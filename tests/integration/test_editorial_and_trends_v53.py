"""Integration & unit tests for v5.3 Editorial Planner, Clean Trend Radar Filters, and Multi-Engine Routing."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def test_editorial_noise_filter_blocks_spam_stubs_and_tragedies():
    from services.trends.adapters import is_editorial_noise_topic

    # Spam & catalog queries rejected
    assert is_editorial_noise_topic("15 aralık bim kataloğu 2026", "BİM 18 Aralık Cuma Aktüel Ürünleri", "google_trends_rss_tr")[0]
    assert is_editorial_noise_topic("faizsiz kredi", "EMEKLİ PROMOSYON TUTARLARI 2026", "google_trends_rss_tr")[0]
    assert is_editorial_noise_topic("2028 UEFA ülkeler sıralaması", "2026-12-10 Wikipedia görüntülenme: 3,691", "wikimedia_top_tr")[0]

    # Tragedies rejected from viral suggestion feed
    assert is_editorial_noise_topic("2016 Beşiktaş saldırıları", "2016 Beşiktaş saldırıları, 10 Aralık 2016'da...", "wikimedia_top_tr")[0]

    # Contextless Wikimedia stub rejected
    assert is_editorial_noise_topic("FK Jablonec", "2026-12-10 Wikipedia görüntülenme: 2,956 (+1101.6%)", "wikimedia_top_tr")[0]

    # Genuine science & news accepted
    assert not is_editorial_noise_topic(
        "STM NETA, Akdenizde batık uçağı görüntüledi",
        "STM'nin milli imkanlarla geliştirdiği insansız otonom su altı aracı batık uçağı tespit etti.",
        "trt_bilim_rss",
    )[0]
    assert not is_editorial_noise_topic(
        "Türk bilim insanları Mars'ta 411 yeni heyelan tespit etti",
        "İstanbul Teknik Üniversitesi araştırmasında Mars yüzeyinde 411 yeni heyelan haritalandı.",
        "trt_bilim_rss",
    )[0]


def test_tragedy_not_misclassified_as_sports():
    from services.trends.engine import _extract_event_context, classify_topic_v4

    cls = classify_topic_v4("2016 Beşiktaş saldırıları", "İstanbul'da bombalı saldırı", "")
    assert cls["category"] != "spor"
    assert _extract_event_context("2016 Beşiktaş saldırıları", "bombalı saldırı", "gündem") != "sports"


def test_editorial_rss_outranks_bare_wikimedia_stub():
    from services.trends.engine import _compute_opportunity_score

    rss_score, _, _ = _compute_opportunity_score(
        metric_value=120.0,
        source_type="LIVE_RSS",
        delta_pct=None,
        cross_source_hits=1,
        title="STM NETA, Akdenizde batık uçağı görüntüledi",
        category="teknoloji",
        snapshot_count=1,
        summary="STM'nin milli imkanlarla geliştirdiği otonom su altı aracı derin sularda batık uçağı görüntüledi.",
        source_key="trt_bilim_rss",
    )
    wiki_score, _, _ = _compute_opportunity_score(
        metric_value=3691.0,
        source_type="LIVE_API",
        delta_pct=15.0,
        cross_source_hits=1,
        title="Rastgele Madde",
        category="gündem",
        snapshot_count=2,
        summary="Kısa özet",
        source_key="wikimedia_top_tr",
    )
    assert rss_score > wiki_score


def test_editorial_prepare_supports_2d_3d_25d_hybrid_and_keeps_5_hooks():
    from services.media.editorial import Brief, prepare

    fake_payload = {
        "hooks": [
            "Akdeniz'in karanlık dibinde yıllardır kayıp olan uçak, insan eli değmeden nasıl bulundu?",
            "STM NETA adlı yerli otonom denizaltı, görüş mesafesinin sıfır olduğu derinlikte akustik taramayla hedefi netleştirdi.",
            "Birçok kişi derin deniz aramalarını yalnızca büyük araştırma gemilerinin yapabildiğini sanıyor.",
            "Sonar dalgalarının metre metre çıkardığı üç boyutlu harita, batığın koordinatını dakikalar içinde doğruladı.",
            "Peki sence otonom su altı robotları gelecekte insan dalgıçların yerini tamamen alabilecek mi?",
        ],
        "scenes": [
            {
                "narration": "Yerli otonom su altı aracı STM NETA, Akdeniz açıklarında rutin bir derin deniz taraması başlatarak kayıp hedefin izine ulaştı.",
                "image_prompt": "Wide shot of autonomous underwater vehicle diving into deep Mediterranean water, volumetric sunbeams, vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks",
                "render_engine": "2d_motion",
                "template_2d": "map_zoom",
                "on_screen_label": "AKDENİZ TARAMASI",
                "emotion": "merak",
                "visual_data": {"origin": "Antalya", "destination": "Akdeniz Açıkları"},
            },
            {
                "narration": "Yüksek çözünürlüklü yan taramalı sonar verileri, deniz tabanındaki metalik silüeti çevredeki kayalardan milimetrik doğrulukla ayırdı.",
                "image_prompt": "Macro cinematic view of underwater sonar beam scanning rocky seabed floor, dramatic cyan light, vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks",
                "render_engine": "2d_motion",
                "template_2d": "news_brief",
                "on_screen_label": "SONAR DOĞRULAMA",
                "emotion": "gizem",
                "visual_data": {},
            },
            {
                "narration": "Kamera ışıkları açıldığında, yıllar önce sulara gömülen tarihi uçağın gövdesi tüm ayrıntılarıyla kadraja girdi.",
                "image_prompt": "Cinematic low-angle underwater view of vintage sunken aircraft fuselage on sandy seafloor, murky water dust, vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks",
                "render_engine": "ai_2_5d",
                "template_2d": "doc_highlight",
                "on_screen_label": "BATIK UÇAK",
                "emotion": "saskinlik",
                "visual_data": {},
            },
            {
                "narration": "Operatör müdahalesi olmadan rota düzelten algoritma, derin su keşiflerinde maliyeti ve insan riskini çarpıcı biçimde düşürüyor.",
                "image_prompt": "Over-the-shoulder shot of marine engineer studying blue ocean sonar telemetry curves in dark lab, vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks",
                "render_engine": "3d_blender",
                "template_2d": "comparison_ab",
                "on_screen_label": "OTONOM ROTA",
                "emotion": "heyecan",
                "visual_data": {},
            },
            {
                "narration": "Bu keşif yerli otonom denizcilik için yeni bir eşik; sence derin sulardaki sıradaki büyük keşif ne olacak?",
                "image_prompt": "Dramatic rising crane shot from dark ocean floor toward sunlit surface ripple, vertical 9:16, photorealistic 35mm film still, no text, no words, no watermarks",
                "render_engine": "2d_motion",
                "template_2d": "myth_vs_fact",
                "on_screen_label": "YENİ EŞİK",
                "emotion": "sicak_samimi",
                "visual_data": {},
            },
        ],
    }

    with (
        patch("services.model_router.lemonade_client.ensure_lemonade_server_running", return_value={"running": True}),
        patch(
            "services.factory.role_router.call_role_llm",
            return_value={"ok": True, "model_used": "Gemma-4-12B-it-GGUF", "parsed_json": fake_payload, "content": json.dumps(fake_payload)},
        ),
        patch("services.trends.adapters.fetch_wikipedia_topic_summary", return_value={"extract": "STM NETA, su altı arama kurtarma görevleri için geliştirilen otonom araçtır."}),
    ):
        res_2d = prepare(Brief(topic="STM NETA batık uçak", visual_style="2d_motion"))
        assert len(res_2d["hooks"]) == 5
        assert len(res_2d["scenes"]) == 5
        assert all(s["render_engine"] == "2d_motion" for s in res_2d["scenes"])

        res_3d = prepare(Brief(topic="STM NETA batık uçak", visual_style="3d_blender", template="auto_topic"))
        assert all(s["render_engine"] == "3d_blender" for s in res_3d["scenes"])

        res_hyb = prepare(Brief(topic="STM NETA batık uçak", visual_style="hybrid"))
        engines_used = {s["render_engine"] for s in res_hyb["scenes"]}
        assert {"2d_motion", "ai_2_5d", "3d_blender"}.issubset(engines_used)


def test_trend_hooks_never_drops_valid_turkish_hooks():
    from services.media.editorial import trend_hooks

    fake_hooks_resp = {
        "title_tr": "STM NETA Akdeniz'de Batık Uçağı Görüntüledi",
        "category": "teknoloji",
        "hooks": [
            {
                "style": "Çarpıcı Soru",
                "title": "Kayıp Uçağı Buldu",
                "hook": "Akdeniz'in zifiri karanlık tabanında yıllardır ulaşılamayan batık uçak, tamamen insansız bir araçla nasıl tespit edildi?",
                "visual": "Deniz dibine dalan sarı otonom su altı aracı",
                "sec": 42,
            },
            {
                "style": "Yanılgı Kırıcı",
                "title": "Dalgıçsız Keşif",
                "hook": "Derin deniz aramalarının yalnızca kalabalık gemi ekipleriyle yapıldığını sanıyorsanız STM NETA ezberi bozuyor.",
                "visual": "Sonar tarama dalgası grafiği",
                "sec": 40,
            },
            {
                "style": "Somut Veri",
                "title": "Otonom Sonar İzi",
                "hook": "Milli otonom su altı aracı STM NETA, yüksek çözünürlüklü sonarıyla Akdeniz tabanındaki metalik izi santimetre hassasiyetle yakaladı.",
                "visual": "Akustik harita üzerinde beliren uçak silüeti",
                "sec": 45,
            },
            {
                "style": "Perde Arkası",
                "title": "Kendi Kararını Veren Robot",
                "hook": "Yukarıdan kumanda kablosu olmadan akıntıya karşı kendi rotasını çizen bu algoritma zorlu derinliği tek başına aştı.",
                "visual": "Kontrol merkezinde rota analiz ekranı",
                "sec": 45,
            },
            {
                "style": "İzleyici İkilemi",
                "title": "Sıradaki Hedef Ne?",
                "hook": "Sence otonom su altı araçları gelecekte tüm batık gemi ve uçakları haritalayabilecek kadar güçlenecek mi?",
                "visual": "Yüzeye doğru yükselen robot kamerası",
                "sec": 38,
            },
        ],
    }

    with (
        patch("services.model_router.lemonade_client.ensure_lemonade_server_running", return_value={"running": True}),
        patch(
            "services.factory.role_router.call_role_llm",
            return_value={"ok": True, "model_used": "Gemma-4-12B-it-GGUF", "parsed_json": fake_hooks_resp, "content": json.dumps(fake_hooks_resp)},
        ),
        patch("services.trends.adapters.fetch_wikipedia_topic_summary", return_value={}),
    ):
        approaches, title_tr, cat, model_used = trend_hooks(
            "STM NETA, Akdenizde batık uçağı görüntüledi",
            "STM'nin milli imkanlarla geliştirdiği otonom su altı aracı batığı görüntüledi.",
            "teknoloji",
        )
        assert len(approaches) == 5
        assert all(a["generator_mode"] == "local_llm" for a in approaches)
        assert model_used == "Gemma-4-12B-it-GGUF"
        assert cat == "teknoloji"
        assert title_tr == "STM NETA Akdeniz'de Batık Uçağı Görüntüledi"


def test_topic_video_scene_engine_resolution():
    from services.media.topic_video import _pick_auto_blender_env, _resolve_scene_engine

    assert _resolve_scene_engine({"render_engine": "auto"}, "2d_motion", 0) == "2d_motion"
    assert _resolve_scene_engine({"render_engine": "auto"}, "3d_blender", 1) == "3d_blender"
    assert _resolve_scene_engine({"render_engine": "auto"}, "ai_2_5d", 2) == "ai_2_5d"
    assert _resolve_scene_engine({"render_engine": "3d_blender"}, "2d_motion", 0) == "3d_blender"
    assert _pick_auto_blender_env("Tam Güneş Tutulması") == "space_eclipse_totality"
    assert _pick_auto_blender_env("Mariana Çukuru") == "ocean_abyss_sub"
