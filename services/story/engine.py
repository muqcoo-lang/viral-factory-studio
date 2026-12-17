"""Story Engine Service: Series Bible, Continuity Verification, Branch Locking, and Honest Audience Voting."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vf_core.models import AudienceVote, StoryCharacter, StoryEpisode, StorySeries, StoryShot
from vf_core.security import sanitize_untrusted_text
from vf_core.state_machine import record_audit

from .pilot_kayip_frekans import (
    build_kayip_frekans_episode_1,
    build_kayip_frekans_episode_2_branch,
    build_kayip_frekans_series_spec,
)

# Strict A/B comment matching patterns (ignores ambiguous chatter; never treats comments as instructions)
_EXACT_A_RE = re.compile(r"^\s*(?:seçim\s*|secim\s*|şık\s*|sik\s*|dal\s*)?a(?:\s*[!.\):\-]|\s+seç|\s+sec|\s+olsun|\s+diyorum|\s+bence)?\s*$", re.IGNORECASE)
_EXACT_B_RE = re.compile(r"^\s*(?:seçim\s*|secim\s*|şık\s*|sik\s*|dal\s*)?b(?:\s*[!.\):\-]|\s+seç|\s+sec|\s+olsun|\s+diyorum|\s+bence)?\s*$", re.IGNORECASE)


@dataclass
class ContinuityCheckResult:
    passed: bool
    contradictions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checked_shots: int = 0
    checked_characters: int = 0
    continuity_ledger: dict[str, Any] = field(default_factory=dict)


def parse_vote_comment(raw_text: str) -> tuple[str, bool, str | None, str]:
    """Safely classify untrusted viewer comment into ('A'|'B'|'AMBIGUOUS'|'INVALID', is_valid, reason, sanitized_text)."""
    clean, inj_flags = sanitize_untrusted_text(raw_text or "")
    trimmed = clean.strip()[:300]
    if inj_flags:
        return ("INVALID", False, f"untrusted_injection_flagged:{','.join(inj_flags)}", trimmed)
    if not trimmed:
        return ("INVALID", False, "empty_comment", "")
    if _EXACT_A_RE.match(trimmed):
        return ("A", True, None, trimmed)
    if _EXACT_B_RE.match(trimmed):
        return ("B", True, None, trimmed)
    # Explicit prefix like "A - verici odası", "A — verici odası", or "B: Deniz"
    m_pref = re.match(r"^\s*([ABab])\s*[:\-\—\–\)\.]\s*\S+", trimmed)
    if m_pref:
        ch = m_pref.group(1).upper()
        # Reject if comment mentions both A and B ambiguously
        other = "B" if ch == "A" else "A"
        if re.search(rf"\b{other}\b", trimmed[m_pref.end() :]):
            return ("AMBIGUOUS", False, "mentions_both_choices", trimmed)
        return (ch, True, None, trimmed)
    return ("AMBIGUOUS", False, "no_unambiguous_ab_choice", trimmed)


def hash_voter_id(platform: str, external_user_id: str) -> str:
    """Privacy-minimized salted SHA-256 voter hash scoped strictly to one platform (never assumes cross-platform identity)."""
    raw = f"vf-vote-v1|{platform.lower().strip()}|{external_user_id.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class StoryEngineService:
    """Manages StorySeries, Characters, Episodes, Shots, Continuity, and Branch-Locked Audience Voting."""

    def ensure_pilot_kayip_frekans(self, db: Session, *, channel_id: str | None = None, actor: str = "system") -> tuple[StorySeries, StoryEpisode]:
        """Idempotently seed the original 'Kayıp Frekans' series, characters, Episode 1, and 16 shots."""
        spec = build_kayip_frekans_series_spec()
        series = db.execute(select(StorySeries).where(StorySeries.slug == spec["slug"])).scalar_one_or_none()
        if series is None:
            series = StorySeries(
                channel_id=channel_id,
                slug=spec["slug"],
                title=spec["title"],
                genre=spec["genre"],
                language=spec["language"],
                premise=spec["premise"],
                style_bible_json=spec["style_bible"],
                world_rules_json=spec["world_rules"],
                inventory_json=spec["inventory"],
                unresolved_questions_json=spec["unresolved_questions"],
                revealed_facts_json=spec["revealed_facts"],
                canonical_branch="root",
                current_season=1,
                current_episode=1,
            )
            db.add(series)
            db.flush()

        for ch_spec in spec["characters"]:
            existing_ch = db.execute(
                select(StoryCharacter).where(
                    StoryCharacter.series_id == series.id,
                    StoryCharacter.character_key == ch_spec["character_key"],
                )
            ).scalar_one_or_none()
            if existing_ch is None:
                db.add(
                    StoryCharacter(
                        series_id=series.id,
                        character_key=ch_spec["character_key"],
                        name=ch_spec["name"],
                        role=ch_spec["role"],
                        age_range=ch_spec["age_range"],
                        appearance_json=ch_spec["appearance"],
                        voice_engine=ch_spec["voice_engine"],
                        voice_id=ch_spec["voice_id"],
                        voice_seed=ch_spec["voice_seed"],
                        voice_params_json=ch_spec["voice_params"],
                        goals_json=ch_spec["goals"],
                        relationships_json=ch_spec["relationships"],
                        state_json=ch_spec["state"],
                    )
                )
        db.flush()

        ep1_spec = build_kayip_frekans_episode_1()
        ep1 = db.execute(
            select(StoryEpisode).where(
                StoryEpisode.series_id == series.id,
                StoryEpisode.season_number == 1,
                StoryEpisode.episode_number == 1,
                StoryEpisode.branch_key == "root",
            )
        ).scalar_one_or_none()

        if ep1 is None:
            cont_hash = hashlib.sha256(
                json.dumps(ep1_spec["shots"], sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            ep1 = StoryEpisode(
                series_id=series.id,
                season_number=1,
                episode_number=1,
                branch_key="root",
                title=ep1_spec["title"],
                genre=ep1_spec["genre"],
                language=ep1_spec["language"],
                target_duration_sec=ep1_spec["target_duration_sec"],
                hook_text=ep1_spec["hook_text"],
                recap_text=ep1_spec["recap_text"],
                script_json={
                    "title": ep1_spec["title"],
                    "hook": ep1_spec["hook_text"],
                    "lines": [
                        {
                            "shot_id": s["shot_id"],
                            "speaker": s["speaker"],
                            "emotion": s["emotion"],
                            "text": s["dialogue_text"],
                        }
                        for s in ep1_spec["shots"]
                    ],
                },
                storyboard_json={"shots": ep1_spec["shots"]},
                choice_a_json=ep1_spec["choice_a"],
                choice_b_json=ep1_spec["choice_b"],
                choice_a_continuation=ep1_spec["choice_a_continuation"],
                choice_b_continuation=ep1_spec["choice_b_continuation"],
                voting_status="draft",
                continuity_hash=cont_hash,
            )
            db.add(ep1)
            db.flush()

            for s in ep1_spec["shots"]:
                db.add(
                    StoryShot(
                        episode_id=ep1.id,
                        shot_id=s["shot_id"],
                        scene_id=s["scene_id"],
                        shot_index=s["shot_index"],
                        environment_key=s["environment_key"],
                        framing=s["framing"],
                        camera_motion=s["camera_motion"],
                        lighting_preset=s["lighting_preset"],
                        duration_sec=4.5,
                        action_text=s["action_text"],
                        character_ids_json=s.get("character_ids", []),
                        dialogue_ids_json=[s["shot_id"]],
                        asset_ids_json=[
                            f"procedural:vf-story-blender-set-{s['environment_key']}-v1",
                            "procedural:vf-story-character-ece-v1",
                            "font:windows-segoe-ui-local",
                        ],
                        animation_clips_json=s.get("animation_clips", []),
                        sfx_json=s.get("sfx", []),
                        continuity_in_json=s.get("continuity_in", {}),
                        continuity_out_json=s.get("continuity_out", {}),
                        render_settings_json={
                            "engine": "blender_story_2_5d",
                            "diegetic_label": s.get("diegetic_label", ""),
                            "clock_display": s.get("clock_display", ""),
                            "speaker": s.get("speaker", "narrator_tr"),
                            "emotion": s.get("emotion", "calm_mystery"),
                            "dialogue_text": s.get("dialogue_text", ""),
                        },
                    )
                )
            record_audit(db, action="story.seed_pilot", entity_type="story_episode", entity_id=ep1.id, actor=actor)
            db.flush()

        return series, ep1

    def check_episode_continuity(self, db: Session, episode_id: str) -> ContinuityCheckResult:
        """Verify character outfit consistency, non-HUD assets, distinct A/B choices, and valid shot ordering."""
        ep = db.get(StoryEpisode, episode_id)
        if ep is None:
            return ContinuityCheckResult(passed=False, contradictions=["Episode bulunamadı."])
        series = db.get(StorySeries, ep.series_id)
        chars = db.execute(select(StoryCharacter).where(StoryCharacter.series_id == ep.series_id)).scalars().all()
        shots = db.execute(
            select(StoryShot).where(StoryShot.episode_id == ep.id).order_by(StoryShot.shot_index.asc())
        ).scalars().all()

        contradictions: list[str] = []
        warnings: list[str] = []
        char_by_key = {c.character_key: c for c in chars}

        # 1. Episode 1 should not carry an unnecessary recap
        if ep.episode_number == 1 and ep.recap_text:
            warnings.append("1. bölümde gereksiz önceki bölüm özeti bulundu.")

        # 2. Choices A and B must exist and be meaningfully distinct
        ca = ep.choice_a_json or {}
        cb = ep.choice_b_json or {}
        if not ca.get("short_label") or not cb.get("short_label"):
            contradictions.append("Bölüm sonunda anlamlı A ve B seçimleri tanımlı değil.")
        elif str(ca.get("short_label")).strip().lower() == str(cb.get("short_label")).strip().lower():
            contradictions.append("Seçim A ve Seçim B aynı etikete sahip; gerçek dallanma yok.")
        if ep.choice_a_continuation.strip() == ep.choice_b_continuation.strip():
            contradictions.append("Seçim A ve Seçim B devam özetleri birebir aynı.")

        # 3. Shots must have distinct environments/framings (forbid single-template HUD slides)
        envs = {s.environment_key for s in shots}
        if ep.episode_number == 1 and len(envs) < 3:
            contradictions.append(f"En az 3 farklı ortam/kadraj grubu gerekli; mevcut: {len(envs)}")

        # 4. Character continuity check (outfits & identity)
        locked_outfits: dict[str, str] = {}
        for c in chars:
            outfit = (c.state_json or {}).get("outfit")
            if outfit and (c.appearance_json or {}).get("outfit_locked"):
                locked_outfits[c.character_key] = str(outfit)

        for s in shots:
            for cid in (s.character_ids_json or []):
                if cid not in char_by_key:
                    contradictions.append(f"Shot {s.shot_id}: tanımsız karakter '{cid}'.")
            c_in = s.continuity_in_json or {}
            if "ece_outfit" in c_in and "ece_karahan" in locked_outfits:
                if str(c_in["ece_outfit"]) != locked_outfits["ece_karahan"]:
                    contradictions.append(
                        f"Shot {s.shot_id}: Ece kıyafeti kilitli kanonla çelişiyor ({c_in['ece_outfit']} != {locked_outfits['ece_karahan']})."
                    )

        # 5. Language check
        if series and series.language.startswith("tr") and not ep.language.startswith("tr"):
            contradictions.append(f"Seri dili {series.language} ancak bölüm dili {ep.language}.")

        # 6. Structured continuity ledger (characters, costumes, locations, lighting presets, branch parent)
        locations_seq: list[str] = []
        lighting_by_scene: dict[str, list[str]] = {}
        for s in shots:
            if s.environment_key and (not locations_seq or locations_seq[-1] != s.environment_key):
                locations_seq.append(str(s.environment_key))
            lighting_by_scene.setdefault(str(s.scene_id), [])
            if s.lighting_preset and s.lighting_preset not in lighting_by_scene[str(s.scene_id)]:
                lighting_by_scene[str(s.scene_id)].append(str(s.lighting_preset))

        if ep.episode_number > 1 and not ep.parent_episode_id:
            contradictions.append("Bölüm 2+ üst bölüm (parent_episode_id) süreklilik bağı taşımıyor.")

        ledger = {
            "episode_id": ep.id,
            "episode_number": ep.episode_number,
            "branch_key": ep.branch_key,
            "parent_episode_id": ep.parent_episode_id,
            "canonical_branch": series.canonical_branch if series else None,
            "characters": {
                c.character_key: {
                    "name": c.name,
                    "outfit": (c.state_json or {}).get("outfit"),
                    "outfit_locked": bool((c.appearance_json or {}).get("outfit_locked")),
                    "location": (c.state_json or {}).get("location"),
                }
                for c in chars
            },
            "locations_sequence": locations_seq,
            "unique_environments_count": len(envs),
            "lighting_by_scene": lighting_by_scene,
            "revealed_facts_count": len(series.revealed_facts_json or []) if series else 0,
        }

        return ContinuityCheckResult(
            passed=len(contradictions) == 0,
            contradictions=contradictions,
            warnings=warnings,
            checked_shots=len(shots),
            checked_characters=len(chars),
            continuity_ledger=ledger,
        )

    def open_voting(self, db: Session, episode_id: str, *, window_hours: int = 24, actor: str = "local_studio_user") -> StoryEpisode:
        ep = db.get(StoryEpisode, episode_id)
        if ep is None:
            raise ValueError("Episode not found")
        if ep.voting_status == "branch_locked":
            return ep
        ep.voting_status = "voting_open"
        ep.voting_deadline = datetime.now(UTC) + timedelta(hours=max(1, int(window_hours)))
        record_audit(db, action="story.voting_open", entity_type="story_episode", entity_id=ep.id, actor=actor)
        db.flush()
        return ep

    def record_vote(
        self,
        db: Session,
        *,
        episode_id: str,
        platform: str,
        voter_external_id: str,
        raw_comment: str,
        source_type: str = "manual_entry",
        is_simulation: bool = False,
    ) -> AudienceVote:
        """Record an audience vote with strict per-platform deduplication and injection sanitization."""
        ep = db.get(StoryEpisode, episode_id)
        if ep is None:
            raise ValueError("Episode not found")
        if ep.voting_status == "branch_locked":
            raise ValueError("Voting is already branch_locked for this episode")

        parsed_choice, is_valid, rejection_reason, sanitized = parse_vote_comment(raw_comment)
        vhash = hash_voter_id(platform, voter_external_id)

        # Deduplicate strictly within the same platform (never assume cross-platform identity!)
        if is_valid:
            prior = db.execute(
                select(AudienceVote).where(
                    AudienceVote.episode_id == episode_id,
                    AudienceVote.platform == platform,
                    AudienceVote.voter_hash == vhash,
                    AudienceVote.is_valid.is_(True),
                    AudienceVote.is_simulation.is_(is_simulation),
                )
            ).scalar_one_or_none()
            if prior is not None:
                is_valid = False
                rejection_reason = "duplicate_voter_same_platform"

        vote = AudienceVote(
            episode_id=episode_id,
            platform=platform,
            source_type="simulation" if is_simulation else source_type,
            voter_hash=vhash,
            raw_comment_sanitized=sanitized,
            parsed_choice=parsed_choice,
            is_valid=is_valid,
            rejection_reason=rejection_reason,
            is_simulation=is_simulation,
        )
        db.add(vote)
        db.flush()
        return vote

    def tally_votes(self, db: Session, episode_id: str, *, include_simulation: bool = False) -> dict[str, Any]:
        """Compute exact per-platform & aggregate valid vote counts; never fabricates numbers."""
        ep = db.get(StoryEpisode, episode_id)
        if ep is None:
            raise ValueError("Episode not found")
        series = db.get(StorySeries, ep.series_id)
        policy = (series.vote_policy_json if series else None) or {}

        stmt = select(AudienceVote).where(AudienceVote.episode_id == episode_id)
        if not include_simulation:
            stmt = stmt.where(AudienceVote.is_simulation.is_(False))
        votes = db.execute(stmt).scalars().all()

        by_platform: dict[str, dict[str, int]] = {}
        valid_a = 0
        valid_b = 0
        rejected = 0
        any_sim = False

        for v in votes:
            if v.is_simulation:
                any_sim = True
            p_bucket = by_platform.setdefault(v.platform, {"A": 0, "B": 0, "rejected": 0})
            if not v.is_valid:
                rejected += 1
                p_bucket["rejected"] += 1
            elif v.parsed_choice == "A":
                valid_a += 1
                p_bucket["A"] += 1
            elif v.parsed_choice == "B":
                valid_b += 1
                p_bucket["B"] += 1

        valid_total = valid_a + valid_b
        if valid_total == 0:
            winner = str(policy.get("no_vote_default", "A")).upper()
            resolution_rule = "no_vote_editorial_default"
            pct_a = None
            pct_b = None
        elif valid_a > valid_b:
            winner = "A"
            resolution_rule = "majority"
            pct_a = round((valid_a / valid_total) * 100.0, 1)
            pct_b = round(100.0 - pct_a, 1)
        elif valid_b > valid_a:
            winner = "B"
            resolution_rule = "majority"
            pct_a = round((valid_a / valid_total) * 100.0, 1)
            pct_b = round(100.0 - pct_a, 1)
        else:
            tb = str(policy.get("tie_breaker", "editorial_default_A"))
            winner = "B" if tb.endswith("_B") else "A"
            resolution_rule = f"tie_breaker:{tb}"
            pct_a = 50.0
            pct_b = 50.0

        return {
            "episode_id": episode_id,
            "has_vote_data": valid_total > 0,
            "status_label": "oy verisi yok" if valid_total == 0 else ("simülasyon verisi (canlı değil)" if any_sim else "gerçek oylama"),
            "is_simulation": any_sim,
            "valid_a": valid_a,
            "valid_b": valid_b,
            "valid_total": valid_total,
            "rejected_count": rejected,
            "pct_a": pct_a,
            "pct_b": pct_b,
            "by_platform": by_platform,
            "recommended_winner": winner,
            "resolution_rule": resolution_rule,
        }

    def close_voting_and_lock_branch(
        self,
        db: Session,
        episode_id: str,
        *,
        include_simulation: bool = False,
        override_winner: str | None = None,
        actor: str = "local_studio_user",
    ) -> tuple[StoryEpisode, StoryEpisode, bool]:
        """Idempotently close voting, lock winning branch, and create the next episode without duplication."""
        ep = db.get(StoryEpisode, episode_id)
        if ep is None:
            raise ValueError("Episode not found")
        series = db.get(StorySeries, ep.series_id)
        if series is None:
            raise ValueError("Series not found")

        summary = self.tally_votes(db, episode_id, include_simulation=include_simulation)
        if ep.voting_status == "branch_locked" and ep.winning_branch:
            winner = ep.winning_branch
        else:
            winner = str(override_winner or summary["recommended_winner"]).upper()
            if winner not in ("A", "B"):
                raise ValueError(f"Invalid branch winner: {winner}")
            ep.winning_branch = winner
            ep.voting_status = "branch_locked"
            ep.branch_locked_at = datetime.now(UTC)
            ep.vote_summary_json = summary

        next_ep_num = ep.episode_number + 1
        next_branch_key = f"ep{ep.episode_number}_{winner}"

        # Idempotency: NEVER duplicate the next episode if voting close is re-processed!
        existing_next = db.execute(
            select(StoryEpisode).where(
                StoryEpisode.series_id == series.id,
                StoryEpisode.season_number == ep.season_number,
                StoryEpisode.episode_number == next_ep_num,
                StoryEpisode.branch_key == next_branch_key,
            )
        ).scalar_one_or_none()
        if existing_next is not None:
            return ep, existing_next, False

        next_spec = build_kayip_frekans_episode_2_branch(winner, summary)
        next_ep = StoryEpisode(
            series_id=series.id,
            season_number=ep.season_number,
            episode_number=next_ep_num,
            branch_key=next_branch_key,
            parent_episode_id=ep.id,
            title=next_spec["title"],
            genre=next_spec["genre"],
            language=next_spec["language"],
            target_duration_sec=next_spec["target_duration_sec"],
            hook_text=next_spec["hook_text"],
            recap_text=next_spec["recap_text"],
            script_json={
                "title": next_spec["title"],
                "branch": winner,
                "lines": [
                    {
                        "shot_id": s["shot_id"],
                        "speaker": s["speaker"],
                        "emotion": s["emotion"],
                        "text": s["dialogue_text"],
                    }
                    for s in next_spec["shots"]
                ],
            },
            storyboard_json={"shots": next_spec["shots"]},
            choice_a_json=next_spec["choice_a"],
            choice_b_json=next_spec["choice_b"],
            choice_a_continuation=next_spec["choice_a_continuation"],
            choice_b_continuation=next_spec["choice_b_continuation"],
            voting_status="draft",
        )
        db.add(next_ep)
        db.flush()

        for s in next_spec["shots"]:
            db.add(
                StoryShot(
                    episode_id=next_ep.id,
                    shot_id=s["shot_id"],
                    scene_id=s["scene_id"],
                    shot_index=s["shot_index"],
                    environment_key=s["environment_key"],
                    framing=s["framing"],
                    camera_motion=s["camera_motion"],
                    lighting_preset=s["lighting_preset"],
                    duration_sec=5.0,
                    action_text=s["action_text"],
                    character_ids_json=s.get("character_ids", []),
                    dialogue_ids_json=[s["shot_id"]],
                    asset_ids_json=[
                        f"procedural:vf-story-blender-set-{s['environment_key']}-v1",
                        "procedural:vf-story-character-ece-v1",
                    ],
                    continuity_in_json=s.get("continuity_in", {}),
                    continuity_out_json=s.get("continuity_out", {}),
                    render_settings_json={
                        "engine": "blender_story_2_5d",
                        "diegetic_label": s.get("diegetic_label", ""),
                        "clock_display": s.get("clock_display", ""),
                        "speaker": s.get("speaker", "narrator_tr"),
                        "emotion": s.get("emotion", "calm_mystery"),
                        "dialogue_text": s.get("dialogue_text", ""),
                    },
                )
            )

        if not include_simulation:
            series.canonical_branch = next_branch_key
            series.current_episode = next_ep_num
            facts = list(series.revealed_facts_json or [])
            for f in next_spec.get("new_revealed_facts", []):
                if f not in facts:
                    facts.append(f)
            series.revealed_facts_json = facts

        record_audit(
            db,
            action="story.branch_locked",
            entity_type="story_episode",
            entity_id=ep.id,
            actor=actor,
            new_state=f"branch_{winner}",
            detail={"next_episode_id": next_ep.id, "is_simulation": include_simulation, "summary": summary},
        )
        db.flush()
        return ep, next_ep, True

    def generate_ai_story_series(
        self,
        db: Session,
        *,
        topic_or_premise: str,
        genre: str = "mystery_thriller",
        language: str = "tr-TR",
        episode_title: str | None = None,
        target_duration_sec: int = 35,
        character_count: int = 2,
        actor: str = "local_studio_user",
    ) -> dict[str, Any]:
        """Use local Gemma-4-12B-it to generate a complete Turkish serialized story bible, cast, choices, and 8 fast AI 2.5D shots."""
        import json
        import re
        from uuid import uuid4

        def _clean(val: Any, max_len: int = 400) -> str:
            return sanitize_untrusted_text(str(val or ""), max_len)[0].strip()

        clean_topic = _clean(topic_or_premise, 1200)
        if not clean_topic:
            raise ValueError("Konu veya hikâye fikri boş olamaz.")

        spec: dict[str, Any] | None = None
        model_used = "Gemma-4-12B-it-GGUF"
        generation_mode = "llm"
        last_llm_err = ""
        try:
            from services.factory.role_router import call_role_llm
            from services.gpu_orchestrator import prepare_gpu_for_llm
            from services.model_router.lemonade_client import ensure_lemonade_server_running

            ensure_lemonade_server_running()
            try:
                prepare_gpu_for_llm()
            except Exception:
                pass

            sys_prompt = (
                "Sen ödüllü bir Türkçe dikey (9:16) kısa dizi ve viral hikâye yönetmenisin.\n"
                "Kullanıcının fikrinden sürükleyici, duygu yüklü, somut ayrıntılarla dolu bir hikâye serisi, tutarlı karakterler, "
                "finalde izleyici A/B ikilemi ve TAM 8 HIZLI SAHNELİ (her sahne 7-14 kelime, toplam ~32-38 sn) ilk bölüm yaz.\n\n"
                "ZORUNLU SENARYO VE GÖRSEL KURALLARI:\n"
                "1. ASLA 'ilk başta sıradan bir kayıt gibi duruyordu', 'hikâyenin kilit noktası' gibi genel özet/dolgu cümleler yazma! "
                "Somut isim, mekân, nesne, tarih ve fiziksel tepki ver.\n"
                "2. İlk sahnede (sh_01) izleyiciyi ilk 2 saniyede çarpan, merak/şok uyandıran somut bir açılış cümlesi kur.\n"
                "3. 8 sahneyi gerçek olay örgüsüne göre kur: "
                "sh_01 Kanca/Uyanış -> sh_02 Somut Anomali -> sh_03 İlk Karşılaşma -> sh_04 Şok Edici Sürpriz -> "
                "sh_05 Yükselen Tehlike/Gerilim -> sh_06 Duygusal Gerçek -> sh_07 Doruk İkilemi -> sh_08 İzleyici A/B Sorusu.\n"
                "4. SES TUTARLILIĞI: `narrator_tr` ana anlatıcı olarak en az 6 sahneyi taşır (`sh_01, sh_02, sh_04, sh_05, sh_07, sh_08`). "
                "`protagonist` en fazla 1-2 dramatik kısa replikte konuşur. "
                "Kilitli VoxCPM2 ses profilleri ve cinsiyet eşleşmesi ZORUNLUDUR: "
                "`tr_voxcpm2_belgesel_erkek` (erkek anlatıcı), `tr_voxcpm2_sinema_gerilim` (erkek dramatik/gerilim karakter), "
                "`tr_voxcpm2_podcast_samimi` (erkek sıcak karakter), `tr_voxcpm2_hikaye_kadin` (kadın karakter). "
                "Her karakterin `gender` alanını (`male` veya `female`) ve `voice_profile` seçimini cinsiyetine birebir uydur.\n"
                "5. DUYGULAR: Sahne tonuna göre seç: `merak`, `gizem`, `saskinlik`, `gerilim`, `heyecanli`, `hayranlik`, `sicak_samimi`, `kararli`.\n"
                "6. GÖRSEL YÖNETİM (`visual_prompt`): Her sahne için 18-28 kelimelik İNGİLİZCE fotogerçekçi betimleme yaz. "
                "Ana karakterin fiziksel görünümünü tüm sahnelerde tutarlı tut; her sahnede FARKLI kamera açısı ve aksiyon "
                "(extreme close-up, wide cinematic shot, over-the-shoulder, low-angle, POV) + dramatik sinematik ışık kullan. "
                "ASLA ekrandaki yazı, tarih, tablet/telefon ekranı yakın çekimi, tabela veya holografik metin tarif etme; "
                "bunun yerine karakterin yüzünü, elindeki parlak cihazın yüzüne vuran ışığını veya dramatik mekânı sinematik betimle ve sonuna ekle: "
                "`vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks`.\n"
                "Sadece geçerli JSON döndür:\n"
                '{"series_title": "...", "premise": "1-2 kısa cümle", '
                '"world_rules": ["Somut kural 1", "Kural 2"], '
                '"inventory": ["Somut nesne 1", "Nesne 2"], '
                '"unresolved_questions": ["Ana gizem sorusu?"], '
                '"characters": [{"character_key": "protagonist", "name": "Ad Soyad", "role": "protagonist", "gender": "male", "voice_profile": "tr_voxcpm2_sinema_gerilim"}], '
                '"episode_title": "Bölüm 1: ...", "hook_text": "...", '
                '"choice_a": {"key": "A", "short_label": "Kısa A seçimi", "description": "Somut A sonucu"}, '
                '"choice_b": {"key": "B", "short_label": "Kısa B seçimi", "description": "Somut B sonucu"}, '
                '"choice_a_continuation": "Kısa devam A", "choice_b_continuation": "Kısa devam B", '
                '"shots": [{"shot_id": "sh_01", "speaker": "narrator_tr", "emotion": "merak", "camera_motion": "dolly_zoom", "diegetic_label": "KISA ETİKET", "dialogue_text": "7-14 kelimelik somut ve vurucu Türkçe cümle.", "visual_prompt": "Wide cinematic shot of ..., dramatic lighting, vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks"}]}'
            )
            user_prompt = (
                f"Hikâye Fikri / Konu: {clean_topic}\n"
                f"Tür: {genre} · Dil: {language} · Hedef Süre: {target_duration_sec} sn · Karakter Sayısı: {character_count}\n"
                + (f"Tercih Edilen Bölüm Başlığı: {episode_title}\n" if episode_title else "")
                + "\nİlk 2 saniyede izleyiciyi kilitleyen, somut olay örgülü 8 hızlı sahneli ve konuya özel A/B ikilemi bırakan ilk bölümü JSON olarak üret."
            )
            for attempt_idx, temp_val in enumerate((0.65, 0.45)):
                resp = call_role_llm(
                    "creative_script",
                    sys_prompt,
                    user_prompt,
                    max_tokens=2600,
                    temperature=temp_val,
                    json_mode=True,
                    timeout_sec=180.0,
                )
                if not resp.get("ok"):
                    last_llm_err = str(resp.get("error") or "LLM yanıt vermedi")
                    continue
                cand = resp.get("parsed_json")
                if not isinstance(cand, dict):
                    raw_txt = str(resp.get("content") or "").strip()
                    m_obj = re.search(r"\{[\s\S]*", raw_txt)
                    if m_obj:
                        frag = m_obj.group(0)
                        for suffix in ("", "]}", '"}]}', '"}]}'):
                            try:
                                cand_try = json.loads(frag + suffix)
                                if isinstance(cand_try, dict):
                                    cand = cand_try
                                    break
                            except Exception:
                                pass
                if isinstance(cand, dict) and isinstance(cand.get("shots"), list) and len(cand["shots"]) >= 5:
                    spec = cand
                    model_used = str(resp.get("model_used") or "Gemma-4-12B-it-GGUF")
                    generation_mode = "llm"
                    break
                last_llm_err = f"Geçersiz/eksik sahne JSON çıktısı (deneme {attempt_idx + 1})"
        except Exception as exc:
            last_llm_err = str(exc)
            spec = None

        if spec is None:
            raise RuntimeError(
                f"AI hikâye senaryosu üretilemedi ({last_llm_err or 'Lemonade / Gemma-4-12B yanıt vermedi'}). "
                "Sahte şablon metin üretilmedi; lütfen Lemonade sunucusunu kontrol edip tekrar deneyin."
            )

        raw_series_title = _clean(spec.get("series_title") or clean_topic[:64], 180)
        slug_base = re.sub(r"[^a-z0-9]+", "-", raw_series_title.lower()).strip("-") or "hikaye"
        slug = f"{slug_base[:56]}-{uuid4().hex[:6]}"

        series = StorySeries(
            slug=slug,
            title=raw_series_title,
            genre=genre[:48],
            language=language[:16],
            premise=_clean(spec.get("premise") or clean_topic, 600),
            style_bible_json={"visual_engine": "ai_2_5d_sdxl", "aspect_ratio": "9:16", "generation_mode": generation_mode},
            world_rules_json=[_clean(x, 180) for x in (spec.get("world_rules") or []) if str(x).strip()][:6],
            timeline_json=[{"episode": 1, "event": _clean(spec.get("episode_title") or "Bölüm 1", 160)}],
            inventory_json=[_clean(x, 120) for x in (spec.get("inventory") or []) if str(x).strip()][:8],
            unresolved_questions_json=[_clean(x, 200) for x in (spec.get("unresolved_questions") or []) if str(x).strip()][:6],
            revealed_facts_json=[],
            canonical_branch="root",
            current_season=1,
            current_episode=1,
            status="active",
        )
        db.add(series)
        db.flush()

        # Always register studio narrator_tr + LLM cast using locked pure VoxCPM2 persona profiles
        # Leave voice_params_json empty unless an explicit ASCII design cue exists so the built-in voice anchor locks cleanly!
        char_defs: list[dict[str, Any]] = [
            {
                "character_key": "narrator_tr",
                "name": "Stüdyo Anlatıcı",
                "role": "narrator",
                "voice_engine": "voxcpm2",
                "voice_id": "tr_voxcpm2_belgesel_erkek",
                "voice_seed": 42,
                "voice_prompt": "",
            }
        ]
        seen_keys = {"narrator_tr"}
        topic_lower = clean_topic.lower()
        male_topic = bool(re.search(r"\b(adam|erkek|oğlan|baba|dede|bey|genç adam)\b", topic_lower)) and not bool(
            re.search(r"\b(kadın|kız|anne|hanım)\b", topic_lower)
        )
        for idx_c, ch in enumerate((spec.get("characters") or [])[:4], start=1):
            if not isinstance(ch, dict):
                continue
            ckey = re.sub(r"[^a-z0-9_]+", "_", str(ch.get("character_key") or f"karakter_{idx_c}").lower()).strip("_") or f"karakter_{idx_c}"
            if ckey in seen_keys:
                continue
            seen_keys.add(ckey)
            gender = str(ch.get("gender") or "").strip().lower()
            is_male_char = gender in {"male", "erkek", "m"}
            is_female_char = gender in {"female", "kadin", "kadın", "f"}
            vp_id = str(ch.get("voice_profile") or "").strip()
            if vp_id not in {"tr_voxcpm2_belgesel_erkek", "tr_voxcpm2_hikaye_kadin", "tr_voxcpm2_sinema_gerilim", "tr_voxcpm2_podcast_samimi"}:
                vp_id = (
                    "tr_voxcpm2_sinema_gerilim"
                    if (is_male_char or (not is_female_char and (male_topic or idx_c % 2 == 0)))
                    else "tr_voxcpm2_hikaye_kadin"
                )
            elif vp_id == "tr_voxcpm2_hikaye_kadin" and (
                is_male_char or (str(ch.get("role") or "").strip().lower() == "protagonist" and male_topic and not is_female_char)
            ):
                vp_id = "tr_voxcpm2_sinema_gerilim"
            elif vp_id in {"tr_voxcpm2_belgesel_erkek", "tr_voxcpm2_sinema_gerilim", "tr_voxcpm2_podcast_samimi"} and is_female_char:
                vp_id = "tr_voxcpm2_hikaye_kadin"
            char_defs.append(
                {
                    "character_key": ckey[:64],
                    "name": _clean(ch.get("name") or f"Karakter {idx_c}", 110),
                    "role": _clean(ch.get("role") or "character", 48),
                    "voice_engine": "voxcpm2",
                    "voice_id": vp_id,
                    "voice_seed": 108 if vp_id in {"tr_voxcpm2_hikaye_kadin", "tr_voxcpm2_sinema_gerilim"} else (77 if vp_id == "tr_voxcpm2_podcast_samimi" else 42),
                    "voice_prompt": "",
                }
            )

        for cd in char_defs:
            v_params = {"voice_prompt": cd["voice_prompt"]} if cd["voice_prompt"] else {}
            db.add(
                StoryCharacter(
                    series_id=series.id,
                    character_key=cd["character_key"],
                    name=cd["name"],
                    role=cd["role"],
                    voice_engine=cd["voice_engine"],
                    voice_id=cd["voice_id"],
                    voice_seed=cd["voice_seed"],
                    voice_params_json=v_params,
                    appearance_json={"style": "photorealistic_9_16"},
                    goals_json=[],
                    relationships_json={},
                    state_json={"status": "active"},
                )
            )

        def _clean(val: Any, max_len: int = 400) -> str:
            return sanitize_untrusted_text(str(val or ""), max_len)[0].strip()

        raw_shots = list(spec.get("shots") or [])[:8]
        norm_shots: list[dict[str, Any]] = []
        valid_cams = {"dolly_zoom", "orbit_pan", "dolly_in", "crane_up", "ken_burns_parallax"}
        for idx_s, sh in enumerate(raw_shots, start=1):
            if not isinstance(sh, dict):
                continue
            is_last = idx_s == len(raw_shots)
            spk = str(sh.get("speaker") or "narrator_tr").strip().lower()
            if spk not in seen_keys:
                spk = "narrator_tr"
            emo = str(sh.get("emotion") or "merak").strip().lower()
            cam = str(sh.get("camera_motion") or "dolly_in").strip().lower()
            if cam not in valid_cams:
                cam = "dolly_zoom" if idx_s == 1 else "dolly_in"
            dlg = _clean(sh.get("dialogue_text"), 450)
            vp_txt = _clean(sh.get("visual_prompt") or f"Vertical 9:16 cinematic scene for {clean_topic[:80]}, no text, no watermarks", 480)
            lbl = _clean(sh.get("diegetic_label"), 24)
            if not dlg:
                continue
            if not dlg.endswith((".", "!", "?", "…")):
                dlg += "."
            norm_shots.append(
                {
                    "shot_id": f"sh_{idx_s:02d}",
                    "scene_id": f"scene_{idx_s:02d}",
                    "shot_index": idx_s,
                    "environment_key": "choice_split_ab" if is_last else f"ai_scene_{idx_s:02d}",
                    "framing": "interactive_choice_hold" if is_last else ("hero_reveal" if idx_s == 1 else "medium"),
                    "camera_motion": cam,
                    "lighting_preset": "editorial_ice_amber",
                    "action_text": _clean(sh.get("action_text") or vp_txt[:140], 240),
                    "dialogue_text": dlg,
                    "visual_prompt": vp_txt,
                    "render_mode": "ai_2_5d",
                    "speaker": spk,
                    "emotion": emo,
                    "diegetic_label": lbl,
                    "character_ids": [spk],
                }
            )

        def _norm_choice(raw: Any, key: str, d_lbl: str, d_desc: str) -> dict[str, Any]:
            d = raw if isinstance(raw, dict) else {}
            lbl = _clean(d.get("short_label") or d.get("label") or d_lbl, 60)
            desc = _clean(d.get("description") or d.get("summary") or d_desc or lbl, 140)
            return {"key": key, "short_label": lbl, "description": desc, "label": lbl, "summary": desc}

        ep_title = _clean(spec.get("episode_title") or episode_title or f"Bölüm 1: {raw_series_title}", 220)
        ca = _norm_choice(spec.get("choice_a"), "A", "Sinyali Takip Et", "Tünelin derinliğine ilerle")
        cb = _norm_choice(spec.get("choice_b"), "B", "Tüneli Terk Et", "Güvenli çıkışa yönel")

        ep = StoryEpisode(
            series_id=series.id,
            season_number=1,
            episode_number=1,
            branch_key="root",
            title=ep_title,
            genre=genre[:48],
            language=language[:16],
            target_duration_sec=target_duration_sec,
            hook_text=_clean(spec.get("hook_text") or (norm_shots[0]["dialogue_text"] if norm_shots else clean_topic), 400),
            recap_text=None,
            script_json={"title": ep_title, "lines": [{"shot_id": s["shot_id"], "speaker": s["speaker"], "emotion": s["emotion"], "text": s["dialogue_text"]} for s in norm_shots]},
            storyboard_json={"shots": norm_shots},
            choice_a_json=ca,
            choice_b_json=cb,
            choice_a_continuation=_clean(spec.get("choice_a_continuation"), 400),
            choice_b_continuation=_clean(spec.get("choice_b_continuation"), 400),
            voting_status="draft",
        )
        db.add(ep)
        db.flush()

        for s in norm_shots:
            db.add(
                StoryShot(
                    episode_id=ep.id,
                    shot_id=s["shot_id"],
                    scene_id=s["scene_id"],
                    shot_index=s["shot_index"],
                    environment_key=s["environment_key"],
                    framing=s["framing"],
                    camera_motion=s["camera_motion"],
                    lighting_preset=s["lighting_preset"],
                    duration_sec=round(max(2.5, target_duration_sec / max(1, len(norm_shots))), 2),
                    action_text=s["action_text"],
                    character_ids_json=s["character_ids"],
                    dialogue_ids_json=[s["shot_id"]],
                    asset_ids_json=[],
                    continuity_in_json={},
                    continuity_out_json={},
                    render_settings_json={
                        "engine": "ai_2_5d",
                        "render_mode": "ai_2_5d",
                        "visual_prompt": s["visual_prompt"],
                        "diegetic_label": s["diegetic_label"],
                        "speaker": s["speaker"],
                        "emotion": s["emotion"],
                        "dialogue_text": s["dialogue_text"],
                    },
                )
            )

        record_audit(
            db,
            action="story.series_generated",
            entity_type="story_series",
            entity_id=series.id,
            actor=actor,
            new_state="created",
            detail={"episode_id": ep.id, "shot_count": len(norm_shots), "generation_mode": generation_mode, "model_used": model_used},
        )
        db.flush()
        return {
            "series_id": series.id,
            "episode_id": ep.id,
            "series_title": series.title,
            "episode_title": ep.title,
            "shot_count": len(norm_shots),
            "generation_mode": generation_mode,
            "model_used": model_used,
        }

    def generate_next_ai_episode(
        self,
        db: Session,
        series_id: str,
        *,
        winning_branch: str | None = None,
        choice_hint: str | None = None,
        target_duration_sec: int = 35,
        actor: str = "local_studio_user",
    ) -> dict[str, Any]:
        """Generate the next serialized AI episode continuing a StorySeries with unbroken cast & facts."""
        from uuid import uuid4

        series = db.get(StorySeries, series_id)
        if series is None:
            raise ValueError("Hikâye serisi bulunamadı.")
        prev_ep = (
            db.execute(
                select(StoryEpisode)
                .where(StoryEpisode.series_id == series.id)
                .order_by(StoryEpisode.episode_number.desc(), StoryEpisode.created_at.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        chars = db.execute(select(StoryCharacter).where(StoryCharacter.series_id == series.id)).scalars().all()
        branch = (winning_branch or (prev_ep.winning_branch if prev_ep and prev_ep.winning_branch in ("A", "B") else "A")).upper()
        next_num = (prev_ep.episode_number + 1) if prev_ep else 2
        branch_key = f"ep{next_num - 1}_{branch}_ai_{uuid4().hex[:5]}"

        cont_note = ""
        if prev_ep is not None:
            cont_note = prev_ep.choice_a_continuation if branch == "A" else prev_ep.choice_b_continuation
            if prev_ep.voting_status != "branch_locked":
                prev_ep.winning_branch = branch
                prev_ep.voting_status = "branch_locked"
                prev_ep.branch_locked_at = datetime.now(UTC)

        char_keys = [c.character_key for c in chars] or ["narrator_tr"]
        spec: dict[str, Any] | None = None
        model_used = "Gemma-4-12B-it-GGUF"
        generation_mode = "llm"
        last_llm_err = ""
        try:
            from services.factory.role_router import call_role_llm
            from services.gpu_orchestrator import prepare_gpu_for_llm
            from services.model_router.lemonade_client import ensure_lemonade_server_running

            ensure_lemonade_server_running()
            try:
                prepare_gpu_for_llm()
            except Exception:
                pass

            sys_prompt = (
                "Sen devam eden bir Türkçe interaktif kısa dizi yönetmenisin.\n"
                "Verilen seri kimliğini ve önceki bölüm sonucunu devam ettiren, TAM 8 HIZLI SAHNELİ "
                "(her sahne 7-14 kelime, somut olaylar, sıfır dolgu cümle, toplam ~35 sn) yeni bölüm yaz.\n"
                "6+ sahnede `narrator_tr` anlatıcı konuşsun; her `visual_prompt` 18-28 kelime İngilizce sinematik sahne olsun. "
                "ASLA ekrandaki yazı, tarih, tablet/telefon ekranı yakın çekimi, tabela veya holografik metin tarif etme; "
                "bunun yerine karakterin yüzünü, elindeki parlak cihazın yüzüne vuran ışığını veya dramatik mekânı sinematik betimle ve sonuna "
                "`vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks` ekle.\n"
                "Sadece JSON döndür: "
                '{"episode_title": "...", "hook_text": "...", "recap_text": "...", '
                '"choice_a": {"key": "A", "short_label": "...", "description": "..."}, '
                '"choice_b": {"key": "B", "short_label": "...", "description": "..."}, '
                '"choice_a_continuation": "...", "choice_b_continuation": "...", '
                '"shots": [{"shot_id": "sh_01", "speaker": "narrator_tr", "emotion": "merak|gizem|gerilim|heyecanli|kararli", "camera_motion": "dolly_zoom|dolly_in|orbit_pan|crane_up", "diegetic_label": "BÖLÜM X", "dialogue_text": "7-14 kelimelik Türkçe replik", "visual_prompt": "Vertical 9:16 photorealistic 35mm film still..., no text, no words, no watermarks"}]}'
            )
            user_prompt = (
                f"Seri: {series.title} | Premis: {series.premise}\n"
                f"Mevcut Karakter Anahtarları: {char_keys}\n"
                f"Yeni Bölüm No: {next_num} (Kazanan Seçim: {branch} -> {cont_note})\n"
                + (f"Kullanıcı Yönlendirmesi: {choice_hint}\n" if choice_hint else "")
            )
            for attempt_idx, temp_val in enumerate((0.62, 0.45)):
                resp = call_role_llm("creative_script", sys_prompt, user_prompt, max_tokens=2500, temperature=temp_val, json_mode=True, timeout_sec=180.0)
                if not resp.get("ok"):
                    last_llm_err = str(resp.get("error") or "LLM yanıt vermedi")
                    continue
                cand = resp.get("parsed_json")
                if not isinstance(cand, dict):
                    raw_txt = str(resp.get("content") or "").strip()
                    m_obj = re.search(r"\{[\s\S]*", raw_txt)
                    if m_obj:
                        frag = m_obj.group(0)
                        for suffix in ("", "]}", '"}]}', '"}]}'):
                            try:
                                cand_try = json.loads(frag + suffix)
                                if isinstance(cand_try, dict):
                                    cand = cand_try
                                    break
                            except Exception:
                                pass
                if isinstance(cand, dict) and isinstance(cand.get("shots"), list) and len(cand["shots"]) >= 5:
                    spec = cand
                    model_used = str(resp.get("model_used") or "Gemma-4-12B-it-GGUF")
                    generation_mode = "llm"
                    break
                last_llm_err = f"Geçersiz/eksik devam bölümü JSON çıktısı (deneme {attempt_idx + 1})"
        except Exception as exc:
            last_llm_err = str(exc)
            spec = None

        if spec is None:
            raise RuntimeError(
                f"AI devam bölümü senaryosu üretilemedi ({last_llm_err or 'Lemonade / Gemma-4-12B yanıt vermedi'}). "
                "Sahte şablon metin üretilmedi; lütfen Lemonade sunucusunu kontrol edip tekrar deneyin."
            )

        def _clean(val: Any, max_len: int = 400) -> str:
            return sanitize_untrusted_text(str(val or ""), max_len)[0].strip()

        raw_shots = list(spec.get("shots") or [])[:8]
        norm_shots: list[dict[str, Any]] = []
        valid_cams = {"dolly_zoom", "orbit_pan", "dolly_in", "crane_up", "ken_burns_parallax"}
        char_set = set(char_keys)
        for idx_s, sh in enumerate(raw_shots, start=1):
            if not isinstance(sh, dict):
                continue
            is_last = idx_s == len(raw_shots)
            spk = str(sh.get("speaker") or "narrator_tr").strip().lower()
            if spk not in char_set:
                spk = char_keys[0]
            cam = str(sh.get("camera_motion") or "dolly_in").strip().lower()
            if cam not in valid_cams:
                cam = "dolly_in"
            dlg = _clean(sh.get("dialogue_text"), 450)
            vp_txt = _clean(sh.get("visual_prompt") or f"Vertical 9:16 cinema scene for {series.title[:60]}, no text, no watermarks", 480)
            if not dlg:
                continue
            if not dlg.endswith((".", "!", "?", "…")):
                dlg += "."
            norm_shots.append(
                {
                    "shot_id": f"sh_{idx_s:02d}",
                    "scene_id": f"scene_{idx_s:02d}",
                    "shot_index": idx_s,
                    "environment_key": "choice_split_ab" if is_last else f"ai_scene_{idx_s:02d}",
                    "framing": "interactive_choice_hold" if is_last else ("hero_reveal" if idx_s == 1 else "medium"),
                    "camera_motion": cam,
                    "lighting_preset": "editorial_ice_amber",
                    "action_text": vp_txt[:220],
                    "dialogue_text": dlg,
                    "visual_prompt": vp_txt,
                    "render_mode": "ai_2_5d",
                    "speaker": spk,
                    "emotion": str(sh.get("emotion") or "merak").strip().lower(),
                    "diegetic_label": _clean(sh.get("diegetic_label") or f"BÖLÜM {next_num}", 24),
                    "character_ids": [spk],
                }
            )

        def _norm_choice(raw: Any, key: str, d_lbl: str, d_desc: str) -> dict[str, Any]:
            d = raw if isinstance(raw, dict) else {}
            lbl = _clean(d.get("short_label") or d.get("label") or d_lbl, 60)
            desc = _clean(d.get("description") or d.get("summary") or d_desc or lbl, 140)
            return {"key": key, "short_label": lbl, "description": desc, "label": lbl, "summary": desc}

        ep_title = _clean(spec.get("episode_title") or f"Bölüm {next_num}", 220)
        ep = StoryEpisode(
            series_id=series.id,
            season_number=series.current_season,
            episode_number=next_num,
            branch_key=branch_key,
            parent_episode_id=prev_ep.id if prev_ep else None,
            title=ep_title,
            genre=series.genre,
            language=series.language,
            target_duration_sec=target_duration_sec,
            hook_text=_clean(spec.get("hook_text"), 400),
            recap_text=_clean(spec.get("recap_text") or cont_note, 400),
            script_json={"title": ep_title, "lines": [{"shot_id": s["shot_id"], "speaker": s["speaker"], "emotion": s["emotion"], "text": s["dialogue_text"]} for s in norm_shots]},
            storyboard_json={"shots": norm_shots},
            choice_a_json=_norm_choice(spec.get("choice_a"), "A", "Riskli Hamle", "İpucu kapısını arala"),
            choice_b_json=_norm_choice(spec.get("choice_b"), "B", "Kanıtı Koru", "Sessizce veri topla"),
            choice_a_continuation=_clean(spec.get("choice_a_continuation"), 400),
            choice_b_continuation=_clean(spec.get("choice_b_continuation"), 400),
            voting_status="draft",
        )
        db.add(ep)
        db.flush()

        for s in norm_shots:
            db.add(
                StoryShot(
                    episode_id=ep.id,
                    shot_id=s["shot_id"],
                    scene_id=s["scene_id"],
                    shot_index=s["shot_index"],
                    environment_key=s["environment_key"],
                    framing=s["framing"],
                    camera_motion=s["camera_motion"],
                    lighting_preset=s["lighting_preset"],
                    duration_sec=round(max(2.5, target_duration_sec / max(1, len(norm_shots))), 2),
                    action_text=s["action_text"],
                    character_ids_json=s["character_ids"],
                    dialogue_ids_json=[s["shot_id"]],
                    asset_ids_json=[],
                    continuity_in_json={},
                    continuity_out_json={},
                    render_settings_json={
                        "engine": "ai_2_5d",
                        "render_mode": "ai_2_5d",
                        "visual_prompt": s["visual_prompt"],
                        "diegetic_label": s["diegetic_label"],
                        "speaker": s["speaker"],
                        "emotion": s["emotion"],
                        "dialogue_text": s["dialogue_text"],
                    },
                )
            )

        series.current_episode = next_num
        series.canonical_branch = branch_key
        record_audit(
            db,
            action="story.episode_generated",
            entity_type="story_episode",
            entity_id=ep.id,
            actor=actor,
            new_state="created",
            detail={"series_id": series.id, "episode_number": next_num, "generation_mode": generation_mode, "model_used": model_used},
        )
        db.flush()
        return {
            "series_id": series.id,
            "episode_id": ep.id,
            "episode_number": ep.episode_number,
            "title": ep.title,
            "shot_count": len(norm_shots),
            "generation_mode": generation_mode,
            "model_used": model_used,
        }
