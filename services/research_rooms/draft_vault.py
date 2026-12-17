"""Shared ScriptDraft Vault, Series Bible Store & Interactive Tree Persistence (v7.1).

All 5 Research & Script Rooms (`trend_research`, `series_studio`, `cartoon_studio`, `interactive_story`, `other_genres`)
save their editable scripts here; the Production Studio loads any ScriptDraft with 1 click
("Üretime Aktar") without mixing research/writing concerns with video rendering.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vf_core.config import get_settings

VALID_ROOM_TYPES = ("trend_research", "series_studio", "cartoon_studio", "interactive_story", "other_genres")
VALID_OTHER_GENRES = ("spor", "magazin", "haber", "belgesel")

_LOCK = threading.RLock()


def _vault_dir() -> Path:
    d = get_settings().data_root / "v7_rooms"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _drafts_file() -> Path:
    return _vault_dir() / "script_drafts.json"


def _series_file() -> Path:
    return _vault_dir() / "series_bibles.json"


def _read_map(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _write_map(path: Path, data: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _normalize_dialogues(raw_dialogues: Any, scene_index: int) -> list[dict[str, Any]]:
    if not isinstance(raw_dialogues, list):
        return []
    out: list[dict[str, Any]] = []
    for li, dl in enumerate(raw_dialogues):
        if not isinstance(dl, dict):
            continue
        txt = str(dl.get("text") or "").strip()
        speaker = str(dl.get("speaker") or "Anlatıcı").strip()
        if not txt and not speaker:
            continue
        pause_ms = int(dl.get("pause_after_ms") if dl.get("pause_after_ms") is not None else 180)
        pause_ms = max(60, min(1200, pause_ms))
        out.append(
            {
                "id": str(dl.get("id") or f"s{scene_index}_d{li}_{uuid.uuid4().hex[:6]}"),
                "speaker": speaker or "Anlatıcı",
                "text": txt,
                "emotion": str(dl.get("emotion") or "dogal_anlatici").strip(),
                "voice_key": str(dl.get("voice_key") or "").strip(),
                "pause_after_ms": pause_ms,
            }
        )
    return out


def _normalize_scenes(scenes: list[dict[str, Any]] | None, target_duration_sec: int) -> list[dict[str, Any]]:
    raw = list(scenes or [])
    if not raw:
        return []
    each = round(max(2.0, float(target_duration_sec) / max(1, len(raw))), 2)
    out: list[dict[str, Any]] = []
    for idx, sc in enumerate(raw):
        if not isinstance(sc, dict):
            continue
        dialogues = _normalize_dialogues(sc.get("dialogues"), idx)
        narr = str(sc.get("narration_segment") or sc.get("narration") or "").strip()
        if dialogues:
            joined = " ".join(d["text"] for d in dialogues if d["text"]).strip()
            if joined:
                narr = joined
        chars_in = [str(c).strip() for c in (sc.get("characters_in_scene") or []) if str(c).strip()]
        if not chars_in and dialogues:
            chars_in = list(dict.fromkeys(d["speaker"] for d in dialogues if d["speaker"] and d["speaker"] != "Anlatıcı"))
        speaker_primary = str(sc.get("speaker") or (dialogues[0]["speaker"] if dialogues else "Anlatıcı")).strip()
        out.append(
            {
                "scene_index": idx,
                "duration_sec": float(sc.get("duration_sec") or each),
                "narration_segment": narr,
                "visual_action": str(sc.get("visual_action") or sc.get("visual_prompt") or "").strip(),
                "camera_motion": str(sc.get("camera_motion") or "smooth cinematic push-in").strip(),
                "emotion": str(sc.get("emotion") or "dogal_anlatici").strip(),
                "sfx_cue": str(sc.get("sfx_cue") or ("impact" if idx == 0 else "whoosh")).strip(),
                "speaker": speaker_primary,
                "dialogues": dialogues,
                "characters_in_scene": chars_in,
                "setting_en": str(sc.get("setting_en") or "").strip(),
            }
        )
    return out


def save_script_draft(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or overwrite a ScriptDraft in the shared vault."""
    room = str(payload.get("room_type") or "trend_research").strip()
    if room not in VALID_ROOM_TYPES:
        raise ValueError(f"Geçersiz oda türü: {room}. Geçerli: {VALID_ROOM_TYPES}")

    now = datetime.now(UTC).isoformat()
    draft_id = str(payload.get("id") or f"draft_{uuid.uuid4().hex[:10]}").strip()
    dur = max(10, min(900, int(payload.get("target_duration_sec") or 30)))
    scenes = _normalize_scenes(payload.get("scenes"), dur)
    narration_full = str(payload.get("narration_full") or "").strip()
    if not narration_full and scenes:
        narration_full = " ".join(s["narration_segment"] for s in scenes if s["narration_segment"]).strip()

    with _LOCK:
        store = _read_map(_drafts_file())
        prev = store.get(draft_id) or {}
        rec: dict[str, Any] = {
            "id": draft_id,
            "room_type": room,
            "sub_genre": str(payload.get("sub_genre") or prev.get("sub_genre") or "").strip(),
            "title": str(payload.get("title") or prev.get("title") or "Adsız Senaryo").strip()[:220],
            "hook_3s": str(payload.get("hook_3s") or prev.get("hook_3s") or "").strip()[:400],
            "language": str(payload.get("language") or prev.get("language") or "tr").strip().lower(),
            "target_duration_sec": dur,
            "aspect_ratio": str(payload.get("aspect_ratio") or prev.get("aspect_ratio") or "9:16"),
            "recommended_studio": str(payload.get("recommended_studio") or prev.get("recommended_studio") or "realistic_video"),
            "recommended_style": str(payload.get("recommended_style") or prev.get("recommended_style") or "photorealistic"),
            "narration_full": narration_full,
            "scenes": scenes,
            "characters": list(payload.get("characters") if payload.get("characters") is not None else prev.get("characters") or []),
            "fact_sheet": payload.get("fact_sheet") if payload.get("fact_sheet") is not None else prev.get("fact_sheet") or {"sources": [], "verified_claims": [], "grounding_warnings": []},
            "interactive_tree": payload.get("interactive_tree") if payload.get("interactive_tree") is not None else prev.get("interactive_tree"),
            "series_meta": payload.get("series_meta") if payload.get("series_meta") is not None else prev.get("series_meta"),
            "cartoon_meta": payload.get("cartoon_meta") if payload.get("cartoon_meta") is not None else prev.get("cartoon_meta"),
            "ai_provider_used": str(payload.get("ai_provider_used") or prev.get("ai_provider_used") or "manual"),
            "status": str(payload.get("status") or prev.get("status") or "ready_for_production"),
            "last_job_id": payload.get("last_job_id") or prev.get("last_job_id"),
            "created_at_utc": prev.get("created_at_utc") or now,
            "updated_at_utc": now,
        }
        store[draft_id] = rec
        _write_map(_drafts_file(), store)
        return rec


