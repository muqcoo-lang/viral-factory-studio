"""Viral Video Factory v7.0 — Universal Slaytsız Multi-Provider Production Pipeline.

Enforces ALL v7.0 invariants:
1. STRICTLY NO PHOTO SLIDESHOW / KEN BURNS: `FORBIDDEN_VIDEO_MODES` rejected immediately.
2. Universal 3-Slot AI Routing:
   - Slot 1 Director: Ollama (keep_alive=0) | Lemonade | OpenAI | Gemini | Claude | OpenRouter
   - Slot 2 Video   : Wan 2.2 TI2V 5B Local | Higgsfield | Kling | fal.ai (+ optional Blender 4.5 LTS toggle for editable 3D)
   - Slot 3 Voice   : VoxCPM2 48kHz Local | ElevenLabs | OpenAI TTS (chosen from Previewable Voice Catalog)
3. Strict Cost Guard: ZERO silent fallback from local -> paid cloud; bounded cloud auto-revision cap.
4. AI Editor: timed broadcast SFX via `sfx_engine.py`, color grading, sidechain ducked BGM, loudnorm, bottom ASS subtitles.
5. Surgical AI QC & Revision Loop: max 2 local auto-revisions (or `max_cloud_auto_revisions` for cloud video),
   respecting `AIResourceOrchestrator` max=1!
6. Supports direct surgical re-entry (`run_surgical_revision_v7`) triggered by Telegram rejection feedback!
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engines.wan22.comfy_wan22 import get_wan22_engine
from services.ai_providers.router_v7 import (
    PROVIDER_REGISTRY,
    CostGuardError,
    director_chat,
    get_router_config,
    synthesize_cloud_tts,
)
from services.ai_providers.video_adapters import generate_cloud_video_clip
from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from services.research_rooms.draft_vault import get_script_draft
from services.video_engine.ai_editor_v7 import apply_ai_edit, build_ai_edit_plan
from services.video_engine.character_bible import get_character
from services.video_engine.enhancement import (
    extract_hero_cover_frame,
    make_contact_sheet,
    resolve_output_dimensions,
    upscale_scenes_batch_realesrgan_comfy,
)
from services.video_engine.pipeline_v6 import (
    _atomic_write_json,
    _clean_json_block,
    _emit,
    _load_checkpoint,
    _run_stage5_subtitles_and_bgm,
)
from services.video_engine.profiles import resolve_performance_profile
from services.video_engine.qc_agent_v6 import inspect_scene_clip
from services.video_engine.studios import build_studio_prompt, resolve_style_template
from services.video_engine.surgical_qc_v7 import (
    SurgicalRevisionLayer,
    evaluate_surgical_qc,
)
from vf_core.config import get_settings

FORBIDDEN_VIDEO_MODES = frozenset(
    {
        "slideshow",
        "photo_slideshow",
        "ken_burns",
        "kenburns",
        "static_images",
        "2.5d_kenburns",
        "image_slideshow",
    }
)


def assert_no_slideshow_mode(request: dict[str, Any]) -> None:
    """Strictly forbid photo-slideshow / Ken Burns video paths in v7.0."""
    for field in ("video_mode", "visual_mode", "engine_mode", "studio_id", "style_id"):
        val = str(request.get(field) or "").strip().lower()
        if val in FORBIDDEN_VIDEO_MODES or "slideshow" in val or "ken_burns" in val or "kenburns" in val:
            raise ValueError(
                f"Slayt/fotoğraf animasyonu ({val}) v7.0 üretim stüdyosunda yasaktır! "
                "Gerçek hareketli video için Wan 2.2 veya Bulut Video (Higgsfield / Kling / fal.ai) kullanılır."
            )


_NON_ASCII_RE = re.compile(r"[çğıİöşüÇĞÖŞÜ]")


def _needs_visual_rewrite(scenes: list[dict[str, Any]]) -> bool:
    for sc in scenes:
        va = str(sc.get("visual_action") or "").strip()
        if not va or "illustrating " in va.lower() or _NON_ASCII_RE.search(va):
            return True
    return False


def _rewrite_visuals_to_english(
    scenes: list[dict[str, Any]],
    *,
    topic: str,
    studio_id: str,
    job_id: str | None,
) -> list[dict[str, Any]]:
    """Rewrite generic or Turkish scene visual_actions into vivid English Wan 2.2 motion prompts via Slot 1."""
    items = [
        {
            "scene_index": sc.get("scene_index", idx),
            "narration": str(sc.get("narration_segment") or "")[:180],
            "current_visual": str(sc.get("visual_action") or "")[:180],
        }
        for idx, sc in enumerate(scenes)
    ]
    sys_p = (
        "You are an expert AI video prompt translator and cinematographer. "
        "Convert each scene into a concrete, vivid ENGLISH video-motion prompt (20-35 words) depicting ONLY the actual "
        "subject, objects, environment and continuous physical motion matching that scene's narration and topic. "
        "NEVER put random people in coats/offices for science, space, nature, history, or documentary topics. "
        'Return ONLY valid JSON: {"scenes": [{"scene_index": 0, "visual_action": "...", "camera_motion": "..."}]}.'
    )
    usr_p = f"Topic: {topic}\nStudio: {studio_id}\nScenes:\n{json.dumps(items, ensure_ascii=False)}"
    res = director_chat(
        system_prompt=sys_p,
        user_prompt=usr_p,
        temperature=0.35,
        max_tokens=1800,
        job_id=job_id,
        use_orchestrator=True,
    )
    cand = _clean_json_block(res.get("content") or "")
    if not isinstance(cand, dict) or not isinstance(cand.get("scenes"), list):
        return scenes
    by_idx = {int(x.get("scene_index", i)): x for i, x in enumerate(cand["scenes"]) if isinstance(x, dict)}
    updated: list[dict[str, Any]] = []
    for idx, sc in enumerate(scenes):
        patch = by_idx.get(idx)
        new_sc = dict(sc)
        if patch and str(patch.get("visual_action") or "").strip():
            new_sc["visual_action"] = str(patch["visual_action"]).strip()
        if patch and str(patch.get("camera_motion") or "").strip():
            new_sc["camera_motion"] = str(patch["camera_motion"]).strip()
        updated.append(new_sc)
    return updated


def _scene_character_token(
    sc: dict[str, Any],
    *,
    explicit_character: dict[str, Any] | None,
    draft_characters: list[dict[str, Any]],
) -> str:
    """Resolve character appearance prompt ONLY for explicitly selected or scene-participating cast."""
    if explicit_character is not None:
        return str(explicit_character.get("prompt_token") or "").strip()
    if not draft_characters:
        return ""
    by_name = {str(c.get("name") or "").strip().lower(): c for c in draft_characters if isinstance(c, dict) and c.get("name")}
    mentioned: list[str] = []
    for cn in sc.get("characters_in_scene") or []:
        key = str(cn).strip().lower()
        if key in by_name:
            mentioned.append(key)
    for dl in sc.get("dialogues") or []:
        if isinstance(dl, dict):
            key = str(dl.get("speaker") or "").strip().lower()
            if key in by_name and key not in mentioned:
                mentioned.append(key)
    spk = str(sc.get("speaker") or "").strip().lower()
    if spk in by_name and spk not in mentioned:
        mentioned.append(spk)
    va_low = str(sc.get("visual_action") or "").lower()
    if not mentioned:
        for cname_low in by_name:
            if cname_low in va_low:
                mentioned.append(cname_low)
    tokens: list[str] = []
    for key in mentioned[:2]:
        c = by_name[key]
        app = str(c.get("appearance_en") or "").strip()
        if app:
            tokens.append(f"consistent character {c.get('name')}: {app}")
    return ", ".join(tokens)


def _build_plan_from_draft_or_director(
    request: dict[str, Any],
    *,
    studio_id: str,
    style_id: str,
    character: dict[str, Any] | None,
    work_dir: Path,
    job_id: str | None,
    revision_feedback: str = "",
) -> dict[str, Any]:
    """Load validated ScriptDraft scenes or invoke Slot 1 Director AI (NEVER silent coat-man garbage)."""
    language = str(request.get("language") or "tr").strip().lower()
    duration_sec = max(10, int(request.get("duration_sec") or 30))
    emotion = str(request.get("emotion") or "dogal_anlatici").strip()
    style_tpl = resolve_style_template(studio_id, style_id)
    offline_mode = bool(request.get("offline_mode", False))

    draft = get_script_draft(str(request["draft_id"])) if request.get("draft_id") else None
    draft_chars = [c for c in ((draft or {}).get("characters") or []) if isinstance(c, dict)]
    char_token_hint = str((character or {}).get("prompt_token") or "").strip()

    raw_scenes: list[dict[str, Any]] = []
    title = str(request.get("topic") or request.get("title") or (draft or {}).get("title") or "Görsel Hikâye").strip()
    hook_3s = str(request.get("hook_3s") or (draft or {}).get("hook_3s") or "").strip()
    director_engine = "script_draft_vault"

    draft_is_stale = bool(
        draft
        and (
            str(draft.get("ai_provider_used") or "") == "offline_template"
            or any("olayın ana kırılma noktası netleşiyor" in str(s.get("narration_segment") or "") for s in (draft.get("scenes") or []))
        )
    )

    if request.get("scenes_override") and isinstance(request["scenes_override"], list) and not revision_feedback:
        raw_scenes = list(request["scenes_override"])
        director_engine = "user_scenes_override"
    elif draft and draft.get("scenes") and not draft_is_stale and not revision_feedback:
        raw_scenes = list(draft["scenes"])
        director_engine = f"script_draft:{draft['id']} ({draft.get('ai_provider_used') or 'manual'})"
        if not offline_mode and _needs_visual_rewrite(raw_scenes):
            try:
                raw_scenes = _rewrite_visuals_to_english(raw_scenes, topic=title, studio_id=studio_id, job_id=job_id)
            except Exception:
                pass
    else:
        target_scene_sec = 4.5 if duration_sec >= 24 else 3.5
        num_scenes = max(2, min(60, round(duration_sec / target_scene_sec)))
        each_dur = round(duration_sec / num_scenes, 2)
        plan_json = None

        if not offline_mode:
            cast_hint = f"\nCast Characters: {json.dumps(draft_chars, ensure_ascii=False)}" if draft_chars else ""
            sys_p = (
                "You are an award-winning Video Director. Return ONLY valid JSON with keys: "
                '"title", "hook_3s", "scenes". '
                f'"scenes" must contain {num_scenes} objects with: scene_index, duration_sec, '
                "visual_action (20-35 words vivid CONCRETE English visual cinematography matching THAT scene's subject, "
                "environment, props and physical motion — NEVER static slideshow, NEVER Turkish, NEVER unrelated men in coats for science/nature/space topics), "
                'camera_motion (English), emotion, sfx_cue, '
                f'narration_segment (natural engaging sentence in {"Turkish" if language == "tr" else "English"} ~{each_dur}s).'
            )
            usr_p = (
                f"Topic: {title}\nStudio: {studio_id} ({style_tpl.name_tr})\n"
                f"Duration: {duration_sec}s ({num_scenes} scenes)\n"
                + (f"Character Bible: {char_token_hint}\n" if char_token_hint else "")
                + (cast_hint + "\n" if cast_hint else "")
                + (f"CRITICAL REVISION FEEDBACK TO APPLY: {revision_feedback}\n" if revision_feedback else "")
            )
            try:
                res = director_chat(
                    system_prompt=sys_p,
                    user_prompt=usr_p,
                    temperature=0.6,
                    max_tokens=2600,
                    job_id=job_id,
                    use_orchestrator=True,
                )
                cand = _clean_json_block(res.get("content") or "")
                if isinstance(cand, dict) and isinstance(cand.get("scenes"), list) and len(cand["scenes"]) >= 2:
                    plan_json = cand
                    director_engine = f"{res['provider_id']}:{res['model']}"
                else:
                    raise RuntimeError("Yönetmen AI geçerli sahne listesi (JSON) döndürmedi.")
            except CostGuardError:
                raise
            except Exception as exc:
                raise RuntimeError(
                    f"Yönetmen AI sahne planı üretemedi ({str(exc)[:220]}). "
                    "Alakasız bozuk video üretmemek için işlem durduruldu; AI Motorları & Ayarlar'dan yönetmen modelini kontrol edin."
                ) from exc

        if plan_json is not None:
            title = str(plan_json.get("title") or title)[:120]
            hook_3s = str(plan_json.get("hook_3s") or hook_3s)
            raw_scenes = list(plan_json["scenes"])[:num_scenes]
        else:
            # Reachable ONLY when explicit offline_mode=True (e.g. deterministic offline tests)
            director_engine = "offline_deterministic_director"
            raw_scenes = [
                {
                    "scene_index": idx,
                    "duration_sec": each_dur,
                    "visual_action": f"cinematic dynamic motion scene {idx + 1} depicting {title}, natural movement and depth",
                    "camera_motion": "slow dramatic push-in" if idx % 2 == 0 else "smooth tracking arc",
                    "emotion": emotion,
                    "sfx_cue": "impact" if idx == 0 else ("sub_drop" if idx == num_scenes - 1 else "whoosh"),
                    "narration_segment": (
                        f"{title}: İlk saniyede dikkat çeken kritik detay ortaya çıkıyor."
                        if idx == 0
                        else f"{title} hikâyesinde {idx + 1}. aşama gözler önüne seriliyor."
                    ),
                }
                for idx in range(num_scenes)
            ]

    final_scenes: list[dict[str, Any]] = []
    each_default = round(duration_sec / max(1, len(raw_scenes)), 2)
    base_seed = int((character or {}).get("seed") or 202700)
    for idx, sc in enumerate(raw_scenes):
        action = str(sc.get("visual_action") or title)
        if revision_feedback:
            action = f"{action}, improved per director note: {revision_feedback[:120]}"
        sc_char_token = _scene_character_token(
            sc,
            explicit_character=character,
            draft_characters=draft_chars,
        )
        built = build_studio_prompt(
            studio_id=studio_id,
            style_id=style_id,
            scene_description=action,
            character_prompt_token=sc_char_token,
            camera_override=str(sc.get("camera_motion") or ""),
            emotion=str(sc.get("emotion") or emotion),
        )
        dialogues = list(sc.get("dialogues") or [])
        narr_seg = str(sc.get("narration_segment") or "").strip()
        if dialogues and not narr_seg:
            narr_seg = " ".join(str(d.get("text") or "").strip() for d in dialogues if isinstance(d, dict) and d.get("text")).strip()
        final_scenes.append(
            {
                "scene_index": idx,
                "duration_sec": float(sc.get("duration_sec") or each_default),
                "visual_action": action,
                "camera_motion": built["camera_motion"],
                "emotion": str(sc.get("emotion") or emotion),
                "sfx_cue": str(sc.get("sfx_cue") or ("impact" if idx == 0 else "whoosh")),
                "speaker": str(sc.get("speaker") or (dialogues[0].get("speaker") if dialogues and isinstance(dialogues[0], dict) else "Anlatıcı")),
                "dialogues": dialogues,
                "characters_in_scene": list(sc.get("characters_in_scene") or []),
                "narration_segment": narr_seg,
                "positive_prompt": built["positive_prompt"],
                "negative_prompt": built["negative_prompt"],
                "seed": base_seed + idx * 101,
            }
        )

    plan = {
        "title": title[:120],
        "hook_3s": hook_3s or (final_scenes[0]["narration_segment"] if final_scenes else title),
        "language": language,
        "studio_id": studio_id,
        "style_id": style_id,
        "room_type": str((draft or {}).get("room_type") or request.get("room_type") or "trend_research"),
        "sub_genre": str((draft or {}).get("sub_genre") or request.get("sub_genre") or ""),
        "draft_id": (draft or {}).get("id"),
        "director_engine": director_engine,
        "character_bible": character,
        "characters": draft_chars,
        "narration_full": " ".join(s["narration_segment"] for s in final_scenes if s["narration_segment"]),
        "scenes": final_scenes,
        "created_at_utc": datetime.now(UTC).isoformat(),
    }
    _atomic_write_json(work_dir / "director_plan.json", plan)
    return plan


def _concat_mp4_clips(clip_paths: list[Path], out_mp4: Path) -> None:
    if len(clip_paths) == 1:
        if clip_paths[0].resolve() != out_mp4.resolve():
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(clip_paths[0].read_bytes())
        return
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    list_txt = out_mp4.parent / f"concat_{out_mp4.stem}.txt"
    list_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in clip_paths), encoding="utf-8")
    proc = subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_txt), "-c", "copy", str(out_mp4)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0 or not out_mp4.is_file():
        subprocess.run(
            [
                ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_txt),
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", str(out_mp4),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )


_SHOT_CAMERA_VARIATIONS = (
    "",
    ", medium close-up reaction angle, vivid expressive detail motion",
    ", sweeping dynamic cutaway perspective, rich atmospheric movement",
)


def _generate_scenes_for_indices(
    *,
    plan: dict[str, Any],
    indices: list[int],
    scenes_dir: Path,
    video_provider: str,
    video_model: str,
    profile: dict[str, Any],
    aspect_ratio: str,
    seed_offset: int,
    ckpt: dict[str, Any],
    ckpt_path: Path,
    job_id: str | None,
    job_spent_usd: float,
    progress_cb: Callable[[str, float, str], None] | None,
    scene_target_durations: dict[int, float] | None = None,
) -> float:
    """Generate real duration-matched motion clips for scene indices using Slot 2 (Wan 2.2 Local OR Cloud Video)."""
    scenes = plan.get("scenes") or []
    scenes_dir.mkdir(parents=True, exist_ok=True)
    spec = PROVIDER_REGISTRY.get(video_provider)
    if spec is None or spec.slot != "video":
        raise ValueError(f"Geçersiz video sağlayıcısı: {video_provider}")

    if spec.mode == "cloud":
        for idx in indices:
            sc = scenes[idx]
            clip_path = scenes_dir / f"scene_{idx:03d}.mp4"
            need_sec = float((scene_target_durations or {}).get(idx) or sc.get("duration_sec") or 5.0)
            _emit(progress_cb, "Görsel üretimi", 32.0 + (idx / max(1, len(scenes))) * 38.0, f"{spec.name} Sahne {idx + 1}/{len(scenes)} ({need_sec:.1f}sn) üretiliyor...")
            gen_res = generate_cloud_video_clip(
                provider_id=video_provider,
                positive_prompt=sc["positive_prompt"],
                negative_prompt=sc["negative_prompt"],
                output_mp4=clip_path,
                aspect_ratio=aspect_ratio,
                duration_sec=max(4, min(10, int(round(need_sec)))),
                model_id=video_model,
                job_id=job_id,
                job_spent_usd=job_spent_usd,
            )
            job_spent_usd += float(gen_res.get("estimated_cost_usd") or 0.0)
            qc = inspect_scene_clip(clip_path)
            ckpt["scene_results"][str(idx)] = {
                "scene_index": idx,
                "clip_path": str(clip_path),
                "provider": video_provider,
                "target_duration_sec": round(need_sec, 3),
                "qc_passed": bool(qc.get("passed", True)),
                "qc": qc,
                "gen": gen_res,
            }
            _atomic_write_json(ckpt_path, ckpt)
        return job_spent_usd

    # Local Wan 2.2 TI2V 5B (STRICTLY NO silent cloud fallback if local fails!)
    orch = get_orchestrator()
    eng = get_wan22_engine()
    fps_nat = max(8, int(profile.get("fps_native") or 16))
    n_frames = max(9, int(profile.get("frame_count") or 33))
    clip_native_sec = max(1.5, float(n_frames - 1) / float(fps_nat))

    def _run_local_wan(_ctx: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx in indices:
            sc = scenes[idx]
            clip_path = scenes_dir / f"scene_{idx:03d}.mp4"
            need_sec = float((scene_target_durations or {}).get(idx) or sc.get("duration_sec") or clip_native_sec)
            n_shots = max(1, min(3, math.ceil(need_sec / (clip_native_sec * 1.40))))
            shot_clips: list[Path] = []
            last_gen: dict[str, Any] = {}
            last_qc: dict[str, Any] = {}
            passed = False

            for k in range(n_shots):
                shot_out = clip_path if n_shots == 1 else (scenes_dir / f"scene_{idx:03d}_shot{k}.mp4")
                suffix_prompt = _SHOT_CAMERA_VARIATIONS[k % len(_SHOT_CAMERA_VARIATIONS)]
                shot_prompt = f"{sc['positive_prompt']}{suffix_prompt}"
                _emit(
                    progress_cb,
                    "Görsel üretimi",
                    32.0 + ((idx + k / max(1, n_shots)) / max(1, len(scenes))) * 38.0,
                    f"Wan 2.2 Sahne {idx + 1}/{len(scenes)}" + (f" (Çekim {k + 1}/{n_shots})" if n_shots > 1 else "") + " üretiliyor...",
                )
                shot_ok = False
                for attempt in range(1, 3):
                    seed = int(sc.get("seed") or 42000) + seed_offset + k * 53 + (attempt - 1) * 997
                    last_gen = eng.generate_scene_clip(
                        positive_prompt=shot_prompt,
                        negative_prompt=sc["negative_prompt"],
                        output_mp4=shot_out,
                        width=profile["width"],
                        height=profile["height"],
                        length=profile["frame_count"],
                        fps=profile["fps_native"],
                        steps=profile["steps"],
                        cfg=profile["cfg"],
                        seed=seed,
                        wan_model_id=video_model or profile["wan_model_id"],
                    )
                    last_qc = inspect_scene_clip(shot_out)
                    if last_qc.get("passed"):
                        shot_ok = True
                        break
                shot_clips.append(shot_out)
                passed = shot_ok if k == 0 else (passed and shot_ok)

            if n_shots > 1:
                _concat_mp4_clips(shot_clips, clip_path)
                last_qc = inspect_scene_clip(clip_path)
                passed = bool(last_qc.get("passed", passed))

            rec = {
                "scene_index": idx,
                "clip_path": str(clip_path),
                "provider": "wan22_local",
                "seed": last_gen.get("seed"),
                "sub_shots": n_shots,
                "target_duration_sec": round(need_sec, 3),
                "qc_passed": passed,
                "qc": last_qc,
                "gen": last_gen,
            }
            ckpt["scene_results"][str(idx)] = rec
            _atomic_write_json(ckpt_path, ckpt)
            out.append(rec)
        return out

    orch.execute_managed_stage(
        model_id=f"Wan2.2-TI2V-5B ({video_model or profile['wan_model_id']})",
        engine="comfyui_wan22",
        job_id=job_id,
        min_free_vram_mb=4600,
        unload_after=True,
        load_fn=lambda: eng.ensure_started(vram_flags=profile["comfy_vram_flags"], job_id=job_id),
        run_fn=_run_local_wan,
        unload_fn=lambda: eng.stop(),
    )
    return job_spent_usd


def _resolve_provider_model(provider_id: str, requested_model: str | None, slot_cfg: dict[str, Any]) -> str:
    if requested_model and str(requested_model).strip():
        return str(requested_model).strip()
    if slot_cfg.get("provider") == provider_id and slot_cfg.get("model"):
        return str(slot_cfg["model"]).strip()
    spec = PROVIDER_REGISTRY.get(provider_id)
    return spec.default_model if spec else ""


def _probe_wav_duration(wav_path: Path) -> float:
    ffprobe = str(get_settings().resolved_ffprobe_bin)
    try:
        pr = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(wav_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return max(0.0, float((pr.stdout or "0").strip()))
    except Exception:
        return 0.0


def _parse_voice_key(
    vkey: str | None,
    *,
    default_provider: str,
    default_voice_id: str,
    default_profile_id: str | None,
) -> tuple[str, str, str | None, str | None]:
    """Parse unified catalog voice_key into (provider, voice_id, voice_profile_id, full_key)."""
    if not vkey:
        return default_provider, default_voice_id, default_profile_id, None
    s = str(vkey).strip()
    if s.startswith("local:"):
        return "voxcpm2_local", s.split(":", 1)[1], None, s
    if s.startswith("elevenlabs:"):
        return "elevenlabs", s.split(":", 1)[1], None, s
    if s.startswith("openai_tts:"):
        return "openai_tts", s.split(":", 1)[1], None, s
    if s.startswith(("profile:", "cloned:", "designed:")):
        return "voxcpm2_local", default_voice_id, s.split(":", 1)[1], s
    return default_provider, s, default_profile_id, s


def _resolve_voxcpm2_voice_assets(
    *,
    voice_key: str | None,
    voice_profile_id: str | None,
    explicit_voice_prompt: str | None,
    explicit_audio_prompt: str | None,
    explicit_prompt_text: str | None,
    exit_stack: Any,
) -> tuple[str | None, str | None, str | None]:
    from services.voice.catalog_v7 import resolve_local_catalog_voice_prompt

    eff_voice_prompt = str(explicit_voice_prompt or "").strip() or resolve_local_catalog_voice_prompt(voice_key)
    eff_audio_prompt = explicit_audio_prompt
    eff_prompt_text = explicit_prompt_text

    if voice_profile_id and not eff_audio_prompt:
        try:
            from sqlalchemy import select

            from services.voice.cloning import open_decrypted_reference_wav
            from vf_core.db import db_session
            from vf_core.models import VoiceProfile, VoiceSample

            with db_session() as db:
                vp_row = db.get(VoiceProfile, str(voice_profile_id))
                if vp_row is not None and vp_row.revoked_at is None and vp_row.consent_confirmed:
                    ep_meta = vp_row.emotion_presets_json or {}
                    if vp_row.source_kind == "voice_design":
                        eff_voice_prompt = str(ep_meta.get("voice_prompt") or "").strip() or eff_voice_prompt
                        prev_map = vp_row.preview_wav_paths_json or {}
                        for cand_p in prev_map.values():
                            if cand_p and Path(str(cand_p)).is_file():
                                eff_audio_prompt = str(cand_p)
                                break
                    else:
                        samp_row = db.execute(select(VoiceSample).where(VoiceSample.profile_id == vp_row.id)).scalars().first()
                        eff_prompt_text = str(ep_meta.get("reference_transcript") or "").strip() or eff_prompt_text
                        if samp_row is not None:
                            decrypted_ref = exit_stack.enter_context(open_decrypted_reference_wav(vp_row, samp_row))
                            if decrypted_ref is not None:
                                eff_audio_prompt = str(decrypted_ref)
        except Exception:
            pass
    return eff_voice_prompt, eff_audio_prompt, eff_prompt_text


def _run_slot3_voice(
    *,
    plan: dict[str, Any],
    work_dir: Path,
    request: dict[str, Any],
    voice_provider: str,
    voice_model: str,
    emotion_override: str | None,
    job_id: str | None,
    job_spent_usd: float,
    force_resynth: bool = False,
) -> tuple[Path, float, dict[int, float], list[dict[str, Any]]]:
    """Synthesize multi-character dialogue or narration via Slot 3 and measure exact per-scene durations."""
    from contextlib import ExitStack

    from services.voice.engine import VoiceSynthesisRequest, get_voice_manager

    spec = PROVIDER_REGISTRY.get(voice_provider)
    if spec is None or spec.slot != "voice":
        raise ValueError(f"Geçersiz ses sağlayıcısı: {voice_provider}")

    language = str(request.get("language") or plan.get("language") or "tr").lower()
    default_vkey = str(request.get("voice_key") or "").strip() or None
    default_vid = str(request.get("voice_id") or ("tr_voxcpm2_belgesel_erkek" if spec.mode == "local" else "coral"))
    default_vpid = str(request.get("voice_profile_id") or "").strip() or None
    default_emotion = emotion_override or str(request.get("emotion") or "dogal_anlatici")

    valid_emotions = {
        "dogal_anlatici", "merak", "gizem", "sicaklik", "sicak_samimi",
        "gerilim", "korku_fisilti", "heyecan", "heyecanli", "hayranlik",
        "saskinlik", "uzgunluk", "mizah", "sakin_aciklama", "kararli", "enerjik_belgesel",
    }
    emotion_alias = {"kizgin": "kararli", "nese": "heyecan"}

    cast_map: dict[str, dict[str, str]] = {}
    for ch in plan.get("characters") or []:
        if isinstance(ch, dict) and ch.get("name"):
            cast_map[str(ch["name"]).strip().lower()] = {
                "voice_key": str(ch.get("voice_key") or "").strip(),
                "emotion": str(ch.get("default_emotion") or default_emotion).strip(),
            }

    scenes_list = plan.get("scenes") or []
    utterances: list[dict[str, Any]] = []
    for pos, sc in enumerate(scenes_list):
        s_idx = int(sc.get("scene_index", pos))
        d_rows = sc.get("dialogues") or []
        if isinstance(d_rows, list) and d_rows:
            for li, dl in enumerate(d_rows):
                if not isinstance(dl, dict):
                    continue
                txt = str(dl.get("text") or "").strip()
                if not txt:
                    continue
                spk = str(dl.get("speaker") or sc.get("speaker") or "Anlatıcı").strip()
                cast_cfg = cast_map.get(spk.lower(), {})
                raw_vkey = str(dl.get("voice_key") or cast_cfg.get("voice_key") or default_vkey or "").strip() or None
                raw_emo = emotion_override or str(dl.get("emotion") or cast_cfg.get("emotion") or sc.get("emotion") or default_emotion).strip()
                prov, vid, vpid, norm_vkey = _parse_voice_key(
                    raw_vkey,
                    default_provider=voice_provider,
                    default_voice_id=default_vid,
                    default_profile_id=default_vpid,
                )
                utterances.append(
                    {
                        "scene_index": s_idx,
                        "line_index": li,
                        "speaker": spk,
                        "text": txt,
                        "emotion": emotion_alias.get(raw_emo, raw_emo),
                        "provider": prov,
                        "voice_id": vid,
                        "voice_profile_id": vpid,
                        "voice_key": norm_vkey,
                        "pause_after_ms": max(60, min(1200, int(dl.get("pause_after_ms") if dl.get("pause_after_ms") is not None else 180))),
                    }
                )
        else:
            txt = str(sc.get("narration_segment") or "").strip()
            if txt:
                spk = str(sc.get("speaker") or "Anlatıcı").strip()
                cast_cfg = cast_map.get(spk.lower(), {})
                raw_vkey = str(sc.get("voice_key") or cast_cfg.get("voice_key") or default_vkey or "").strip() or None
                raw_emo = emotion_override or str(sc.get("emotion") or cast_cfg.get("emotion") or default_emotion).strip()
                prov, vid, vpid, norm_vkey = _parse_voice_key(
                    raw_vkey,
                    default_provider=voice_provider,
                    default_voice_id=default_vid,
                    default_profile_id=default_vpid,
                )
                utterances.append(
                    {
                        "scene_index": s_idx,
                        "line_index": 0,
                        "speaker": spk,
                        "text": txt,
                        "emotion": emotion_alias.get(raw_emo, raw_emo),
                        "provider": prov,
                        "voice_id": vid,
                        "voice_profile_id": vpid,
                        "voice_key": norm_vkey,
                        "pause_after_ms": 160,
                    }
                )

    if not utterances:
        fallback_txt = str(plan.get("narration_full") or plan.get("title") or "").strip()
        if not fallback_txt:
            raise ValueError("Seslendirme metni boş.")
        utterances.append(
            {
                "scene_index": 0,
                "line_index": 0,
                "speaker": "Anlatıcı",
                "text": fallback_txt[:900],
                "emotion": emotion_alias.get(default_emotion, default_emotion),
                "provider": voice_provider,
                "voice_id": default_vid,
                "voice_profile_id": default_vpid,
                "voice_key": default_vkey,
                "pause_after_ms": 160,
            }
        )

    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    orch = get_orchestrator()

    def _clean_segment_wav(raw_p: Path, clean_p: Path, pause_ms: int) -> float:
        pad_s = round(max(0.06, pause_ms / 1000.0), 3)
        p = subprocess.run(
            [
                ffmpeg, "-y", "-i", str(raw_p),
                "-af",
                "silenceremove=start_periods=1:start_silence=0.06:start_threshold=-45dB,"
                "areverse,silenceremove=start_periods=1:start_silence=0.08:start_threshold=-45dB,areverse,"
                f"apad=pad_dur={pad_s:.3f}",
                "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(clean_p),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if p.returncode != 0 or not clean_p.is_file() or clean_p.stat().st_size < 1000:
            clean_p.write_bytes(raw_p.read_bytes())
        return max(0.4, _probe_wav_duration(clean_p))

    # 1. Synthesize any CLOUD TTS lines outside the GPU orchestrator
    for utt in utterances:
        if utt["provider"] not in ("elevenlabs", "openai_tts"):
            continue
        s_idx = utt["scene_index"]
        li = utt["line_index"]
        raw_p = audio_dir / f"line_{s_idx:03d}_{li:02d}_raw.wav"
        clean_p = audio_dir / f"line_{s_idx:03d}_{li:02d}.wav"
        utt["raw_path"] = raw_p
        utt["clean_path"] = clean_p
        if force_resynth or not (clean_p.is_file() and clean_p.stat().st_size > 1000):
            c_spec = PROVIDER_REGISTRY[utt["provider"]]
            eff_model = voice_model if voice_model in c_spec.models else c_spec.default_model
            res = synthesize_cloud_tts(
                provider_id=utt["provider"],
                text=utt["text"][:650],
                voice_id=utt["voice_id"],
                output_wav=raw_p,
                model_override=eff_model,
                job_id=job_id,
                job_spent_usd=job_spent_usd,
            )
            job_spent_usd += float(res.get("estimated_cost_usd") or 0.0)
            _clean_segment_wav(raw_p, clean_p, utt["pause_after_ms"])

    # 2. Synthesize ALL local VoxCPM2 lines in ONE isolated Orchestrator slot -> then unload completely
    local_utts = [u for u in utterances if u["provider"] == "voxcpm2_local"]
    need_local = [
        u
        for u in local_utts
        if force_resynth
        or not ((audio_dir / f"line_{u['scene_index']:03d}_{u['line_index']:02d}.wav").is_file() and (audio_dir / f"line_{u['scene_index']:03d}_{u['line_index']:02d}.wav").stat().st_size > 1000)
    ]

    if need_local:
        mgr = get_voice_manager()

        def _run_local_batch(_ctx: Any) -> int:
            voice_cache: dict[tuple[str | None, str | None], tuple[str | None, str | None, str | None]] = {}
            with ExitStack() as stack:
                for u in need_local:
                    if orch._cancelled:
                        raise RuntimeError("Üretim kullanıcı tarafından iptal edildi.")
                    cache_key = (u["voice_key"], u["voice_profile_id"])
                    if cache_key not in voice_cache:
                        voice_cache[cache_key] = _resolve_voxcpm2_voice_assets(
                            voice_key=u["voice_key"],
                            voice_profile_id=u["voice_profile_id"],
                            explicit_voice_prompt=request.get("voice_prompt"),
                            explicit_audio_prompt=request.get("audio_prompt_path"),
                            explicit_prompt_text=request.get("prompt_text"),
                            exit_stack=stack,
                        )
                    v_prompt, a_prompt, p_text = voice_cache[cache_key]
                    s_idx = u["scene_index"]
                    li = u["line_index"]
                    raw_p = audio_dir / f"line_{s_idx:03d}_{li:02d}_raw.wav"
                    clean_p = audio_dir / f"line_{s_idx:03d}_{li:02d}.wav"
                    use_emo = u["emotion"] if u["emotion"] in valid_emotions else "dogal_anlatici"
                    req = VoiceSynthesisRequest(
                        text=u["text"][:600],
                        language=language,
                        engine="voxcpm2",
                        voice_id=u["voice_id"],
                        voice_profile_id=u["voice_profile_id"],
                        voice_prompt=v_prompt,
                        emotion=use_emo,
                        audio_prompt_path=a_prompt,
                        prompt_text=p_text,
                        seed=42 + s_idx * 7 + li,
                    )
                    res = mgr.synthesize(req, output_wav=raw_p)
                    _clean_segment_wav(Path(res.wav_path), clean_p, u["pause_after_ms"])
            return len(need_local)

        orch.execute_managed_stage(
            model_id="VoxCPM2-48kHz",
            engine="voxcpm2_tts",
            job_id=job_id,
            min_free_vram_mb=3500,
            unload_after=True,
            run_fn=_run_local_batch,
            unload_fn=lambda: mgr.unload(),
        )

    # 3. Assemble per-scene audio files + full timeline timings + final loudnorm master WAV
    all_line_wavs: list[Path] = []
    by_scene: dict[int, list[dict[str, Any]]] = {}
    dialogue_timings: list[dict[str, Any]] = []
    scene_durations_map: dict[int, float] = {}
    t_cursor = 0.0

    for u in utterances:
        s_idx = u["scene_index"]
        li = u["line_index"]
        clean_p = audio_dir / f"line_{s_idx:03d}_{li:02d}.wav"
        dur = max(0.4, _probe_wav_duration(clean_p))
        start_t = t_cursor
        end_t = start_t + dur
        t_cursor = end_t
        dialogue_timings.append(
            {
                "scene_index": s_idx,
                "line_index": li,
                "speaker": u["speaker"],
                "text": u["text"],
                "start_sec": round(start_t, 3),
                "end_sec": round(end_t, 3),
                "duration_sec": round(dur, 3),
                "voice_key": u["voice_key"],
            }
        )
        scene_durations_map[s_idx] = round(scene_durations_map.get(s_idx, 0.0) + dur, 3)
        by_scene.setdefault(s_idx, []).append({**u, "clean_path": clean_p})
        all_line_wavs.append(clean_p)

    # Write per-scene seg_XXX.wav for inspection/resume
    for s_idx, items in by_scene.items():
        seg_p = audio_dir / f"seg_{s_idx:03d}.wav"
        if len(items) == 1:
            seg_p.write_bytes(items[0]["clean_path"].read_bytes())
        else:
            sc_txt = audio_dir / f"concat_scene_{s_idx:03d}.txt"
            sc_txt.write_text("\n".join(f"file '{it['clean_path'].resolve().as_posix()}'" for it in items), encoding="utf-8")
            subprocess.run(
                [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(sc_txt), "-c", "copy", str(seg_p)],
                capture_output=True,
                check=True,
                timeout=60,
            )

    concat_wav_txt = audio_dir / "concat_vox.txt"
    concat_wav_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in all_line_wavs), encoding="utf-8")
    raw_merged = audio_dir / "voiceover_merged.wav"
    out_wav = audio_dir / "voiceover.wav"
    subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_wav_txt), "-c", "copy", str(raw_merged)],
        capture_output=True,
        check=True,
        timeout=60,
    )
    subprocess.run(
        [ffmpeg, "-y", "-i", str(raw_merged), "-af", "loudnorm=I=-16:TP=-1.5:LRA=9", "-ar", "48000", "-ac", "1", str(out_wav)],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return out_wav, job_spent_usd, scene_durations_map, dialogue_timings


def run_v7_production_pipeline(
    request: dict[str, Any],
    work_dir: Path,
    *,
    progress_cb: Callable[[str, float, str], None] | None = None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Full v7.0 Production Pipeline with AI Editor & Surgical AI QC Auto-Revision Loop."""
    assert_no_slideshow_mode(request)

    work_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = work_dir / "checkpoint.json"
    ckpt = _load_checkpoint(ckpt_path)

    router_cfg = get_router_config()
    video_provider = str(request.get("video_provider") or router_cfg["slots"]["video"]["provider"] or "wan22_local")
    video_model = _resolve_provider_model(video_provider, request.get("video_model"), router_cfg["slots"]["video"])
    voice_provider = str(request.get("voice_provider") or router_cfg["slots"]["voice"]["provider"] or "voxcpm2_local")
    voice_model = _resolve_provider_model(voice_provider, request.get("voice_model"), router_cfg["slots"]["voice"])

    studio_id = str(request.get("studio_id") or ckpt.get("studio_id") or "realistic_video")
    style_id = str(request.get("style_id") or ckpt.get("style_id") or "photorealistic")
    profile_name = str(request.get("profile") or ckpt.get("profile") or "balanced")
    aspect_ratio = str(request.get("aspect_ratio") or ckpt.get("aspect_ratio") or "9:16")
    output_format = str(request.get("output_format") or ckpt.get("output_format") or "1080x1920")
    container = str(request.get("container") or ckpt.get("container") or "mp4").lower()
    language = str(request.get("language") or ckpt.get("language") or "tr").lower()
    duration_sec = max(10, int(request.get("duration_sec") or ckpt.get("duration_sec") or 30))
    offline_mode = bool(request.get("offline_mode", ckpt.get("offline_mode", False)))
    skip_voice = bool(request.get("skip_voice", False))
    enable_sfx = bool(request.get("enable_sfx", True))
    color_grade = request.get("color_grade")
    pacing_profile = request.get("pacing_profile")
    run_vlm_qc = bool(request.get("run_vlm_qc", not offline_mode))

    profile = resolve_performance_profile(profile_name, aspect_ratio=aspect_ratio)
    target_w, target_h = resolve_output_dimensions(output_format, aspect_ratio)

    char_id = request.get("character_id") or (ckpt.get("character") or {}).get("id")
    character = get_character(str(char_id)) if char_id else (ckpt.get("character") if isinstance(ckpt.get("character"), dict) else None)

    ckpt.update(
        {
            "version": "7.0",
            "job_id": job_id,
            "studio_id": studio_id,
            "style_id": style_id,
            "profile": profile_name,
            "video_provider": video_provider,
            "video_model": video_model,
            "voice_provider": voice_provider,
            "voice_model": voice_model,
            "voice_key": request.get("voice_key") or ckpt.get("voice_key"),
            "voice_id": request.get("voice_id") or ckpt.get("voice_id"),
            "voice_profile_id": request.get("voice_profile_id") or ckpt.get("voice_profile_id"),
            "emotion": str(request.get("emotion") or ckpt.get("emotion") or "dogal_anlatici"),
            "color_grade": color_grade or ckpt.get("color_grade"),
            "pacing_profile": pacing_profile or ckpt.get("pacing_profile"),
            "enable_sfx": enable_sfx,
            "offline_mode": offline_mode,
            "aspect_ratio": aspect_ratio,
            "output_format": output_format,
            "container": container,
            "language": language,
            "duration_sec": duration_sec,
            "character": character,
            "completed_stages": ckpt.get("completed_stages") or [],
            "scene_results": ckpt.get("scene_results") or {},
            "revision_history": ckpt.get("revision_history") or [],
            "updated_at_utc": datetime.now(UTC).isoformat(),
        }
    )
    _atomic_write_json(ckpt_path, ckpt)

    job_spent_usd = 0.0

    # 1. Director / ScriptDraft Stage
    _emit(progress_cb, "Konu analizi", 10.0, "Senaryo & Sahne Planı hazırlanıyor...")
    plan = _build_plan_from_draft_or_director(
        request,
        studio_id=studio_id,
        style_id=style_id,
        character=character,
        work_dir=work_dir,
        job_id=job_id,
        revision_feedback=str(request.get("revision_feedback") or ""),
    )
    scenes = plan.get("scenes") or []

    # 2. Voice Stage FIRST (Slot 3: VoxCPM2 Local multi-speaker OR Cloud TTS) -> exact per-scene audio durations!
    voice_wav_path: Path | None = None
    scene_durations_map: dict[int, float] = {
        int(sc["scene_index"]): float(sc.get("duration_sec") or 3.5)
        for sc in scenes
    }
    dialogue_timings: list[dict[str, Any]] = list(ckpt.get("dialogue_timings") or [])
    if not skip_voice:
        _emit(progress_cb, "Seslendirme", 20.0, f"Seslendirme üretiliyor ve sahne süreleri ölçülüyor ({voice_provider})...")
        voice_wav_path, job_spent_usd, measured_durs, dialogue_timings = _run_slot3_voice(
            plan=plan,
            work_dir=work_dir,
            request=request,
            voice_provider=voice_provider,
            voice_model=voice_model,
            emotion_override=None,
            job_id=job_id,
            job_spent_usd=job_spent_usd,
        )
        scene_durations_map.update(measured_durs)
        ckpt["voice_wav"] = str(voice_wav_path)
        ckpt["scene_audio_durations"] = {str(k): v for k, v in scene_durations_map.items()}
        ckpt["dialogue_timings"] = dialogue_timings
        _atomic_write_json(ckpt_path, ckpt)

    # 3. Video Scene Generation Stage (Slaytsız — Wan 2.2 or Cloud Video, DURATION-MATCHED to narration!)
    scenes_dir = work_dir / "scenes"
    pending = [
        sc["scene_index"]
        for sc in scenes
        if not (
            str(sc["scene_index"]) in ckpt["scene_results"]
            and Path(ckpt["scene_results"][str(sc["scene_index"])].get("clip_path", "")).is_file()
        )
    ]
    if pending:
        job_spent_usd = _generate_scenes_for_indices(
            plan=plan,
            indices=pending,
            scenes_dir=scenes_dir,
            video_provider=video_provider,
            video_model=video_model,
            profile=profile,
            aspect_ratio=aspect_ratio,
            seed_offset=0,
            ckpt=ckpt,
            ckpt_path=ckpt_path,
            job_id=job_id,
            job_spent_usd=job_spent_usd,
            progress_cb=progress_cb,
            scene_target_durations=scene_durations_map,
        )

    # 4. Script-Aligned Subtitles & Ambient BGM
    _emit(progress_cb, "Seslendirme", 74.0, "Senaryo-hizalı altyazı ve müzik katmanı hazırlanıyor...")
    sub_meta = _run_stage5_subtitles_and_bgm(
        voice_wav=voice_wav_path,
        plan=plan,
        work_dir=work_dir,
        language=language,
        offline_mode=offline_mode,
        dialogue_timings=dialogue_timings,
    )
    ckpt["subtitle_meta"] = sub_meta

    # 5. Real-ESRGAN Upscale (only when local Wan 2.2 + balanced/max_quality)
    scene_clips = [Path(ckpt["scene_results"][str(sc["scene_index"])]["clip_path"]) for sc in scenes]
    enhanced_clips = scene_clips
    if video_provider == "wan22_local" and profile.get("upscale_to_1080p"):
        _emit(progress_cb, "Kurgu ve final", 80.0, "Real-ESRGAN x4plus ile 1080p yükseltme uygulanıyor...")
        enhanced_clips = upscale_scenes_batch_realesrgan_comfy(
            scene_clips,
            work_dir / "enhanced_scenes",
            target_w=target_w,
            target_h=target_h,
            fps_out=int(profile["fps_native"]),
            smooth_motion=False,
            job_id=job_id,
        )

    # 6 & 7. AI Editor + Surgical AI QC Auto-Revision Loop (max 2 local, Cost Guard cap for cloud!)
    is_cloud_video = PROVIDER_REGISTRY[video_provider].mode == "cloud"
    max_auto_revs = int(router_cfg["cost_guard"].get("max_cloud_auto_revisions", 1)) if is_cloud_video else 2
    max_auto_revs = max(0, min(2, max_auto_revs))

    ext = container if container in ("mp4", "webm", "mov") else "mp4"
    master_out = work_dir / f"master.{ext}"
    sheet_path = work_dir / "contact_sheet.png"
    cover_path = work_dir / "cover.png"
    sub_file = Path(sub_meta["ass_path"]) if sub_meta.get("ass_path") and Path(sub_meta["ass_path"]).is_file() else None
    bgm_file = Path(sub_meta["bgm_path"]) if sub_meta.get("bgm_path") and Path(sub_meta["bgm_path"]).is_file() else None

    edit_adjustments: dict[str, Any] = {}
    applied_edit_sigs: set[str] = set()
    render_res: dict[str, Any] = {}
    qc_res: dict[str, Any] = {}

    for rev_round in range(0, max_auto_revs + 1):
        _emit(
            progress_cb,
            "Kurgu ve final",
            86.0 + rev_round * 4.0,
            f"AI Editör (SFX, Renk, Ducking, Altyazı) çalışıyor (Tur {rev_round + 1})...",
        )
        ordered_scene_durs = (
            [scene_durations_map.get(int(sc["scene_index"]), float(sc.get("duration_sec") or 3.5)) for sc in scenes]
            if not skip_voice
            else None
        )
        edit_plan = build_ai_edit_plan(
            scenes=scenes,
            studio_id=studio_id,
            room_type=str(plan.get("room_type") or "trend_research"),
            sub_genre=str(plan.get("sub_genre") or ""),
            color_grade=color_grade,
            pacing_profile=pacing_profile,
            enable_sfx=enable_sfx,
            scene_durations=ordered_scene_durs,
            feedback_adjustments=edit_adjustments,
        )
        render_res = apply_ai_edit(
            scene_clips=enhanced_clips,
            edit_plan=edit_plan,
            output_path=master_out,
            target_w=target_w,
            target_h=target_h,
            fps_out=24,
            voice_audio_path=voice_wav_path,
            bgm_audio_path=bgm_file,
            subtitle_path=sub_file,
            container_format=ext,
            target_duration_sec=float(duration_sec),
            scene_target_durations=ordered_scene_durs,
        )
        make_contact_sheet(master_out, sheet_path, cols=4, rows=2)

        _emit(progress_cb, "Kurgu ve final", 93.0, f"Cerrahi AI QC (Teknik + VLM) denetliyor (Tur {rev_round + 1})...")
        qc_res = evaluate_surgical_qc(
            video_path=master_out,
            contact_sheet_path=sheet_path,
            topic=plan["title"],
            studio_id=studio_id,
            scenes_meta=[ckpt["scene_results"].get(str(s["scene_index"]), s) for s in scenes],
            expected_scenes=[str(s.get("visual_action") or "") for s in scenes],
            subtitle_path=sub_file,
            expect_audio=not skip_voice,
            expect_min_width=min(720, target_w, target_h),
            run_vlm=run_vlm_qc,
            job_id=job_id,
            job_spent_usd=job_spent_usd,
        )
        if qc_res.get("vlm", {}).get("estimated_cost_usd"):
            job_spent_usd += float(qc_res["vlm"]["estimated_cost_usd"])

        layer = qc_res.get("recommended_layer", SurgicalRevisionLayer.PASS.value)
        ckpt["revision_history"].append(
            {
                "round": rev_round,
                "layer": layer,
                "passed": qc_res.get("passed"),
                "technical_score": qc_res.get("technical_score"),
                "reasons_tr": qc_res.get("reasons_tr"),
                "timestamp_utc": datetime.now(UTC).isoformat(),
            }
        )
        _atomic_write_json(ckpt_path, ckpt)

        if qc_res.get("passed") or rev_round >= max_auto_revs:
            break

        # Apply surgical revision strictly on the failing layer
        if layer == SurgicalRevisionLayer.EDIT_ONLY.value:
            next_adj = {**edit_adjustments, **(qc_res.get("edit_adjustments") or {})}
            sig = json.dumps(next_adj, sort_keys=True)
            vlm_d = qc_res.get("vlm") or {}
            # Avoid futile identical EDIT_ONLY re-renders if technical QC & topic adherence already passed
            if sig in applied_edit_sigs and (qc_res.get("technical") or {}).get("passed") and int(vlm_d.get("prompt_adherence") or 100) >= 60:
                break
            applied_edit_sigs.add(sig)
            edit_adjustments = next_adj
        elif layer == SurgicalRevisionLayer.VOICE_AND_EDIT.value and not skip_voice:
            voice_wav_path, job_spent_usd, measured_durs, dialogue_timings = _run_slot3_voice(
                plan=plan,
                work_dir=work_dir,
                request=request,
                voice_provider=voice_provider,
                voice_model=voice_model,
                emotion_override=None,
                job_id=job_id,
                job_spent_usd=job_spent_usd,
                force_resynth=True,
            )
            scene_durations_map.update(measured_durs)
            sub_meta = _run_stage5_subtitles_and_bgm(
                voice_wav=voice_wav_path,
                plan=plan,
                work_dir=work_dir,
                language=language,
                offline_mode=offline_mode,
                dialogue_timings=dialogue_timings,
            )
            sub_file = Path(sub_meta["ass_path"]) if sub_meta.get("ass_path") else sub_file
        elif layer == SurgicalRevisionLayer.SINGLE_SCENE_REGEN.value:
            bad_idx = list(qc_res.get("target_scene_indices") or [0])
            try:
                job_spent_usd = _generate_scenes_for_indices(
                    plan=plan,
                    indices=bad_idx,
                    scenes_dir=scenes_dir,
                    video_provider=video_provider,
                    video_model=video_model,
                    profile=profile,
                    aspect_ratio=aspect_ratio,
                    seed_offset=(rev_round + 1) * 3331,
                    ckpt=ckpt,
                    ckpt_path=ckpt_path,
                    job_id=job_id,
                    job_spent_usd=job_spent_usd,
                    progress_cb=progress_cb,
                    scene_target_durations=scene_durations_map,
                )
                raw_clips = [Path(ckpt["scene_results"][str(sc["scene_index"])]["clip_path"]) for sc in scenes]
                if video_provider == "wan22_local" and profile.get("upscale_to_1080p"):
                    valid_bad_idx = [i for i in bad_idx if str(i) in ckpt["scene_results"]]
                    regen_clips = [Path(ckpt["scene_results"][str(i)]["clip_path"]) for i in valid_bad_idx]
                    if regen_clips:
                        upscaled_regen = upscale_scenes_batch_realesrgan_comfy(
                            regen_clips,
                            work_dir / "enhanced_scenes",
                            target_w=target_w,
                            target_h=target_h,
                            fps_out=int(profile["fps_native"]),
                            smooth_motion=False,
                            job_id=job_id,
                        )
                        up_map = {idx: up for idx, up in zip(valid_bad_idx, upscaled_regen, strict=False)}
                        enhanced_clips = [
                            up_map.get(sc["scene_index"], enhanced_clips[pos] if pos < len(enhanced_clips) else raw_clips[pos])
                            for pos, sc in enumerate(scenes)
                        ]
                else:
                    enhanced_clips = raw_clips
            except CostGuardError:
                break
        elif layer == SurgicalRevisionLayer.FULL_SCRIPT_REWRITE.value:
            try:
                plan = _build_plan_from_draft_or_director(
                    request,
                    studio_id=studio_id,
                    style_id=style_id,
                    character=character,
                    work_dir=work_dir,
                    job_id=job_id,
                    revision_feedback="; ".join(qc_res.get("reasons_tr") or ["Görsel tutarlılık artırılmalı"]),
                )
                scenes = plan.get("scenes") or []
                if not skip_voice:
                    voice_wav_path, job_spent_usd, measured_durs, dialogue_timings = _run_slot3_voice(
                        plan=plan,
                        work_dir=work_dir,
                        request=request,
                        voice_provider=voice_provider,
                        voice_model=voice_model,
                        emotion_override=None,
                        job_id=job_id,
                        job_spent_usd=job_spent_usd,
                        force_resynth=True,
                    )
                    scene_durations_map = dict(measured_durs)
                    sub_meta = _run_stage5_subtitles_and_bgm(
                        voice_wav=voice_wav_path,
                        plan=plan,
                        work_dir=work_dir,
                        language=language,
                        offline_mode=offline_mode,
                        dialogue_timings=dialogue_timings,
                    )
                    sub_file = Path(sub_meta["ass_path"]) if sub_meta.get("ass_path") else sub_file
                job_spent_usd = _generate_scenes_for_indices(
                    plan=plan,
                    indices=[sc["scene_index"] for sc in scenes],
                    scenes_dir=scenes_dir,
                    video_provider=video_provider,
                    video_model=video_model,
                    profile=profile,
                    aspect_ratio=aspect_ratio,
                    seed_offset=(rev_round + 1) * 7777,
                    ckpt=ckpt,
                    ckpt_path=ckpt_path,
                    job_id=job_id,
                    job_spent_usd=job_spent_usd,
                    progress_cb=progress_cb,
                    scene_target_durations=scene_durations_map,
                )
                raw_clips = [Path(ckpt["scene_results"][str(sc["scene_index"])]["clip_path"]) for sc in scenes]
                if video_provider == "wan22_local" and profile.get("upscale_to_1080p"):
                    enhanced_clips = upscale_scenes_batch_realesrgan_comfy(
                        raw_clips,
                        work_dir / "enhanced_scenes",
                        target_w=target_w,
                        target_h=target_h,
                        fps_out=int(profile["fps_native"]),
                        smooth_motion=False,
                        job_id=job_id,
                    )
                else:
                    enhanced_clips = raw_clips
            except CostGuardError:
                break

    extract_hero_cover_frame(master_out, cover_path)
    ckpt["master_output"] = str(master_out)
    ckpt["cover_path"] = str(cover_path) if cover_path.is_file() else None
    ckpt["contact_sheet"] = str(sheet_path) if sheet_path.is_file() else None
    ckpt["final_qc"] = qc_res
    ckpt["job_spent_usd"] = round(job_spent_usd, 4)
    _atomic_write_json(ckpt_path, ckpt)

    report = {
        "version": "7.1",
        "job_id": job_id,
        "title": plan["title"],
        "studio_id": studio_id,
        "style_id": style_id,
        "video_provider": video_provider,
        "voice_provider": voice_provider,
        "director_engine": plan.get("director_engine"),
        "language": language,
        "master_path": str(master_out),
        "cover_path": str(cover_path) if cover_path.is_file() else None,
        "contact_sheet_path": str(sheet_path) if sheet_path.is_file() else None,
        "voice_wav_path": str(voice_wav_path) if voice_wav_path else None,
        "subtitle_path": str(sub_file) if sub_file else None,
        "render": render_res,
        "qc": qc_res,
        "revision_history": ckpt["revision_history"],
        "estimated_cloud_cost_usd": round(job_spent_usd, 4),
        "scenes_count": len(scenes),
        "checkpoint_path": str(ckpt_path),
    }
    _atomic_write_json(work_dir / "pipeline_report.json", report)
    _emit(progress_cb, "Kurgu ve final", 100.0, f"v7.0 Üretim tamamlandı! QC: {qc_res.get('technical_score')}/100")
    return report


