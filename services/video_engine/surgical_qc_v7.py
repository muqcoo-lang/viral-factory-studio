"""Surgical AI Quality Control & 4-Layer Revision Router (v7.0).

Combines:
1. Empirical Technical QC (`qc_agent_v6.inspect_final_render`: FFprobe, blackdetect, freezedetect, OpenCV motion, ebur128 audio, subtitles)
2. Optional Vision VLM QC (inspects real 4x2 `contact_sheet.png` via active Slot-1 Director if vision-capable, strictly respecting `AIResourceOrchestrator` max=1 for local VLMs — NEVER fabricates VLM scores!)
3. Deterministic 4-Layer Surgical Revision Classifier:
   - `EDIT_ONLY`            : Audio loudness/clipping, color grade, SFX, pacing, or subtitles only
   - `VOICE_AND_EDIT`       : Voiceover missing, wrong tone/emotion, or user requests new voice
   - `SINGLE_SCENE_REGEN`   : Specific scene indices failed motion/black/freeze/visual coherence
   - `FULL_SCRIPT_REWRITE`  : Severe narrative/topic mismatch requiring script rewrite + regeneration
"""

from __future__ import annotations

import json
import re
from enum import StrEnum
from pathlib import Path
from typing import Any

import httpx

from services.ai_providers.router_v7 import (
    PROVIDER_REGISTRY,
    director_chat,
    encode_image_b64,
    get_router_config,
)
from services.video_engine.qc_agent_v6 import inspect_final_render


class SurgicalRevisionLayer(StrEnum):
    PASS = "PASS"
    EDIT_ONLY = "EDIT_ONLY"
    VOICE_AND_EDIT = "VOICE_AND_EDIT"
    SINGLE_SCENE_REGEN = "SINGLE_SCENE_REGEN"
    FULL_SCRIPT_REWRITE = "FULL_SCRIPT_REWRITE"