def list_script_drafts(room_type: str | None = None, sub_genre: str | None = None) -> list[dict[str, Any]]:
    with _LOCK:
        items = list(_read_map(_drafts_file()).values())
    if room_type and room_type != "ALL":
        items = [x for x in items if x.get("room_type") == room_type]
    if sub_genre and sub_genre != "ALL":
        items = [x for x in items if x.get("sub_genre") == sub_genre]
    items.sort(key=lambda x: str(x.get("updated_at_utc") or ""), reverse=True)
    return items


def get_script_draft(draft_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return _read_map(_drafts_file()).get(draft_id)


def update_script_draft(draft_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        existing = _read_map(_drafts_file()).get(draft_id)
        if existing is None:
            return None
        merged = {**existing, **patch, "id": draft_id}
    return save_script_draft(merged)


def delete_script_draft(draft_id: str) -> bool:
    with _LOCK:
        store = _read_map(_drafts_file())
        if draft_id not in store:
            return False
        del store[draft_id]
        _write_map(_drafts_file(), store)
        return True


def mark_draft_sent_to_production(draft_id: str, job_id: str) -> dict[str, Any] | None:
    return update_script_draft(draft_id, {"status": "sent_to_production", "last_job_id": job_id})


def record_interactive_votes(draft_id: str, votes: dict[str, int]) -> dict[str, Any] | None:
    """Update social viewer vote counts (e.g. {'A': 42, 'B': 18}) on an interactive story draft."""
    with _LOCK:
        store = _read_map(_drafts_file())
        rec = store.get(draft_id)
        if rec is None:
            return None
        tree = dict(rec.get("interactive_tree") or {})
        choices = list(tree.get("choices") or [])
        for ch in choices:
            k = str(ch.get("key") or "").upper()
            if k in votes:
                ch["vote_count"] = max(0, int(votes[k]))
        if choices:
            winner = max(choices, key=lambda c: int(c.get("vote_count") or 0))
            tree["winning_choice_key"] = winner.get("key")
        tree["choices"] = choices
        rec["interactive_tree"] = tree
        rec["updated_at_utc"] = datetime.now(UTC).isoformat()
        store[draft_id] = rec
        _write_map(_drafts_file(), store)
        return rec


# ── Series Bible Store (Room 2: Dizi Stüdyosu) ──


def save_series_bible(payload: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    sid = str(payload.get("id") or f"series_{uuid.uuid4().hex[:10]}").strip()
    with _LOCK:
        store = _read_map(_series_file())
        prev = store.get(sid) or {}
        rec = {
            "id": sid,
            "title": str(payload.get("title") or prev.get("title") or "Yeni Dizi").strip()[:160],
            "genre": str(payload.get("genre") or prev.get("genre") or "gerilim_gizem").strip(),
            "logline": str(payload.get("logline") or prev.get("logline") or "").strip(),
            "world_rules": str(payload.get("world_rules") or prev.get("world_rules") or "").strip(),
            "visual_studio": str(payload.get("visual_studio") or prev.get("visual_studio") or "realistic_video"),
            "visual_style": str(payload.get("visual_style") or prev.get("visual_style") or "cinematic_short"),
            "language": str(payload.get("language") or prev.get("language") or "tr"),
            "characters": list(payload.get("characters") if payload.get("characters") is not None else prev.get("characters") or []),
            "episode_ids": list(payload.get("episode_ids") if payload.get("episode_ids") is not None else prev.get("episode_ids") or []),
            "season_arc": str(payload.get("season_arc") or prev.get("season_arc") or "").strip(),
            "created_at_utc": prev.get("created_at_utc") or now,
            "updated_at_utc": now,
        }
        store[sid] = rec
        _write_map(_series_file(), store)
        return rec


def list_series_bibles() -> list[dict[str, Any]]:
    with _LOCK:
        items = list(_read_map(_series_file()).values())
    items.sort(key=lambda x: str(x.get("updated_at_utc") or ""), reverse=True)
    return items


def get_series_bible(series_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return _read_map(_series_file()).get(series_id)


def delete_series_bible(series_id: str) -> bool:
    with _LOCK:
        store = _read_map(_series_file())
        if series_id not in store:
            return False
        del store[series_id]
        _write_map(_series_file(), store)
        return True
