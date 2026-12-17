"""Creator Station Pro — Monetization Intelligence, 1-Click 5-Video Weekly Pack,
Hook & VLM Thumbnail A/B Battle, and End-to-End Hybrid 2D/2.5D/3D Broadcast Video Assembler.

Connects all Content Factory 4.1 engines into a unified production powerhouse:
- Multi-AI Specialist Router (`Gemma-4-12B` / `Gemma-4-26B` / `Qwen3.6-35B`)
- Broadcast 2D Motion Graphics (`broadcast_2d.py` — 7 viral templates + 2D talking mascot)
- 2.5D Depth Parallax (`hybrid_visuals.py`) & Modular 3D Assets (`asset_library.py`)
- Broadcast Voice (`VoxCPM2+Ahenk` / `Edge-TTS`) + `-14 LUFS` Mastering + Procedural SFX + Sidechain Music
- Word-by-Word Animated Viral Subtitles + Fact-Check Source Badge + Brand Watermark
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from vf_core.config import Settings, get_settings
from vf_core.security import sha256_file

# Empirical Shorts / Reels / YouTube RPM & engagement profiles (transparent estimates, never fake guarantees)
_NICHE_MONETIZATION_BENCHMARKS: dict[str, dict[str, Any]] = {
    "ekonomi": {
        "label": "Ekonomi & Finans",
        "tr_shorts_rpm_usd": (0.04, 0.11),
        "global_en_shorts_rpm_usd": (0.18, 0.42),
        "tr_long_rpm_usd": (1.10, 2.80),
        "global_en_long_rpm_usd": (6.50, 15.00),
        "sponsor_fit": 95,
        "best_formats": ["comparison_ab", "news_brief", "myth_vs_fact"],
        "peak_hours_tr": ["08:30", "12:30", "18:30", "21:15"],
        "peak_hours_us_tr_time": ["16:30", "19:00", "23:00"],
    },
    "teknoloji": {
        "label": "Yapay Zekâ & Teknoloji",
        "tr_shorts_rpm_usd": (0.04, 0.09),
        "global_en_shorts_rpm_usd": (0.15, 0.35),
        "tr_long_rpm_usd": (0.95, 2.40),
        "global_en_long_rpm_usd": (5.00, 12.00),
        "sponsor_fit": 92,
        "best_formats": ["comparison_ab", "countdown_top5", "news_brief"],
        "peak_hours_tr": ["12:00", "17:30", "20:30", "22:00"],
        "peak_hours_us_tr_time": ["17:00", "20:00", "23:30"],
    },
    "bilim": {
        "label": "Bilim, Uzay & Doğa",
        "tr_shorts_rpm_usd": (0.03, 0.08),
        "global_en_shorts_rpm_usd": (0.12, 0.28),
        "tr_long_rpm_usd": (0.80, 1.90),
        "global_en_long_rpm_usd": (4.00, 8.50),
        "sponsor_fit": 84,
        "best_formats": ["belgesel_sinema", "myth_vs_fact", "countdown_top5"],
        "peak_hours_tr": ["13:00", "18:00", "21:00", "22:30"],
        "peak_hours_us_tr_time": ["17:30", "20:30", "00:00"],
    },
    "tarih": {
        "label": "Tarih & Gizem Belgesel",
        "tr_shorts_rpm_usd": (0.03, 0.07),
        "global_en_shorts_rpm_usd": (0.11, 0.26),
        "tr_long_rpm_usd": (0.85, 2.00),
        "global_en_long_rpm_usd": (4.20, 9.00),
        "sponsor_fit": 82,
        "best_formats": ["belgesel_sinema", "biography_60s", "myth_vs_fact"],
        "peak_hours_tr": ["18:30", "20:45", "22:15"],
        "peak_hours_us_tr_time": ["18:00", "21:00", "00:30"],
    },
    "spor": {
        "label": "Spor & Analiz",
        "tr_shorts_rpm_usd": (0.03, 0.07),
        "global_en_shorts_rpm_usd": (0.10, 0.24),
        "tr_long_rpm_usd": (0.70, 1.60),
        "global_en_long_rpm_usd": (3.20, 7.00),
        "sponsor_fit": 86,
        "best_formats": ["comparison_ab", "countdown_top5", "news_brief"],
        "peak_hours_tr": ["13:00", "19:00", "21:30", "23:00"],
        "peak_hours_us_tr_time": ["18:30", "22:00", "01:00"],
    },
    "oyun": {
        "label": "Oyun & E-Spor",
        "tr_shorts_rpm_usd": (0.02, 0.06),
        "global_en_shorts_rpm_usd": (0.09, 0.22),
        "tr_long_rpm_usd": (0.55, 1.35),
        "global_en_long_rpm_usd": (2.50, 5.80),
        "sponsor_fit": 80,
        "best_formats": ["countdown_top5", "myth_vs_fact", "comparison_ab"],
        "peak_hours_tr": ["15:30", "19:30", "22:00", "00:00"],
        "peak_hours_us_tr_time": ["19:00", "22:30", "02:00"],
    },
}


def score_niche_monetization_opportunity(
    topic_title: str,
    *,
    category: str = "bilim",
    format_key: str = "belgesel_sinema",
    hybrid_visuals: bool = True,
    original_voice: bool = True,
    fact_checked: bool = True,
) -> dict[str, Any]:
    """Transparent monetization, RPM, originality-safety, and optimal posting-window advisor."""
    cat_key = (category or "bilim").strip().lower()
    if cat_key not in _NICHE_MONETIZATION_BENCHMARKS:
        if any(k in cat_key for k in ("finans", "borsa", "ekonomi", "kripto")):
            cat_key = "ekonomi"
        elif any(k in cat_key for k in ("ai", "tech", "tekno", "yazılım")):
            cat_key = "teknoloji"
        elif any(k in cat_key for k in ("tarih", "gizem", "biyografi")):
            cat_key = "tarih"
        elif any(k in cat_key for k in ("spor", "futbol")):
            cat_key = "spor"
        elif any(k in cat_key for k in ("oyun", "game")):
            cat_key = "oyun"
        else:
            cat_key = "bilim"

    bench = _NICHE_MONETIZATION_BENCHMARKS[cat_key]
    originality_score = 45
    checks: list[dict[str, Any]] = []
    if hybrid_visuals:
        originality_score += 22
        checks.append({"rule": "Karma 2D/2.5D/3D Görsel Çeşitlilik", "pass": True, "note": "Tekrarlayan içerik (Reused Content) riskini düşürür."})
    else:
        checks.append({"rule": "Karma 2D/2.5D/3D Görsel Çeşitlilik", "pass": False, "note": "Tek şablon kullanımı para kazanma onayını zorlaştırabilir."})
    if original_voice:
        originality_score += 18
        checks.append({"rule": "Özgün Anlatım & Broadcast Ses (-14 LUFS)", "pass": True, "note": "İnsan benzeri 48 kHz seslendirme + dinamik ritim aktif."})
    if fact_checked:
        originality_score += 15
        checks.append({"rule": "Kaynak Doğrulama & Ekranda Kaynak Rozeti", "pass": True, "note": "Güvenilir yayıncı sinyali ve reklamveren dostu içerik."})

    # Compute transparent dual-language upside multiplier (TR vs Global EN cross-channel)
    tr_mid = sum(bench["tr_shorts_rpm_usd"]) / 2.0
    en_mid = sum(bench["global_en_shorts_rpm_usd"]) / 2.0
    en_multiplier = round(en_mid / max(0.01, tr_mid), 1)

    return {
        "topic_title": topic_title,
        "niche_key": cat_key,
        "niche_label": bench["label"],
        "format_key": format_key,
        "monetization_safety_score": min(100, originality_score),
        "monetization_checks": checks,
        "rpm_estimates_usd_per_1k_views": {
            "tr_shorts": list(bench["tr_shorts_rpm_usd"]),
            "global_en_shorts": list(bench["global_en_shorts_rpm_usd"]),
            "tr_long_form_16x9": list(bench["tr_long_rpm_usd"]),
            "global_en_long_form_16x9": list(bench["global_en_long_rpm_usd"]),
            "global_en_upside_multiplier": en_multiplier,
            "disclaimer": "Tahmini sektör aralıklarıdır; gerçek gelir izleyici ülkesi, izlenme süresi ve reklam talebine göre değişir.",
        },
        "sponsor_fit_score": bench["sponsor_fit"],
        "recommended_formats": bench["best_formats"],
        "posting_heatmap": {
            "turkey_trt_peaks": bench["peak_hours_tr"],
            "global_us_peaks_in_trt": bench["peak_hours_us_tr_time"],
            "best_days": ["Salı", "Perşembe", "Cumartesi", "Pazar"],
        },
        "growth_strategy_tip": (
            f"{bench['label']} nişinde aynı 2D/3D projeyi hem Türkçe hem İngilizce sesle iki ayrı kanalda "
            f"yayınlamak (Multi-Cut + 16:9 özet dahil) tahmini RPM getirisini yaklaşık {en_multiplier}× artırabilir."
        ),
    }


def generate_weekly_5_video_pack(
    niche: str,
    *,
    channel_id: str = "bilim_3d",
    focus_theme: str = "",
    use_llm: bool = True,
) -> dict[str, Any]:
    """Generate a 5-day varied-format weekly viral video pack ready to enqueue into Night Factory."""
    niche_clean = (niche or "Bilim ve Teknoloji").strip()
    theme_clean = (focus_theme or niche_clean).strip()

    days_blueprint = [
        ("Pazartesi", "myth_vs_fact", "2d_motion", "20:30", "Yanılgı kırıcı yüksek yorum açılışı"),
        ("Salı", "belgesel_sinema", "3d_blender", "21:00", "2D Harita + 3D Kesit sinematik derin anlatım"),
        ("Çarşamba", "comparison_ab", "2d_motion", "20:00", "A vs B bölünmüş ekran canlı karşılaştırma"),
        ("Perşembe", "countdown_top5", "2_5d_flux", "21:15", "Top 5 → 1 artan tempo geri sayım"),
        ("Cuma", "biography_60s", "2_5d_flux", "19:45", "60 saniyede dönüm noktası + hafta sonu devam sorusu"),
    ]

    llm_items: list[dict[str, Any]] = []
    model_used = "deterministic_pack_planner"
    if use_llm:
        try:
            from services.factory.role_router import call_role_llm

            sys_p = (
                "Sen Türkiye'nin en yüksek izlenmeli YouTube Shorts ve Reels içerik stratejistisin. "
                "Verilen niş için 5 farklı güne 5 farklı viral formatta birbirinden tamamen özgün Türkçe video fikri üret. "
                "Sadece geçerli JSON döndür: {\"videos\": [{\"day\": \"Pazartesi\", \"title\": \"...\", "
                "\"hook\": \"İlk 3 saniyede durduran merak cümlesi\", \"cta_question\": \"Yorum sorusu\", \"source_hint\": \"...\"}]}"
            )
            usr_p = (
                f"Niş: {niche_clean}\nOdak Tema: {theme_clean}\n"
                "Günler ve zorunlu formatlar:\n"
                "1) Pazartesi -> Mit vs Gerçek\n"
                "2) Salı -> Sinematik Belgesel (Harita + 3D Mekanizma)\n"
                "3) Çarşamba -> A vs B Karşılaştırma\n"
                "4) Perşembe -> Top 5 Geri Sayım\n"
                "5) Cuma -> 60 Saniyede Biyografi / Dönüm Noktası\n"
                "Doğal, akıcı, tıklama tuzağı olmayan ama güçlü merak kancalı Türkçe başlıklar yaz."
            )
            r = call_role_llm("creative_script", sys_p, usr_p, max_tokens=950, temperature=0.75, json_mode=True, timeout_sec=75.0)
            if r.get("ok") and isinstance(r.get("parsed_json"), dict):
                vids = r["parsed_json"].get("videos")
                if isinstance(vids, list) and len(vids) >= 3:
                    llm_items = vids
                    model_used = str(r.get("model_used") or "local_llm")
        except Exception:
            pass

    pack: list[dict[str, Any]] = []
    fallback_templates = [
        (f"{theme_clean} Hakkında Herkesin Yanlış Bildiği 1 Kritik Gerçek", f"Çoğu kişi {theme_clean.lower()} konusunda bu eski bilgiye hâlâ inanıyor — oysa gerçek tam tersi!"),
        (f"{theme_clean} Nasıl Çalışır? 3 Boyutlu Perde Arkası", f"Yüzeyde basit görünen {theme_clean.lower()} mekanizmasının içine yakından bakınca her şey değişiyor."),
        (f"{theme_clean}: Eski Yöntem vs Yeni Nesil Farkı", f"İkisini yan yana koyduğumuzda aradaki fark sandığınızdan üç kat daha büyük."),
        (f"{theme_clean} Dünyasını Değiştiren En Büyük 5 Kırılma", f"Beşinci sırada neredeyse kimsenin fark etmediği o detay var — birincisi ise oyunu bitiriyor."),
        (f"60 Saniyede {theme_clean} Tarihini Değiştiren Dönüm Noktası", f"Tek bir gece alınan o karar olmasaydı bugün {theme_clean.lower()} bambaşka olacaktı."),
    ]

    for idx, (day_name, fmt, prim_eng, post_time, angle_desc) in enumerate(days_blueprint):
        ai_row = llm_items[idx] if idx < len(llm_items) and isinstance(llm_items[idx], dict) else {}
        fb_title, fb_hook = fallback_templates[idx]
        title = str(ai_row.get("title") or fb_title).strip()[:160]
        hook = str(ai_row.get("hook") or fb_hook).strip()[:320]
        cta = str(ai_row.get("cta_question") or "Sizce ikinci bölümde hangi detayı inceleyelim? Yorumda yazın.").strip()[:220]
        src_hint = str(ai_row.get("source_hint") or "Resmî Araştırma / Arşiv").strip()[:120]
        pack.append(
            {
                "day_index": idx + 1,
                "day": day_name,
                "recommended_time_tr": post_time,
                "format_key": fmt,
                "primary_visual_engine": prim_eng,
                "channel_id": channel_id,
                "topic_title": title,
                "selected_hook": hook,
                "cta_question": cta,
                "source_hint": src_hint,
                "angle_desc": angle_desc,
                "target_duration_sec": 42 if fmt in ("myth_vs_fact", "comparison_ab") else 50,
            }
        )

    return {
        "niche": niche_clean,
        "channel_id": channel_id,
        "model_used": model_used,
        "monetization_outlook": score_niche_monetization_opportunity(theme_clean, category=niche_clean),
        "videos": pack,
        "generated_at": datetime.now(UTC).isoformat(),
    }


def run_hook_and_thumbnail_ab_battle(
    hooks: list[str],
    *,
    topic_title: str = "",
    thumbnail_paths: list[str] | None = None,
    use_vlm: bool = True,
) -> dict[str, Any]:
    """Score candidate hooks empirically + optionally inspect thumbnail candidates with local Gemma-4 Vision (VLM)."""
    curiosity_words = ("neden", "nasıl", "gerçek", "kimse", "gizli", "imkânsız", "yanlış", "fark", "aslında", "saniye", "dakika", "?", "!")
    scored_hooks: list[dict[str, Any]] = []

    for idx, raw_h in enumerate(hooks[:10], start=1):
        h = (raw_h or "").strip()
        if not h:
            continue
        words = h.split()
        wc = len(words)
        low = h.lower()
        curiosity = min(30, sum(8 for kw in curiosity_words if kw in low))
        has_num = 18 if re.search(r"\d+", h) else 6
        pace = 28 if 7 <= wc <= 16 else (20 if 4 <= wc <= 22 else 10)
        punch = 24 if (h.endswith("?") or h.endswith("!") or ":" in h or "—" in h) else 14
        total = min(100, curiosity + has_num + pace + punch)
        notes = []
        if wc > 18:
            notes.append("İlk 3 saniye için biraz uzun — 12–15 kelimeye kısaltın.")
        if has_num < 10:
            notes.append("Somut bir sayı/ölçek eklemek durdurma gücünü artırır.")
        if curiosity < 16:
            notes.append("Daha belirgin bir merak boşluğu veya zıtlık kelimesi ekleyin.")
        scored_hooks.append(
            {
                "rank": 0,
                "index": idx,
                "hook": h,
                "score": total,
                "word_count": wc,
                "est_read_sec": round(wc / 2.6, 1),
                "breakdown": {"curiosity": curiosity, "specificity": has_num, "pace_3s": pace, "punch": punch},
                "coaching": notes or ["İlk 3 saniye kanca temposu ve merak dengesi çok güçlü."],
            }
        )

    scored_hooks.sort(key=lambda x: x["score"], reverse=True)
    for rank, item in enumerate(scored_hooks, start=1):
        item["rank"] = rank

    vlm_reviews: list[dict[str, Any]] = []
    if thumbnail_paths and use_vlm:
        from services.factory.role_router import inspect_image_with_vlm

        for tp in thumbnail_paths[:3]:
            p = Path(tp)
            if p.is_file():
                res = inspect_image_with_vlm(
                    p,
                    (
                        f"Bu YouTube Shorts / Reels kapak görselini ({topic_title}) mobil ekranda (%25 boyutta) "
                        "tıklanabilirlik, yazı kontrastı, odak noktası ve netlik açısından 100 üzerinden puanla. "
                        "Kısa Türkçe 2 cümlelik geliştirme önerisi ver."
                    ),
                )
                vlm_reviews.append({"path": p.name, **res})

    return {
        "topic_title": topic_title,
        "winner_hook": scored_hooks[0] if scored_hooks else None,
        "ranked_hooks": scored_hooks,
        "vlm_thumbnail_reviews": vlm_reviews,
    }


def _generate_hero_art_png(title: str, accent_hex: str, out_png: Path, *, seed_idx: int = 0) -> Path:
    """Create a rich, atmospheric dark-cinema hero frame for 2.5D parallax when ComfyUI isn't active."""
    w, h = 1080, 1920
    img = Image.new("RGB", (w, h), (10, 14, 22))
    dr = ImageDraw.Draw(img)
    hex_c = accent_hex.lstrip("#")
    try:
        ac = (int(hex_c[0:2], 16), int(hex_c[2:4], 16), int(hex_c[4:6], 16))
    except Exception:
        ac = (232, 168, 56)

    # Multi-layered radial studio glow + architectural perspective grid
    for y in range(0, h, 4):
        t = y / float(h)
        r = int(10 + 18 * (1 - abs(t - 0.45)))
        g = int(14 + 22 * (1 - abs(t - 0.45)))
        b = int(24 + 34 * (1 - abs(t - 0.45)))
        dr.rectangle((0, y, w, y + 4), fill=(r, g, b))

    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gdr = ImageDraw.Draw(glow)
    cx = int(w * (0.48 + 0.08 * ((seed_idx % 3) - 1)))
    cy = int(h * 0.42)
    for rad in range(440, 40, -40):
        alpha = max(6, int(65 * (1.0 - rad / 460.0)))
        gdr.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(ac[0], ac[1], ac[2], alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=38))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    dr = ImageDraw.Draw(img)

    # Crisp geometric depth rings (creates strong 2.5D foreground/background depth cues)
    for ring_r in (160, 260, 380):
        dr.ellipse((cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r), outline=ac, width=3)
    for gx in range(0, w, 90):
        dr.line((gx, int(h * 0.65), int(w * 0.5 + (gx - w * 0.5) * 2.2), h), fill=(48, 62, 84), width=2)
    for gy in range(int(h * 0.68), h, 55):
        dr.line((0, gy, w, gy), fill=(42, 56, 78), width=2)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, format="PNG")
    return out_png


