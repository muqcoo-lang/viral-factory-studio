"""Unified Cinematic Production Engine (`SINGLE` | `STORY_EPISODE`) — Viral Factory AI Studio 4.0.

P0-2 Guarantees:
- Topic-specific end-to-end production: every topic derives its own 3D environments, visual objects,
  camera/lighting choreography, grounded Turkish narration, captions, SFX, cover text, and metadata.
- The Mariana Trench / deep-ocean visual set (`ocean_abyss_sub`, `ocean_biolum_creature`, etc.) is
  STRICTLY RESTRICTED to explicit ocean/Mariana topics or sample mode — NEVER injected into
  unrelated topics like cinema biographies or astronomy!
- Every production receives a unique `project_id`, monotonic `version`, isolated directory
  `media/singles/<project_id>/v<N>/`, and full provenance metadata (`trend_id`, `source_summary`,
  `selected_hook`, `category`, `domain`, `director_style`, `language`, `target_duration_sec`,
  `channel_id`, `scenes_snapshot`).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from engines.blender.story_renderer import render_story_episode
from services.agents.story_qc import evaluate_story_mp4_qc
from services.media.cover_studio import generate_cover_banner_and_bundle
from services.story.engine import StoryEngineService
from vf_core.config import Settings, get_settings
from vf_core.models import PublishBundle
from vf_core.security import sanitize_untrusted_text


DIRECTOR_STYLES: dict[str, dict[str, Any]] = {
    "belgesel_sinema": {
        "label_tr": "Belgesel Sinema",
        "pace": "balanced",
        "voice_variant": "dramatik",
        "camera_default": "slow_push_in",
    },
    "hizli_shorts": {
        "label_tr": "Hızlı Shorts",
        "pace": "snappy",
        "voice_variant": "yuksek_enerji",
        "camera_default": "handheld_subtle",
    },
    "gizem_gerilim": {
        "label_tr": "Gizem & Gerilim",
        "pace": "tense",
        "voice_variant": "dramatik",
        "camera_default": "slow_push_in",
    },
    "biyografi_portre": {
        "label_tr": "Biyografi & Portre",
        "pace": "editorial",
        "voice_variant": "normal",
        "camera_default": "slow_push_in",
    },
}


def _slugify(text: str, max_len: int = 28) -> str:
    s = (text or "video").lower().strip()
    s = s.translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU"))
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return (s[:max_len] or "video").strip("_")


def detect_topic_domain(
    topic_title: str,
    *,
    category: str | None = None,
    source_summary: str | None = None,
    theme: str | None = None,
) -> str:
    """Classify the actual subject domain so visuals & narration NEVER mismatch the topic."""
    if theme == "ocean_discovery":
        return "ocean_mariana"
    blob = f"{topic_title} {category or ''} {source_summary or ''}".lower()

    # 1. Explicit Mariana / Deep Ocean ONLY when topic genuinely concerns oceans/marine life
    ocean_keys = (
        "mariana", "okyanus", "derin deniz", "biyolüminesans", "batiskaf", "hidrotermal",
        "denizanası", "atolla", "pasifik çukuru", "sualtı", "abyss", "deep sea", "ocean trench",
    )
    if any(k in blob for k in ocean_keys):
        return "ocean_mariana"

    # 2. Astronomy / Solar Eclipse / Space
    space_keys = (
        "güneş tutulması", "tutulma", "eclipse", "güneş", "ay tutulması", "uzay", "yörünge",
        "galaksi", "nasa", "teleskop", "mars", "gezegen", "kara delik", "yıldız", "kozmos",
        "astronomi", "asteroid", "uydu", "james webb", "korona",
    )
    if any(k in blob for k in space_keys) or (category or "").lower() in ("uzay", "uzay & keşif"):
        return "space_eclipse"

    # 3. Cinema / Actor / Biography / Film
    cinema_keys = (
        "michael caine", "sinema", "oyuncu", "aktör", "yönetmen", "oscar", "film", "tiyatro",
        "senaryo", "hollywood", "londra sahnesi", "biyografi", "kare", "kamera", "dizi",
        "christopher nolan", "alfie", "interstellar", "sinemacı",
    )
    if any(k in blob for k in cinema_keys) or (category or "").lower() in ("sinema", "kültür & hikâye"):
        return "cinema_biography"

    # 4. History / Period / Maritime Expedition
    history_keys = (
        "tarih", "sefer", "imparatorluk", "antik", "osmanlı", "roma", "mısır", "arkeoloji",
        "gemi", "kuzey denizi", "keşif gemisi", "uygarlık", "savaş", "1941", "yüzyıl",
    )
    if any(k in blob for k in history_keys) or (category or "").lower() in ("tarih",):
        return "history_expedition"

    # 4b. Sports / Football / Arena / Athletics
    sports_keys = (
        "futbol", "spor", "kulüp", "takım", "stadyum", "lig", "maç", "derbi", "aek",
        "uefa", "şampiyon", "basketbol", "voleybol", "olimpiyat", "tenis", "formula",
        "galatasaray", "fenerbahçe", "beşiktaş", "trabzonspor", "transfer", "gol",
    )
    if any(k in blob for k in sports_keys) or (category or "").lower() in ("spor", "spor & analiz"):
        return "sports_arena"

    # 5. Technology / AI / Science / General Editorial (clean architectural 3D studio — ZERO jellyfish!)
    return "tech_editorial"


def build_single_viral_spec(
    *,
    topic_title: str = "Mariana Çukuru: Zifiri Karanlığın Kendi Işığı",
    subtitle: str = "Okyanusun 10.900 metre altında güneşsiz yaşamın sırrı",
    theme: str = "ocean_discovery",
) -> dict[str, Any]:
    """Explicit sample/ocean mode spec — ONLY used when domain is genuinely `ocean_mariana`."""
    return {
        "title": topic_title,
        "subtitle": subtitle,
        "content_type": "SINGLE",
        "genre": "science_discovery",
        "domain": "ocean_mariana",
        "language": "tr-TR",
        "theme": theme,
        "shots": [
            {
                "shot_id": "oc_01_hook",
                "shot_index": 1,
                "scene_id": "sc_descent",
                "environment_key": "ocean_abyss_sub",
                "framing": "wide_establishing",
                "camera_motion": "slow_push_in",
                "lighting_preset": "abyss_cyan_beam",
                "speaker": "narrator_tr",
                "emotion": "gizem",
                "diegetic_label": "DERİNLİK · 4.000 METRE",
                "dialogue_text": "Okyanusun dört bin metre altında güneş ışığı tamamen yok olur. Peki bu zifiri karanlıkta yaşam nasıl parlıyor?",
                "sfx": [{"cue": "sub_impact", "at_sec": 0.15}, {"cue": "tension_riser", "at_sec": 2.4}],
            },
            {
                "shot_id": "oc_02_cabin",
                "shot_index": 2,
                "scene_id": "sc_cabin",
                "environment_key": "ocean_viewport_explorer",
                "framing": "medium_character",
                "camera_motion": "handheld_subtle",
                "lighting_preset": "cabin_warm_cyan",
                "speaker": "narrator_tr",
                "emotion": "merak",
                "diegetic_label": "MARİANA KEŞİF KAPSÜLÜ",
                "diegetic_metric": "4.000 M",
                "dialogue_text": "Keşif kapsülü derinliğe indikçe basınç yüzlerce atmosferi aşıyor. Tam o anda camın dışında mavi kıvılcımlar beliriyor.",
                "sfx": [{"cue": "heartbeat_sub", "at_sec": 0.3}],
            },
            {
                "shot_id": "oc_03_biolum",
                "shot_index": 3,
                "scene_id": "sc_creature",
                "environment_key": "ocean_biolum_creature",
                "framing": "macro_discovery",
                "camera_motion": "slow_push_in",
                "lighting_preset": "biolum_magenta_cyan",
                "speaker": "narrator_tr",
                "emotion": "hayranlik",
                "diegetic_label": "BİYOLÜMİNESANS · ATOLLA",
                "dialogue_text": "Bu canlılar enerjiyi neredeyse hiç ısı kaybetmeden saf ışığa çeviriyor. Doğanın en verimli lambası işte tam karşımızda!",
                "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.25}],
            },
            {
                "shot_id": "oc_04_reaction",
                "shot_index": 4,
                "scene_id": "sc_predator_alarm",
                "environment_key": "ocean_predator_alarm",
                "framing": "dynamic_cause_effect",
                "camera_motion": "slow_push_in",
                "lighting_preset": "biolum_alarm_wave",
                "speaker": "narrator_tr",
                "emotion": "enerjik_belgesel",
                "diegetic_label": "ALARM DALGASI · 8.500 METRE",
                "diegetic_metric": "8.500 M",
                "dialogue_text": "Avcılar karanlıkta yaklaşırken, bu ışık halkası bir alarm sireni gibi parlayıp dev yırtıcıları şaşırtıyor.",
                "sfx": [{"cue": "dual_signal_lock", "at_sec": 0.2}],
            },
            {
                "shot_id": "oc_05_vent",
                "shot_index": 5,
                "scene_id": "sc_vent",
                "environment_key": "ocean_vent_discovery",
                "framing": "hero_reveal",
                "camera_motion": "crane_up",
                "lighting_preset": "hydrothermal_ember",
                "speaker": "narrator_tr",
                "emotion": "heyecanli",
                "diegetic_label": "HİDROTERMAL BACA · 10.900 M",
                "dialogue_text": "On bin dokuz yüz metre dipte ise güneş yerine yerin derin ısısıyla beslenen bambaşka bir ekosistem yükseliyor!",
                "sfx": [{"cue": "sub_impact", "at_sec": 0.2}, {"cue": "reveal_chime_dark", "at_sec": 1.8}],
            },
            {
                "shot_id": "oc_06_outro",
                "shot_index": 6,
                "scene_id": "sc_outro",
                "environment_key": "ocean_trench_ascent",
                "framing": "wide_finale",
                "camera_motion": "crane_up",
                "lighting_preset": "abyss_cyan_beam",
                "speaker": "narrator_tr",
                "emotion": "sicak_samimi",
                "diegetic_label": "KEŞFETMEYE DEVAM ET",
                "dialogue_text": "Okyanusların henüz yüzde seksenini keşfetmedik. Sence derinlerde başka neler saklı? Yorumlarda tahminini yaz!",
                "sfx": [{"cue": "outro_lock_chord", "at_sec": 0.4}],
            },
        ],
    }


_DOMAIN_DEFAULT_MUSIC_MOOD: dict[str, str] = {
    "sports_arena": "kinetic_marimba",
    "cinema_biography": "warm_cinematic",
    "history_expedition": "warm_cinematic",
    "ocean_mariana": "cosmic_ambient",
    "space_eclipse": "cosmic_ambient",
    "tech_editorial": "precision_minimal",
}


def _sanitize_diegetic_label(text: str | None, max_len: int = 26) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return ""
    # Drop trailing unclosed parenthesis after slicing
    if len(raw) > max_len:
        cut = raw[:max_len].rsplit(" ", 1)[0].strip() or raw[:max_len]
        raw = cut
    if raw.count("(") > raw.count(")"):
        raw = re.sub(r"\([^)]*$", "", raw).strip()
    return raw.rstrip(":-–,;(").strip()


def _needs_context_enrichment(summary: str | None) -> bool:
    s = (summary or "").strip()
    if len(s) < 40:
        return True
    low = s.lower()
    if "wikipedia görüntülenme:" in low or "günlük arama trendi" in low or "ilk gözlem)" in low:
        return True
    if re.match(r"^\d{4}-\d{2}-\d{2}\s+wikipedia", low):
        return True
    return False


def _is_canned_hook(hook: str | None) -> bool:
    low = (hook or "").strip().lower()
    if len(low) < 15:
        return True
    canned_markers = (
        "karmaşık detayları sadeleştirelim",
        "birbirini tetikleyen üç net adımla",
        "herkes bir açıdan bakıyor ama asıl şaşırtıcı",
        "tek seferlik bir haber değil",
    )
    return any(m in low for m in canned_markers)


def _strip_disambiguator(title: str) -> str:
    base = re.sub(
        r"\s*:\s*(?:Üç Adımda Neler Oldu\??|Herkesin Gözden Kaçırdığı Ayrıntı|Karar Anı ve İnsan Hikâyesi|"
        r"Somut Verilerle Kıyaslama|Bundan Sonra Ne Olacak\??).*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    base = re.sub(r"\s*\([^)]{2,40}\)\s*$", "", base).strip()
    return base or title


def _generate_llm_ai_shots(
    *,
    topic_title: str,
    subtitle: str,
    selected_hook: str | None,
    source_summary: str | None,
    category: str | None,
    domain: str,
    director_style: str | None,
    target_duration_sec: int,
) -> dict[str, Any] | None:
    """Use local Gemma-4-12B-it to author 8 fast-paced topic-grounded Turkish scenes + photorealistic SDXL prompts."""
    try:
        from services.factory.role_router import call_role_llm
    except Exception:
        return None

    clean_subject = _strip_disambiguator(topic_title)
    ctx_note = (source_summary or "").strip()
    hook_hint = "" if _is_canned_hook(selected_hook) else (selected_hook or "").strip()

    sys_prompt = (
        "Sen milyon izlenen Türkçe YouTube Shorts / TikTok / Reels belgesel yönetmenisin.\n"
        "Sana verilen konu ve doğrulanmış kaynak özeti hakkında TEMPOLU, DUYGU YÜKLÜ, KONUYA %100 ÖZEL "
        "8 hızlı sahnelik dikey (9:16) viral video senaryosu ve her sahne için İNGİLİZCE sinematik SDXL görsel üretim tarifi yazacaksın.\n\n"
        "KESİN YASAKLAR:\n"
        "1. ASLA ham Wikipedia görüntülenme istatistiği, tarih logu veya şablon dolgu cümlesi yazma.\n"
        "2. Sahne sözleri (dialogue_text) VİRAL RİTİMDE KISA VE VURUCU olmalı: her sahne SADECE 7-14 KELİME (~3-4 sn), sıfır laf kalabalığı!\n"
        "3. Konu bir spor kulübü, tarihi olay, bilim veya kişi ise gerçek tarihini, dönüm noktalarını, dramatik detaylarını ve güncel önemini duygusal bir yayla anlat.\n"
        "4. Her sahnenin `visual_prompt` alanı İNGİLİZCE olmalı; O SAHNENİN sözleriyle birebir eşleşen sinematik kare ('cinematic lighting, shallow depth of field, rich color grade, 35mm lens, vertical 9:16, no text, no words, no watermarks, no logos') olmalı.\n"
        "5. `diegetic_label` en fazla 22 karakter, eksiksiz BÜYÜK HARF/kesiksiz Türkçe kısa etiket.\n"
        "6. Duygu yayını sahneden sahneye değiştir (`merak` -> `gizem`/`saskinlik` -> `gerilim`/`heyecanli` -> `hayranlik`/`sicak_samimi` -> `kararli`).\n"
        "7. Sadece geçerli JSON döndür:\n"
        '{"title_clean": "...", "subtitle_clean": "...", '
        '"music_mood": "kinetic_marimba|warm_cinematic|cosmic_ambient|precision_minimal|industrial_tech", '
        '"shots": [{"shot_id": "ai_01_hook", "diegetic_label": "ATİNA · 1924", '
        '"dialogue_text": "7-14 kelimelik vurucu Türkçe anlatım.", '
        '"visual_prompt": "Vertical 9:16 cinematic scene...", '
        '"emotion": "merak|gizem|saskinlik|gerilim|heyecanli|hayranlik|sicak_samimi|kararli", '
        '"camera_motion": "dolly_zoom|orbit_pan|dolly_in|crane_up|ken_burns_parallax"}]}'
    )
    user_prompt = (
        f"Ana Konu: {topic_title} (Kısa Ad: {clean_subject})\n"
        f"Kategori / Alan: {category or domain} ({domain})\n"
        f"Yönetmen Tarzı: {director_style or 'belgesel_sinema'} · Hedef Süre: {target_duration_sec} sn\n"
        + (f"Doğrulanmış Kaynak Özeti:\n{ctx_note[:1050]}\n" if ctx_note else "")
        + (f"Kullanıcı Kanca İpucu: {hook_hint}\n" if hook_hint else "")
        + "\nLütfen tam 8 hızlı sahneli (`ai_01_hook`..`ai_08_outro`, her sahne 7-14 kelime), "
        "ilk 2 saniyede merak uyandıran, hızlı kurgulu viral senaryoyu JSON olarak üret."
    )

    resp = call_role_llm(
        "creative_script",
        sys_prompt,
        user_prompt,
        max_tokens=2200,
        temperature=0.62,
        json_mode=True,
        timeout_sec=150.0,
    )
    if not resp.get("ok") or not isinstance(resp.get("parsed_json"), dict):
        return None

    data = resp["parsed_json"]
    raw_shots = data.get("shots")
    if not isinstance(raw_shots, list) or len(raw_shots) < 5:
        return None

    sfx_defaults = [
        "sub_impact",
        "whoosh_fast",
        "reveal_chime_dark",
        "glitch_whisper",
        "dual_signal_lock",
        "impact_boom_soft",
        "whoosh_fast",
        "outro_lock_chord",
    ]
    valid_emotions = {
        "merak",
        "enerjik_belgesel",
        "heyecanli",
        "hayranlik",
        "sicak_samimi",
        "gizem",
        "saskinlik",
        "gerilim",
        "kararli",
        "normal",
    }
    valid_cams = {"dolly_zoom", "orbit_pan", "dolly_in", "crane_up", "ken_burns_parallax"}
    shots_out: list[dict[str, Any]] = []

    for idx, sh in enumerate(raw_shots[:8], start=1):
        if not isinstance(sh, dict):
            continue
        dlg = re.sub(r"\s+", " ", str(sh.get("dialogue_text") or "").strip())
        vp = re.sub(r"\s+", " ", str(sh.get("visual_prompt") or "").strip())
        if len(dlg) < 10 or len(vp) < 18:
            continue
        if "wikipedia görüntülenme" in dlg.lower() or "karmaşık detayları sadeleştirelim" in dlg.lower():
            continue
        emo = str(sh.get("emotion") or "enerjik_belgesel").strip().lower()
        if emo not in valid_emotions:
            emo = "enerjik_belgesel"
        cam = str(sh.get("camera_motion") or "dolly_in").strip().lower()
        if cam not in valid_cams:
            cam = "dolly_zoom" if idx == 1 else ("crane_up" if idx == len(raw_shots) else "dolly_in")
        lbl = _sanitize_diegetic_label(str(sh.get("diegetic_label") or clean_subject), max_len=22) or clean_subject[:22].upper()
        shots_out.append(
            {
                "shot_id": f"ai_{idx:02d}",
                "shot_index": idx,
                "scene_id": f"ai_scene_{idx:02d}",
                "environment_key": f"ai_scene_{idx:02d}",
                "render_mode": "ai_2_5d",
                "visual_prompt": vp[:440],
                "framing": "hero_reveal" if idx == 1 else "dynamic_cause_effect",
                "camera_motion": cam,
                "lighting_preset": "editorial_ice_amber",
                "speaker": "narrator_tr",
                "emotion": emo,
                "diegetic_label": lbl,
                "diegetic_metric": "",
                "dialogue_text": dlg if dlg[-1] in ".!?" else dlg + ".",
                "sfx": [{"cue": sfx_defaults[min(idx - 1, len(sfx_defaults) - 1)], "at_sec": 0.08}],
            }
        )

    if len(shots_out) < 5:
        return None

    return {
        "title_clean": sanitize_untrusted_text(str(data.get("title_clean") or clean_subject), 140)[0],
        "subtitle_clean": sanitize_untrusted_text(str(data.get("subtitle_clean") or subtitle or clean_subject), 160)[0],
        "music_mood": str(data.get("music_mood") or _DOMAIN_DEFAULT_MUSIC_MOOD.get(domain, "precision_minimal")),
        "model_used": str(resp.get("model_used") or "Gemma-4-12B-it-GGUF"),
        "shots": shots_out,
    }


def _clean_sentence(text: str | None, fallback: str) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if len(raw) < 12:
        return fallback
    if raw[-1] not in ".!?":
        raw += "."
    return raw


def build_topic_specific_production_spec(
    *,
    topic_title: str,
    subtitle: str = "",
    selected_hook: str | None = None,
    source_summary: str | None = None,
    category: str | None = None,
    director_style: str | None = "belgesel_sinema",
    language: str = "tr",
    target_duration_sec: int = 40,
    scenes_override: list[dict[str, Any]] | None = None,
    theme: str | None = None,
    use_llm: bool = True,
    enrich_context: bool = True,
) -> dict[str, Any]:
    """Build a 100% topic-specific, multi-scene production spec using real Wikipedia context + Gemma-4-12B when online."""
    clean_title = (topic_title or "Yeni Video").strip()
    clean_sub = (subtitle or "").strip()
    domain = detect_topic_domain(clean_title, category=category, source_summary=source_summary, theme=theme)
    style_cfg = DIRECTOR_STYLES.get(director_style or "belgesel_sinema", DIRECTOR_STYLES["belgesel_sinema"])
    cam_default = style_cfg["camera_default"]

    # If user customized scenes in the Unified Scene Editor / 3-Step Studio, honor them faithfully!
    if scenes_override:
        normalized_shots = []
        for idx, sh in enumerate(scenes_override, start=1):
            vis_prompt = str(sh.get("visual_prompt") or "").strip()
            v_eng = str(sh.get("visual_engine") or "").strip().lower()
            env_k = str(sh.get("environment_key") or f"ai_scene_{idx:02d}" if vis_prompt else "tech_editorial_stage")
            r_mode = str(sh.get("render_mode") or "").strip()
            if not r_mode:
                r_mode = "ai_2_5d" if (vis_prompt or v_eng in ("auto", "2_5d_flux", "ai_image", "sdxl")) else "blender_3d"
            if r_mode == "ai_2_5d" and not vis_prompt:
                vis_prompt = f"{_strip_disambiguator(clean_title)}, dramatic documentary scene {idx}, cinematic lighting, no text, no watermarks"
            dlg = str(sh.get("dialogue_text") or sh.get("narration") or "").strip() or f"{_strip_disambiguator(clean_title)} sahnesi."
            normalized_shots.append(
                {
                    "shot_id": str(sh.get("shot_id") or f"sc_{idx:02d}"),
                    "shot_index": idx,
                    "scene_id": str(sh.get("scene_id") or f"scene_{idx:02d}"),
                    "environment_key": env_k,
                    "render_mode": r_mode,
                    "visual_prompt": vis_prompt,
                    "framing": str(sh.get("framing") or "medium_character"),
                    "camera_motion": str(sh.get("camera_motion") or cam_default),
                    "lighting_preset": str(sh.get("lighting_preset") or "editorial_ice_amber"),
                    "speaker": str(sh.get("speaker") or "narrator_tr"),
                    "emotion": str(sh.get("emotion") or "merak"),
                    "diegetic_label": _sanitize_diegetic_label(str(sh.get("diegetic_label") or sh.get("on_screen_label") or _strip_disambiguator(clean_title)), max_len=24),
                    "diegetic_metric": str(sh.get("diegetic_metric") or ""),
                    "dialogue_text": dlg,
                    "sfx": list(sh.get("sfx") or [{"cue": "reveal_chime_dark", "at_sec": 0.2}]),
                }
            )
        return {
            "title": clean_title,
            "subtitle": clean_sub,
            "content_type": "SINGLE",
            "genre": domain,
            "domain": domain,
            "music_mood": _DOMAIN_DEFAULT_MUSIC_MOOD.get(domain, "precision_minimal"),
            "director_style": director_style or "belgesel_sinema",
            "language": "tr-TR" if language.startswith("tr") else language,
            "target_duration_sec": target_duration_sec,
            "shots": normalized_shots,
        }

    # --- DOMAIN 1: EXPLICIT OCEAN SAMPLE / MARIANA TRENCH MODE ---
    if theme == "ocean_discovery":
        spec = build_single_viral_spec(
            topic_title=clean_title,
            subtitle=clean_sub or "Okyanusun 10.900 metre altında güneşsiz yaşamın sırrı",
            theme="ocean_discovery",
        )
        if selected_hook and len(selected_hook.strip()) > 15 and not _is_canned_hook(selected_hook):
            spec["shots"][0]["dialogue_text"] = _clean_sentence(selected_hook, spec["shots"][0]["dialogue_text"])
        spec["director_style"] = director_style or "belgesel_sinema"
        spec["music_mood"] = "cosmic_ambient"
        return spec

    # Enrich raw trend/pageview stubs with genuine Wikipedia factual extract before scripting
    effective_summary = (source_summary or "").strip()
    if enrich_context and _needs_context_enrichment(effective_summary):
        try:
            from services.trends.adapters import fetch_wikipedia_topic_summary

            wiki_res = fetch_wikipedia_topic_summary(clean_title, lang="tr" if language.startswith("tr") else "en", timeout_sec=7.0)
            if wiki_res.get("extract"):
                effective_summary = wiki_res["extract"]
        except Exception:
            pass

    # Primary Path: Local Gemma-4-12B Topic-Grounded Script + SDXL-Turbo Visual Prompts
    if use_llm:
        llm_spec = _generate_llm_ai_shots(
            topic_title=clean_title,
            subtitle=clean_sub,
            selected_hook=selected_hook,
            source_summary=effective_summary,
            category=category,
            domain=domain,
            director_style=director_style,
            target_duration_sec=target_duration_sec,
        )
        if llm_spec and llm_spec.get("shots"):
            return {
                "title": clean_title,
                "subtitle": llm_spec.get("subtitle_clean") or clean_sub or _strip_disambiguator(clean_title),
                "content_type": "SINGLE",
                "genre": category or domain,
                "domain": domain,
                "music_mood": llm_spec.get("music_mood") or _DOMAIN_DEFAULT_MUSIC_MOOD.get(domain, "precision_minimal"),
                "script_model": llm_spec.get("model_used"),
                "enriched_summary": effective_summary[:600],
                "director_style": director_style or "belgesel_sinema",
                "language": "tr-TR" if language.startswith("tr") else language,
                "target_duration_sec": target_duration_sec,
                "shots": llm_spec["shots"],
            }

    if domain == "ocean_mariana":
        spec = build_single_viral_spec(
            topic_title=clean_title,
            subtitle=clean_sub or "Okyanusun 10.900 metre altında güneşsiz yaşamın sırrı",
            theme="ocean_discovery",
        )
        if selected_hook and len(selected_hook.strip()) > 15 and not _is_canned_hook(selected_hook):
            spec["shots"][0]["dialogue_text"] = _clean_sentence(selected_hook, spec["shots"][0]["dialogue_text"])
        spec["director_style"] = director_style or "belgesel_sinema"
        spec["music_mood"] = "cosmic_ambient"
        return spec

    # --- DOMAIN 2: SPACE / SOLAR ECLIPSE (Astronomi & Gökyüzü — ZERO JELLYFISH!) ---
    if domain == "space_eclipse":
        is_eclipse = any(k in clean_title.lower() for k in ("tutulma", "eclipse", "güneş"))
        hook_line = _clean_sentence(
            selected_hook,
            "Ay her ay Dünya'nın etrafında döner; peki neden her ay gökyüzü gündüz vakti kararmaz?"
            if is_eclipse
            else f"{clean_title} gözlemleri kozmik ölçekte bildiğimiz dengeleri yeniden yazıyor.",
        )
        summary_fact = _clean_sentence(
            source_summary,
            "Güneş, Ay'dan tam dört yüz kat daha büyüktür ama Dünya'ya da dört yüz kat daha uzaktır; bu nadir oran tam hizalanmada kusursuz örtülmeyi yaratır.",
        )
        return {
            "title": clean_title,
            "subtitle": clean_sub or "Gökyüzünün en hassas kozmik hizalanması",
            "content_type": "SINGLE",
            "genre": "space_science",
            "domain": "space_eclipse",
            "director_style": director_style or "belgesel_sinema",
            "language": "tr-TR",
            "target_duration_sec": target_duration_sec,
            "shots": [
                {
                    "shot_id": "sp_01_hook",
                    "shot_index": 1,
                    "scene_id": "sc_eclipse_totality",
                    "environment_key": "space_eclipse_totality",
                    "framing": "wide_establishing",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "solar_corona_gold",
                    "speaker": "narrator_tr",
                    "emotion": "gizem",
                    "diegetic_label": "KOZMİK HİZALANMA · 400× ORAN",
                    "diegetic_metric": "TAM GÜNEŞ TUTULMASI",
                    "dialogue_text": hook_line,
                    "sfx": [{"cue": "sub_impact", "at_sec": 0.15}, {"cue": "tension_riser", "at_sec": 2.0}],
                },
                {
                    "shot_id": "sp_02_orbit",
                    "shot_index": 2,
                    "scene_id": "sc_lunar_tilt",
                    "environment_key": "space_eclipse_orbit",
                    "framing": "dynamic_cause_effect",
                    "camera_motion": cam_default,
                    "lighting_preset": "orbital_ice_amber",
                    "speaker": "narrator_tr",
                    "emotion": "merak",
                    "diegetic_label": "AY YÖRÜNGE EĞİMİ · 5.1°",
                    "diegetic_metric": "5.1° YÖRÜNGE EĞİMİ",
                    "dialogue_text": "Sırrı Ay'ın yörünge açısında saklı. Yörünge düzlemi beş derece eğik olduğu için gölge çoğu ay Dünya'yı teğet geçer.",
                    "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.25}],
                },
                {
                    "shot_id": "sp_03_shadow",
                    "shot_index": 3,
                    "scene_id": "sc_umbra_path",
                    "environment_key": "space_eclipse_shadow",
                    "framing": "hero_reveal",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "earth_limb_glow",
                    "speaker": "narrator_tr",
                    "emotion": "enerjik_belgesel",
                    "diegetic_label": "UMBRA GÖLGE HIZI · 2.400 KM/SA",
                    "diegetic_metric": "2.400 KM/SA GÖLGE",
                    "dialogue_text": "Tam düğüm noktası yakalandığında Ay'ın karanlık gölgesi saatte iki bin dört yüz kilometre hızla kıtaların üzerinden geçer.",
                    "sfx": [{"cue": "dual_signal_lock", "at_sec": 0.2}],
                },
                {
                    "shot_id": "sp_04_corona",
                    "shot_index": 4,
                    "scene_id": "sc_corona_science",
                    "environment_key": "space_eclipse_totality",
                    "framing": "macro_discovery",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "solar_corona_diamond",
                    "speaker": "narrator_tr",
                    "emotion": "hayranlik",
                    "diegetic_label": "GÜNEŞ KORONASI · ELMAS YÜZÜK",
                    "diegetic_metric": "1.000.000 °C KORONA",
                    "dialogue_text": summary_fact,
                    "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.2}],
                },
                {
                    "shot_id": "sp_05_outro",
                    "shot_index": 5,
                    "scene_id": "sc_cosmos_finale",
                    "environment_key": "space_eclipse_orbit",
                    "framing": "wide_finale",
                    "camera_motion": "crane_up",
                    "lighting_preset": "orbital_ice_amber",
                    "speaker": "narrator_tr",
                    "emotion": "sicak_samimi",
                    "diegetic_label": "BİR SONRAKİ TUTULMA TAKVİMİ",
                    "diegetic_metric": "GÖKYÜZÜNÜ İZLE",
                    "dialogue_text": "Gündüzün ortasında yıldızların belirdiği o birkaç dakikaya hiç şahit oldun mu? Gördüğün en etkileyici gökyüzü olayını yorumda paylaş!",
                    "sfx": [{"cue": "outro_lock_chord", "at_sec": 0.35}],
                },
            ],
        }

    # --- DOMAIN 3: CINEMA / ACTOR BIOGRAPHY (e.g. Michael Caine — ZERO JELLYFISH!) ---
    if domain == "cinema_biography":
        is_caine = "michael caine" in clean_title.lower() or "caine" in clean_title.lower()
        subj = "Michael Caine" if is_caine else clean_title.split(":")[0].strip()[:42]
        hook_line = _clean_sentence(
            selected_hook,
            "Londra'nın güneyinde sıradan bir işçi ailesinde doğan bir genç, altmış yılda sinema tarihinin en tanınan sesine nasıl dönüştü?"
            if is_caine
            else f"{subj} perdede göründüğü an seyircinin bakışını değiştiren o sade ama güçlü oyunculuk sırrı neydi?",
        )
        mid_fact = _clean_sentence(
            source_summary,
            "Altı farklı on yılda yüz altmıştan fazla filmde rol alan Caine, abartısız bakışı ve keskin zamanlamasıyla iki Oscar kazandı."
            if is_caine
            else f"{subj} etrafında şekillenen yapımlar, kamera önü disiplinini ve karakter ekonomisini sinema okuluna dönüştürdü.",
        )
        return {
            "title": clean_title,
            "subtitle": clean_sub or f"{subj}: 35mm perdede ustalık ve kariyer dönüm noktaları",
            "content_type": "SINGLE",
            "genre": "cinema_biography",
            "domain": "cinema_biography",
            "director_style": director_style or "biyografi_portre",
            "language": "tr-TR",
            "target_duration_sec": target_duration_sec,
            "shots": [
                {
                    "shot_id": "cin_01_hook",
                    "shot_index": 1,
                    "scene_id": "sc_projector_open",
                    "environment_key": "cinema_bio_projector",
                    "framing": "wide_establishing",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "cinema_amber_booth",
                    "speaker": "narrator_tr",
                    "emotion": "merak",
                    "diegetic_label": "SİNEMA PORTRE · 35MM ARŞİV",
                    "diegetic_metric": "35MM SİNEMA ARŞİVİ",
                    "dialogue_text": hook_line,
                    "sfx": [{"cue": "sub_impact", "at_sec": 0.15}, {"cue": "clock_tick_heavy", "at_sec": 1.6}],
                },
                {
                    "shot_id": "cin_02_stage",
                    "shot_index": 2,
                    "scene_id": "sc_theater_craft",
                    "environment_key": "cinema_bio_stage",
                    "framing": "medium_character",
                    "camera_motion": cam_default,
                    "lighting_preset": "stage_warm_spot",
                    "speaker": "narrator_tr",
                    "emotion": "bilgilendirici_sicak",
                    "diegetic_label": "LONDRA SAHNESİ · İLK DERS",
                    "diegetic_metric": "SAHNE · 01",
                    "dialogue_text": (
                        "Gençlik yıllarında sahneye çıktığında ilk kuralı kameradan öğrendi: yakın planda göz kırpmadan dinlemek, en yüksek tirattan daha etkilidir."
                        if is_caine
                        else f"{subj} için sahne disiplini gösterişte değil, kameranın yakaladığı en küçük sessizlikte saklıydı."
                    ),
                    "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.2}],
                },
                {
                    "shot_id": "cin_03_filmstrip",
                    "shot_index": 3,
                    "scene_id": "sc_career_arc",
                    "environment_key": "cinema_bio_filmstrip",
                    "framing": "hero_reveal",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "archive_gold_ice",
                    "speaker": "narrator_tr",
                    "emotion": "hayranlik",
                    "diegetic_label": "6 ON YIL · 160+ FİLM · 2 OSCAR" if is_caine else "KARİYER İZİ · SİNEMA",
                    "diegetic_metric": "160+ FİLM · 2 OSCAR" if is_caine else "SİNEMA MİRASI",
                    "dialogue_text": mid_fact,
                    "sfx": [{"cue": "dual_signal_lock", "at_sec": 0.2}],
                },
                {
                    "shot_id": "cin_04_craft",
                    "shot_index": 4,
                    "scene_id": "sc_modern_era",
                    "environment_key": "cinema_bio_projector",
                    "framing": "macro_discovery",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "cinema_amber_booth",
                    "speaker": "narrator_tr",
                    "emotion": "enerjik_belgesel",
                    "diegetic_label": "KLASİKLERDEN MODERN SİNEMAYA",
                    "diegetic_metric": "USTALIK KURALI",
                    "dialogue_text": (
                        "Alfie'den Kara Şövalye ve Yıldızlararası'na kadar her kuşağın hafızasında ayrı bir karakterle yer etti; çünkü rolün büyüklüğüne değil gerçeğine baktı."
                        if is_caine
                        else f"Farklı kuşakların hâlâ {subj} sahnelerine dönüp bakmasının nedeni, modası geçmeyen yalın anlatı gücüdür."
                    ),
                    "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.25}],
                },
                {
                    "shot_id": "cin_05_outro",
                    "shot_index": 5,
                    "scene_id": "sc_cinema_outro",
                    "environment_key": "cinema_bio_stage",
                    "framing": "wide_finale",
                    "camera_motion": "crane_up",
                    "lighting_preset": "stage_warm_spot",
                    "speaker": "narrator_tr",
                    "emotion": "sicak_samimi",
                    "diegetic_label": "SENİN FAVORİ SAHNEN HANGİSİ?",
                    "diegetic_metric": "FİNAL · PERDE",
                    "dialogue_text": (
                        "Senin hafızanda en çok iz bırakan Michael Caine filmi hangisi? Favori sahneni yorumlarda yaz!"
                        if is_caine
                        else f"{subj} denince aklına ilk gelen sahne hangisi? Yorumlarda paylaş!"
                    ),
                    "sfx": [{"cue": "outro_lock_chord", "at_sec": 0.35}],
                },
            ],
        }

    # --- DOMAIN 4: HISTORY / PERIOD EXPEDITION ---
    if domain == "history_expedition":
        hook_line = _clean_sentence(
            selected_hook,
            f"Tarihin tozlu arşivlerinde saklı kalan {clean_title} olayı, tek bir kararın kaderi nasıl değiştirdiğini gösteriyor.",
        )
        fact_line = _clean_sentence(
            source_summary,
            f"{clean_title} dönemine ait kayıtlar, dönemin zorlu koşullarında alınan stratejik adımların bugün hâlâ incelendiğini ortaya koyuyor.",
        )
        return {
            "title": clean_title,
            "subtitle": clean_sub or "Tarih arşivinden sinematik kesit",
            "content_type": "SINGLE",
            "genre": "history_documentary",
            "domain": "history_expedition",
            "director_style": director_style or "belgesel_sinema",
            "language": "tr-TR",
            "target_duration_sec": target_duration_sec,
            "shots": [
                {
                    "shot_id": "hs_01_hook",
                    "shot_index": 1,
                    "scene_id": "sc_period_open",
                    "environment_key": "history_period_horizon",
                    "framing": "wide_establishing",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "north_sea_dusk",
                    "speaker": "narrator_tr",
                    "emotion": "gizem",
                    "diegetic_label": clean_title[:32],
                    "diegetic_metric": "TARİH ARŞİVİ",
                    "dialogue_text": hook_line,
                    "sfx": [{"cue": "sub_impact", "at_sec": 0.15}],
                },
                {
                    "shot_id": "hs_02_evidence",
                    "shot_index": 2,
                    "scene_id": "sc_archive_fact",
                    "environment_key": "tech_editorial_stage",
                    "framing": "medium_character",
                    "camera_motion": cam_default,
                    "lighting_preset": "editorial_ice_amber",
                    "speaker": "narrator_tr",
                    "emotion": "merak",
                    "diegetic_label": "KAYITLI KRONOLOJİ",
                    "diegetic_metric": "DÖNÜM NOKTASI",
                    "dialogue_text": fact_line,
                    "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.2}],
                },
                {
                    "shot_id": "hs_03_turning",
                    "shot_index": 3,
                    "scene_id": "sc_turning_point",
                    "environment_key": "history_period_horizon",
                    "framing": "hero_reveal",
                    "camera_motion": "crane_up",
                    "lighting_preset": "north_sea_lantern",
                    "speaker": "narrator_tr",
                    "emotion": "enerjik_belgesel",
                    "diegetic_label": "SONUÇ VE MİRAS",
                    "diegetic_metric": "TARİHSEL ETKİ",
                    "dialogue_text": f"{clean_title} bize yalnızca geçmişi değil, kriz anlarında insan iradesinin sınırlarını da hatırlatıyor.",
                    "sfx": [{"cue": "dual_signal_lock", "at_sec": 0.25}],
                },
                {
                    "shot_id": "hs_04_outro",
                    "shot_index": 4,
                    "scene_id": "sc_history_outro",
                    "environment_key": "tech_editorial_stage",
                    "framing": "wide_finale",
                    "camera_motion": "slow_push_in",
                    "lighting_preset": "editorial_ice_amber",
                    "speaker": "narrator_tr",
                    "emotion": "sicak_samimi",
                    "diegetic_label": "SEN OLSAN NE YAPARDIN?",
                    "diegetic_metric": "YORUMDA PAYLAŞ",
                    "dialogue_text": "Tarihin bu kritik anında karar koltuğunda sen olsaydın hangi adımı atardın? Yorumlarda buluşalım.",
                    "sfx": [{"cue": "outro_lock_chord", "at_sec": 0.35}],
                },
            ],
        }

    # --- DOMAIN 5: TECH / SCIENCE / GENERAL EDITORIAL (Clean Graphite + Ice-Blue + Amber Studio) ---
    short_tag = clean_title.split(":")[0].strip()[:26].upper()
    hook_line = _clean_sentence(
        selected_hook,
        f"{clean_title} gündeme geldiğinde çoğumuz sadece manşeti görüyoruz; oysa asıl kırılma perde arkasındaki mekanizmada yaşanıyor.",
    )
    fact_line = _clean_sentence(
        source_summary,
        f"{clean_title} üzerine paylaşılan güncel bulgular, günlük alışkanlıklarımızı ve sektör dengelerini doğrudan etkileyen somut bir dönüşüme işaret ediyor.",
    )
    return {
        "title": clean_title,
        "subtitle": clean_sub or f"{clean_title} · Kısa görsel analiz",
        "content_type": "SINGLE",
        "genre": category or "editorial_analysis",
        "domain": "tech_editorial",
        "director_style": director_style or "belgesel_sinema",
        "language": "tr-TR" if language.startswith("tr") else language,
        "target_duration_sec": target_duration_sec,
        "shots": [
            {
                "shot_id": "ed_01_hook",
                "shot_index": 1,
                "scene_id": "sc_editorial_open",
                "environment_key": "tech_editorial_stage",
                "framing": "wide_establishing",
                "camera_motion": "slow_push_in",
                "lighting_preset": "editorial_ice_amber",
                "speaker": "narrator_tr",
                "emotion": "merak",
                "diegetic_label": f"{short_tag} · GİRİŞ",
                "diegetic_metric": short_tag[:18],
                "dialogue_text": hook_line,
                "sfx": [{"cue": "sub_impact", "at_sec": 0.15}],
            },
            {
                "shot_id": "ed_02_mechanism",
                "shot_index": 2,
                "scene_id": "sc_editorial_fact",
                "environment_key": "tech_data_monolith",
                "framing": "dynamic_cause_effect",
                "camera_motion": cam_default,
                "lighting_preset": "editorial_ice_amber",
                "speaker": "narrator_tr",
                "emotion": "enerjik_belgesel",
                "diegetic_label": "SOMUT KAYNAK VERİSİ",
                "diegetic_metric": "TEMEL MEKANİZMA",
                "dialogue_text": fact_line,
                "sfx": [{"cue": "reveal_chime_dark", "at_sec": 0.2}],
            },
            {
                "shot_id": "ed_03_impact",
                "shot_index": 3,
                "scene_id": "sc_editorial_impact",
                "environment_key": "tech_editorial_stage",
                "framing": "hero_reveal",
                "camera_motion": "crane_up",
                "lighting_preset": "editorial_amber_key",
                "speaker": "narrator_tr",
                "emotion": "bilgilendirici_sicak",
                "diegetic_label": "NEDEN ÖNEMLİ?",
                "diegetic_metric": "SONRAKİ ADIM",
                "dialogue_text": f"Özetle {clean_title}, tek seferlik bir haber değil; önümüzdeki aylarda yeni standartları belirleyecek bir eşik.",
                "sfx": [{"cue": "dual_signal_lock", "at_sec": 0.25}],
            },
            {
                "shot_id": "ed_04_outro",
                "shot_index": 4,
                "scene_id": "sc_editorial_outro",
                "environment_key": "tech_data_monolith",
                "framing": "wide_finale",
                "camera_motion": "slow_push_in",
                "lighting_preset": "editorial_ice_amber",
                "speaker": "narrator_tr",
                "emotion": "sicak_samimi",
                "diegetic_label": "SENİN GÖRÜŞÜN NE?",
                "diegetic_metric": "YORUMDA TARTIŞ",
                "dialogue_text": f"Sence {clean_title.split(':')[0].strip()} konusunda sıradaki en büyük gelişme ne olacak? Fikrini yorumlarda yaz!",
                "sfx": [{"cue": "outro_lock_chord", "at_sec": 0.35}],
            },
        ],
    }


def _export_contact_sheet(video_path: Path, out_jpg: Path, ffmpeg_bin: Path) -> Path:
    cmd = [
        str(ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vf", "fps=1/4.5,scale=270:480,tile=4x3:margin=6:padding=6:color=#08090C",
        "-frames:v", "1",
        str(out_jpg),
    ]
    subprocess.run(cmd, check=True)
    return out_jpg


def _measure_audio_lra(video_path: Path, ffmpeg_bin: Path) -> dict[str, float | None]:
    p = subprocess.run(
        [str(ffmpeg_bin), "-hide_banner", "-i", str(video_path), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    lufs = lra = peak = None
    for ln in p.stderr.splitlines():
        s = ln.strip()
        if s.startswith("I:") and "LUFS" in s:
            lufs = float(s.split()[1])
        elif s.startswith("LRA:") and "LU" in s:
            lra = float(s.split()[1])
        elif s.startswith("Peak:") and "dBFS" in s:
            peak = float(s.split()[1])
    return {"integrated_lufs": lufs, "lra_lu": lra, "true_peak_dbfs": peak}


def produce_single_viral_video(
    db: Session,
    *,
    work_dir: Path,
    samples_export_dir: Path | None = None,
    topic_title: str = "Mariana Çukuru: Zifiri Karanlığın Kendi Işığı",
    subtitle: str = "Konuya özgü yerel 3B sinematik video",
    project_id: str | None = None,
    version: int = 1,
    trend_id: str | None = None,
    source_summary: str | None = None,
    selected_hook: str | None = None,
    category: str | None = None,
    director_style: str | None = "belgesel_sinema",
    language: str = "tr",
    target_duration_sec: int = 40,
    channel_id: str | None = None,
    scenes_override: list[dict[str, Any]] | None = None,
    voice_engine: str = "voxcpm2",
    voice_variant: str = "dramatik",
    audio_prompt_path: str | None = None,
    prompt_text: str | None = None,
    voice_prompt: str | None = None,
    profile: str = "final",
    actor: str = "local_user",
    settings: Settings | None = None,
    progress_cb: Callable[[str, float, str], None] | None = None,
) -> dict[str, Any]:
    """Produce a full 1080x1920 30fps Topic-Specific Single Video + 3 covers + banners + ZIP + QC + full provenance."""
    cfg = settings or get_settings()
    resolved_project_id = (project_id or "").strip() or f"proj_{_slugify(topic_title)}_{uuid.uuid4().hex[:6]}"
    episode_uid = f"{resolved_project_id}_v{version}"

    if progress_cb:
        progress_cb("Senaryo yazımı", 12.0, f"Konuya özgü sahne ve anlatı kuruluyor: {topic_title}")

    spec = build_topic_specific_production_spec(
        topic_title=topic_title,
        subtitle=subtitle,
        selected_hook=selected_hook,
        source_summary=source_summary,
        category=category,
        director_style=director_style,
        language=language,
        target_duration_sec=target_duration_sec,
        scenes_override=scenes_override,
    )
    domain = str(spec.get("domain") or "tech_editorial")
    resolved_music_mood = str(spec.get("music_mood") or _DOMAIN_DEFAULT_MUSIC_MOOD.get(domain, "precision_minimal"))
    if voice_engine in {"auto_best_tr", "voxcpm2_ahenk", "edge_tts", "freya_small", "ema_lightning", "chatterbox_v3", "moss_nano"}:
        voice_engine = "voxcpm2"

    # Deterministic per-project seed so distinct topics have distinct voice/music colorations
    topic_seed = int(hashlib.sha256(f"{resolved_project_id}:{topic_title}".encode("utf-8")).hexdigest()[:6], 16) % 900 + 40
    default_vid_map = {
        "voxcpm2": "tr_voxcpm2_belgesel_erkek",
    }
    char_voices = {
        "narrator_tr": {
            "engine": voice_engine,
            "voice_id": default_vid_map.get(voice_engine, "tr_voxcpm2_belgesel_erkek"),
            "seed": topic_seed,
            "speed": 1.04,
            "audio_prompt_path": audio_prompt_path,
            "prompt_text": prompt_text,
            "voice_prompt": voice_prompt,
        },
    }
    res = render_story_episode(
        spec,
        work_dir,
        episode_id=episode_uid,
        profile=profile,
        voice_engine_default=voice_engine,
        voice_variant=voice_variant,
        use_voice_director=True,
        audio_prompt_path=audio_prompt_path,
        character_voices=char_voices,
        music_mood=resolved_music_mood,
        settings=cfg,
        progress_cb=progress_cb,
    )

    if progress_cb:
        progress_cb("Kurgu ve final", 93.0, "Bağımsız kalite kontrol (QC) ve yayın paketi oluşturuluyor")

    qc = evaluate_story_mp4_qc(
        res.master_mp4,
        episode_id=episode_uid,
        episode_spec=spec,
        out_dir=work_dir / "qc",
        expected_language="tr" if language.startswith("tr") else language[:2],
        ass_path=res.ass_path,
        srt_path=res.srt_path,
        vlm_available=None,
        settings=cfg,
    )
    qc_dict = qc.to_dict() if hasattr(qc, "to_dict") else dict(qc)
    qc_dict["audio_dynamics"] = _measure_audio_lra(res.master_mp4, cfg.resolved_ffmpeg_bin)
    (work_dir / "qc" / "QC_REPORT.json").write_text(json.dumps(qc_dict, indent=2, ensure_ascii=False), encoding="utf-8")

    contact_sheet = _export_contact_sheet(res.master_mp4, work_dir / "qc" / "contact_sheet.jpg", cfg.resolved_ffmpeg_bin)

    provenance = {
        "project_id": resolved_project_id,
        "version": version,
        "episode_uid": episode_uid,
        "trend_id": trend_id,
        "topic_title": topic_title,
        "subtitle": subtitle,
        "source_summary": source_summary or "",
        "selected_hook": selected_hook or (spec["shots"][0]["dialogue_text"] if spec.get("shots") else ""),
        "category": category or domain,
        "domain": domain,
        "director_style": director_style or "belgesel_sinema",
        "language": language,
        "format": "SINGLE",
        "target_duration_sec": target_duration_sec,
        "channel_id": channel_id,
        "work_dir": str(work_dir),
        "visual_engine": "SDXL-Turbo + 2.5D Depth Parallax" if any(s.get("render_mode") == "ai_2_5d" for s in spec.get("shots", [])) else "Blender 4.5 LTS Local Procedural",
        "script_model": spec.get("script_model") or "domain_template",
        "music_mood": resolved_music_mood,
        "environments_used": [s.get("environment_key") for s in spec.get("shots", [])],
        "scenes_snapshot": spec.get("shots", []),
    }
    (work_dir / "provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False), encoding="utf-8")

    bundle = generate_cover_banner_and_bundle(
        db,
        video_path=res.master_mp4,
        out_dir=work_dir / "bundle",
        title=topic_title,
        subtitle=subtitle,
        content_type="SINGLE",
        source_entity_id=resolved_project_id,
        srt_path=res.srt_path,
        clean_frame_paths=[a.poster_path for a in res.shots if a.poster_path.is_file()],
        qc_summary=qc_dict,
        voice_engine=voice_engine,
        actor=actor,
        settings=cfg,
    )

    # Persist version + full provenance directly onto the PublishBundle row so Library & Scene Editor open it cleanly!
    b_row = db.get(PublishBundle, bundle["id"])
    if b_row is not None:
        meta = dict(b_row.platform_metadata_json or {})
        meta["provenance"] = provenance
        meta["category"] = provenance["category"]
        meta["domain"] = domain
        meta["scenes"] = spec.get("shots", [])
        b_row.platform_metadata_json = meta
        b_row.version = version
        db.flush()

    if samples_export_dir is not None:
        samples_export_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(res.master_mp4, samples_export_dir / "master.mp4")
        shutil.copy2(res.srt_path, samples_export_dir / "subtitles_tr.srt")
        shutil.copy2(contact_sheet, samples_export_dir / "contact_sheet.jpg")
        shutil.copy2(work_dir / "qc" / "QC_REPORT.json", samples_export_dir / "QC_REPORT.json")
        shutil.copy2(work_dir / "provenance.json", samples_export_dir / "provenance.json")
        for cc in bundle["cover_candidates"]:
            shutil.copy2(cc["path"], samples_export_dir / Path(cc["path"]).name)
        shutil.copy2(bundle["banner_path"], samples_export_dir / "banner_hero_16x9.jpg")
        shutil.copy2(bundle["channel_banner_path"], samples_export_dir / "banner_channel_2560x1440.jpg")
        shutil.copy2(work_dir / "bundle" / "publish_metadata.json", samples_export_dir / "publish_metadata.json")
        shutil.copy2(bundle["export_zip_path"], samples_export_dir / "publish_bundle.zip")

    return {
        "content_type": "SINGLE",
        "project_id": resolved_project_id,
        "version": version,
        "domain": domain,
        "title": topic_title,
        "duration_sec": res.total_duration_sec,
        "master_mp4": str(res.master_mp4),
        "master_sha256": res.master_sha256,
        "contact_sheet": str(contact_sheet),
        "provenance": provenance,
        "qc": qc_dict,
        "bundle": bundle,
    }


def produce_upgraded_story_pilot(
    db: Session,
    *,
    work_dir: Path,
    samples_export_dir: Path | None = None,
    voice_engine: str = "ema_lightning",
    voice_variant: str = "dramatik",
    audio_prompt_path: str | None = None,
    profile: str = "final",
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Produce upgraded Story Episode ('Kayıp Frekans' with Voice Director + clean A/B interactive cards)."""
    cfg = settings or get_settings()
    from services.story.pilot_kayip_frekans import build_kayip_frekans_episode_1

    story_svc = StoryEngineService()
    seeded = story_svc.ensure_pilot_kayip_frekans(db)
    db.commit()
    ep_id = seeded[1].id if isinstance(seeded, tuple) else seeded["episode"].id
    spec = build_kayip_frekans_episode_1()
    spec["content_type"] = "STORY_EPISODE"
    spec["choice_a"] = {"short_label": "Verici Odasına Gir", "description": "Kilitli çelik kapıyı aç"}
    spec["choice_b"] = {"short_label": "Deniz'e Ulaş", "description": "Acil hattan gerçeği sor"}

    for sh in spec["shots"]:
        if sh.get("environment_key") == "radio_console_closeup" and sh.get("shot_index", 0) > 4:
            sh["environment_key"] = "radio_room"
            sh["framing"] = "close_up_character"
        if "B yaz" in str(sh.get("dialogue_text", "")):
            sh["dialogue_text"] = str(sh["dialogue_text"]).replace("B yaz", "B harfini yaz")

    char_voices = {
        "narrator_tr": {"engine": voice_engine, "voice_id": "tr_narrator_cinematic", "seed": 42, "speed": 1.06, "audio_prompt_path": audio_prompt_path},
        "ece_karahan": {"engine": voice_engine, "voice_id": "tr_ece_protagonist", "seed": 108, "speed": 1.03, "audio_prompt_path": audio_prompt_path},
        "deniz_kaya": {"engine": "chatterbox_v3", "voice_id": "tr_deniz_radio", "seed": 307, "speed": 1.0, "audio_prompt_path": audio_prompt_path},
    }
    res = render_story_episode(
        spec,
        work_dir,
        episode_id=f"{ep_id}_v4",
        profile=profile,
        voice_engine_default=voice_engine,
        voice_variant=voice_variant,
        use_voice_director=True,
        audio_prompt_path=audio_prompt_path,
        character_voices=char_voices,
        settings=cfg,
    )
    qc = evaluate_story_mp4_qc(
        res.master_mp4,
        episode_id=f"{ep_id}_v4",
        episode_spec=spec,
        out_dir=work_dir / "qc",
        expected_language="tr",
        ass_path=res.ass_path,
        srt_path=res.srt_path,
        settings=cfg,
    )
    qc_dict = qc.to_dict() if hasattr(qc, "to_dict") else dict(qc)
    qc_dict["audio_dynamics"] = _measure_audio_lra(res.master_mp4, cfg.resolved_ffmpeg_bin)
    (work_dir / "qc" / "QC_REPORT.json").write_text(json.dumps(qc_dict, indent=2, ensure_ascii=False), encoding="utf-8")

    contact_sheet = _export_contact_sheet(res.master_mp4, work_dir / "qc" / "contact_sheet.jpg", cfg.resolved_ffmpeg_bin)
    bundle = generate_cover_banner_and_bundle(
        db,
        video_path=res.master_mp4,
        out_dir=work_dir / "bundle",
        title="Kayıp Frekans — 1. Bölüm",
        subtitle="Kar fırtınasındaki gizemli telsiz sinyali: A mı, B mi?",
        content_type="STORY_EPISODE",
        source_entity_id=ep_id,
        srt_path=res.srt_path,
        clean_frame_paths=[a.poster_path for a in res.shots if a.poster_path.is_file()],
        qc_summary=qc_dict,
        voice_engine=voice_engine,
        actor=actor,
        settings=cfg,
    )
    b_row = db.get(PublishBundle, bundle["id"])
    if b_row is not None:
        meta = dict(b_row.platform_metadata_json or {})
        meta["provenance"] = {"project_id": ep_id, "version": 1, "category": "gizem", "format": "STORY_EPISODE", "scenes_snapshot": spec.get("shots", [])}
        meta["scenes"] = spec.get("shots", [])
        b_row.platform_metadata_json = meta
        db.flush()

    if samples_export_dir is not None:
        samples_export_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(res.master_mp4, samples_export_dir / "master.mp4")
        shutil.copy2(res.srt_path, samples_export_dir / "subtitles_tr.srt")
        shutil.copy2(contact_sheet, samples_export_dir / "contact_sheet.jpg")
        shutil.copy2(work_dir / "qc" / "QC_REPORT.json", samples_export_dir / "QC_REPORT.json")
        for cc in bundle["cover_candidates"]:
            shutil.copy2(cc["path"], samples_export_dir / Path(cc["path"]).name)
        shutil.copy2(bundle["banner_path"], samples_export_dir / "banner_hero_16x9.jpg")
        shutil.copy2(bundle["channel_banner_path"], samples_export_dir / "banner_channel_2560x1440.jpg")
        shutil.copy2(work_dir / "bundle" / "publish_metadata.json", samples_export_dir / "publish_metadata.json")
        shutil.copy2(bundle["export_zip_path"], samples_export_dir / "publish_bundle.zip")

    return {
        "content_type": "STORY_EPISODE",
        "title": "Kayıp Frekans — 1. Bölüm",
        "duration_sec": res.total_duration_sec,
        "master_mp4": str(res.master_mp4),
        "contact_sheet": str(contact_sheet),
        "qc": qc_dict,
        "bundle": bundle,
    }