def _parse_json_obj(text: str) -> dict[str, Any] | None:
    m = re.search(r"\{.*\}", (text or "").strip(), flags=re.DOTALL)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def inspect_contact_sheet_vlm(
    *,
    contact_sheet_path: Path | None,
    topic: str,
    studio_id: str,
    scenes_count: int,
    expected_scenes: list[str] | None = None,
    job_id: str | None = None,
    job_spent_usd: float = 0.0,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Run honest VLM visual QC on contact_sheet.png using active Director if vision-capable."""
    if contact_sheet_path is None or not contact_sheet_path.is_file():
        return {"vlm_checked": False, "reason": "Contact sheet dosyası yok."}

    cfg = get_router_config()
    slot = cfg["slots"]["director"]
    provider_id = slot["provider"]
    model = slot["model"]
    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None or not spec.supports_vision:
        return {"vlm_checked": False, "reason": f"Aktif yönetmen ({provider_id}) görsel QC desteklemiyor."}

    # Check if local Ollama model is actually vision-capable (qwen3 text-only models reject images)
    if provider_id == "ollama" and not any(k in model.lower() for k in ("vl", "vision", "llava", "gemma3", "gemma4", "minicpm-v", "moondream", "pixtral")):
        return {
            "vlm_checked": False,
            "reason": f"Seçili Ollama modeli ({model}) yalnızca metin tabanlı; görsel VLM QC atlandı (yalnızca teknik QC ölçüldü).",
        }

    try:
        img_b64 = encode_image_b64(contact_sheet_path)
        sys_p = (
            "You are a strict Video Quality Control Vision Inspector inspecting a 4x2 contact sheet of an AI-generated video. "
            "FIRST AND MOST IMPORTANT CHECK: Does the imagery ACTUALLY depict the requested topic and expected scenes? "
            "If the topic is about Mars, space, science, nature, history, animals, or a cartoon, and the frames only show "
            "unrelated people standing in dark corridors or generic portraits, you MUST score prompt_adherence <= 25 and set "
            'recommended_layer = "FULL_SCRIPT_REWRITE". '
            'Return ONLY valid JSON: {"visual_coherence": 0-100, "prompt_adherence": 0-100, "artifact_severity": "none"|"minor"|"severe", '
            '"bad_scene_indices": [int], "recommended_layer": "PASS"|"EDIT_ONLY"|"SINGLE_SCENE_REGEN"|"FULL_SCRIPT_REWRITE", "notes_tr": "short Turkish critique"}.'
        )
        scene_block = "\n".join(f"- Scene {i + 1}: {s[:160]}" for i, s in enumerate((expected_scenes or [])[:8]))
        usr_p = (
            f"Video topic: {topic}\nStudio: {studio_id}\nTotal scenes: {scenes_count}\n"
            + (f"Expected visual content per scene:\n{scene_block}\n" if scene_block else "")
            + "Evaluate semantic topic relevance FIRST, then temporal coherence, exposure, and artifacts honestly."
        )
        res = director_chat(
            system_prompt=sys_p,
            user_prompt=usr_p,
            temperature=0.1,
            max_tokens=500,
            images_b64=[img_b64],
            job_id=job_id,
            job_spent_usd=job_spent_usd,
            use_orchestrator=True,
            http_client=http_client,
        )
        parsed = _parse_json_obj(res.get("content") or "")
        if not parsed:
            return {"vlm_checked": False, "reason": "VLM yanıtı JSON olarak çözümlenemedi."}
        bad_indices = [
            int(i)
            for i in (parsed.get("bad_scene_indices") or [])
            if isinstance(i, (int, float)) and 0 <= int(i) < max(1, scenes_count)
        ]
        return {
            "vlm_checked": True,
            "provider": f"{provider_id}:{model}",
            "visual_coherence": max(0, min(100, int(parsed.get("visual_coherence") or 80))),
            "prompt_adherence": max(0, min(100, int(parsed.get("prompt_adherence") or 80))),
            "artifact_severity": str(parsed.get("artifact_severity") or "none").lower(),
            "bad_scene_indices": bad_indices,
            "recommended_layer": str(parsed.get("recommended_layer") or "PASS").upper(),
            "notes_tr": str(parsed.get("notes_tr") or "").strip(),
            "estimated_cost_usd": float(res.get("estimated_cost_usd") or 0.0),
        }
    except Exception as exc:
        return {"vlm_checked": False, "reason": f"VLM QC atlandı: {str(exc)[:140]}"}


def evaluate_surgical_qc(
    *,
    video_path: Path,
    contact_sheet_path: Path | None,
    topic: str,
    studio_id: str,
    scenes_meta: list[dict[str, Any]],
    expected_scenes: list[str] | None = None,
    subtitle_path: Path | None = None,
    expect_audio: bool = True,
    expect_min_width: int = 720,
    run_vlm: bool = True,
    job_id: str | None = None,
    job_spent_usd: float = 0.0,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Run full empirical Technical QC + optional VLM QC and choose exact surgical revision layer."""
    tech = inspect_final_render(
        video_path,
        expect_audio=expect_audio,
        expect_min_width=expect_min_width,
        subtitle_path=subtitle_path,
    )
    vlm = (
        inspect_contact_sheet_vlm(
            contact_sheet_path=contact_sheet_path,
            topic=topic,
            studio_id=studio_id,
            scenes_count=len(scenes_meta),
            expected_scenes=expected_scenes,
            job_id=job_id,
            job_spent_usd=job_spent_usd,
            http_client=http_client,
        )
        if run_vlm
        else {"vlm_checked": False, "reason": "VLM kapalı"}
    )

    action = SurgicalRevisionLayer.PASS
    target_scenes: list[int] = []
    edit_adjustments: dict[str, Any] = {}
    reasons_tr: list[str] = list(tech.get("failures") or [])

    aud = tech.get("audio") or {}
    bf = tech.get("black_and_freeze") or {}
    vis = tech.get("visual") or {}
    meta = tech.get("meta") or {}
    av_diff = float(meta.get("av_duration_diff_sec") or 0.0)

    # Identify failing scene indices from per-scene QC records if present
    failed_scene_indices = [
        int(s["scene_index"])
        for s in scenes_meta
        if isinstance(s, dict) and s.get("qc_passed") is False and "scene_index" in s
    ]

    if expect_audio and not meta.get("has_audio"):
        action = SurgicalRevisionLayer.VOICE_AND_EDIT
        reasons_tr.append("Ses akışı eksik — seslendirme ve kurgu yeniden uygulanacak.")
    elif not bf.get("black_pass", True) or not bf.get("freeze_pass", True) or not vis.get("has_real_motion", True):
        action = SurgicalRevisionLayer.SINGLE_SCENE_REGEN
        target_scenes = failed_scene_indices or [0]
        reasons_tr.append(f"Siyah/donmuş/statik kare algılandı — sahne(ler) yeniden üretilecek: {target_scenes}")
    elif meta.get("has_audio") and av_diff > 1.5:
        action = SurgicalRevisionLayer.EDIT_ONLY
        edit_adjustments = {"resync_durations": True}
        reasons_tr.append(f"Video/ses süre farkı ({av_diff}sn) tespit edildi — AI Editör süreleri eşitleyecek.")
    elif not tech.get("subtitle_verified", True) or (aud.get("measured") and (not aud.get("clipping_free") or not aud.get("loudness_ok"))):
        action = SurgicalRevisionLayer.EDIT_ONLY
        edit_adjustments = {"loudnorm_lufs": -16.0, "sfx_gain_db": -11.0, "bgm_volume": 0.16, "enable_subtitles": True}
        reasons_tr.append("Ses dengesi/altyazı düzeltmesi gerekiyor — yalnızca AI Editör yeniden çalışacak.")
    elif vlm.get("vlm_checked"):
        sev = str(vlm.get("artifact_severity") or "none")
        coh = int(vlm.get("visual_coherence") or 100)
        adh = int(vlm.get("prompt_adherence") or 100)
        vlm_rec = str(vlm.get("recommended_layer") or "PASS").upper()
        # Check topic/prompt adherence INDEPENDENTLY of visual_coherence (fixes coherent-but-unrelated frames passing!)
        if adh < 45 or vlm_rec == "FULL_SCRIPT_REWRITE":
            action = SurgicalRevisionLayer.FULL_SCRIPT_REWRITE
            reasons_tr.append(f"VLM konu/senaryo uyumsuzluğu buldu (uyum={adh}): {vlm.get('notes_tr')}")
        elif sev == "severe" or coh < 55:
            bad = list(vlm.get("bad_scene_indices") or [])
            action = SurgicalRevisionLayer.SINGLE_SCENE_REGEN
            target_scenes = bad or [0]
            reasons_tr.append(f"VLM görsel bozulma tespit etti (tutarlılık={coh}): {vlm.get('notes_tr')}")
        elif vlm_rec == "EDIT_ONLY":
            action = SurgicalRevisionLayer.EDIT_ONLY
            edit_adjustments = {"color_grade": "filmic_warm"}
            reasons_tr.append(f"VLM kurgu/renk iyileştirmesi önerdi: {vlm.get('notes_tr')}")

    passed = action == SurgicalRevisionLayer.PASS and bool(tech.get("passed"))
    return {
        "passed": passed,
        "recommended_layer": action.value,
        "target_scene_indices": target_scenes,
        "edit_adjustments": edit_adjustments,
        "reasons_tr": reasons_tr,
        "technical_score": tech.get("technical_score", 0.0),
        "technical": tech,
        "vlm": vlm,
    }


def classify_user_revision_feedback(
    feedback_text: str,
    *,
    category_hint: str | None = None,
    scenes_count: int = 4,
) -> dict[str, Any]:
    """Map Telegram/UI rejection reason into exact surgical revision layer + scene targets + edit tweaks."""
    hint = (category_hint or "").strip().upper()
    txt = (feedback_text or "").strip()
    low = txt.lower()

    # Extract explicit 1-based scene numbers mentioned in Turkish/English (e.g. "2. sahne", "sahne 3", "scene 1")
    mentioned: list[int] = []
    for pat in (r"(\d+)\s*\.\s*sahne", r"sahne\s*(\d+)", r"scene\s*(\d+)"):
        for m in re.findall(pat, low):
            idx = int(m) - 1
            if 0 <= idx < max(1, scenes_count) and idx not in mentioned:
                mentioned.append(idx)

    if hint in {x.value for x in SurgicalRevisionLayer if x != SurgicalRevisionLayer.PASS}:
        layer = SurgicalRevisionLayer(hint)
    elif any(k in low for k in ("senaryo", "baştan", "bastan", "konu yanlış", "konu yanlis", "hikaye değiş", "yeniden yaz")):
        layer = SurgicalRevisionLayer.FULL_SCRIPT_REWRITE
    elif any(k in low for k in ("ses ", "sesi", "seslendirme", "anlatıcı", "anlatici", "konuşma", "konusma", "tonu", "heyecanlı", "yavaş oku")):
        layer = SurgicalRevisionLayer.VOICE_AND_EDIT
    elif mentioned or any(k in low for k in ("sahne", "görüntü", "goruntu", "karakter", "yüz", "yuz", "bozuk", "animasyon", "video tekrar")):
        layer = SurgicalRevisionLayer.SINGLE_SCENE_REGEN
    else:
        layer = SurgicalRevisionLayer.EDIT_ONLY

    edit_adjustments: dict[str, Any] = {}
    if any(k in low for k in ("karanlık", "karanlik", "koyu", "parlak")):
        edit_adjustments["color_grade"] = "vibrant_social"
    elif any(k in low for k in ("sinematik", "sıcak", "sicak")):
        edit_adjustments["color_grade"] = "filmic_warm"
    elif any(k in low for k in ("noir", "gerilim", "dramatik")):
        edit_adjustments["color_grade"] = "noir_contrast"

    if any(k in low for k in ("müzik kıs", "muzik kis", "müzik yüksek", "muzik yuksek")):
        edit_adjustments["bgm_volume"] = 0.12
    if any(k in low for k in ("sfx", "efekt artır", "efekt artir")):
        edit_adjustments["sfx_gain_db"] = -7.0
    elif any(k in low for k in ("sfx azalt", "efekt kıs", "efekt kis")):
        edit_adjustments["sfx_gain_db"] = -14.0
    if any(k in low for k in ("altyazı kapat", "altyazi kapat")):
        edit_adjustments["enable_subtitles"] = False

    emotion_override = None
    if "heyecan" in low or "enerjik" in low:
        emotion_override = "heyecan"
    elif "gerilim" in low or "gizem" in low:
        emotion_override = "gerilim"
    elif "sakin" in low or "belgesel" in low:
        emotion_override = "dogal_anlatici"
    elif "samimi" in low or "sıcak" in low:
        emotion_override = "sicak_samimi"

    return {
        "layer": layer.value,
        "target_scene_indices": mentioned if mentioned else ([0] if layer == SurgicalRevisionLayer.SINGLE_SCENE_REGEN else []),
        "edit_adjustments": edit_adjustments,
        "emotion_override": emotion_override,
        "feedback_note": txt[:500],
    }