def render_hybrid_factory_video(
    *,
    topic_title: str,
    work_dir: Path,
    format_key: str = "belgesel_sinema",
    category: str = "bilim",
    source_summary: str = "",
    selected_hook: str = "",
    voice_engine: str = "edge_tts",
    voice_id: str = "tr_edge_ahmet",
    subtitle_style: str = "viral_pop_amber",
    channel_id: str = "bilim_3d",
    enable_mascot: bool = False,
    enable_sfx: bool = True,
    use_llm: bool = True,
    target_duration_sec: int = 36,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Assemble a complete 1080x1920 Hybrid 2D + 2.5D + 3D Broadcast Video with Viral Captions, SFX, Voice & Source Badge."""
    cfg = settings or get_settings()
    ffmpeg = str(cfg.resolved_ffmpeg_bin)
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    from engines.animation2d.broadcast_2d import render_broadcast_2d_scene
    from engines.comfyui.hybrid_visuals import render_2_5d_parallax_clip
    from engines.editing.viral_captions import build_viral_word_ass, burn_viral_captions_and_badge
    from services.audio.sfx_engine import build_sfx_track, ensure_sfx_library
    from services.factory.asset_vault import get_channel_dna
    from services.factory.hybrid_director import (
        analyze_first_3s_retention,
        generate_hybrid_script,
        run_fact_check_shield,
    )
    from services.voice.engine import VoiceSynthesisRequest, get_voice_manager
    from services.voice.mastering import apply_broadcast_voice_chain, measure_audio_loudness

    dna = get_channel_dna(channel_id) or {}
    accent_hex = str(dna.get("accent_hex") or "#E8A838")

    # 1. Hybrid Director Script + Fact-Check Shield
    script_res = generate_hybrid_script(
        topic_title=topic_title,
        source_summary=source_summary,
        selected_hook=selected_hook,
        category=category,
        format_key=format_key,
        target_duration_sec=target_duration_sec,
        channel_dna=dna,
        use_llm=use_llm,
    )
    scenes = list(script_res.get("scenes") or [])
    fact_res = run_fact_check_shield(scenes, topic_title=topic_title, source_summary=source_summary, use_llm=False)
    source_badge = str(fact_res.get("recommended_source_badge") or "") if dna.get("source_badge_enabled", True) else ""

    # 1b. Batch-generate AI 2.5D hero stills via warm SDXL-Turbo BEFORE VoxCPM2 loads GPU VRAM
    warmed_sdxl_hero = False
    for idx, sc in enumerate(scenes, start=1):
        if str(sc.get("render_engine") or "") != "2_5d_flux":
            continue
        hero_out = work_dir / f"scene_{idx:02d}_hero.png"
        vis_p = str(sc.get("visual_prompt") or f"{topic_title}, {sc.get('on_screen_label') or ''}").strip()
        try:
            from engines.comfyui.hybrid_visuals import generate_lemonade_scene_image

            generate_lemonade_scene_image(
                vis_p,
                aspect_ratio="9:16",
                out_path=hero_out,
                steps=4,
                unload_llm_first=not warmed_sdxl_hero,
                settings=cfg,
            )
            warmed_sdxl_hero = True
        except Exception:
            _generate_hero_art_png(str(sc.get("on_screen_label") or topic_title), accent_hex, hero_out, seed_idx=idx)
    if warmed_sdxl_hero:
        try:
            import httpx
            httpx.post(f"{cfg.lemonade_base_url.rstrip('/')}/api/v1/unload", timeout=10.0)
        except Exception:
            pass

    # 2. Synthesize per-scene narration & render each scene with its assigned hybrid engine (2D / 2.5D / 3D)
    voice_mgr = get_voice_manager()
    scene_mp4s: list[Path] = []
    scene_wavs: list[Path] = []
    global_word_timings: list[dict[str, Any]] = []
    sfx_events: list[dict[str, Any]] = []
    cursor_sec = 0.0

    for idx, sc in enumerate(scenes, start=1):
        sc_text = str(sc.get("dialogue_text") or "").strip() or topic_title
        sc_emo = str(sc.get("emotion") or "merak")
        sc_wav = work_dir / f"scene_{idx:02d}_voice.wav"
        vres = voice_mgr.synthesize(
            VoiceSynthesisRequest(
                text=sc_text,
                language="tr",
                engine=voice_engine,
                voice_id=voice_id,
                emotion=sc_emo,
                broadcast_master=False,
                allow_cache=True,
                allow_fallback=True,
            ),
            output_wav=sc_wav,
        )
        sc_dur = max(2.2, round(float(vres.duration_sec) + 0.25, 2))
        scene_wavs.append(sc_wav)

        # Accumulate global word timings
        if vres.word_timings:
            for wt in vres.word_timings:
                global_word_timings.append(
                    {
                        "start": round(cursor_sec + float(wt["start"]), 3),
                        "end": round(cursor_sec + float(wt["end"]), 3),
                        "text": str(wt["text"]).strip(),
                    }
                )
        else:
            toks = sc_text.split()
            step = max(0.12, float(vres.duration_sec) / max(1, len(toks)))
            for wi, tok in enumerate(toks):
                global_word_timings.append(
                    {
                        "start": round(cursor_sec + wi * step, 3),
                        "end": round(cursor_sec + (wi + 1) * step, 3),
                        "text": tok,
                    }
                )

        # Schedule automatic SFX on hook/cut/stat
        sfx_cue = str(sc.get("sfx_cue") or ("impact" if idx == 1 else ("paper_flip" if sc.get("template_2d") == "doc_highlight" else "whoosh")))
        sfx_events.append({"sfx": sfx_cue, "at_sec": round(cursor_sec + (0.05 if idx == 1 else 0.0), 3), "gain_db": -11.0 if idx == 1 else -13.5})

        # Render scene visual via assigned hybrid engine
        sc_mp4 = work_dir / f"scene_{idx:02d}_visual.mp4"
        rend_eng = str(sc.get("render_engine") or "2d_motion")
        tmpl_2d = str(sc.get("template_2d") or "news_brief")
        if rend_eng == "2_5d_flux":
            hero_png = work_dir / f"scene_{idx:02d}_hero.png"
            if not hero_png.is_file():
                hero_png = _generate_hero_art_png(str(sc.get("on_screen_label") or topic_title), accent_hex, hero_png, seed_idx=idx)
            render_2_5d_parallax_clip(hero_png, sc_mp4, duration_sec=sc_dur, fps=30, motion="dolly_zoom", aspect_ratio="9:16")
        else:
            render_broadcast_2d_scene(
                {
                    "template": tmpl_2d,
                    "title": str(sc.get("on_screen_label") or topic_title)[:72],
                    "subtitle": sc_text[:110],
                    "accent_hex": accent_hex,
                    "source_badge": source_badge,
                    "visual_data": sc.get("visual_data") or {},
                },
                sc_mp4,
                duration_sec=sc_dur,
                fps=30,
                aspect_ratio="9:16",
                brand_kit={"accent_hex": accent_hex},
                mascot_audio_wav=sc_wav if enable_mascot else None,
                preset="veryfast",
            )
        scene_mp4s.append(sc_mp4)
        cursor_sec += sc_dur

    total_dur = round(cursor_sec, 2)

    # 3. Concatenate visuals + concatenate voice audio (padded to exact per-scene durations)
    concat_list = work_dir / "concat_video.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in scene_mp4s), encoding="utf-8")
    raw_video = work_dir / "stitched_video.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(raw_video)],
        check=True,
    )

    # Stitch padded voice WAVs in Python for frame-accurate sync with each scene clip
    import numpy as np
    import soundfile as sf

    sr_out = 48000
    voice_chunks: list[np.ndarray] = []
    for idx, (sc_wav, sc_mp4) in enumerate(zip(scene_wavs, scene_mp4s)):
        arr, sr = sf.read(str(sc_wav), dtype="float32")
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if sr != sr_out:
            from scipy.signal import resample_poly
            import math
            g = math.gcd(sr_out, sr)
            arr = resample_poly(arr, sr_out // g, sr // g).astype(np.float32)
        pad_tail = np.zeros(int(0.25 * sr_out), dtype=np.float32)
        voice_chunks.extend([arr, pad_tail])
    full_voice = np.concatenate(voice_chunks) if voice_chunks else np.zeros(sr_out, dtype=np.float32)
    voice_master_wav = work_dir / "voice_master_48k.wav"
    sf.write(str(voice_master_wav), full_voice, sr_out, subtype="PCM_16")
    apply_broadcast_voice_chain(voice_master_wav, voice_master_wav, preset="broadcast_doc", sample_rate=sr_out, settings=cfg)

    # 4. Build SFX stem & mix cleanly with voice (-14 LUFS / -1.5 dBTP)
    final_audio_wav = work_dir / "audio_mix_48k.wav"
    sfx_wav: Path | None = None
    if enable_sfx and sfx_events:
        ensure_sfx_library()
        sfx_wav = work_dir / "sfx_stem_48k.wav"
        build_sfx_track(sfx_events, total_dur + 0.5, sfx_wav)
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(voice_master_wav), "-i", str(sfx_wav),
                "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14.0:TP=-1.5:LRA=9:linear=true[out]",
                "-map", "[out]", "-ar", "48000", "-c:a", "pcm_s16le", str(final_audio_wav),
            ],
            check=True,
        )
    else:
        final_audio_wav = voice_master_wav

    # 5. Mux audio + burn word-by-word animated viral subtitles + Fact-Check source badge
    muxed_mp4 = work_dir / "muxed_no_subs.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(raw_video), "-i", str(final_audio_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
            str(muxed_mp4),
        ],
        check=True,
    )

    ass_path = work_dir / "viral_captions.ass"
    build_viral_word_ass(global_word_timings, ass_path, style=subtitle_style, play_res=(1080, 1920), source_badge="")
    master_mp4 = work_dir / "hybrid_master_1080x1920.mp4"
    burn_viral_captions_and_badge(
        muxed_mp4,
        master_mp4,
        ass_path=ass_path,
        style=subtitle_style,
        source_badge=source_badge,
        play_res=(1080, 1920),
        ffmpeg_bin=cfg.resolved_ffmpeg_bin,
        crf=21,
        preset="fast",
    )

    loudness = measure_audio_loudness(master_mp4, settings=cfg)
    retention = analyze_first_3s_retention(scenes)

    return {
        "ok": True,
        "topic_title": topic_title,
        "format_key": format_key,
        "master_mp4": str(master_mp4),
        "master_sha256": sha256_file(master_mp4),
        "duration_sec": total_dur,
        "scene_count": len(scenes),
        "scene_clips": [str(p) for p in scene_mp4s],
        "voice_wav": str(voice_master_wav),
        "sfx_wav": str(sfx_wav) if sfx_wav else None,
        "ass_path": str(ass_path),
        "source_badge": source_badge,
        "loudness": loudness,
        "retention": retention,
        "fact_check": fact_res,
        "script_model": script_res.get("model_used"),
    }