def run_surgical_revision_v7(
    *,
    work_dir: Path,
    layer: str,
    feedback_note: str = "",
    target_scene_indices: list[int] | None = None,
    edit_adjustments: dict[str, Any] | None = None,
    emotion_override: str | None = None,
    voice_id_override: str | None = None,
    job_id: str | None = None,
    progress_cb: Callable[[str, float, str], None] | None = None,
) -> dict[str, Any]:
    """Execute a targeted surgical revision (EDIT_ONLY / VOICE_AND_EDIT / SINGLE_SCENE_REGEN / FULL_SCRIPT_REWRITE) on an existing project."""
    ckpt_path = work_dir / "checkpoint.json"
    plan_path = work_dir / "director_plan.json"
    if not ckpt_path.is_file() or not plan_path.is_file():
        raise FileNotFoundError(f"Revizyon için proje checkpoint dosyası bulunamadı: {work_dir}")

    ckpt = _load_checkpoint(ckpt_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    scenes = plan.get("scenes") or []
    layer_up = layer.strip().upper()
    rev_num = len(ckpt.get("revision_history") or []) + 1

    target_w, target_h = resolve_output_dimensions(
        str(ckpt.get("output_format") or "1080x1920"),
        str(ckpt.get("aspect_ratio") or "9:16"),
    )
    ext = str(ckpt.get("container") or "mp4")
    master_out = work_dir / f"master_rev{rev_num}.{ext}"
    sheet_path = work_dir / f"contact_sheet_rev{rev_num}.png"
    cover_rev = work_dir / f"cover_rev{rev_num}.png"
    voice_wav = Path(ckpt["voice_wav"]) if ckpt.get("voice_wav") and Path(ckpt["voice_wav"]).is_file() else None
    sub_meta = ckpt.get("subtitle_meta") or {}
    sub_file = Path(sub_meta["ass_path"]) if sub_meta.get("ass_path") and Path(sub_meta["ass_path"]).is_file() else None
    bgm_file = Path(sub_meta["bgm_path"]) if sub_meta.get("bgm_path") and Path(sub_meta["bgm_path"]).is_file() else None
    saved_scene_durs: dict[int, float] = {
        int(k): float(v) for k, v in (ckpt.get("scene_audio_durations") or {}).items()
    }
    saved_dialogue_timings: list[dict[str, Any]] = list(ckpt.get("dialogue_timings") or [])
    job_spent_usd = 0.0

    router_cfg = get_router_config()
    orig_video_provider = str(ckpt.get("video_provider") or router_cfg["slots"]["video"]["provider"] or "wan22_local")
    orig_video_model = _resolve_provider_model(orig_video_provider, ckpt.get("video_model"), router_cfg["slots"]["video"])
    orig_voice_provider = str(ckpt.get("voice_provider") or router_cfg["slots"]["voice"]["provider"] or "voxcpm2_local")
    orig_voice_model = _resolve_provider_model(orig_voice_provider, ckpt.get("voice_model"), router_cfg["slots"]["voice"])

    if layer_up == SurgicalRevisionLayer.FULL_SCRIPT_REWRITE.value:
        rewrite_dir = work_dir / f"rewrite_v{rev_num}"
        rewrite_res = run_v7_production_pipeline(
            {
                "topic": plan.get("title"),
                "studio_id": ckpt.get("studio_id", "realistic_video"),
                "style_id": ckpt.get("style_id", "photorealistic"),
                "profile": ckpt.get("profile", "balanced"),
                "video_provider": orig_video_provider,
                "video_model": orig_video_model,
                "voice_provider": orig_voice_provider,
                "voice_model": orig_voice_model,
                "voice_key": ckpt.get("voice_key"),
                "voice_id": voice_id_override or ckpt.get("voice_id"),
                "voice_profile_id": ckpt.get("voice_profile_id"),
                "emotion": emotion_override or ckpt.get("emotion", "dogal_anlatici"),
                "color_grade": (edit_adjustments or {}).get("color_grade") or ckpt.get("color_grade"),
                "pacing_profile": (edit_adjustments or {}).get("pacing_profile") or ckpt.get("pacing_profile"),
                "enable_sfx": ckpt.get("enable_sfx", True),
                "offline_mode": bool(ckpt.get("offline_mode", False)),
                "duration_sec": ckpt.get("duration_sec", 30),
                "aspect_ratio": ckpt.get("aspect_ratio", "9:16"),
                "output_format": ckpt.get("output_format", "1080x1920"),
                "language": ckpt.get("language", "tr"),
                "revision_feedback": feedback_note,
            },
            rewrite_dir,
            progress_cb=progress_cb,
            job_id=job_id,
        )
        return {
            **rewrite_res,
            "ok": True,
            "revision_number": rev_num,
            "layer": SurgicalRevisionLayer.FULL_SCRIPT_REWRITE.value,
            "work_dir": str(rewrite_dir),
        }

    if layer_up == SurgicalRevisionLayer.SINGLE_SCENE_REGEN.value:
        indices = [i for i in (target_scene_indices or [0]) if 0 <= i < len(scenes)]
        if feedback_note:
            for idx in indices:
                scenes[idx]["positive_prompt"] = f"{scenes[idx]['positive_prompt']}, revision note: {feedback_note[:140]}"
            _atomic_write_json(plan_path, plan)
        profile = resolve_performance_profile(str(ckpt.get("profile") or "balanced"), aspect_ratio=str(ckpt.get("aspect_ratio") or "9:16"))
        job_spent_usd = _generate_scenes_for_indices(
            plan=plan,
            indices=indices,
            scenes_dir=work_dir / "scenes",
            video_provider=orig_video_provider,
            video_model=orig_video_model,
            profile=profile,
            aspect_ratio=str(ckpt.get("aspect_ratio") or "9:16"),
            seed_offset=rev_num * 5113,
            ckpt=ckpt,
            ckpt_path=ckpt_path,
            job_id=job_id,
            job_spent_usd=job_spent_usd,
            progress_cb=progress_cb,
            scene_target_durations=saved_scene_durs or None,
        )
        if orig_video_provider == "wan22_local" and profile.get("upscale_to_1080p") and indices:
            regen_clips = [Path(ckpt["scene_results"][str(i)]["clip_path"]) for i in indices if str(i) in ckpt["scene_results"]]
            if regen_clips:
                upscale_scenes_batch_realesrgan_comfy(
                    regen_clips,
                    work_dir / "enhanced_scenes",
                    target_w=target_w,
                    target_h=target_h,
                    fps_out=int(profile["fps_native"]),
                    smooth_motion=False,
                    job_id=job_id,
                )

    if layer_up == SurgicalRevisionLayer.VOICE_AND_EDIT.value:
        voice_wav, job_spent_usd, measured_durs, dialogue_timings_rev = _run_slot3_voice(
            plan=plan,
            work_dir=work_dir,
            request={
                "language": ckpt.get("language", "tr"),
                "voice_key": ckpt.get("voice_key"),
                "voice_id": voice_id_override or ckpt.get("voice_id"),
                "voice_profile_id": None if voice_id_override else ckpt.get("voice_profile_id"),
                "emotion": emotion_override or ckpt.get("emotion", "dogal_anlatici"),
            },
            voice_provider=orig_voice_provider,
            voice_model=orig_voice_model,
            emotion_override=emotion_override,
            job_id=job_id,
            job_spent_usd=job_spent_usd,
            force_resynth=True,
        )
        saved_scene_durs = dict(measured_durs)
        saved_dialogue_timings = list(dialogue_timings_rev)
        ckpt["voice_wav"] = str(voice_wav)
        ckpt["scene_audio_durations"] = {str(k): v for k, v in saved_scene_durs.items()}
        ckpt["dialogue_timings"] = saved_dialogue_timings
        if emotion_override:
            ckpt["emotion"] = emotion_override
        sub_meta = _run_stage5_subtitles_and_bgm(
            voice_wav=voice_wav,
            plan=plan,
            work_dir=work_dir,
            language=str(ckpt.get("language") or "tr"),
            offline_mode=bool(ckpt.get("offline_mode", False)),
            dialogue_timings=dialogue_timings_rev,
        )
        ckpt["subtitle_meta"] = sub_meta
        sub_file = Path(sub_meta["ass_path"]) if sub_meta.get("ass_path") else sub_file
        bgm_file = Path(sub_meta["bgm_path"]) if sub_meta.get("bgm_path") else bgm_file

    # Always run AI Editor to assemble the revised master cleanly (preferring upscaled enhanced clips if present)!
    scene_clips: list[Path] = []
    ordered_durs_rev: list[float] = []
    enh_dir = work_dir / "enhanced_scenes"
    for sc in scenes:
        skey = str(sc["scene_index"])
        if skey not in ckpt.get("scene_results", {}):
            continue
        raw_p = Path(ckpt["scene_results"][skey]["clip_path"])
        enh_cand = enh_dir / f"{raw_p.stem}_enhanced.mp4"
        scene_clips.append(enh_cand if enh_cand.is_file() else raw_p)
        ordered_durs_rev.append(float(saved_scene_durs.get(sc["scene_index"], sc.get("duration_sec", 4.0))))
    edit_plan = build_ai_edit_plan(
        scenes=scenes,
        studio_id=str(ckpt.get("studio_id") or "realistic_video"),
        room_type=str(plan.get("room_type") or "trend_research"),
        sub_genre=str(plan.get("sub_genre") or ""),
        color_grade=(edit_adjustments or {}).get("color_grade") or ckpt.get("color_grade"),
        pacing_profile=(edit_adjustments or {}).get("pacing_profile") or ckpt.get("pacing_profile"),
        enable_sfx=bool(ckpt.get("enable_sfx", True)),
        feedback_adjustments=edit_adjustments,
        scene_durations=ordered_durs_rev or None,
    )
    render_res = apply_ai_edit(
        scene_clips=scene_clips,
        edit_plan=edit_plan,
        output_path=master_out,
        target_w=target_w,
        target_h=target_h,
        fps_out=24,
        voice_audio_path=voice_wav,
        bgm_audio_path=bgm_file,
        subtitle_path=sub_file,
        container_format=ext,
        target_duration_sec=float(ckpt.get("duration_sec") or 30),
        scene_target_durations=ordered_durs_rev or None,
    )
    make_contact_sheet(master_out, sheet_path, cols=4, rows=2)
    extract_hero_cover_frame(master_out, cover_rev)
    qc_res = evaluate_surgical_qc(
        video_path=master_out,
        contact_sheet_path=sheet_path,
        topic=str(plan.get("title") or ""),
        studio_id=str(ckpt.get("studio_id") or "realistic_video"),
        scenes_meta=scenes,
        expected_scenes=[str(s.get("visual_action") or "") for s in scenes],
        subtitle_path=sub_file,
        expect_audio=voice_wav is not None,
        expect_min_width=min(720, target_w, target_h),
        run_vlm=False,
        job_id=job_id,
    )
    ckpt.setdefault("revision_history", []).append(
        {
            "round": rev_num,
            "layer": layer_up,
            "feedback_note": feedback_note,
            "passed": qc_res.get("passed"),
            "technical_score": qc_res.get("technical_score"),
            "master_output": str(master_out),
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
    )
    ckpt["master_output"] = str(master_out)
    ckpt["cover_path"] = str(cover_rev) if cover_rev.is_file() else ckpt.get("cover_path")
    ckpt["contact_sheet"] = str(sheet_path) if sheet_path.is_file() else None
    ckpt["final_qc"] = qc_res
    _atomic_write_json(ckpt_path, ckpt)
    return {
        "ok": True,
        "revision_number": rev_num,
        "layer": layer_up,
        "work_dir": str(work_dir),
        "scenes_count": len(scenes),
        "master_path": str(master_out),
        "cover_path": str(cover_rev) if cover_rev.is_file() else ckpt.get("cover_path"),
        "contact_sheet_path": str(sheet_path) if sheet_path.is_file() else None,
        "render": render_res,
        "qc": qc_res,
        "estimated_cloud_cost_usd": round(job_spent_usd, 4),
    }
