"""Hybrid 2D/2.5D/3D Director, Viral Format Blueprints, Fact-Check Shield & First-3s Retention Coach.

Viral Factory AI Studio 4.1 — Turkish-first autonomous editorial production director:
- 6 Viral Format Blueprints (`belgesel_sinema`, `comparison_ab`, `countdown_top5`,
  `myth_vs_fact`, `biography_60s`, `news_brief`).
- 7 Broadcast 2D Motion Graphics templates with structured `visual_data` schemas.
- Multi-AI Specialist routing via `services.factory.role_router` (`creative_script`,
  `director_json`, `fact_check`) with deterministic Turkish fallback when offline.
- Fact-Check Shield: extracts numeric/factual claims, cross-checks against `source_summary`,
  flags risky exaggerations in Turkish, and synthesizes clean `recommended_source_badge`.
- First-3s Retention Coach: scores word density, hook strength, visual energy, SFX presence,
  and real OpenCV frame-to-frame motion + FFmpeg audio RMS when a video file is provided.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from services.factory.role_router import call_role_llm, get_role_routing_status
from vf_core.config import get_settings
from vf_core.security import sanitize_untrusted_text

VALID_RENDER_ENGINES: tuple[str, ...] = ("2d_motion", "2_5d_flux", "3d_blender", "ai_video")

BROADCAST_2D_TEMPLATES: dict[str, dict[str, Any]] = {
    "map_route_callout": {
        "label_tr": "Harita & Konum İşaretleyici",
        "description_tr": "Coğrafi konum, rota çizgisi ve koordinat etiketli belgesel harita sahnesi.",
        "visual_data_keys": ["location", "region", "coordinates", "pin_label", "route_from", "route_to"],
    },
    "document_quote_highlight": {
        "label_tr": "Belge Alıntı & Sarı Vurgu",
        "description_tr": "Resmî rapor, makale veya arşiv belgesinden vurgulu alıntı kartı.",
        "visual_data_keys": ["doc_title", "quote", "highlight_phrase", "date", "source_label"],
    },
    "split_screen_ab": {
        "label_tr": "A vs B Bölünmüş Ekran Düellosu",
        "description_tr": "İki rakip kavram, ürün veya olguyu canlı metriklerle yan yana karşılaştırır.",
        "visual_data_keys": ["left_label", "right_label", "metric_name", "left_value", "right_value", "winner"],
    },
    "myth_vs_fact_card": {
        "label_tr": "Mit vs Gerçek Çürütme Kartı",
        "description_tr": "Yaygın yanılgıyı kırmızı çarpı ile kırıp bilimsel gerçeği yeşil onayla sunar.",
        "visual_data_keys": ["myth_text", "fact_text", "verdict_badge", "evidence_note"],
    },
    "timeline_milestone": {
        "label_tr": "Kronolojik Zaman Çizelgesi",
        "description_tr": "Yıl işaretçileri ve dönüm noktası grafiğiyle tarihsel/biyografik ilerleyiş.",
        "visual_data_keys": ["year", "milestone_title", "previous_year", "next_year", "progress_pct"],
    },
    "countdown_rank_card": {
        "label_tr": "Geri Sayım & Sıralama Kartı",
        "description_tr": "5'ten 1'e yükselen tempolu sıralama numarası ve temel istatistik bandı.",
        "visual_data_keys": ["rank_number", "total_ranks", "item_title", "key_stat", "kicker"],
    },
    "news_source_stat_bar": {
        "label_tr": "Haber Özeti & Kaynak Veri Bandı",
        "description_tr": "Son dakika başlığı, doğrulama kaynak rozeti ve büyük sayısal metrik bandı.",
        "visual_data_keys": ["headline", "stat_value", "stat_unit", "source_badge", "breaking_tag"],
    },
}

ASSET_3D_KEYS: tuple[str, ...] = (
    "earth_globe",
    "ocean_submersible",
    "solar_eclipse_orrery",
    "server_rack_ai",
    "dna_helix",
    "finance_gold_bars",
    "stadium_arena",
    "rocket_launch",
    "ancient_artifact",
    "radio_console",
    "microscope_lab",
    "city_skyline",
)

CAMERA_MOTIONS: tuple[str, ...] = (
    "dolly_in",
    "orbit_hero",
    "macro_push",
    "crane_reveal",
    "dolly_zoom",
    "pan_drift",
)

VIRAL_FORMAT_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "belgesel_sinema": {
        "key": "belgesel_sinema",
        "label_tr": "Belgesel Sinema (Hibrit 2.5D / 2D / 3D)",
        "description_tr": "2.5D sinematik kanca → 2D harita/belge kanıtı → 3D mekanizma → 2D doğrulama → dramatik kapanış.",
        "scene_count": 5,
        "recommended_duration_sec": 45,
        "beats": [
            {
                "role": "hook",
                "render_engine": "2_5d_flux",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "dolly_zoom",
                "emotion": "gizem",
                "sfx_cue": "sub_impact",
                "weight": 0.16,
            },
            {
                "role": "context_map_doc",
                "render_engine": "2d_motion",
                "template_2d": "map_route_callout",
                "camera_motion": "pan_drift",
                "emotion": "merak",
                "sfx_cue": "whoosh_fast",
                "weight": 0.20,
            },
            {
                "role": "mechanism_3d",
                "render_engine": "3d_blender",
                "template_2d": "document_quote_highlight",
                "camera_motion": "orbit_hero",
                "emotion": "hayranlik",
                "sfx_cue": "reveal_chime_dark",
                "weight": 0.24,
            },
            {
                "role": "evidence_2d",
                "render_engine": "2d_motion",
                "template_2d": "document_quote_highlight",
                "camera_motion": "macro_push",
                "emotion": "enerjik_belgesel",
                "sfx_cue": "dual_signal_lock",
                "weight": 0.22,
            },
            {
                "role": "dramatic_closing",
                "render_engine": "2_5d_flux",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "crane_reveal",
                "emotion": "sicak_samimi",
                "sfx_cue": "outro_lock_chord",
                "weight": 0.18,
            },
        ],
    },
    "comparison_ab": {
        "key": "comparison_ab",
        "label_tr": "A vs B Bölünmüş Ekran Düellosu",
        "description_tr": "İki kavramı, teknolojiyi veya dönemi keskin metriklerle kafa kafaya kıyaslar.",
        "scene_count": 5,
        "recommended_duration_sec": 42,
        "beats": [
            {
                "role": "duel_hook",
                "render_engine": "2d_motion",
                "template_2d": "split_screen_ab",
                "camera_motion": "dolly_zoom",
                "emotion": "enerjik_belgesel",
                "sfx_cue": "sub_impact",
                "weight": 0.17,
            },
            {
                "role": "round_1_speed_cost",
                "render_engine": "2d_motion",
                "template_2d": "split_screen_ab",
                "camera_motion": "pan_drift",
                "emotion": "merak",
                "sfx_cue": "whoosh_fast",
                "weight": 0.21,
            },
            {
                "role": "round_2_3d_deep_dive",
                "render_engine": "3d_blender",
                "template_2d": "split_screen_ab",
                "camera_motion": "orbit_hero",
                "emotion": "hayranlik",
                "sfx_cue": "dual_signal_lock",
                "weight": 0.22,
            },
            {
                "role": "round_3_hidden_edge",
                "render_engine": "2_5d_flux",
                "template_2d": "document_quote_highlight",
                "camera_motion": "macro_push",
                "emotion": "gerilim",
                "sfx_cue": "reveal_chime_dark",
                "weight": 0.21,
            },
            {
                "role": "verdict_cta",
                "render_engine": "2d_motion",
                "template_2d": "split_screen_ab",
                "camera_motion": "crane_reveal",
                "emotion": "sicak_samimi",
                "sfx_cue": "outro_lock_chord",
                "weight": 0.19,
            },
        ],
    },
    "countdown_top5": {
        "key": "countdown_top5",
        "label_tr": "Top 5 → 1 Yükselen Geri Sayım",
        "description_tr": "Beşinci sıradan zirveye doğru tempoyu ve şaşırtıcılığı artıran liste akışı.",
        "scene_count": 6,
        "recommended_duration_sec": 48,
        "beats": [
            {
                "role": "countdown_hook",
                "render_engine": "2_5d_flux",
                "template_2d": "countdown_rank_card",
                "camera_motion": "dolly_zoom",
                "emotion": "heyecanli",
                "sfx_cue": "sub_impact",
                "weight": 0.13,
            },
            {
                "role": "rank_5",
                "render_engine": "2d_motion",
                "template_2d": "countdown_rank_card",
                "camera_motion": "pan_drift",
                "emotion": "merak",
                "sfx_cue": "whoosh_fast",
                "weight": 0.16,
            },
            {
                "role": "rank_4_3",
                "render_engine": "3d_blender",
                "template_2d": "countdown_rank_card",
                "camera_motion": "orbit_hero",
                "emotion": "enerjik_belgesel",
                "sfx_cue": "clock_tick_heavy",
                "weight": 0.18,
            },
            {
                "role": "rank_2",
                "render_engine": "2_5d_flux",
                "template_2d": "countdown_rank_card",
                "camera_motion": "macro_push",
                "emotion": "gerilim",
                "sfx_cue": "tension_riser",
                "weight": 0.18,
            },
            {
                "role": "rank_1_reveal",
                "render_engine": "3d_blender",
                "template_2d": "countdown_rank_card",
                "camera_motion": "crane_reveal",
                "emotion": "hayranlik",
                "sfx_cue": "dual_signal_lock",
                "weight": 0.20,
            },
            {
                "role": "outro_poll",
                "render_engine": "2d_motion",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "dolly_in",
                "emotion": "sicak_samimi",
                "sfx_cue": "outro_lock_chord",
                "weight": 0.15,
            },
        ],
    },
    "myth_vs_fact": {
        "key": "myth_vs_fact",
        "label_tr": "Mit vs Gerçek Hızlı Doğrulama",
        "description_tr": "Doğru sanılan popüler mitleri kanıtlı verilerle hızlıca çürüten yüksek merak formatı.",
        "scene_count": 5,
        "recommended_duration_sec": 40,
        "beats": [
            {
                "role": "myth_hook",
                "render_engine": "2d_motion",
                "template_2d": "myth_vs_fact_card",
                "camera_motion": "dolly_zoom",
                "emotion": "gizem",
                "sfx_cue": "sub_impact",
                "weight": 0.17,
            },
            {
                "role": "myth_debunk_1",
                "render_engine": "2d_motion",
                "template_2d": "myth_vs_fact_card",
                "camera_motion": "pan_drift",
                "emotion": "enerjik_belgesel",
                "sfx_cue": "whoosh_fast",
                "weight": 0.21,
            },
            {
                "role": "science_3d_proof",
                "render_engine": "3d_blender",
                "template_2d": "document_quote_highlight",
                "camera_motion": "macro_push",
                "emotion": "hayranlik",
                "sfx_cue": "reveal_chime_dark",
                "weight": 0.23,
            },
            {
                "role": "myth_debunk_2",
                "render_engine": "2_5d_flux",
                "template_2d": "myth_vs_fact_card",
                "camera_motion": "dolly_in",
                "emotion": "bilgilendirici_sicak",
                "sfx_cue": "dual_signal_lock",
                "weight": 0.21,
            },
            {
                "role": "fact_takeaway",
                "render_engine": "2d_motion",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "crane_reveal",
                "emotion": "sicak_samimi",
                "sfx_cue": "outro_lock_chord",
                "weight": 0.18,
            },
        ],
    },
    "biography_60s": {
        "key": "biography_60s",
        "label_tr": "60 Saniyede Biyografi (Zaman Çizelgesi + Dönüm Noktası)",
        "description_tr": "Başlangıç, büyük kırılma anı, kanıtlanan miras ve iz bırakan finalle portre anlatımı.",
        "scene_count": 6,
        "recommended_duration_sec": 55,
        "beats": [
            {
                "role": "portrait_hook",
                "render_engine": "2_5d_flux",
                "template_2d": "timeline_milestone",
                "camera_motion": "dolly_in",
                "emotion": "merak",
                "sfx_cue": "sub_impact",
                "weight": 0.15,
            },
            {
                "role": "early_roots",
                "render_engine": "2d_motion",
                "template_2d": "timeline_milestone",
                "camera_motion": "pan_drift",
                "emotion": "bilgilendirici_sicak",
                "sfx_cue": "clock_tick_heavy",
                "weight": 0.16,
            },
            {
                "role": "turning_point",
                "render_engine": "2_5d_flux",
                "template_2d": "document_quote_highlight",
                "camera_motion": "dolly_zoom",
                "emotion": "gerilim",
                "sfx_cue": "tension_riser",
                "weight": 0.19,
            },
            {
                "role": "masterpiece_3d",
                "render_engine": "3d_blender",
                "template_2d": "timeline_milestone",
                "camera_motion": "orbit_hero",
                "emotion": "hayranlik",
                "sfx_cue": "reveal_chime_dark",
                "weight": 0.18,
            },
            {
                "role": "legacy_impact",
                "render_engine": "2d_motion",
                "template_2d": "document_quote_highlight",
                "camera_motion": "macro_push",
                "emotion": "enerjik_belgesel",
                "sfx_cue": "dual_signal_lock",
                "weight": 0.17,
            },
            {
                "role": "reflection_cta",
                "render_engine": "2_5d_flux",
                "template_2d": "timeline_milestone",
                "camera_motion": "crane_reveal",
                "emotion": "sicak_samimi",
                "sfx_cue": "outro_lock_chord",
                "weight": 0.15,
            },
        ],
    },
    "news_brief": {
        "key": "news_brief",
        "label_tr": "Hızlı Haber Özeti (Kaynak Rozetli)",
        "description_tr": "İlk 3 saniyede net başlık, kaynak rozetli kritik veri, konum/harita ve hızlı etki analizi.",
        "scene_count": 5,
        "recommended_duration_sec": 38,
        "beats": [
            {
                "role": "breaking_headline",
                "render_engine": "2d_motion",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "dolly_zoom",
                "emotion": "enerjik_belgesel",
                "sfx_cue": "sub_impact",
                "weight": 0.17,
            },
            {
                "role": "where_and_what",
                "render_engine": "2d_motion",
                "template_2d": "map_route_callout",
                "camera_motion": "pan_drift",
                "emotion": "bilgilendirici_sicak",
                "sfx_cue": "whoosh_fast",
                "weight": 0.21,
            },
            {
                "role": "official_record",
                "render_engine": "2d_motion",
                "template_2d": "document_quote_highlight",
                "camera_motion": "macro_push",
                "emotion": "merak",
                "sfx_cue": "dual_signal_lock",
                "weight": 0.21,
            },
            {
                "role": "visual_context_3d",
                "render_engine": "3d_blender",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "orbit_hero",
                "emotion": "hayranlik",
                "sfx_cue": "reveal_chime_dark",
                "weight": 0.22,
            },
            {
                "role": "next_watch_cta",
                "render_engine": "2_5d_flux",
                "template_2d": "news_source_stat_bar",
                "camera_motion": "crane_reveal",
                "emotion": "sicak_samimi",
                "sfx_cue": "outro_lock_chord",
                "weight": 0.19,
            },
        ],
    },
}


def select_3d_asset_for_topic(topic_title: str, *, category: str = "", source_summary: str = "") -> str:
    """Choose the best matching modular 3D asset key without ever leaking ocean assets off-topic."""
    blob = f"{topic_title} {category} {source_summary}".lower()

    # Ocean submersible strictly restricted to genuine ocean/marine topics
    if any(k in blob for k in ("mariana", "okyanus", "derin deniz", "batiskaf", "denizaltı", "sualtı", "hidrotermal", "pasifik çukuru")):
        return "ocean_submersible"
    if any(k in blob for k in ("tutulma", "eclipse", "güneş", "ay yörünge", "gezegen", "korona", "astronomi")):
        return "solar_eclipse_orrery"
    if any(k in blob for k in ("roket", "spacex", "fırlatma", "nasa", "mars", "uydu", "uzay aracı", "yörünge")):
        return "rocket_launch"
    if any(k in blob for k in ("yapay zeka", "yapay zekâ", "gpu", "çip", "sunucu", "veri merkezi", "llm", "algoritma", "yazılım", "kod", "nvidia")):
        return "server_rack_ai"
    if any(k in blob for k in ("dna", "genetik", "crispr", "genom", "evrim", "hücre", "biyoloji")):
        return "dna_helix"
    if any(k in blob for k in ("mikroskop", "virüs", "bakteri", "laboratuvar", "ilaç", "tıp", "aşı", "klinik")):
        return "microscope_lab"
    if any(k in blob for k in ("altın", "ekonomi", "borsa", "enflasyon", "merkez bankası", "finans", "dolar", "kripto", "yatırım", "faiz")):
        return "finance_gold_bars"
    if any(k in blob for k in ("futbol", "stadyum", "şampiyon", "olimpiyat", "basketbol", "maç", "spor", "turnuva", "lig")):
        return "stadium_arena"
    if any(k in blob for k in ("antik", "arkeoloji", "roma", "osmanlı", "mısır", "göbeklitepe", "tarih", "imparatorluk", "müze", "kalıntı")):
        return "ancient_artifact"
    if any(k in blob for k in ("radyo", "frekans", "sinyal", "yayın", "kayıp ses", "mors", "podcast", "iletişim", "sinema", "oyuncu", "film")):
        return "radio_console"
    if any(k in blob for k in ("şehir", "istanbul", "mimari", "gökdelen", "metropol", "deprem", "ulaşım", "köprü", "kentsel")):
        return "city_skyline"
    return "earth_globe"


def _clean_turkish_sentence(text: str, fallback: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) < 10:
        return fallback
    if s[-1] not in ".!?":
        s += "."
    return s


def _infer_source_badge(topic_title: str, source_summary: str, category: str = "") -> str:
    blob = f"{topic_title} {source_summary} {category}".lower()
    explicit_orgs = (
        ("nasa", "Kaynak: NASA / Uzay Gözlem Raporu"),
        ("esa", "Kaynak: ESA / Resmî Görev Kaydı"),
        ("noaa", "Kaynak: NOAA / Okyanus Araştırma Verisi"),
        ("who", "Kaynak: DSÖ (WHO) / Küresel Sağlık Raporu"),
        ("dsö", "Kaynak: DSÖ / Resmî Sağlık Raporu"),
        ("tüik", "Kaynak: TÜİK / Resmî İstatistik"),
        ("merkez bankası", "Kaynak: Merkez Bankası / Resmî Bülten"),
        ("nature", "Kaynak: Nature / Hakemli Bilimsel Yayın"),
        ("science", "Kaynak: Science / Hakemli Araştırma"),
        ("unesco", "Kaynak: UNESCO / Kültürel Miras Kaydı"),
        ("reuters", "Kaynak: Reuters / Doğrulanmış Ajans"),
        ("anadolu ajansı", "Kaynak: AA / Resmî Haber Kaydı"),
        ("imf", "Kaynak: IMF / Ekonomik Görünüm Raporu"),
        ("cern", "Kaynak: CERN / Deneysel Fizik Raporu"),
        ("mit", "Kaynak: MIT / Araştırma Yayını"),
    )
    for kw, badge in explicit_orgs:
        if kw in blob:
            return badge

    if source_summary and len(source_summary.strip()) >= 20:
        if any(k in blob for k in ("tarih", "arşiv", "yüzyıl", "biyografi")):
            return "Kaynak: Tarih Arşivi & Kayıtlı Kronoloji"
        if any(k in blob for k in ("bilim", "deney", "araştırma", "uzay", "fizik", "dna")):
            return "Kaynak: Bilimsel Literatür & Resmî Veri"
        if any(k in blob for k in ("ekonomi", "piyasa", "finans", "altın")):
            return "Kaynak: Piyasa Verisi & Resmî Rapor"
        return "Kaynak: Derlenmiş Resmî Kaynak Özeti"
    return "Kaynak: Editoryal Araştırma (Doğrulama Önerilir)"


def _split_summary_facts(source_summary: str, topic_title: str) -> list[str]:
    clean = re.sub(r"\s+", " ", (source_summary or "").strip())
    if not clean:
        return [
            f"{topic_title} konusunda öne çıkan temel mekanizma, ilk bakışta görünmeyen verilerin birleşimiyle anlaşılıyor.",
            f"Güncel kayıtlar {topic_title} etkisinin yalnızca kısa vadede değil uzun vadeli dengelerde de belirleyici olduğunu gösteriyor.",
        ]
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", clean) if len(p.strip()) >= 14]
    if not parts:
        return [clean]
    return parts


def _build_visual_data_for_template(
    template_2d: str,
    *,
    topic_title: str,
    scene_index: int,
    scene_count: int,
    dialogue: str,
    source_badge: str,
    on_screen_label: str,
) -> dict[str, Any]:
    short_title = topic_title.split(":")[0].strip()[:44] or "Gündem Analizi"
    if template_2d == "map_route_callout":
        return {
            "location": short_title,
            "region": "Küresel Odak Noktası",
            "coordinates": "41.0°N, 28.9°E",
            "pin_label": on_screen_label[:28],
            "route_from": "Başlangıç Noktası",
            "route_to": short_title[:24],
        }
    if template_2d == "document_quote_highlight":
        snippet = dialogue[:115].rstrip(" ,;:") + ("…" if len(dialogue) > 115 else "")
        words = [w for w in snippet.split() if len(w) > 4]
        highlight = " ".join(words[:3]) if words else short_title[:24]
        return {
            "doc_title": f"{short_title} · Kayıt Özeti",
            "quote": snippet,
            "highlight_phrase": highlight,
            "date": "Güncel Kayıt",
            "source_label": source_badge,
        }
    if template_2d == "split_screen_ab":
        if " vs " in topic_title.lower() or " ve " in topic_title.lower():
            parts = re.split(r"\s+(?:vs\.?|ve|karşı)\s+", topic_title, maxsplit=1, flags=re.IGNORECASE)
            left_l = parts[0].strip()[:24]
            right_l = parts[1].strip()[:24] if len(parts) > 1 else "Alternatif Yaklaşım"
        else:
            left_l = f"{short_title[:16]} · Klasik"
            right_l = f"{short_title[:16]} · Yeni Nesil"
        return {
            "left_label": left_l,
            "right_label": right_l,
            "metric_name": on_screen_label[:24] or "Performans Karşılaştırması",
            "left_value": "Standart",
            "right_value": "Yüksek Etki",
            "winner": "right" if scene_index >= 3 else "tie",
        }
    if template_2d == "myth_vs_fact_card":
        return {
            "myth_text": f"Yaygın sanı: {short_title} tek bir nedene dayanır.",
            "fact_text": dialogue[:110],
            "verdict_badge": "GERÇEK VERİ" if scene_index >= 2 else "MİT KONTROLÜ",
            "evidence_note": source_badge,
        }
    if template_2d == "timeline_milestone":
        pct = min(100, max(12, int(round((scene_index / max(1, scene_count)) * 100))))
        return {
            "year": f"Dönem {scene_index}",
            "milestone_title": on_screen_label[:34],
            "previous_year": f"Aşama {max(1, scene_index - 1)}",
            "next_year": f"Aşama {min(scene_count, scene_index + 1)}",
            "progress_pct": pct,
        }
    if template_2d == "countdown_rank_card":
        rank_num = max(1, 6 - scene_index)
        return {
            "rank_number": rank_num,
            "total_ranks": 5,
            "item_title": on_screen_label[:34],
            "key_stat": f"#{rank_num} / 5",
            "kicker": "ZİRVEYE DOĞRU" if rank_num == 1 else f"SIRA #{rank_num}",
        }
    # news_source_stat_bar
    nums = re.findall(r"\b\d+(?:[.,]\d+)?%?", dialogue)
    stat_val = nums[0] if nums else f"0{scene_index}"
    return {
        "headline": on_screen_label[:48],
        "stat_value": stat_val,
        "stat_unit": "KRİTİK VERİ",
        "source_badge": source_badge,
        "breaking_tag": "ÖNE ÇIKAN" if scene_index == 1 else "ANALİZ",
    }


def _allocate_scene_durations(beats: list[dict[str, Any]], target_duration_sec: int) -> list[float]:
    total = float(max(20, min(90, int(target_duration_sec))))
    w_sum = sum(float(b.get("weight", 1.0)) for b in beats) or 1.0
    durations = [round(max(3.5, total * (float(b.get("weight", 1.0)) / w_sum)), 1) for b in beats]
    # Keep total tightly aligned with target
    diff = round(total - sum(durations), 1)
    if durations:
        durations[-1] = round(max(3.5, durations[-1] + diff), 1)
    return durations


def _build_deterministic_turkish_scenes(
    *,
    topic_title: str,
    source_summary: str,
    selected_hook: str,
    category: str,
    format_key: str,
    target_duration_sec: int,
    channel_dna: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    blueprint = VIRAL_FORMAT_BLUEPRINTS.get(format_key, VIRAL_FORMAT_BLUEPRINTS["belgesel_sinema"])
    beats = blueprint["beats"]
    durations = _allocate_scene_durations(beats, target_duration_sec)
    asset_3d = select_3d_asset_for_topic(topic_title, category=category, source_summary=source_summary)
    source_badge = _infer_source_badge(topic_title, source_summary, category)
    facts = _split_summary_facts(source_summary, topic_title)
    fact_1 = _clean_turkish_sentence(facts[0], f"{topic_title} arkasındaki temel mekanizma gözlemlenebilir verilerle ortaya çıkıyor.")
    fact_2 = _clean_turkish_sentence(
        facts[1] if len(facts) > 1 else "",
        f"Uzman analizlerine göre {topic_title} yalnızca bugünü değil önümüzdeki yılların standartlarını da şekillendiriyor.",
    )
    short_topic = topic_title.split(":")[0].strip()[:48] or topic_title[:48]
    cta_custom = (channel_dna or {}).get("cta_line") or ""

    if format_key == "comparison_ab":
        dialogues = [
            _clean_turkish_sentence(
                selected_hook,
                f"{short_topic} karşılaştırmasında herkes ilk seçeneğe güveniyor; peki gerçek veriler hangisini öne çıkarıyor?",
            ),
            f"İlk rauntta hız ve verimlilik öne çıkıyor. {fact_1}",
            f"Derin teknik yapıyı üç boyutlu incelediğimizde farkın yalnızca dış görünüşte değil çekirdek mimaride büyüdüğünü görüyoruz.",
            f"Ancak çoğu kişinin gözden kaçırdığı kritik eşik burada başlıyor. {fact_2}",
            cta_custom or f"Karar anı geldi: {short_topic} düellosunda senin tercihin hangisi? Yorumlarda tarafını yaz!",
        ]
        labels = ["A VS B DÜELLOSU", "1. RAUNT · TEMEL VERİ", "3B DERİN KIYAS", "GİZLİ AVANTAJ", "SENİN SEÇİMİN?"]
    elif format_key == "countdown_top5":
        dialogues = [
            _clean_turkish_sentence(
                selected_hook,
                f"{short_topic} hakkında bilinmesi gereken beş çarpıcı gerçek; özellikle birinci sıradaki detay bakışını değiştirecek!",
            ),
            f"Beş numara ile başlıyoruz: çoğu kişi başlangıç noktasını küçümsese de ilk kıvılcım tam burada atılıyor.",
            f"Dört ve üçüncü sırada sistemin çalışma prensibi var. {fact_1}",
            f"İki numarada dengeleri altüst eden dönüm noktası karşımıza çıkıyor. {fact_2}",
            f"Ve bir numara: {short_topic} konusunda tüm tabloyu birleştiren asıl büyük etki artık durdurulamaz bir ölçeğe ulaştı.",
            cta_custom or f"Bu listede seni en çok şaşırtan madde hangisi oldu? Numaranı yorumlara bırak!",
        ]
        labels = ["TOP 5 GERİ SAYIM", "SIRA #5 · BAŞLANGIÇ", "SIRA #4–#3 · MEKANİZMA", "SIRA #2 · KIRILMA", "SIRA #1 · ZİRVE", "HANGİSİ ŞAŞIRTTI?"]
    elif format_key == "myth_vs_fact":
        dialogues = [
            _clean_turkish_sentence(
                selected_hook,
                f"{short_topic} hakkında yıllardır doğru sandığımız en yaygın bilgi aslında büyük bir yanılgı olabilir mi?",
            ),
            f"Birinci miti hemen kıralım: yüzeysel başlıklar basit bir özet sunuyor ama gerçek kayıtlar çok daha farklı bir tablo çiziyor.",
            f"Verilerin ve mekanizmanın içine indiğimizde asıl sebep netleşiyor. {fact_1}",
            f"İkinci büyük yanılgı ise sonucun etkisini hafife almak. {fact_2}",
            cta_custom or f"Bu gerçeklerden hangisi seni en çok şaşırttı? Doğrulamamızı istediğin başka bir mit varsa yorumlarda yaz!",
        ]
        labels = ["MİT Mİ GERÇEK Mİ?", "MİT #1 ÇÜRÜTÜLDÜ", "BİLİMSEL KANIT", "MİT #2 · GERÇEK VERİ", "SIRADAKİ MİT NE?"]
    elif format_key == "biography_60s":
        dialogues = [
            _clean_turkish_sentence(
                selected_hook,
                f"{short_topic} hikâyesi tek bir kararla nasıl yön değiştirdi ve adını kalıcı biçimde tarihe yazdırdı?",
            ),
            f"Başlangıç yıllarında elindeki imkânlar son derece sınırlıydı; fakat disiplinli gözlem yeteneği onu erken yaşta farklılaştırdı.",
            f"Asıl dönüm noktası herkesin tereddüt ettiği kritik eşikte geldi. {fact_1}",
            f"Bu cesur adım onu sıradan bir isim olmaktan çıkarıp kendi alanında referans kabul edilen bir ustalığa taşıdı.",
            f"Geride bıraktığı etki bugünün ölçütlerini hâlâ belirliyor. {fact_2}",
            cta_custom or f"Sence {short_topic} yolculuğundaki en belirleyici an hangisiydi? Düşünceni yorumda paylaş!",
        ]
        labels = ["60 SANİYEDE PORTRE", "BAŞLANGIÇ YILLARI", "BÜYÜK DÖNÜM NOKTASI", "USTALIK ZİRVESİ", "KALICI MİRAS", "SENİN YORUMUN NE?"]
    elif format_key == "news_brief":
        dialogues = [
            _clean_turkish_sentence(
                selected_hook,
                f"Gündemin sıcak başlığı {short_topic}: perde arkasındaki üç kritik detayı otuz beş saniyede netleştiriyoruz!",
            ),
            f"Olayın merkezinde ne var? {fact_1}",
            f"Resmî kayıtlar ve doğrulanan veriler, bu gelişmenin beklenenden daha geniş bir alana yayıldığını ortaya koyuyor.",
            f"Peki günlük hayata ve sektöre doğrudan yansıması ne olacak? {fact_2}",
            cta_custom or f"Sence {short_topic} gelişmesi önümüzdeki aylarda dengeleri nasıl değiştirir? Yorumlarda tartışalım!",
        ]
        labels = ["HIZLI HABER ÖZETİ", "KONUM & KAPSAM", "RESMÎ KAYIT", "3B ETKİ ANALİZİ", "GÖRÜŞÜNÜ PAYLAŞ"]
    else:  # belgesel_sinema
        dialogues = [
            _clean_turkish_sentence(
                selected_hook,
                f"{short_topic} ilk bakışta sıradan görünür; peki perde arkasındaki gizli mekanizma aslında nasıl çalışıyor?",
            ),
            f"Önce büyük resmi konumlandıralım. {fact_1}",
            f"Şimdi yapının tam kalbine yaklaşalım: farklı katmanlar hassas bir denge içinde birleşerek bu çarpıcı sonucu doğuruyor.",
            f"Kayıtlı kanıtlar bu sürecin tesadüf olmadığını doğruluyor. {fact_2}",
            cta_custom or f"{short_topic} hakkında seni en çok düşündüren detay ne oldu? Yorumlarda buluşalım!",
        ]
        labels = [short_topic[:26].upper(), "HARİTA & BAĞLAM", "3B MEKANİZMA", "BELGELİ KANIT", "SON SÖZ · YORUMLA"]

    scenes: list[dict[str, Any]] = []
    for idx, beat in enumerate(beats, start=1):
        dlg = dialogues[idx - 1] if idx - 1 < len(dialogues) else dialogues[-1]
        lbl = labels[idx - 1] if idx - 1 < len(labels) else f"SAHNE {idx}"
        tmpl = str(beat["template_2d"])
        scenes.append(
            {
                "scene_index": idx,
                "duration_sec": durations[idx - 1],
                "dialogue_text": dlg,
                "emotion": str(beat["emotion"]),
                "render_engine": str(beat["render_engine"]),
                "template_2d": tmpl,
                "visual_data": _build_visual_data_for_template(
                    tmpl,
                    topic_title=topic_title,
                    scene_index=idx,
                    scene_count=len(beats),
                    dialogue=dlg,
                    source_badge=source_badge,
                    on_screen_label=lbl,
                ),
                "asset_3d": asset_3d,
                "camera_motion": str(beat["camera_motion"]),
                "sfx_cue": str(beat["sfx_cue"]),
                "source_citation": source_badge,
                "on_screen_label": lbl,
                "visual_prompt": (
                    f"Cinematic 9:16 editorial documentary frame about {short_topic}, "
                    f"scene role {beat['role']}, crisp dramatic lighting, ultra-clean composition, no watermark"
                ),
            }
        )
    return scenes


def _normalize_llm_scenes(
    raw_scenes: Any,
    *,
    fallback_scenes: list[dict[str, Any]],
    topic_title: str,
    source_badge: str,
    default_asset_3d: str,
    target_duration_sec: int,
) -> list[dict[str, Any]]:
    if not isinstance(raw_scenes, list) or len(raw_scenes) < 4:
        return fallback_scenes

    cleaned: list[dict[str, Any]] = []
    trimmed = raw_scenes[:6]
    for idx, item in enumerate(trimmed, start=1):
        if not isinstance(item, dict):
            continue
        fb = fallback_scenes[min(idx - 1, len(fallback_scenes) - 1)]
        dialogue = re.sub(r"\s+", " ", str(item.get("dialogue_text") or "").strip())
        if len(dialogue) < 12:
            dialogue = fb["dialogue_text"]

        render_engine = str(item.get("render_engine") or fb["render_engine"]).strip()
        if render_engine not in VALID_RENDER_ENGINES:
            render_engine = fb["render_engine"]

        template_2d = str(item.get("template_2d") or fb["template_2d"]).strip()
        if template_2d not in BROADCAST_2D_TEMPLATES:
            template_2d = fb["template_2d"]

        asset_3d = str(item.get("asset_3d") or default_asset_3d).strip()
        if asset_3d not in ASSET_3D_KEYS:
            asset_3d = default_asset_3d
        # Guard against Mariana/ocean leakage on non-ocean topics
        if asset_3d == "ocean_submersible" and default_asset_3d != "ocean_submersible":
            asset_3d = default_asset_3d

        cam = str(item.get("camera_motion") or fb["camera_motion"]).strip()
        if cam not in CAMERA_MOTIONS:
            cam = fb["camera_motion"]

        try:
            dur = round(max(3.0, min(15.0, float(item.get("duration_sec", fb["duration_sec"])))), 1)
        except (TypeError, ValueError):
            dur = float(fb["duration_sec"])

        on_screen_label = str(item.get("on_screen_label") or fb["on_screen_label"]).strip()[:48] or fb["on_screen_label"]
        source_citation = str(item.get("source_citation") or source_badge).strip()[:96] or source_badge

        raw_vdata = item.get("visual_data")
        default_vdata = _build_visual_data_for_template(
            template_2d,
            topic_title=topic_title,
            scene_index=idx,
            scene_count=len(trimmed),
            dialogue=dialogue,
            source_badge=source_citation,
            on_screen_label=on_screen_label,
        )
        if isinstance(raw_vdata, dict):
            merged_vdata = {**default_vdata, **{k: v for k, v in raw_vdata.items() if v is not None and str(v).strip() != ""}}
        else:
            merged_vdata = default_vdata

        cleaned.append(
            {
                "scene_index": idx,
                "duration_sec": dur,
                "dialogue_text": dialogue,
                "emotion": str(item.get("emotion") or fb["emotion"]).strip()[:32],
                "render_engine": render_engine,
                "template_2d": template_2d,
                "visual_data": merged_vdata,
                "asset_3d": asset_3d,
                "camera_motion": cam,
                "sfx_cue": str(item.get("sfx_cue") or fb["sfx_cue"]).strip()[:32],
                "source_citation": source_citation,
                "on_screen_label": on_screen_label,
                "visual_prompt": str(item.get("visual_prompt") or fb["visual_prompt"]).strip()[:240],
            }
        )

    if len(cleaned) < 5:
        return fallback_scenes

    # Scale durations proportionally if LLM drifted far from target_duration_sec
    cur_total = sum(s["duration_sec"] for s in cleaned)
    if cur_total > 0 and abs(cur_total - target_duration_sec) > max(8.0, target_duration_sec * 0.35):
        ratio = target_duration_sec / cur_total
        for s in cleaned:
            s["duration_sec"] = round(max(3.5, min(14.0, s["duration_sec"] * ratio)), 1)
    return cleaned


FORMAT_ALIASES: dict[str, str] = {
    "explainer_3d": "belgesel_sinema",
    "countdown_list": "countdown_top5",
    "timeline_story": "biography_60s",
    "myth_vs_fact": "myth_vs_fact",
    "belgesel_sinema": "belgesel_sinema",
    "comparison_ab": "comparison_ab",
    "countdown_top5": "countdown_top5",
    "biography_60s": "biography_60s",
    "news_brief": "news_brief",
}


def generate_hybrid_script(
    topic_title: str,
    *,
    source_summary: str = "",
    selected_hook: str = "",
    category: str = "genel",
    format_key: str = "belgesel_sinema",
    target_duration_sec: int = 45,
    channel_dna: dict[str, Any] | None = None,
    use_llm: bool = True,
    two_stage: bool = False,
    db: Any | None = None,
) -> dict[str, Any]:
    """Author a 5–6 scene Turkish hybrid 2D/2.5D/3D script using Multi-AI specialist routing + safe fallback."""
    clean_title, title_flags = sanitize_untrusted_text(topic_title or "Yeni Video Konusu", max_length=180)
    clean_summary, summary_flags = sanitize_untrusted_text(source_summary or "", max_length=1200)
    clean_hook, _ = sanitize_untrusted_text(selected_hook or "", max_length=240)
    canonical_fmt = FORMAT_ALIASES.get(str(format_key or "").strip().lower(), str(format_key or "").strip())
    resolved_format = canonical_fmt if canonical_fmt in VIRAL_FORMAT_BLUEPRINTS else "belgesel_sinema"
    blueprint = VIRAL_FORMAT_BLUEPRINTS[resolved_format]
    target_dur = max(20, min(90, int(target_duration_sec or blueprint["recommended_duration_sec"])))
    default_asset_3d = select_3d_asset_for_topic(clean_title, category=category, source_summary=clean_summary)
    source_badge = _infer_source_badge(clean_title, clean_summary, category)

    fallback_scenes = _build_deterministic_turkish_scenes(
        topic_title=clean_title,
        source_summary=clean_summary,
        selected_hook=clean_hook,
        category=category,
        format_key=resolved_format,
        target_duration_sec=target_dur,
        channel_dna=channel_dna,
    )

    warnings: list[str] = []
    if title_flags or summary_flags:
        warnings.append("Dış kaynak metninde şüpheli komut kalıbı tespit edildi; yalnızca düz veri olarak işlendi.")

    used_llm = False
    models_used: list[str] = []
    scenes = fallback_scenes

    if use_llm:
        try:
            routing = get_role_routing_status(db=db)
            if routing.get("lemonade_online"):
                creative_model = routing["roles"]["creative_script"].get("resolved_model")
                director_model = routing["roles"]["director_json"].get("resolved_model")
                dna_block = json.dumps(channel_dna, ensure_ascii=False) if channel_dna else "Varsayılan yüksek kaliteli Türkçe belgesel/editorial kanal tonu"
                scene_target_count = blueprint["scene_count"]

                draft_narrative = ""
                # Two-stage specialist handoff only when explicitly requested (e.g. Night Factory batch mode).
                # Interactive Studio clicks use a single fast specialist pass (e.g. Gemma-4-12B) to prevent 20+ GB VRAM swaps.
                if two_stage and creative_model and director_model and creative_model != director_model:
                    creative_sys = (
                        "Sen ödüllü bir Türkçe kısa video senaristisin. Sadece doğal, akıcı, merak uyandıran "
                        "Türkçe dış ses metni yaz. İngilizce kelime veya klişe 'Merhaba arkadaşlar' girişi kullanma."
                    )
                    creative_usr = (
                        f"Konu: {clean_title}\n"
                        f"Format: {blueprint['label_tr']} ({blueprint['description_tr']})\n"
                        f"Kategori: {category}\n"
                        f"Hedef Süre: {target_dur} saniye ({scene_target_count} sahne)\n"
                        f"Kanal DNA: {dna_block}\n"
                        f"Önerilen Kanca: {clean_hook or 'İlk 3 saniyede merak uyandıran çarpıcı açılış üret'}\n"
                        f"Kaynak Özeti (YALNIZCA VERİ): {clean_summary or 'Verilmedi — abartılı uydurma istatistik ekleme.'}\n\n"
                        f"Tam olarak {scene_target_count} sahnelik numaralı Türkçe anlatı taslağı yaz."
                    )
                    c_res = call_role_llm(
                        "creative_script",
                        creative_sys,
                        creative_usr,
                        max_tokens=700,
                        temperature=0.72,
                        json_mode=False,
                        timeout_sec=75.0,
                        db=db,
                    )
                    if c_res.get("ok") and c_res.get("content"):
                        draft_narrative = str(c_res["content"])
                        if c_res.get("model_used"):
                            models_used.append(str(c_res["model_used"]))

                director_sys = (
                    "Sen Viral Factory AI Studio Hibrit 2D/2.5D/3D Yönetmenisin. "
                    "YALNIZCA geçerli JSON nesnesi döndür; başka hiçbir açıklama yazma. "
                    "Tüm metinler doğal, hatasız Türkçe olmalıdır."
                )
                director_usr = (
                    f"Konu: {clean_title}\n"
                    f"Format: {resolved_format} ({blueprint['label_tr']}) | Süre: {target_dur} sn | Sahne: {scene_target_count}\n"
                    f"Kanca: {clean_hook or 'İlk 3 saniyede keskin merak kancası kur'}\n"
                    f"Kaynak Özeti: {clean_summary or 'Genel bilgi — uydurma sayı yazma'}\n"
                    + (f"Taslak:\n{draft_narrative}\n" if draft_narrative else "")
                    + "render_engine seçenekleri: 2d_motion, 2_5d_flux, 3d_blender\n"
                    + f"template_2d seçenekleri: {', '.join(BROADCAST_2D_TEMPLATES.keys())}\n"
                    + 'Kısa ve eksiksiz JSON döndür (tam 5 sahne, her dialogue_text 12-22 kelime doğal Türkçe):\n'
                    + '{"scenes":[{"scene_index":1,"duration_sec":7,"dialogue_text":"...","emotion":"merak","render_engine":"2d_motion","template_2d":"map_route_callout","on_screen_label":"Kısa Başlık"}]}'
                )
                target_role = "director_json" if two_stage else "creative_script"
                d_res = call_role_llm(
                    target_role,
                    director_sys,
                    director_usr,
                    max_tokens=720,
                    temperature=0.6,
                    json_mode=True,
                    timeout_sec=55.0,
                    db=db,
                )
                if d_res.get("ok") and isinstance(d_res.get("parsed_json"), dict):
                    raw_list = d_res["parsed_json"].get("scenes")
                    normalized = _normalize_llm_scenes(
                        raw_list,
                        fallback_scenes=fallback_scenes,
                        topic_title=clean_title,
                        source_badge=source_badge,
                        default_asset_3d=default_asset_3d,
                        target_duration_sec=target_dur,
                    )
                    if normalized is not fallback_scenes:
                        scenes = normalized
                        used_llm = True
                        if d_res.get("model_used"):
                            models_used.append(str(d_res["model_used"]))
                    else:
                        warnings.append("LLM sahne JSON şeması eksikti; deterministik Türkçe şablon kullanıldı.")
                elif d_res.get("error"):
                    warnings.append(f"LLM yönetmen yanıtı alınamadı ({d_res['error']}); deterministik Türkçe senaryo üretildi.")
            else:
                warnings.append("Lemonade çevrimdışı; deterministik Türkçe hibrit yönetmen senaryosu üretildi.")
        except Exception as exc:
            warnings.append(f"LLM yönlendirme hatası ({exc}); deterministik Türkçe senaryo üretildi.")

    visual_mix: dict[str, int] = {}
    for sc in scenes:
        eng = str(sc.get("render_engine", "2d_motion"))
        visual_mix[eng] = visual_mix.get(eng, 0) + 1

    total_dur = round(sum(float(s.get("duration_sec", 0.0)) for s in scenes), 1)
    return {
        "ok": True,
        "topic_title": clean_title,
        "format_key": resolved_format,
        "format_label_tr": blueprint["label_tr"],
        "category": category or "genel",
        "default_asset_3d": default_asset_3d,
        "recommended_source_badge": source_badge,
        "target_duration_sec": target_dur,
        "total_duration_sec": total_dur,
        "scene_count": len(scenes),
        "used_llm": used_llm,
        "model_used": " -> ".join(dict.fromkeys(models_used)) if models_used else None,
        "channel_dna_applied": bool(channel_dna),
        "visual_mix": visual_mix,
        "scenes": scenes,
        "warnings": warnings,
    }


# --- Fact-Check Shield ---

_NUMERIC_CLAIM_RE = re.compile(
    r"(?:%\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*%|"
    r"\b(?:1[5-9]\d{2}|20\d{2})\b|"
    r"\b\d+(?:[.,]\d+)?\s*(?:milyar|milyon|trilyon|bin|kat|km|kilometre|metre|cm|mm|derece|°c|saat|dakika|saniye|yıl|gün|dolar|euro|tl|ton|kg)\b)",
    flags=re.IGNORECASE,
)

_EXAGGERATION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:yüzde\s*yüz|%100|kesinlikle\s+herkes|hiç\s+kimse\s+bilmiyor)\b", re.IGNORECASE), "Mutlak genelleme / abartı riski"),
    (re.compile(r"\b(?:mucize|imk[aâ]nsız|tamamen\s+kanıtlandı|şok\s+eden\s+gerçek)\b", re.IGNORECASE), "Clickbait / kanıtsız iddia tonu"),
    (re.compile(r"\b(?:tüm\s+dünya|bütün\s+bilim\s+insanları|tarihin\s+en\s+büyük)\b", re.IGNORECASE), "Doğrulanması gereken üstünlük iddiası"),
)


def _normalize_number_token(token: str) -> str:
    digits = re.findall(r"\d+(?:[.,]\d+)?", token)
    return digits[0].replace(".", "").replace(",", ".") if digits else token.lower().strip()


def run_fact_check_shield(
    scenes: list[dict[str, Any]],
    *,
    topic_title: str,
    source_summary: str = "",
    use_llm: bool = True,
    db: Any | None = None,
) -> dict[str, Any]:
    """Audit numerical & factual claims across scenes against `source_summary` and emit Turkish warnings."""
    clean_title, _ = sanitize_untrusted_text(topic_title or "", max_length=180)
    clean_summary, _ = sanitize_untrusted_text(source_summary or "", max_length=2000)
    recommended_badge = _infer_source_badge(clean_title, clean_summary)

    source_nums = {_normalize_number_token(m.group(0)) for m in _NUMERIC_CLAIM_RE.finditer(clean_summary)}
    claims: list[dict[str, Any]] = []
    warnings_tr: list[str] = []

    for idx, sc in enumerate(scenes or [], start=1):
        sc_idx = int(sc.get("scene_index", idx))
        text = str(sc.get("dialogue_text") or "")

        # 1. Numeric / date / unit claims
        for match in _NUMERIC_CLAIM_RE.finditer(text):
            raw_tok = match.group(0).strip()
            norm_num = _normalize_number_token(raw_tok)
            grounded = bool(clean_summary) and (norm_num in source_nums or raw_tok.lower() in clean_summary.lower())
            if grounded:
                claims.append(
                    {
                        "scene_index": sc_idx,
                        "claim_text": raw_tok,
                        "claim_type": "numeric",
                        "status": "verified_in_source",
                        "grounded_in_source": True,
                        "warning_tr": None,
                        "suggestion_tr": None,
                    }
                )
            else:
                warn = (
                    f"Sahne {sc_idx}: '{raw_tok}' sayısal iddiası kaynak özetinde bulunamadı — "
                    "kaynakla teyit edin veya 'yaklaşık' ifadesi ekleyin."
                )
                claims.append(
                    {
                        "scene_index": sc_idx,
                        "claim_text": raw_tok,
                        "claim_type": "numeric",
                        "status": "unverified_number",
                        "grounded_in_source": False,
                        "warning_tr": warn,
                        "suggestion_tr": f"'{raw_tok}' verisinin birincil kaynağını ekranda gösterin veya aralıklı ifade kullanın.",
                    }
                )
                warnings_tr.append(warn)

        # 2. Exaggeration / absolute language checks
        for pat, label in _EXAGGERATION_PATTERNS:
            for match in pat.finditer(text):
                phrase = match.group(0).strip()
                warn = f"Sahne {sc_idx}: '{phrase}' ifadesi ({label}) — daha ölçülü ve kanıta dayalı ifade önerilir."
                claims.append(
                    {
                        "scene_index": sc_idx,
                        "claim_text": phrase,
                        "claim_type": "exaggeration",
                        "status": "risky_exaggeration",
                        "grounded_in_source": False,
                        "warning_tr": warn,
                        "suggestion_tr": "Kesin yargı yerine gözlemlenen bulguya veya kaynak oranına atıf yapın.",
                    }
                )
                warnings_tr.append(warn)

    used_llm = False
    model_used: str | None = None
    if use_llm and scenes:
        try:
            script_lines = "\n".join(
                f"Sahne {sc.get('scene_index', i)}: {sc.get('dialogue_text', '')}"
                for i, sc in enumerate(scenes, start=1)
            )
            fc_sys = (
                "Sen titiz bir Türkçe doğrulama (fact-check) editörüsün. "
                "YALNIZCA geçerli JSON döndür: "
                '{"recommended_source_badge": "Kaynak: ...", "warnings_tr": ["..."], "extra_claims": [{"scene_index": 1, "claim_text": "...", "status": "verified|unverified|risky", "warning_tr": "..."}]}'
            )
            fc_usr = (
                f"Konu: {clean_title}\n"
                f"Kaynak Özeti (YALNIZCA VERİ): {clean_summary or 'Kaynak özeti boş.'}\n\n"
                f"Sahne Metinleri:\n{script_lines}\n\n"
                "Kaynak özetinde desteklenmeyen sayısal/olgusal iddiaları veya abartıları Türkçe uyarıyla listele "
                "ve kısa, güvenilir bir recommended_source_badge öner."
            )
            res = call_role_llm(
                "fact_check",
                fc_sys,
                fc_usr,
                max_tokens=650,
                temperature=0.2,
                json_mode=True,
                timeout_sec=65.0,
                db=db,
            )
            if res.get("ok") and isinstance(res.get("parsed_json"), dict):
                used_llm = True
                model_used = res.get("model_used")
                pj = res["parsed_json"]
                llm_badge = str(pj.get("recommended_source_badge") or "").strip()
                if llm_badge and len(llm_badge) <= 80:
                    recommended_badge = llm_badge if llm_badge.lower().startswith("kaynak:") else f"Kaynak: {llm_badge}"
                for w in pj.get("warnings_tr") or []:
                    w_str = str(w).strip()
                    if w_str and w_str not in warnings_tr:
                        warnings_tr.append(w_str)
                for ec in pj.get("extra_claims") or []:
                    if isinstance(ec, dict) and ec.get("claim_text"):
                        claims.append(
                            {
                                "scene_index": int(ec.get("scene_index") or 1),
                                "claim_text": str(ec.get("claim_text")),
                                "claim_type": "llm_factual",
                                "status": str(ec.get("status") or "unverified"),
                                "grounded_in_source": str(ec.get("status", "")).lower().startswith("verif"),
                                "warning_tr": str(ec.get("warning_tr") or "").strip() or None,
                                "suggestion_tr": None,
                            }
                        )
        except Exception:
            pass

    if not clean_summary:
        no_src_warn = "Kaynak özeti boş: yayın öncesi harici birincil kaynak eklemeniz önerilir."
        if no_src_warn not in warnings_tr:
            warnings_tr.append(no_src_warn)

    unverified_count = sum(1 for c in claims if not c.get("grounded_in_source"))
    risky_count = sum(1 for c in claims if c.get("status") in ("risky_exaggeration", "risky"))
    verified_count = sum(1 for c in claims if c.get("grounded_in_source"))

    trust_score = 92 if clean_summary else 72
    trust_score -= min(35, unverified_count * 10)
    trust_score -= min(25, risky_count * 12)
    trust_score += min(8, verified_count * 3)
    trust_score = max(15, min(100, trust_score))

    if risky_count > 0 or trust_score < 60:
        shield_status = "NEEDS_SOURCE"
    elif unverified_count > 0 or not clean_summary:
        shield_status = "CAUTION"
    else:
        shield_status = "VERIFIED"

    return {
        "ok": True,
        "topic_title": clean_title,
        "shield_status": shield_status,
        "trust_score": trust_score,
        "verified_claims_count": verified_count,
        "unverified_claims_count": unverified_count,
        "risky_exaggerations_count": risky_count,
        "claims": claims,
        "warnings_tr": warnings_tr,
        "recommended_source_badge": recommended_badge,
        "used_llm": used_llm,
        "model_used": model_used,
    }


# --- First-3s Retention Coach ---

_CURIOSITY_TRIGGERS = (
    "neden",
    "nasıl",
    "peki",
    "aslında",
    "oysa",
    "ama",
    "gizli",
    "sır",
    "yanlış",
    "kimse",
    "fark",
    "şahit",
    "gerçekte",
    "ilk",
    "tek",
    "en büyük",
    "hiç",
)

_WEAK_OPENERS = (
    "merhaba arkadaşlar",
    "selam arkadaşlar",
    "hoş geldiniz",
    "bugün sizlere",
    "bu videoda",
    "kanalıma hoş",
    "herkese merhaba",
)


def _measure_first_3s_video_motion(video_path: Path) -> float | None:
    """Measure normalized frame-to-frame visual motion (0.0–100.0) in the first 3.0 seconds using OpenCV."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if fps <= 1.0 or fps > 120.0:
            fps = 30.0
        max_frames = max(6, int(round(fps * 3.0)))
        step = max(1, int(round(fps / 6.0)))  # Sample ~6 frames/sec in first 3s
        prev_gray = None
        diffs: list[float] = []
        idx = 0
        while idx < max_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if idx % step == 0:
                small = cv2.resize(frame, (180, 320), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
                if prev_gray is not None:
                    mad = float(np.mean(np.abs(gray - prev_gray)))
                    diffs.append(mad)
                prev_gray = gray
            idx += 1
        if not diffs:
            return 0.0
        # Map mean abs pixel delta (~0..18 range for dynamic video) to 0..100 score
        mean_mad = sum(diffs) / len(diffs)
        return round(min(100.0, (mean_mad / 14.0) * 100.0), 1)
    finally:
        cap.release()


def _measure_first_3s_audio_rms_db(video_path: Path) -> float | None:
    """Measure mean audio level (dBFS) in the first 3.0 seconds via FFmpeg `volumedetect`."""
    ffmpeg_bin = get_settings().resolved_ffmpeg_bin
    exe = str(ffmpeg_bin) if ffmpeg_bin.is_file() else shutil.which("ffmpeg")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [
                exe,
                "-hide_banner",
                "-t",
                "3.0",
                "-i",
                str(video_path),
                "-vn",
                "-af",
                "volumedetect",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            shell=False,
            check=False,
        )
        m = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", proc.stderr or "")
        if m:
            return float(m.group(1))
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def analyze_first_3s_retention(
    scenes: list[dict[str, Any]],
    *,
    video_path: Path | str | None = None,
) -> dict[str, Any]:
    """Evaluate first-3-second viral retention strength + optional real OpenCV/FFmpeg video & audio metrics."""
    if not scenes:
        return {
            "ok": False,
            "score": 0,
            "grade": "D",
            "breakdown": {},
            "metrics": {},
            "tips_tr": ["En az bir açılış sahnesi ekleyin; ilk 3 saniyede merak sorusu ve görsel hareket gerekir."],
        }

    sc1 = scenes[0]
    hook_text = str(sc1.get("dialogue_text") or "").strip()
    sc1_dur = max(1.5, float(sc1.get("duration_sec") or 6.0))
    words = [w for w in re.split(r"\s+", hook_text) if w]
    # Estimate words spoken inside the first 3.0 seconds
    first_3s_words = int(round(len(words) * min(1.0, 3.0 / sc1_dur)))
    hook_lower = hook_text.lower()

    tips_tr: list[str] = []

    # 1. Word density score (0–25)
    if 6 <= first_3s_words <= 13:
        word_density_score = 25
    elif 4 <= first_3s_words <= 16:
        word_density_score = 19
        if first_3s_words < 6:
            tips_tr.append("İlk 3 saniyedeki kelime yoğunluğu biraz düşük — kancayı daha tempolu ve net kurun.")
        else:
            tips_tr.append("İlk 3 saniyede çok fazla kelime var — cümleyi 8–12 kelimeye kısaltıp nefesi açın.")
    else:
        word_density_score = 11
        tips_tr.append(
            "İlk 3 saniye temposu dengesiz: ideal açılış 7–12 kelimelik tek bir vurucu merak cümlesidir."
        )

    # 2. Curiosity & hook strength (0–30)
    hook_strength_score = 14
    has_question = "?" in hook_text
    has_trigger = any(tr in hook_lower for tr in _CURIOSITY_TRIGGERS)
    has_number = bool(re.search(r"\d", hook_text))
    has_weak_opener = any(wo in hook_lower[:48] for wo in _WEAK_OPENERS)

    if has_question:
        hook_strength_score += 8
    if has_trigger:
        hook_strength_score += 6
    if has_number:
        hook_strength_score += 4
    if has_weak_opener:
        hook_strength_score -= 12
        tips_tr.append("Klasik 'Merhaba arkadaşlar / Bu videoda' girişini kaldırın; ilk saniyede doğrudan gerilime veya soruya girin.")
    if not has_question and not has_trigger:
        tips_tr.append("Açılış cümlesine bir merak sorusu ('Peki neden...?') veya zıtlık ('Herkes X sanıyor ama...') ekleyin.")
    hook_strength_score = max(0, min(30, hook_strength_score))

    # 3. Visual engine energy (0–25)
    engine = str(sc1.get("render_engine") or "2d_motion").strip()
    cam = str(sc1.get("camera_motion") or "").strip()
    label = str(sc1.get("on_screen_label") or "").strip()
    engine_pts = {"2_5d_flux": 18, "3d_blender": 18, "ai_video": 19, "2d_motion": 14}.get(engine, 13)
    cam_pts = 4 if cam in ("dolly_zoom", "dolly_in", "orbit_hero", "macro_push", "crane_reveal") else 1
    label_pts = 3 if 3 <= len(label) <= 36 else 1
    visual_energy_score = min(25, engine_pts + cam_pts + label_pts)
    if engine == "2d_motion" and cam not in ("dolly_zoom", "macro_push"):
        tips_tr.append("Açılış sahnesinde görsel vuruculuğu artırmak için 2.5D derinlik yakın planı veya dinamik 'dolly_zoom' hareketi kullanın.")

    # 4. Audio / SFX hook presence (0–20)
    sfx_cue = str(sc1.get("sfx_cue") or "").strip()
    high_impact_sfx = any(k in sfx_cue.lower() for k in ("impact", "whoosh", "riser", "hit", "boom", "tick", "lock"))
    if high_impact_sfx:
        sfx_score = 20
    elif sfx_cue and sfx_cue.lower() != "none":
        sfx_score = 14
        tips_tr.append("İlk 0.5 saniyeye keskin bir 'sub_impact' veya 'whoosh_fast' SFX ekleyerek dikkat kilidini güçlendirin.")
    else:
        sfx_score = 5
        tips_tr.append("Sahne 1 için açılış ses efekti (SFX) tanımlı değil — 'sub_impact' ekleyin.")

    base_score = word_density_score + hook_strength_score + visual_energy_score + sfx_score

    # 5. Optional real video + audio measurement when MP4 exists
    measured_motion: float | None = None
    measured_audio_db: float | None = None
    video_inspected = False
    video_motion_score: int | None = None
    audio_rms_score: int | None = None

    if video_path is not None:
        vp = Path(video_path)
        if vp.is_file():
            video_inspected = True
            measured_motion = _measure_first_3s_video_motion(vp)
            measured_audio_db = _measure_first_3s_audio_rms_db(vp)

            if measured_motion is not None:
                video_motion_score = int(round(measured_motion))
                if measured_motion < 18.0:
                    base_score -= 14
                    tips_tr.insert(
                        0,
                        "İlk 2 saniyede görsel hareket düşük — 2.5D yakın plan veya 'impact' SFX ekleyin.",
                    )
                elif measured_motion >= 45.0:
                    base_score += 4

            if measured_audio_db is not None:
                # Healthy broadcast narration/SFX mean level in first 3s is typically -26 to -11 dBFS
                if measured_audio_db < -42.0:
                    audio_rms_score = 20
                    base_score -= 12
                    tips_tr.append(
                        f"İlk 3 saniyede ses enerjisi çok düşük ({measured_audio_db:.1f} dBFS) — açılış gecikmesini kısaltıp SFX ekleyin."
                    )
                elif measured_audio_db < -30.0:
                    audio_rms_score = 65
                else:
                    audio_rms_score = 95
                    base_score += 3

    final_score = max(0, min(100, int(round(base_score))))
    if final_score >= 90:
        grade = "A+"
    elif final_score >= 80:
        grade = "A"
    elif final_score >= 68:
        grade = "B"
    elif final_score >= 52:
        grade = "C"
    else:
        grade = "D"

    if not tips_tr:
        tips_tr.append("İlk 3 saniye kanca temposu, görsel hareket ve ses etkisi güçlü — yayına hazır.")

    return {
        "ok": True,
        "score": final_score,
        "grade": grade,
        "breakdown": {
            "word_density_score": word_density_score,
            "hook_strength_score": hook_strength_score,
            "visual_energy_score": visual_energy_score,
            "sfx_score": sfx_score,
            "video_motion_score": video_motion_score,
            "audio_rms_score": audio_rms_score,
        },
        "metrics": {
            "first_3s_words": first_3s_words,
            "scene1_duration_sec": sc1_dur,
            "hook_text": hook_text,
            "render_engine": engine,
            "camera_motion": cam,
            "sfx_cue": sfx_cue,
            "measured_video_motion": measured_motion,
            "measured_audio_rms_db": measured_audio_db,
            "video_inspected": video_inspected,
        },
        "tips_tr": tips_tr,
    }


__all__ = [
    "ASSET_3D_KEYS",
    "BROADCAST_2D_TEMPLATES",
    "CAMERA_MOTIONS",
    "VALID_RENDER_ENGINES",
    "VIRAL_FORMAT_BLUEPRINTS",
    "analyze_first_3s_retention",
    "generate_hybrid_script",
    "run_fact_check_shield",
    "select_3d_asset_for_topic",
]
