"""Active Trend Radar Engine & Non-Template Creative Researcher (Viral Factory AI Studio 4.0).

P0-3 Guarantees:
- ZERO fixed 3-sentence templates (`Kimsenin Fark Etmediği...`, `60 Saniyede...`, `...Esrarı 1. Bölüm` permanently removed).
- Generates >= 5 distinct narrative approaches per topic with separate `title`, `opening_spoken_line`,
  `first_visual`, `opening_question`, `promise`, `source_grounding`, `target_duration_sec`, `rationale`,
  and honest `generator_mode` (`local_llm` vs `topic_grounded_structured`).
- Anti-repetition gate compares every generated opening line against the last 100 stored hooks using
  token Jaccard + character 3-gram similarity and diversifies near-duplicates automatically.
- 11 primary categories (`bilim`, `uzay`, `teknoloji`, `tarih`, `doğa`, `gizem`, `spor`, `sinema`, `oyun`,
  `gündem`, `diğer`) + multi-tags + category confidence + persistent manual override.
- Persistent filters (region, language, source, category, time window 1h/6h/24h/7d, trend direction
  yükselen/zirvede/düşen/bilinmiyor, status, favorites, watchlist, search query).
- Real UTC time-series snapshots in PostgreSQL — NEVER fabricates momentum percentages!
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from vf_core.config import get_settings

logger = logging.getLogger("viralfactory.trends")

from concurrent.futures import ThreadPoolExecutor

from services.trends.adapters import (
    PERMITTED_RSS_FEEDS,
    PLATFORM_CAPABILITY_STATUS,
    AdapterFetchResult,
    RawTrendItem,
    fetch_google_trends_rss,
    fetch_permitted_rss_feed,
    fetch_wikimedia_pageviews,
    fetch_youtube_most_popular,
    is_editorial_noise_topic,
    parse_manual_csv_trends,
    sanitize_untrusted_text,
    validate_permitted_https_url,
)
from vf_core.models import LocalSetting, TopicCandidate, TrendSnapshot, TrendSource
from vf_core.state_machine import record_audit

PRIMARY_CATEGORIES: tuple[str, ...] = (
    "bilim",
    "uzay",
    "teknoloji",
    "tarih",
    "doğa",
    "gizem",
    "spor",
    "sinema",
    "oyun",
    "gündem",
    "diğer",
)

CATEGORY_LABELS_TR: dict[str, str] = {
    "bilim": "Bilim",
    "uzay": "Uzay",
    "teknoloji": "Teknoloji",
    "tarih": "Tarih",
    "doğa": "Doğa",
    "gizem": "Gizem",
    "spor": "Spor",
    "sinema": "Sinema",
    "oyun": "Oyun",
    "gündem": "Gündem",
    "diğer": "Diğer",
}

_CATEGORY_RULES: list[tuple[str, tuple[str, ...], str, str]] = [
    ("uzay", ("uzay", "nasa", "mars", "galaksi", "yıldız", "kara delik", "tutulma", "güneş tutulması", "ay tutulması", "ay yüzeyi", "eclipse", "telescope", "planet", "asteroid", "astronomi", "yörünge", "james webb", "ötegezegen", "satürn", "jüpiter", "moon", "lunar", "spacex", "rocket"), "SINGLE", "hayranlik"),
    ("oyun", ("oyun", "fortnite", "epic games", "tim sweeney", "playstation", "xbox", "nintendo", "steam", "espor", "gta", "minecraft", "valorant", "skins", "gaming", "video game", "player backlash", "gamer", "konsol", "twitch"), "SINGLE", "enerjik_belgesel"),
    ("spor", ("spor", "futbol", "basketbol", "şampiyonlar", "fenerbahçe", "galatasaray", "beşiktaş", "nba", "nfl", "ufc", "f1", "formula 1", "olimpiyat", "olympic", "maç", "gol", "tenis", "sport", "u-17", "u-19", "u-21", "vs", "live stream", "predictions", "league", "tournament", "soccer", "football", "swimmer"), "SINGLE", "enerjik_belgesel"),
    ("sinema", ("sinema", "film", "dizi", "oyuncu", "aktör", "aktris", "oscar", "yönetmen", "michael caine", "nolan", "hollywood", "tiyatro", "senaryo", "movie", "actor", "actress", "cinema", "season", "episode", "the chosen", "country singer", "singer", "album", "concert", "mindy kaling", "netflix series"), "SINGLE", "merak"),
    ("teknoloji", ("yapay zeka", "yapay zekâ", "artificial intelligence", "ai", "teknoloji", "çip", "robot", "yazılım", "telefon", "apple", "nvidia", "google", "microsoft", "openai", "chatgpt", "oracle", "orcl", "aws", "quantum", "kuantum", "algoritma", "battery", "cyber", "software", "chip"), "SINGLE", "enerjik_belgesel"),
    ("tarih", ("tarih", "antik", "imparatorluk", "osmanlı", "roma", "mısır", "arkeoloji", "keşif gemisi", "sefer", "savaş", "uygarlık", "ancient", "history", "historical", "century"), "STORY_EPISODE", "gizem"),
    ("doğa", ("doğa", "okyanus", "mariana", "deprem", "volkan", "iklim", "fırtına", "hayvan", "orman", "biyolüminesans", "ocean", "climate", "nature", "wildlife", "earthquake", "volcano"), "SINGLE", "hayranlik"),
    ("gizem", ("gizem", "kayıp", "sır", "esrarengiz", "efsane", "frekans", "telsiz", "anomali", "mystery", "unexplained", "conspiracy"), "STORY_EPISODE", "gizem"),
    ("bilim", ("bilim", "deney", "beyin", "hücre", "genetik", "fizik", "kimya", "tıp", "araştırma", "keşif", "science", "study", "discovery", "dna", "researchers", "scientists", "medical"), "SINGLE", "merak"),
    ("gündem", ("ekonomi", "altın", "dolar", "piyasa", "enerji", "haber", "seçim", "karar", "merkez bankası", "gündem", "vergi", "tax", "stock", "nasdaq", "nyse", "bitcoin", "crypto", "debt", "earnings", "q2", "q3", "gov", "governor", "senate", "president", "policy", "wealthiest", "child care", "shares", "wall street"), "SINGLE", "bilgilendirici_sicak"),
]

_COMPILED_CAT_RULES: list[tuple[str, list[re.Pattern[str]], str, str]] = [
    (
        cat_key,
        [re.compile(rf"(?<!\w){re.escape(kw)}(?!\w)", re.IGNORECASE) for kw in kws],
        rec_fmt,
        tone,
    )
    for cat_key, kws, rec_fmt, tone in _CATEGORY_RULES
]

SOURCE_URL_MAP: dict[str, str] = {
    "google_trends_rss_tr": "https://trends.google.com/trending/rss?geo=TR",
    "google_trends_rss_us": "https://trends.google.com/trending/rss?geo=US",
    "wikimedia_top_tr": "https://tr.wikipedia.org/",
    "wikimedia_top_en": "https://en.wikipedia.org/",
    "bbc_turkce_rss": "https://feeds.bbci.co.uk/turkce/rss.xml",
    "trt_bilim_rss": "https://www.trthaber.com/bilim_teknoloji_articles.rss",
    "nasa_breaking_rss": "https://www.nasa.gov/rss/dyn/breaking_news.rss",
    "sciencedaily_top_rss": "https://www.sciencedaily.com/rss/top/science.xml",
    "youtube_api_v3_tr": "https://developers.google.com/youtube/v3",
    "manual_csv_import": "",
}


def _normalize_cluster_key(title: str) -> str:
    s = title.lower().strip()
    s = s.translate(str.maketrans("çğıöşü", "cgiosu"))
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:24]


def _normalize_for_sim(text: str) -> str:
    s = (text or "").lower().strip().translate(str.maketrans("çğıöşü", "cgiosu"))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _title_tokens(title: str) -> set[str]:
    return {w for w in _normalize_for_sim(title).split() if len(w) >= 2}


def _char_ngrams(text: str, n: int = 3) -> set[str]:
    s = _normalize_for_sim(text).replace(" ", "_")
    if len(s) < n:
        return {s} if s else set()
    return {s[i : i + n] for i in range(len(s) - n + 1)}


def hook_similarity_score(a: str, b: str) -> float:
    """Combined token Jaccard + character 3-gram similarity (0.0 .. 1.0) for anti-repetition enforcement."""
    ta, tb = _title_tokens(a), _title_tokens(b)
    tok_sim = len(ta & tb) / max(1, len(ta | tb)) if (ta and tb) else 0.0
    ga, gb = _char_ngrams(a, 3), _char_ngrams(b, 3)
    gram_sim = len(ga & gb) / max(1, len(ga | gb)) if (ga and gb) else 0.0
    return round(0.55 * tok_sim + 0.45 * gram_sim, 3)


def _titles_near_duplicate(t1: str, t2: str) -> bool:
    if _normalize_cluster_key(t1) == _normalize_cluster_key(t2):
        return True
    tok1, tok2 = _title_tokens(t1), _title_tokens(t2)
    if not tok1 or not tok2:
        return False
    return (len(tok1 & tok2) / max(1, len(tok1 | tok2))) >= 0.72


def classify_topic_v4(title: str, summary: str, raw_cat: str) -> dict[str, Any]:
    """Return 1 of 11 primary categories using strict word-boundary matching (zero substring false positives)."""
    title_l = (title or "").lower()
    summary_l = (summary or "").lower()
    raw_l = (raw_cat or "").lower()
    scores: list[tuple[str, int, str, str]] = []
    has_non_sport_crime = bool(re.search(r"(?:saldırı|terör|katliam|mahkeme|dava|cinayet|bombalı)", f"{title_l} {summary_l}"))
    for cat_key, patterns, rec_fmt, tone in _COMPILED_CAT_RULES:
        if cat_key == "spor" and has_non_sport_crime:
            continue
        # Weight title matches higher than summary matches so primary subject wins cleanly
        t_hits = sum(2 for pat in patterns if pat.search(title_l))
        s_hits = sum(1 for pat in patterns if pat.search(summary_l))
        r_hits = sum(1 for pat in patterns if pat.search(raw_l))
        total_hits = t_hits + s_hits + r_hits
        if total_hits > 0:
            scores.append((cat_key, total_hits, rec_fmt, tone))
    scores.sort(key=lambda x: x[1], reverse=True)
    if scores:
        primary, top_hits, rec_fmt, tone = scores[0]
        tags = [s[0] for s in scores[:3]]
        conf = round(min(0.96, 0.56 + 0.09 * top_hits), 2)
    else:
        primary, rec_fmt, tone = "diğer", "SINGLE", "merak"
        tags = ["diğer"]
        conf = 0.45
    return {
        "category": primary,
        "category_label_tr": CATEGORY_LABELS_TR[primary],
        "tags": tags,
        "category_confidence": conf,
        "recommended_format": rec_fmt,
        "recommended_emotion": tone,
    }


def _derive_trend_direction(delta_pct: float | None, snapshot_count: int) -> str:
    """Map real snapshot deltas into honest Turkish trend directions (`yükselen` | `zirvede` | `düşen` | `bilinmiyor`)."""
    if delta_pct is None and snapshot_count < 2:
        return "bilinmiyor"
    if delta_pct is None:
        return "bilinmiyor"
    if delta_pct >= 18.0:
        return "yükselen"
    if delta_pct >= -5.0:
        return "zirvede"
    return "düşen"


def _extract_grounding_clause(title: str, summary: str, category: str) -> str:
    """Pull a concise factual grounding snippet from the real source summary (never inventing stats)."""
    clean_sum = sanitize_untrusted_text(summary or "", 260)
    # Strip boilerplate "Gözlemlendi (...)" prefixes if present
    clean_sum = re.sub(r"https?://\S+", "", clean_sum).strip()
    if len(clean_sum) >= 24:
        first_sent = re.split(r"(?<=[.!?])\s+", clean_sum)[0].strip()
        if len(first_sent) >= 20:
            return first_sent[:180]
    cat_lbl = CATEGORY_LABELS_TR.get(category, "Gündem")
    return f"Kaynak kaydı ({cat_lbl}): {sanitize_untrusted_text(title, 90)}"


def _format_clean_subject(title: str, summary: str) -> str:
    """Turn raw lowercase search tags or parenthetical Wikipedia titles into readable editorial subjects."""
    raw = sanitize_untrusted_text(title, 90).strip()
    if ":" in raw and len(raw.split(":")[0].strip()) >= 4:
        raw = raw.split(":")[0].strip()
    # Strip trailing parenthetical disambiguators (e.g. "AEK (futbol takımı)" -> "AEK") for crisp headline flow
    raw = re.sub(r"\s*\([^)]{2,40}\)\s*$", "", raw).strip() or raw
    words_raw = raw.split()
    # Only expand single-word lowercase tickers/abbreviations (e.g. 'orcl', 'tax') when summary is a real headline (not Wikipedia stats)
    if (
        len(words_raw) == 1
        and raw == raw.lower()
        and len(summary or "") > 25
        and "wikipedia" not in (summary or "").lower()
        and not re.match(r"^\d{4}-\d{2}-\d{2}", (summary or "").strip())
    ):
        s_clean = re.sub(r"https?://\S+", "", sanitize_untrusted_text(summary, 140)).strip()
        s_clean = re.sub(r"^[^\wÇĞİÖŞÜçğıöşü]+", "", s_clean)
        if len(s_clean) >= 16:
            return " ".join(s_clean.split()[:7]).rstrip(":-–,;.")
    # Title-case pure lowercase English tags so they never look broken in UI
    if raw == raw.lower() and re.search(r"[a-z]", raw) and not re.search(r"[çğıöşü]", raw):
        acronyms = {"ai": "AI", "us": "ABD", "uk": "İngiltere", "orcl": "Oracle", "aws": "AWS", "nba": "NBA", "nfl": "NFL", "u-17": "U-17"}
        words = [acronyms.get(w, w.capitalize()) for w in words_raw[:6]]
        return " ".join(words)
    return " ".join(words_raw[:7])


def _extract_event_context(title: str, summary: str, category: str) -> str:
    blob = f" {title} {summary} ".lower()
    if any(k in blob for k in ("saldırı", "terör", "katliam", "mahkeme", "dava", "cinayet", "bombalı")):
        return "trending"
    if any(k in blob for k in ("backlash", "tepki", "tartışma", "protest", "controversy", "doubles down", "speaks out")):
        return "controversy"
    if any(k in blob for k in ("stock", "shares", "dips", "surge", "nasdaq", "bitcoin", "debt", "earnings", "tax", "vergi", "dolar", "altın", "hisse", "piyasa")):
        return "economy"
    if any(k in blob for k in (" vs ", "u-17", "match", "maç", "league", "olympic", "championship", "predictions", "live stream", "gol", "şampiyon")):
        return "sports"
    if any(k in blob for k in ("passes", "dies", "vefat", "hayatını kaybetti", "tribute", "anısına", "legacy")):
        return "tribute"
    if category in ("uzay", "bilim", "doğa"):
        return "discovery"
    if category in ("sinema", "tarih", "gizem"):
        return "story"
    return "trending"


def _resolve_local_lemonade_model(base_url: str, preferred_model: str) -> str | None:
    """Query local Lemonade server for an already-loaded or available chat model (zero cloud calls)."""
    root = base_url.rstrip("/")
    api_root = root[:-3] if root.endswith("/v1") else root
    try:
        with httpx.Client(timeout=2.5) as client:
            h = client.get(f"{api_root}/api/v1/health")
            if h.status_code == 200:
                hd = h.json()
                loaded = hd.get("model_loaded")
                if loaded:
                    return str(loaded)
                for m in hd.get("all_models_loaded") or []:
                    if m.get("type") == "llm" and m.get("model_name"):
                        return str(m["model_name"])
            r = client.get(f"{root}/models")
            if r.status_code == 200:
                data = r.json().get("data") or []
                ids = [str(m.get("id")) for m in data if m.get("id")]
                if preferred_model in ids:
                    return preferred_model
                if ids:
                    return ids[0]
    except Exception:
        return None
    return None


def generate_approaches_with_local_llm(
    *,
    title: str,
    summary: str,
    category: str,
    region: str = "TR",
    recent_hooks: list[str] | None = None,
    salt: int = 0,
    timeout_sec: float = 85.0,
) -> tuple[list[dict[str, Any]], str | None, str | None, str] | None:
    """Call local Lemonade LLM (e.g. Qwen3-Coder-30B) to write 5 genuinely topic-specific Turkish hooks & headlines.

    Strictly local-only (`127.0.0.1`). Uses compact JSON schema (~550 tokens) for fast, reliable RTX 3060 Ti inference.
    """
    cfg = get_settings()
    base_url = (cfg.lemonade_base_url or "http://127.0.0.1:13305/v1").rstrip("/")
    if not (base_url.startswith("http://127.0.0.1") or base_url.startswith("http://localhost")):
        return None

    model_id: str | None = None
    try:
        from services.factory.role_router import resolve_model_for_role
        resolved = resolve_model_for_role("fast_hooks")
        if resolved and resolved.get("available"):
            model_id = str(resolved.get("model_id") or "") or None
    except Exception:
        model_id = None
    if not model_id:
        model_id = _resolve_local_lemonade_model(base_url, cfg.lemonade_default_model)
    if not model_id:
        return None

    clean_t = sanitize_untrusted_text(title, 140)
    clean_s = sanitize_untrusted_text(summary or "", 360)
    variety_hint = f" (Tur #{salt + 1}: yeni açılar)" if salt > 0 else ""

    sys_prompt = (
        "Türkiye'nin en iyi kısa video (Shorts/Reels) senaristisin. "
        "Verilen gerçek haberdeki kişi, marka, çatışma ve verileri kullanarak DOĞAL TÜRKÇE 5 farklı kısa video kancası yaz. "
        "Ham İngilizce başlığı cümleye yapıştırma; jenerik kalıp kullanma. Sadece kısa geçerli JSON döndür."
    )
    user_prompt = (
        f"Haber: {clean_t}\nÖzet: {clean_s or '-'}\nBölge: {region}{variety_hint}\n"
        f"Kategoriler: {', '.join(PRIMARY_CATEGORIES)}\n"
        'JSON formatı (tam 5 eleman, kısa ve vurucu):\n'
        '{"title_tr":"doğal Türkçe başlık","category":"kategori","approaches":['
        '{"style":"açı adı","title":"Türkçe video başlığı","hook":"ilk 3 sn vurucu konuşma cümlesi (kişi/olay odaklı)","visual":"ilk 3 sn görsel fikri","sec":45}]}'
    )

    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.post(
                f"{base_url}/chat/completions",
                json={
                    "model": model_id,
                    "temperature": min(0.95, 0.72 + 0.06 * (salt % 3)),
                    "max_tokens": 680,
                    "enable_thinking": False,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            if resp.status_code != 200:
                return None
            content = str(((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    except Exception as exc:
        logger.info("Local Lemonade LLM unavailable or timed out for trend hooks: %s", exc)
        return None

    m = re.search(r"\{[\s\S]*\}", content)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
    except Exception:
        return None

    raw_approaches = parsed.get("approaches")
    if not isinstance(raw_approaches, list) or len(raw_approaches) < 3:
        return None

    llm_title_tr = sanitize_untrusted_text(str(parsed.get("title_tr") or ""), 120).strip() or None
    llm_cat = str(parsed.get("category") or "").strip().lower()
    if llm_cat not in PRIMARY_CATEGORIES:
        llm_cat = None

    grounding = _extract_grounding_clause(clean_t, clean_s, llm_cat or category)
    results: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_approaches[:5]):
        if not isinstance(item, dict):
            continue
        t_val = sanitize_untrusted_text(str(item.get("title") or ""), 120).strip()
        h_val = sanitize_untrusted_text(str(item.get("hook") or item.get("opening_spoken_line") or ""), 300).strip()
        if not t_val or not h_val:
            continue
        dur = item.get("sec") or item.get("target_duration_sec")
        dur_int = int(dur) if isinstance(dur, (int, float)) and 20 <= int(dur) <= 90 else 45
        aid = f"llm_approach_{idx + 1}"
        vis = sanitize_untrusted_text(str(item.get("visual") or item.get("first_visual") or ""), 220).strip() or f"{llm_title_tr or clean_t} açılış sahnesi"
        style_lbl = sanitize_untrusted_text(str(item.get("style") or item.get("style_label_tr") or f"AI Açı {idx + 1}"), 48)
        results.append(
            {
                "approach_id": aid,
                "angle_id": aid,
                "style_label_tr": style_lbl,
                "format": "STORY_EPISODE" if (llm_cat or category) in ("gizem", "tarih") and idx == 4 else "SINGLE",
                "title": t_val,
                "title_tr": t_val,
                "opening_spoken_line": h_val,
                "hook_tr": h_val,
                "first_visual": vis,
                "visual_plan": vis,
                "opening_question": f"{t_val}?",
                "promise": f"{dur_int} saniyede konunun öne çıkan boyutunu netleştirir.",
                "source_grounding": grounding,
                "target_duration_sec": dur_int,
                "rationale": f"Yerel {model_id} modeli tarafından habere özel üretildi.",
                "generator_mode": "local_llm",
                "model_name": model_id,
                "anti_repetition_adjusted": False,
            }
        )

    if len(results) < 5:
        # Pad remaining slots cleanly from structured generator if LLM emitted 3-4 items
        extra = generate_narrative_approaches(
            title=llm_title_tr or clean_t,
            summary=clean_s,
            category=llm_cat or category,
            region=region,
            recent_hooks=[r["opening_spoken_line"] for r in results] + list(recent_hooks or []),
            salt=salt,
        )
        for ex in extra:
            if len(results) >= 5:
                break
            results.append(ex)

    return results[:5], llm_title_tr, llm_cat, model_id


def _extract_number_clue(text: str) -> str | None:
    m = re.search(r"\b\d[\d.,]*\s*(?:%|bin|milyon|milyar|metre|km|yıl|derece|saat|dakika|oscar|film)?", text, re.I)
    return m.group(0).strip() if m else None


def generate_narrative_approaches(
    *,
    title: str,
    summary: str,
    category: str,
    region: str = "TR",
    recent_hooks: list[str] | None = None,
    salt: int = 0,
) -> list[dict[str, Any]]:
    """Generate >= 5 genuinely distinct, non-template narrative approaches with anti-repetition dedupe.

    Every approach strictly separates:
    - `title` (editorial headline)
    - `opening_spoken_line` (first spoken hook — NEVER repeats title verbatim!)
    - `first_visual` (concrete 3D opening frame)
    - `opening_question` (curiosity tension question)
    - `promise` (what viewer learns/gets in <= 45-60s)
    - `source_grounding` (real source note)
    - `target_duration_sec`
    - `rationale`
    - `generator_mode` (honest label: `topic_grounded_structured` or `local_llm`)
    """
    clean_t = sanitize_untrusted_text(title, 100)
    subj = _format_clean_subject(clean_t, summary)
    grounding = _extract_grounding_clause(clean_t, summary, category)
    num_clue = _extract_number_clue(f"{clean_t} {summary}")
    event_ctx = _extract_event_context(clean_t, summary, category)
    existing_pool = list(recent_hooks or [])

    # Event-specific instant Turkish hooks (zero generic physics templates on games/finance/sports!)
    ctx_openers: dict[str, list[dict[str, Any]]] = {
        "controversy": [
            {
                "approach_id": "conflict_core",
                "style_label_tr": "Tepki ve Çatışma",
                "format": "SINGLE",
                "title": f"{subj}: Tepkiler Neden Büyüdü?",
                "opening_spoken_line": f"Topluluk ayağa kalktı ama karar değişmiyor — {subj} gündeminde ipleri geren asıl hamle ne?",
                "alt_openers": [f"{subj} tartışmasında taraflar tamamen ikiye bölündü; işte krizin fitilini ateşleyen açıklama."],
                "first_visual": f"{subj} gündemindeki karşıt tepkileri ikiye bölen yüksek kontrastlı editoryal sahne",
                "opening_question": f"{subj} kararında geri adım atılmazsa ne değişecek?",
                "promise": "40 saniyede tartışmanın iki tarafını ve gerçek gerekçeyi özetler.",
                "target_duration_sec": 40,
                "rationale": "Çatışma ve kullanıcı tepkisi içeren gündemlerde yüksek yorum etkileşimi sağlar.",
            },
            {
                "approach_id": "decision_maker",
                "style_label_tr": "Karar Verici & Strateji",
                "format": "SINGLE",
                "title": f"{subj}: Bu Israrın Arkasındaki Hesap",
                "opening_spoken_line": f"Bu kadar tepkiye rağmen aynı çizgide kalmak tesadüf değil; {subj} kararında masadaki asıl hesap başka.",
                "alt_openers": [f"Herkes tepkiyi konuşuyor ama {subj} hamlesinin uzun vadeli stratejisini çok az kişi fark etti."],
                "first_visual": "Strateji masasında kilit kararın artı-eksi dengesini gösteren 3B grafik sahnesi",
                "opening_question": "Kısa vadeli tepkiye rağmen bu risk neden göze alınıyor?",
                "promise": "Olayın perde arkasındaki ekonomik ve stratejik motivasyonu açar.",
                "target_duration_sec": 45,
                "rationale": "Yüzeysel haber yerine stratejik analiz sunarak kaydetme oranını artırır.",
            },
            {
                "approach_id": "user_impact",
                "style_label_tr": "Kullanıcıya Etkisi",
                "format": "SINGLE",
                "title": f"{subj} Seni Doğrudan Nasıl Etkileyecek?",
                "opening_spoken_line": f"Gündemdeki {subj} gelişmesi sadece bir manşet değil; yakın zamanda deneyimimizi doğrudan değiştirecek 3 sonuç doğuruyor.",
                "alt_openers": [f"{subj} tartışması bittiğinde kazanan kim olacak, kaybeden kim?"],
                "first_visual": "Eski deneyim ile yeni dönemi yan yana kıyaslayan 3B bölünmüş ekran",
                "opening_question": "Bu değişim günlük deneyimi iyileştirecek mi yoksa bozacak mı?",
                "promise": "İzleyiciyi doğrudan ilgilendiren 3 somut sonucu sıralar.",
                "target_duration_sec": 45,
                "rationale": "Kişisel etki odaklı açılışlar izlenme süresini yükseltir.",
            },
            {
                "approach_id": "fact_timeline",
                "style_label_tr": "Kronoloji & Kaynak",
                "format": "SINGLE",
                "title": f"45 Saniyede {subj} Olayının Özeti",
                "opening_spoken_line": f"Kafa karıştıran söylentileri geçelim: {subj} konusunda kaynaklara yansıyan net tablo tam olarak şöyle.",
                "alt_openers": [f"{subj} olayında ne söylendi, ne yaşandı? Üç maddede doğrulanmış kronoloji."],
                "first_visual": "Zaman çizgisi üstünde kilit açıklamaları vurgulayan 3B haber stüdyosu",
                "opening_question": "Krizin dönüm noktası tam olarak hangi açıklamayla geldi?",
                "promise": "Söylentiden arındırılmış, kaynağa dayalı hızlı özet sunar.",
                "target_duration_sec": 40,
                "rationale": "Gündemi hızlı kavramak isteyen izleyici için yüksek tamamlama sağlar.",
            },
            {
                "approach_id": "community_poll",
                "style_label_tr": "İzleyiciye Soru & Senaryo",
                "format": "SINGLE",
                "title": f"{subj}: Haklı Taraf Kim?",
                "opening_spoken_line": f"Bir tarafta yenilik savunucuları, diğer tarafta sert itirazlar — {subj} konusunda sen hangi taraftasın?",
                "alt_openers": [f"Bu karar senin elinde olsaydı {subj} krizinde geri adım atar mıydın, yoksa devam mı ederdin?"],
                "first_visual": "İki zıt görüşü simgeleyen amber ve buz mavisi 3B karar kartı",
                "opening_question": "Bu süreç sektörün yeni standardı mı olacak yoksa geri mi çekilecek?",
                "promise": "İki olasılığı tartıp finalde izleyiciyi yoruma davet eder.",
                "target_duration_sec": 50,
                "rationale": "Tartışmalı gündemde doğal yorum etkileşimi oluşturur.",
            },
        ],
        "economy": [
            {
                "approach_id": "market_shock",
                "style_label_tr": "Piyasa Hareketi & Neden",
                "format": "SINGLE",
                "title": f"{subj}: Piyasaları Sarsan Gelişme",
                "opening_spoken_line": (
                    f"Gündemdeki {num_clue} rakamı tesadüf değil — {subj} haberi yatırımcıların dengesini neden bir anda değiştirdi?"
                    if num_clue
                    else f"Piyasa grafiklerinde sert kırılma var: {subj} gelişmesinin arkasında tek bir kritik tetikleyici yatıyor."
                ),
                "alt_openers": [f"Yatırımcılar bu sabah {subj} haberine kilitlendi; işte tabloyu tersine çeviren ana neden."],
                "first_visual": "Koyu stüdyoda yükselen-düşen 3B piyasa grafiği ve kilit sayı vurgusu",
                "opening_question": "Bu hamle geçici bir dalga mı, yoksa daha büyük bir trendin başlangıcı mı?",
                "promise": "Finansal jargona boğmadan piyasa tepkisinin nedenini açıklar.",
                "target_duration_sec": 40,
                "rationale": "Ekonomi/hisse gündeminde net neden-sonuç merakı kurar.",
            },
            {
                "approach_id": "numbers_decoded",
                "style_label_tr": "Rakamların Tercümesi",
                "format": "SINGLE",
                "title": f"{subj}: Rakamlar Aslında Ne Söylüyor?",
                "opening_spoken_line": f"Manşetteki sayı büyük görünüyor ama {subj} verisini günlük ölçeğe indirince gerçek resim çok daha net ortaya çıkıyor.",
                "alt_openers": [f"Bilanço ve vergi başlıkları karmaşık durur; gel {subj} haberini 3 basit kıyasla çözelim."],
                "first_visual": "İki ölçek sütununu karşılaştıran temiz 3B veri anıtı",
                "opening_question": "Bu gelişme hane bütçesini ve şirketleri nasıl etkileyecek?",
                "promise": "Soyut ekonomi verisini anlaşılır karşılaştırmaya çevirir.",
                "target_duration_sec": 45,
                "rationale": "Veri okuryazarlığı arayan izleyicide yüksek kaydetme oranı verir.",
            },
            {
                "approach_id": "winners_losers",
                "style_label_tr": "Kazananlar ve Kaybedenler",
                "format": "SINGLE",
                "title": f"{subj} Sonrası Kim Kazanır, Kim Kaybeder?",
                "opening_spoken_line": f"Her büyük ekonomi kararında denge yer değiştirir; {subj} hamlesinde en çok etkilenecek iki taraf belli oldu.",
                "alt_openers": [f"{subj} gelişmesi tek bir sektörü değil, zincirleme biçimde rakipleri de harekete geçirdi."],
                "first_visual": "İki sektör sütununun ağırlık değişimini gösteren 3B terazi",
                "opening_question": "Bu tablodan avantaj çıkaracak aktörler hangileri?",
                "promise": "Zincirleme sektör etkisini 45 saniyede haritalar.",
                "target_duration_sec": 45,
                "rationale": "Karşılaştırmalı analiz izleyiciyi sonuna kadar tutar.",
            },
            {
                "approach_id": "risk_check",
                "style_label_tr": "Risk ve Beklenti",
                "format": "SINGLE",
                "title": f"{subj}: Gözden Kaçan Risk Sinyali",
                "opening_spoken_line": f"Herkes bugünkü fiyata bakıyor ama {subj} dosyasında gelecek çeyreği belirleyecek asıl sinyal başka satırda.",
                "alt_openers": [f"Uzmanların {subj} konusunda özellikle uyardığı o tek detayı inceleyelim."],
                "first_visual": "Büyüteç ışığı altında öne çıkan kilit finansal gösterge",
                "opening_question": "Piyasa bu riski şimdiden fiyatladı mı?",
                "promise": "Yatırım tavsiyesi vermeden haberdeki temel risk ve fırsat dengesini sunar.",
                "target_duration_sec": 45,
                "rationale": "Bilinçli izleyici kitlesinde güven ve paylaşım üretir.",
            },
            {
                "approach_id": "big_picture",
                "style_label_tr": "Büyük Resim",
                "format": "SINGLE",
                "title": f"{subj} Neden Daha Büyük Bir Dönüşümün Parçası?",
                "opening_spoken_line": f"{subj} tek başına bir günlük haber gibi görünse de, son bir yıldaki büyük ekonomik eğilimin en net parçası.",
                "alt_openers": [f"Bugün {subj} ile konuşulan başlık, önümüzdeki yılın en büyük tartışmasına zemin hazırlıyor."],
                "first_visual": "Yıllık trend çizgisinin bugünkü kırılma noktasına odaklanan sinematik plan",
                "opening_question": "Önümüzdeki aylarda benzer adımlar başka yerlerde de gelir mi?",
                "promise": "Tekil haberi makro bağlama oturtur.",
                "target_duration_sec": 50,
                "rationale": "Uzun ömürlü, gündem geçse de izlenen içerik sağlar.",
            },
        ],
        "sports": [
            {
                "approach_id": "match_tactics",
                "style_label_tr": "Maç Analizi & Taktik",
                "format": "SINGLE",
                "title": f"{subj}: Maçın Kaderini Belirleyecek Detay",
                "opening_spoken_line": f"Kağıt üstünde favori konuşuluyor ama {subj} karşılaşmasında sonucu belirleyecek asıl taktik düğüm orta sahada.",
                "alt_openers": [f"Skor tahminlerini bir kenara bırak; {subj} mücadelesinde gözlerin çevrileceği 3 kritik eşleşme var."],
                "first_visual": "Koyu stadyum ışığı altında 3B taktik saha dizilimi",
                "opening_question": "Hangi taraf ilk kırılmayı yaratacak?",
                "promise": "40 saniyede karşılaşmanın öne çıkan taktik ve form detaylarını verir.",
                "target_duration_sec": 40,
                "rationale": "Spor izleyicisi hızlı taktik öngörüye yüksek ilgi gösterir.",
            },
            {
                "approach_id": "form_stats",
                "style_label_tr": "Form & İstatistik Kıyas",
                "format": "SINGLE",
                "title": f"{subj}: Son Maçların Sayıları Ne Diyor?",
                "opening_spoken_line": f"Son haftaların verileri yan yana konunca {subj} eşleşmesinde beklenmedik bir üstünlük ortaya çıkıyor.",
                "alt_openers": [f"{subj} öncesi istatistikler taraftarların düşündüğünden çok farklı bir tablo çiziyor."],
                "first_visual": "İki takımın hız ve skor metriklerini karşılaştıran 3B pano",
                "opening_question": "Saha içi istatistik bu kez sonucu doğrulayacak mı?",
                "promise": "Söylenti yerine son form ve eşleşme dengesini özetler.",
                "target_duration_sec": 40,
                "rationale": "Maç öncesi tahmin ve yorum etkileşimini tetikler.",
            },
            {
                "approach_id": "key_player",
                "style_label_tr": "Öne Çıkan İsim",
                "format": "SINGLE",
                "title": f"{subj}: Herkesin Gözü Bu İsimde",
                "opening_spoken_line": f"Büyük karşılaşmalar tek bir anla çözülür — {subj} gündeminde tüm baskıyı omuzlayan kilit hikâyeye bakalım.",
                "alt_openers": [f"{subj} sahnesinde bir anlık refleks bütün turnuva hikâyesini değiştirebilir."],
                "first_visual": "Spot ışığı altında dinamik spor silüeti ve tempo sayacı",
                "opening_question": "Büyük sahne baskısında kim öne çıkacak?",
                "promise": "Karşılaşmayı insan hikâyesi ve rekabet gerilimi üzerinden anlatır.",
                "target_duration_sec": 45,
                "rationale": "Duygusal rekabet anlatısı spor içeriklerinde paylaşım getirir.",
            },
            {
                "approach_id": "upset_angle",
                "style_label_tr": "Sürpriz Senaryosu",
                "format": "SINGLE",
                "title": f"{subj} Eşleşmesinde Sürpriz Nasıl Gelir?",
                "opening_spoken_line": f"Herkes tek bir senaryoya kilitlendi ama {subj} mücadelesinde planları bozabilecek gizli bir senaryo var.",
                "alt_openers": [f"Favori görülen tarafın en zayıf karnı: {subj} karşılaşmasında sürprizin anahtarı."],
                "first_visual": "Hızlı kontra atak çizgisiyle kırılan 3B savunma hattı",
                "opening_question": "Beklenmeyen skor hangi dakikalarda gelebilir?",
                "promise": "Alternatif maç senaryosunu net adımlarla kurar.",
                "target_duration_sec": 45,
                "rationale": "Karşıt görüş sunarak yorum tartışması başlatır.",
            },
            {
                "approach_id": "fan_prediction",
                "style_label_tr": "Skor Tahmini & Tartışma",
                "format": "SINGLE",
                "title": f"{subj}: Senin Tahminin Ne?",
                "opening_spoken_line": f"İki farklı oyun tarzı karşı karşıya — {subj} sonunda sevinen taraf sence hangisi olacak?",
                "alt_openers": [f"Turnuva temposu yükseldi: {subj} için en gerçekçi senaryoyu 35 saniyede tartalım."],
                "first_visual": "İki tarafın amblem renkleriyle aydınlanan 3B skor panosu",
                "opening_question": "Skor tahminin ne ve kilit an hangi dakikada gelir?",
                "promise": "Hızlı özet sonrası izleyiciden skor tahmini ister.",
                "target_duration_sec": 35,
                "rationale": "Kısa ve yüksek yorum potansiyelli spor formatı.",
            },
        ],
    }

    if event_ctx in ctx_openers:
        variant_openers = [
            {**item, "source_grounding": grounding}
            for item in ctx_openers[event_ctx]
        ]
    else:
        # Domain-grounded first visuals & concrete framing for discovery/cinema/history/general
        visual_bank: dict[str, tuple[str, str, str, str, str]] = {
            "uzay": (
                "Tam tutulma korona halkası ve elmas yüzük parlaması yakın çekimi",
                "Dünya etrafında 5.1° eğik dönen Ay yörünge düzlemi 3B diyagramı",
                "Yörüngeden kıta üstünde hızla kayan karanlık umbra gölgesi",
                "Güneş ve Ay'ın 400× ölçek-mesafe hizalanması karşılaştırması",
                "Karanlık gökyüzünde aniden açılan yıldız haritası ve gözlem noktası",
            ),
            "sinema": (
                "35mm projeksiyon odasında dönen pirinç makaralar ve sıcak ışık hüzmesi",
                "Boş tiyatro sahnesinde tek tepe spotu ve klaket kapanışı",
                "Karanlık stüdyoda kıvrılarak akan 35mm selüloit film şeridi kareleri",
                "Altın ödül silüeti ve yakın plan kamera merceği odak geçişi",
                "Klasik sinema koltuklarından perdeye uzanan nostaljik takip çekimi",
            ),
            "doğa": (
                "Zifiri derinlikte keşif aracı projektörlerinin aydınlattığı uçurum duvarı",
                "Biyolüminesan ışık halkalarının karanlık suda yayıldığı makro plan",
                "Hidrotermal bacadan yükselen sıcak mineral bulutu ve deniz tabanı",
                "Yüzeyden 10.900 metre derine inen 3B dikey basınç ölçeği",
                "Okyanus tabanından uzak mavi yüzeye yükselen kabarcık hattı",
            ),
            "tarih": (
                "Sisli ufukta yükselen perçinli dönem gemisi ve sıcak fener ışığı",
                "Eski arşiv kronolojisinde kilit tarihin öne çıktığı 3B zaman katmanı",
                "Dönem haritası üstünde rota ve strateji kırılma noktasının canlandırması",
                "İki kritik tarihsel kararın görsel karşılaştırma sahnesi",
                "Arşiv ışığı altında son karar anına odaklanan dramatik kapanış",
            ),
            "teknoloji": (
                "Koyu grafit stüdyoda dönen optik prizma ve buz mavisi veri halkası",
                "Sistemin iç işleyişini katman katman ayıran 3B mekanizma şeması",
                "Önceki nesil ile yeni eşiğin somut hız ve ölçek kıyaslaması",
                "Gerçek kullanım senaryosunda tek kritik darboğazın çözülüş anı",
                "Kullanıcı alışkanlığını değiştiren kırılma noktasının yakın çekimi",
            ),
        }
        v1, v2, v3, v4, v5 = visual_bank.get(
            category,
            (
                f"{subj} konusunun merkezindeki ana unsura yaklaşan koyu sinema kadrajı",
                f"{subj} olayının üç aşamasını gösteren net 3B akış diyagramı",
                f"{subj} hikâyesindeki dönüm noktasına odaklanan portre ışığı",
                f"{subj} bilgisini günlük ölçekle yan yana koyan 3B karşılaştırma sahnesi",
                f"{subj} hakkında en çok merak edilen soruyu açan kontrast sahne",
            ),
        )
        scale_hook = (
            f"{subj} haberindeki {num_clue} rakamı küçük gibi görünse de bütün tabloyu değiştiren eşik tam burası."
            if num_clue
            else f"{subj} ilk bakışta sıradan bir başlık gibi duruyor ama yakından bakınca neden herkesin konuştuğu ortaya çıkıyor."
        )
        variant_openers = [
            {
                "approach_id": "paradox_curiosity",
                "style_label_tr": "Merak & Kırılma Anı",
                "format": "SINGLE",
                "title": f"{subj}: Herkesin Gözden Kaçırdığı Ayrıntı",
                "opening_spoken_line": f"Gündemdeki {subj} başlığına herkes bir açıdan bakıyor ama asıl şaşırtıcı ayrıntı olayın içinde gizli.",
                "alt_openers": [f"{subj} hakkında konuşulanların ötesinde, kayıtlara yansıyan çok daha çarpıcı bir detay var."],
                "first_visual": v1,
                "opening_question": f"{subj} neden bir anda bu kadar konuşulmaya başladı?",
                "promise": "40 saniyede konunun en çarpıcı ve doğrulanmış yönünü netleştirir.",
                "source_grounding": grounding,
                "target_duration_sec": 40,
                "rationale": "İlk 3 saniyede net merak boşluğu kurar.",
            },
            {
                "approach_id": "mechanism_visual",
                "style_label_tr": "3 Adımda Perde Arkası",
                "format": "SINGLE",
                "title": f"{subj}: Hikâyenin Perde Arkası",
                "opening_spoken_line": f"Gündemdeki {subj} adını çok duyuyoruz; peki bu yükselişin arkasındaki gerçek hikâye ne?",
                "alt_openers": [f"{subj} konusunu tek solukta anlamak için önce olayı başlatan ilk kırılma noktasına bakalım."],
                "first_visual": v2,
                "opening_question": f"{subj} sürecinde dönüm noktasını yaratan adım hangisiydi?",
                "promise": "Konuyu 3 akıcı ve somut aşamada görselleştirir.",
                "source_grounding": grounding,
                "target_duration_sec": 45,
                "rationale": "Adım adım özet formatı kaydetme oranını artırır.",
            },
            {
                "approach_id": "human_turning_point",
                "style_label_tr": "İnsan & Dönüm Noktası",
                "format": "SINGLE",
                "title": f"{subj}: Karar Anı ve İnsan Hikâyesi",
                "opening_spoken_line": f"{subj} sadece bir başlık değil; arkasında herkesin merak ettiği kritik bir karar ve insan hikâyesi var.",
                "alt_openers": [f"Perde arkasında yaşananlar açığa çıkınca {subj} hikâyesi bambaşka bir anlam kazanıyor."],
                "first_visual": v3,
                "opening_question": f"{subj} hikâyesinde yönü değiştiren asıl an neydi?",
                "promise": "Haberin insan boyutunu empati kurulabilir şekilde anlatır.",
                "source_grounding": grounding,
                "target_duration_sec": 50,
                "rationale": "Biyografi, kültür ve sinema konularında yüksek etkileşim üretir.",
            },
            {
                "approach_id": "scale_evidence",
                "style_label_tr": "Somut Kanıt & Ölçek",
                "format": "SINGLE",
                "title": f"{subj}: Somut Verilerle Kıyaslama",
                "opening_spoken_line": scale_hook,
                "alt_openers": [f"{subj} konusunda kaynaklara yansıyan gerçek ölçüyü yan yana koyduğumuzda fark hemen ortaya çıkıyor."],
                "first_visual": v4,
                "opening_question": f"{subj} somut verilerle kıyaslandığında ne anlama geliyor?",
                "promise": "Doğrulanmış veriyi akılda kalıcı görsel kıyaslamaya dönüştürür.",
                "source_grounding": grounding,
                "target_duration_sec": 40,
                "rationale": "Görsel şaşkınlık ve güven yaratır.",
            },
            {
                "approach_id": "myth_twist_story",
                "style_label_tr": "Ezber Bozan Açı / Seri",
                "format": "STORY_EPISODE" if category in ("gizem", "tarih") else "SINGLE",
                "title": f"{subj}: Bundan Sonra Ne Olacak?",
                "opening_spoken_line": f"İlk tepkiler verildi ama {subj} dosyasında asıl kritik soru henüz sorulmadı: bundan sonraki adım ne?",
                "alt_openers": [f"Eğer {subj} konusunun burada kapandığını sanıyorsan, sonraki aşama seni şaşırtacak."],
                "first_visual": v5,
                "opening_question": f"{subj} konusunda sıradaki büyük gelişme ne olabilir?",
                "promise": "Gelecek senaryolarını açar ve izleyiciyi tartışmaya davet eder.",
                "source_grounding": grounding,
                "target_duration_sec": 50,
                "rationale": "Yorum etkileşimini ve devam videosu merakını yükseltir.",
            },
        ]

    # Enforce anti-repetition against last 100 stored hooks + internal uniqueness across the 5 approaches!
    final_approaches: list[dict[str, Any]] = []
    used_lines = list(existing_pool)
    for idx, item in enumerate(variant_openers):
        candidates = [item["opening_spoken_line"], *item["alt_openers"]]
        # Rotate start index when user explicitly clicks "Yeni yaklaşımlar üret" (salt > 0)
        if salt > 0:
            shift = salt % len(candidates)
            candidates = candidates[shift:] + candidates[:shift]

        chosen = candidates[0]
        deduped_note = False
        for cand in candidates:
            max_sim = max((hook_similarity_score(cand, prev) for prev in used_lines), default=0.0)
            if max_sim < 0.58 and hook_similarity_score(cand, item["title"]) < 0.65:
                chosen = cand
                break
        else:
            # Synthesize a fresh subject+grounding opening line if all 3 variants overlapped with history
            chosen = f"{subj} dosyasında {grounding[:90].rstrip('.')} — peki bu ayrıntı neyi değiştiriyor?"
            deduped_note = True

        used_lines.append(chosen)
        final_approaches.append(
            {
                "approach_id": item["approach_id"],
                "angle_id": item["approach_id"],  # backward-compatible alias
                "style_label_tr": item["style_label_tr"],
                "format": item["format"],
                "title": item["title"],
                "title_tr": item["title"],  # backward-compatible alias
                "opening_spoken_line": chosen,
                "hook_tr": chosen,  # backward-compatible alias
                "first_visual": item["first_visual"],
                "visual_plan": item["first_visual"],  # backward-compatible alias
                "opening_question": item["opening_question"],
                "promise": item["promise"],
                "source_grounding": item["source_grounding"],
                "target_duration_sec": item["target_duration_sec"],
                "rationale": item["rationale"],
                "generator_mode": "topic_grounded_structured",
                "anti_repetition_adjusted": deduped_note,
            }
        )
    return final_approaches


def _detect_risk_flags(title: str, summary: str, source_type: str) -> list[str]:
    blob = f"{title} {summary}".lower()
    flags: list[str] = []
    if any(k in blob for k in ("söylenti", "iddia", "doğrulanmamış", "rumor", "unverified", "sızdı", "leaked")):
        flags.append("fact_check_required")
    if any(k in blob for k in ("telif", "copyright", "belirsiz lisans", "klip")):
        flags.append("license_ambiguity_review")
    if source_type == "MANUAL_IMPORT" and not flags and len(summary.strip()) < 15:
        flags.append("insufficient_source_context")
    return flags


_EDITORIAL_RSS_KEYS = frozenset(
    {"bbc_turkce_rss", "trt_bilim_rss", "nasa_breaking_rss", "sciencedaily_top_rss"}
)


def _compute_opportunity_score(
    *,
    metric_value: float,
    source_type: str,
    delta_pct: float | None,
    cross_source_hits: int,
    title: str,
    category: str,
    freshness_hours: float | None = None,
    snapshot_count: int = 1,
    summary: str = "",
    source_key: str = "",
) -> tuple[float, float, dict[str, Any]]:
    fh = 2.0 if freshness_hours is None else max(0.0, float(freshness_hours))
    freshness = round(max(4.0, min(20.0, 20.0 - fh * 0.65)), 1)

    if delta_pct is not None:
        if delta_pct >= 50:
            velocity = 20.0
        elif delta_pct >= 15:
            velocity = 16.0
        elif delta_pct >= 0:
            velocity = 11.0
        else:
            velocity = 5.0
    else:
        velocity = 6.0

    channel_fit = 18.0 if category in ("uzay", "bilim", "teknoloji", "sinema", "doğa", "gizem", "tarih") else 14.0
    if len(title.split()) < 2:
        channel_fit = max(8.0, channel_fit - 3.0)

    log_sig = math.log10(max(10.0, metric_value + 1.0))
    saturation = round(max(6.0, min(20.0, 20.0 - max(0.0, log_sig - 4.8) * 4.5)), 1)

    sk_low = (source_key or "").lower()
    is_editorial_rss = sk_low in _EDITORIAL_RSS_KEYS
    is_wikimedia = sk_low.startswith("wikimedia_")

    source_trust = 19.5 if is_editorial_rss else (18.0 if source_type == "LIVE_API" else (16.5 if source_type == "LIVE_RSS" else 11.0))
    source_trust = round(min(20.0, source_trust + min(3.5, max(0, cross_source_hits - 1) * 2.0)), 1)

    editorial_bonus = 0.0
    if is_editorial_rss:
        editorial_bonus = 11.0 if len((summary or "").strip()) >= 80 else 7.0
    elif len((summary or "").strip()) >= 80 and "wikipedia görüntülenme:" not in (summary or "").lower():
        editorial_bonus = 4.0

    if delta_pct is not None or snapshot_count >= 2:
        confidence = min(0.95, 0.68 + 0.08 * min(3, cross_source_hits))
    else:
        confidence = min(0.54, 0.42 + 0.06 * min(2, cross_source_hits))

    raw_total = freshness + velocity + channel_fit + saturation + source_trust + editorial_bonus
    if is_editorial_rss:
        rss_floor = 74.0 + min(14.0, (max(0.0, metric_value) / 120.0) * 14.0) + (4.0 if len((summary or "").strip()) >= 80 else 0.0)
        raw_total = max(raw_total, rss_floor)
    elif is_wikimedia and (delta_pct is None or delta_pct < 40.0):
        raw_total = min(raw_total, 76.0)

    total = round(min(99.0, max(15.0, raw_total)), 1)
    breakdown = {
        "freshness": freshness,
        "velocity": velocity,
        "channel_fit": channel_fit,
        "saturation": saturation,
        "source_trust": source_trust,
        "verified_delta_pct": delta_pct,
        "insufficient_data": delta_pct is None and snapshot_count < 2,
    }
    return total, round(confidence, 2), breakdown


class TrendRadarService:
    """Manages real trend sources, UTC snapshots, honest momentum deltas, 11 categories, and >=5 narrative approaches."""

    def ensure_default_sources(self, db: Session) -> list[TrendSource]:
        existing = {s.adapter_key: s for s in db.execute(select(TrendSource)).scalars().all()}
        defaults = [
            ("google_trends_rss_tr", "Google Trends RSS (TR)", "search_trends", True, False, {"region": "TR", "language": "tr"}),
            ("google_trends_rss_us", "Google Trends RSS (US)", "search_trends", True, False, {"region": "US", "language": "en"}),
            ("wikimedia_top_tr", "Wikimedia Pageviews (tr.wikipedia)", "knowledge_spikes", True, False, {"region": "TR", "language": "tr"}),
            ("wikimedia_top_en", "Wikimedia Pageviews (en.wikipedia)", "knowledge_spikes", True, False, {"region": "GLOBAL", "language": "en"}),
            ("bbc_turkce_rss", "BBC Türkçe RSS", "news_rss", True, False, {"region": "TR", "language": "tr"}),
            ("trt_bilim_rss", "TRT Haber Bilim-Teknoloji RSS", "science_rss", True, False, {"region": "TR", "language": "tr"}),
            ("nasa_breaking_rss", "NASA Breaking News RSS", "science_rss", True, False, {"region": "GLOBAL", "language": "en"}),
            ("sciencedaily_top_rss", "ScienceDaily Top Science RSS", "science_rss", True, False, {"region": "GLOBAL", "language": "en"}),
            ("youtube_api_v3_tr", "YouTube Data API v3 (TR)", "video_platform", False, True, {"region": "TR", "language": "tr"}),
            ("manual_csv_import", "Manuel URL / CSV İçe Aktarım", "manual", True, False, {"region": "TR", "language": "tr"}),
        ]
        changed = False
        for key, name, cat, enabled, req_key, cfg in defaults:
            if key not in existing:
                src = TrendSource(
                    adapter_key=key,
                    display_name=name,
                    category=cat,
                    enabled=enabled,
                    requires_api_key=req_key,
                    health_status="ready" if enabled else "needs_api_key",
                    config_json=cfg,
                )
                db.add(src)
                existing[key] = src
                changed = True
        if changed:
            db.flush()
        return list(existing.values())

    def _get_youtube_api_key(self, db: Session) -> str | None:
        row = db.get(LocalSetting, "trends.youtube_api_key")
        if row and isinstance(row.value_json, dict):
            return str(row.value_json.get("api_key") or "").strip() or None
        return None

    def _load_recent_hooks(self, db: Session, limit: int = 100) -> list[str]:
        rows = (
            db.execute(select(TopicCandidate).order_by(desc(TopicCandidate.last_observed_at)).limit(40))
            .scalars()
            .all()
        )
        hooks: list[str] = []
        for r in rows:
            for ang in (r.angles_json or []):
                line = str(ang.get("opening_spoken_line") or ang.get("hook_tr") or "").strip()
                if line:
                    hooks.append(line)
                    if len(hooks) >= limit:
                        return hooks
        return hooks

    def fetch_live_radar(
        self,
        db: Session,
        *,
        regions: list[str] | None = None,
        include_rss: bool = True,
        actor: str = "local_user",
    ) -> dict[str, Any]:
        self.ensure_default_sources(db)
        reg_set = {r.upper() for r in (regions or ["TR", "GLOBAL"])}
        tasks = []
        if "TR" in reg_set:
            tasks.append(("google_tr", lambda: fetch_google_trends_rss("TR")))
            tasks.append(("wiki_tr", lambda: fetch_wikimedia_pageviews("TR")))
        if "US" in reg_set or "GLOBAL" in reg_set:
            tasks.append(("google_us", lambda: fetch_google_trends_rss("US")))
            tasks.append(("wiki_en", lambda: fetch_wikimedia_pageviews("GLOBAL")))
        if include_rss:
            for feed in PERMITTED_RSS_FEEDS:
                if feed["region"] in reg_set or feed["region"] == "GLOBAL":
                    tasks.append((feed["source_key"], lambda f=feed: fetch_permitted_rss_feed(f)))

        yt_key = self._get_youtube_api_key(db)
        yt_geo = "TR" if "TR" in reg_set else "US"
        tasks.append(("youtube", lambda: fetch_youtube_most_popular(yt_key, yt_geo)))

        adapter_results: list[AdapterFetchResult] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(fn) for _, fn in tasks]
            for fut in futures:
                adapter_results.append(fut.result())

        now_utc = datetime.now(timezone.utc)
        all_items: list[RawTrendItem] = []
        filtered_noise_count = 0
        source_reports: list[dict[str, Any]] = []

        for res in adapter_results:
            src = db.execute(select(TrendSource).where(TrendSource.adapter_key == res.source_key)).scalar_one_or_none()
            if src is None:
                src = TrendSource(
                    adapter_key=res.source_key,
                    display_name=res.source_name,
                    category="discovery",
                    enabled=True,
                )
                db.add(src)
                db.flush()

            src.health_status = res.status.lower()
            if res.status == "LIVE_OK":
                src.last_success_at = now_utc
                src.last_error = None
            else:
                src.last_error = res.message

            if res.status == "LIVE_OK" and res.items:
                for it in res.items:
                    ckey = _normalize_cluster_key(it.title)
                    snap = TrendSnapshot(
                        source_key=res.source_key,
                        external_id=ckey,
                        url=it.url[:600] if it.url else None,
                        observed_at_utc=now_utc,
                        title=it.title[:320],
                        category=it.category[:64],
                        region=it.region[:16],
                        language=it.language[:16],
                        metric_name=it.metric_label[:48],
                        metric_value=it.metric_value,
                        available_metrics_json={
                            "source_name": it.source_name,
                            "source_type": it.source_type,
                            "extra": it.extra,
                        },
                        license_or_terms="public_rss_or_open_api",
                        freshness_hours=0.0,
                        confidence=0.82 if it.source_type == "LIVE_API" else 0.75,
                        raw_snippet_sanitized=it.summary[:500],
                    )
                    db.add(snap)
                for it in res.items:
                    if is_editorial_noise_topic(it.title, it.summary, it.source_key)[0]:
                        filtered_noise_count += 1
                    else:
                        all_items.append(it)

            source_reports.append(
                {
                    "source_key": res.source_key,
                    "source_name": res.source_name,
                    "status": res.status,
                    "item_count": len(res.items),
                    "fetched_at_utc": res.fetched_at_utc,
                    "message": res.message,
                    "http_status": res.http_status,
                }
            )

        db.flush()
        key_hits: dict[str, int] = {}
        for it in all_items:
            k = _normalize_cluster_key(it.title)
            key_hits[k] = key_hits.get(k, 0) + 1

        upserted = self._upsert_candidates(db, all_items, key_hits=key_hits, now_utc=now_utc)
        record_audit(
            db,
            action="trends.fetch_live",
            entity_type="trend_radar",
            entity_id="radar",
            actor=actor,
            detail={
                "live_sources_ok": sum(1 for r in source_reports if r["status"] == "LIVE_OK"),
                "items_fetched": len(all_items),
                "candidates_upserted": len(upserted),
            },
        )
        db.commit()

        return {
            "fetched_at_utc": now_utc.isoformat(),
            "live_sources_ok": sum(1 for r in source_reports if r["status"] == "LIVE_OK"),
            "total_items_fetched": len(all_items),
            "filtered_noise_count": filtered_noise_count,
            "candidates_updated": len(upserted),
            "sources": source_reports,
            "platform_capabilities": PLATFORM_CAPABILITY_STATUS,
            "candidates": upserted[:30],
        }

    def _upsert_candidates(
        self,
        db: Session,
        items: list[RawTrendItem],
        *,
        key_hits: dict[str, int],
        now_utc: datetime,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        recent_hooks = self._load_recent_hooks(db, limit=100)

        merged_clusters: list[tuple[RawTrendItem, list[RawTrendItem]]] = []
        for item in items:
            matched = False
            for primary, group in merged_clusters:
                if _titles_near_duplicate(primary.title, item.title):
                    group.append(item)
                    matched = True
                    break
            if not matched:
                merged_clusters.append((item, [item]))

        for item, group in merged_clusters:
            ckey = _normalize_cluster_key(item.title)
            cross_hits = max(key_hits.get(ckey, 1), len({g.source_key for g in group}))

            existing = db.execute(
                select(TopicCandidate).where(TopicCandidate.cluster_key == ckey)
            ).scalar_one_or_none()
            prev_bd = dict(existing.score_breakdown_json or {}) if existing else {}

            snaps = (
                db.execute(
                    select(TrendSnapshot)
                    .where(TrendSnapshot.external_id == ckey)
                    .order_by(desc(TrendSnapshot.observed_at_utc))
                    .limit(10)
                )
                .scalars()
                .all()
            )
            snapshot_count = max(1, len(snaps))
            delta_pct: float | None = None
            momentum_status = "first_observation_only"

            if len(snaps) >= 2:
                latest_v = float(snaps[0].metric_value or 0.0)
                prev_v = float(snaps[1].metric_value or 0.0)
                if prev_v > 0:
                    delta_pct = round(((latest_v - prev_v) / prev_v) * 100.0, 2)
                    momentum_status = "verified_multi_snapshot_delta"
            elif item.extra.get("verified_24h_delta_pct") is not None:
                delta_pct = float(item.extra["verified_24h_delta_pct"])
                momentum_status = "verified_24h_api_delta"
                snapshot_count = max(snapshot_count, 2)

            cls = classify_topic_v4(item.title, item.summary, item.category)
            # Respect user's manual category override if previously set!
            if prev_bd.get("category_manual_override") and existing and existing.category in PRIMARY_CATEGORIES:
                cat_key = existing.category
                cat_conf = 1.0
            else:
                cat_key = cls["category"]
                cat_conf = cls["category_confidence"]

            rec_format = cls["recommended_format"]
            tone = cls["recommended_emotion"]
            score, conf, breakdown = _compute_opportunity_score(
                metric_value=item.metric_value,
                source_type=item.source_type,
                delta_pct=delta_pct,
                cross_source_hits=cross_hits,
                title=item.title,
                category=cat_key,
                snapshot_count=snapshot_count,
                summary=item.summary,
                source_key=item.source_key,
            )
            risk_flags = _detect_risk_flags(item.title, item.summary, item.source_type)
            breakdown["recommended_emotion"] = tone
            breakdown["metric_label"] = item.metric_label
            breakdown["metric_value"] = item.metric_value
            breakdown["data_origin"] = "MANUAL_IMPORT" if item.source_type == "MANUAL_IMPORT" else "LIVE_VERIFIED"
            breakdown["tags"] = cls["tags"]
            breakdown["category_confidence"] = cat_conf
            breakdown["category_manual_override"] = bool(prev_bd.get("category_manual_override", False))
            breakdown["trend_direction"] = _derive_trend_direction(delta_pct, snapshot_count)
            breakdown["favorite"] = bool(prev_bd.get("favorite", False))
            breakdown["watchlist"] = bool(prev_bd.get("watchlist", False))
            if prev_bd.get("selected_hook"):
                breakdown["selected_hook"] = prev_bd["selected_hook"]
            if prev_bd.get("notes"):
                breakdown["notes"] = prev_bd["notes"]

            angles = generate_narrative_approaches(
                title=item.title,
                summary=item.summary,
                category=cat_key,
                region=item.region,
                recent_hooks=recent_hooks,
            )
            for ang in angles:
                recent_hooks.append(ang["opening_spoken_line"])
            recent_hooks = recent_hooks[-100:]

            src_entries = [
                {
                    "source_key": g.source_key,
                    "source_name": g.source_name,
                    "source_type": g.source_type,
                    "url": g.url,
                    "observed_at_utc": now_utc.isoformat(),
                }
                for g in group
            ]
            why_text = item.summary or f"{item.source_name} akışında gözlemlendi ({item.metric_label}: {item.metric_value:,.0f})"

            if existing is None:
                cand = TopicCandidate(
                    cluster_key=ckey,
                    title=item.title[:260],
                    region=item.region[:16],
                    language=item.language[:16],
                    category=cat_key,
                    is_evergreen=False,
                    recommended_format=rec_format,
                    why_trending=why_text,
                    momentum_status=momentum_status,
                    momentum_delta_per_hour=delta_pct,
                    snapshot_count=snapshot_count,
                    opportunity_score=score,
                    confidence=conf,
                    score_breakdown_json=breakdown,
                    angles_json=angles,
                    source_urls_json=src_entries[:5],
                    risk_flags_json=risk_flags,
                    status="needs_review" if risk_flags else "candidate",
                    last_observed_at=now_utc,
                )
                db.add(cand)
                db.flush()
                existing = cand
            else:
                if existing.why_trending == why_text and any(a.get("generator_mode") in ("local_llm","source_excerpt") for a in (existing.angles_json or [])):
                    angles=existing.angles_json
                    for key in ("llm_model","llm_title_tr","generator_mode","hook_regen_count"):
                        if key in prev_bd: breakdown[key]=prev_bd[key]
                existing.why_trending = why_text
                existing.category = cat_key
                existing.recommended_format = rec_format
                existing.momentum_status = momentum_status
                existing.momentum_delta_per_hour = delta_pct
                existing.snapshot_count = snapshot_count
                existing.opportunity_score = score
                existing.confidence = conf
                existing.score_breakdown_json = breakdown
                existing.angles_json = angles
                existing.risk_flags_json = risk_flags
                if risk_flags and existing.status == "candidate":
                    existing.status = "needs_review"
                urls = list(existing.source_urls_json or [])
                for se in src_entries:
                    if not any(u.get("source_key") == se["source_key"] for u in urls):
                        urls.append(se)
                existing.source_urls_json = urls[-5:]
                existing.last_observed_at = now_utc
                db.flush()

            results.append(self.serialize_candidate(existing))

        results.sort(key=lambda r: r["opportunity_score"], reverse=True)
        return results

    def update_candidate(
        self,
        db: Session,
        candidate_id: str,
        *,
        category: str | None = None,
        status: str | None = None,
        favorite: bool | None = None,
        watchlist: bool | None = None,
        selected_hook: str | None = None,
        notes: str | None = None,
        actor: str = "local_studio_user",
    ) -> dict[str, Any]:
        c = db.get(TopicCandidate, candidate_id)
        if c is None:
            raise KeyError(f"Trend adayı bulunamadı: {candidate_id}")
        bd = dict(c.score_breakdown_json or {})
        if category is not None:
            norm_cat = category.strip().lower()
            if norm_cat not in PRIMARY_CATEGORIES:
                raise ValueError(f"Geçersiz kategori: {category}. Geçerliler: {', '.join(PRIMARY_CATEGORIES)}")
            c.category = norm_cat
            bd["category_manual_override"] = True
            bd["category_confidence"] = 1.0
            tags = list(bd.get("tags") or [])
            if norm_cat not in tags:
                tags.insert(0, norm_cat)
            bd["tags"] = tags[:4]
        if status is not None:
            if status not in ("candidate", "drafted", "produced", "needs_review", "archived"):
                raise ValueError(f"Geçersiz durum: {status}")
            c.status = status
        if favorite is not None:
            bd["favorite"] = bool(favorite)
        if watchlist is not None:
            bd["watchlist"] = bool(watchlist)
        if selected_hook is not None:
            bd["selected_hook"] = selected_hook.strip()[:400]
        if notes is not None:
            bd["notes"] = notes.strip()[:500]
        c.score_breakdown_json = bd
        record_audit(db, action="trends.candidate_update", entity_type="topic_candidate", entity_id=c.id, actor=actor)
        db.commit()
        return self.serialize_candidate(c)

    def regenerate_candidate_approaches(
        self,
        db: Session,
        candidate_id: str,
        *,
        use_llm: bool = True,
        actor: str = "local_studio_user",
    ) -> dict[str, Any]:
        c = db.get(TopicCandidate, candidate_id)
        if c is None:
            raise KeyError(f"Trend adayı bulunamadı: {candidate_id}")
        bd = dict(c.score_breakdown_json or {})
        salt = int(bd.get("hook_regen_count", 0)) + 1
        recent_hooks = self._load_recent_hooks(db, limit=100)
        cls = classify_topic_v4(c.title, c.why_trending, "")
        cat_key = c.category if (bd.get("category_manual_override") and c.category in PRIMARY_CATEGORIES) else cls["category"]
        if not bd.get("category_manual_override"):
            c.category = cat_key
            bd["tags"] = cls["tags"]
            bd["category_confidence"] = cls["category_confidence"]
            bd["classifier_version"] = 2

        llm_res = None
        llm_err = ""
        if use_llm:
            try:
                from services.media.editorial import trend_hooks

                llm_res = trend_hooks(
                    c.title,
                    c.why_trending,
                    cat_key,
                    region=c.region,
                    salt=salt,
                )
            except Exception as exc:
                llm_err = str(exc)
                logger.warning("Trend LLM hook generation fell back to structured hooks: %s", exc)
                llm_res = None

        if llm_res is not None:
            llm_approaches, llm_title_tr, llm_cat, model_id = llm_res
            c.angles_json = llm_approaches
            if llm_title_tr:
                bd["llm_title_tr"] = llm_title_tr
            if llm_cat and not bd.get("category_manual_override"):
                c.category = llm_cat
            bd["llm_model"] = model_id
            bd["generator_mode"] = "local_llm"
            bd.pop("llm_error", None)
        else:
            c.angles_json = generate_narrative_approaches(
                title=bd.get("llm_title_tr") or c.title,
                summary=c.why_trending,
                category=cat_key,
                region=c.region,
                recent_hooks=recent_hooks,
                salt=salt,
            )
            bd["generator_mode"] = "topic_grounded_structured"
            if llm_err:
                bd["llm_error"] = llm_err[:240]

        bd["hook_regen_count"] = salt
        c.score_breakdown_json = bd
        record_audit(
            db,
            action="trends.regenerate_hooks",
            entity_type="topic_candidate",
            entity_id=c.id,
            actor=actor,
            detail={"generator_mode": bd["generator_mode"], "llm_model": bd.get("llm_model")},
        )
        db.commit()
        return self.serialize_candidate(c)

    def select_eligible_for_auto(
        self,
        db: Session,
        *,
        min_score: float = 70.0,
        min_confidence: float = 0.60,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        rows = (
            db.execute(
                select(TopicCandidate)
                .where(
                    TopicCandidate.opportunity_score >= float(min_score),
                    TopicCandidate.confidence >= float(min_confidence),
                    TopicCandidate.status == "candidate",
                )
                .order_by(desc(TopicCandidate.opportunity_score), desc(TopicCandidate.confidence))
                .limit(limit * 3)
            )
            .scalars()
            .all()
        )
        eligible = [self.serialize_candidate(r) for r in rows if not (r.risk_flags_json or [])]
        return eligible[:limit]

    def import_manual_trends(
        self,
        db: Session,
        *,
        csv_text: str | None = None,
        url: str | None = None,
        title: str | None = None,
        region: str = "TR",
        language: str = "tr",
        actor: str = "local_user",
    ) -> dict[str, Any]:
        self.ensure_default_sources(db)
        now_utc = datetime.now(timezone.utc)
        items: list[RawTrendItem] = []

        if csv_text and csv_text.strip():
            items.extend(parse_manual_csv_trends(csv_text, region=region, language=language))
        if url and url.strip():
            safe_url = validate_permitted_https_url(url, allow_any_public_https=True)
            clean_title = sanitize_untrusted_text(title or safe_url.split("/")[-1].replace("-", " "), 160) or "Manuel Trend Bağlantısı"
            items.append(
                RawTrendItem(
                    source_key="manual_csv_import",
                    source_name="Manuel URL İçe Aktarım",
                    source_type="MANUAL_IMPORT",
                    title=clean_title,
                    region=region.upper(),
                    language=language.lower(),
                    category="manuel_trend",
                    url=safe_url,
                    summary=f"Kullanıcı tarafından eklenen kaynak bağlantısı ({safe_url[:90]})",
                    metric_label="manual_priority",
                    metric_value=500.0,
                    published_at_utc=now_utc.isoformat(),
                )
            )
        if not items:
            raise ValueError("İçe aktarılacak geçerli CSV satırı veya HTTPS bağlantısı bulunamadı.")

        for it in items:
            db.add(
                TrendSnapshot(
                    source_key=it.source_key,
                    external_id=_normalize_cluster_key(it.title),
                    url=it.url[:600] if it.url else None,
                    observed_at_utc=now_utc,
                    title=it.title[:320],
                    category=it.category[:64],
                    region=it.region[:16],
                    language=it.language[:16],
                    metric_name=it.metric_label[:48],
                    metric_value=it.metric_value,
                    license_or_terms="user_manual_import",
                    confidence=0.9,
                    raw_snippet_sanitized=it.summary[:500],
                )
            )
        db.flush()
        upserted = self._upsert_candidates(db, items, key_hits={}, now_utc=now_utc)
        record_audit(
            db,
            action="trends.manual_import",
            entity_type="trend_radar",
            entity_id="manual",
            actor=actor,
            detail={"imported_count": len(upserted)},
        )
        db.commit()
        return {"imported_count": len(upserted), "candidates": upserted}

    def list_candidates(
        self,
        db: Session,
        *,
        region: str | None = None,
        language: str | None = None,
        source: str | None = None,
        category: str | None = None,
        fmt: str | None = None,
        time_window: str | None = None,
        trend_direction: str | None = None,
        status: str | None = None,
        favorite_only: bool = False,
        watchlist_only: bool = False,
        q: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        self.ensure_default_sources(db)
        stmt = select(TopicCandidate).order_by(desc(TopicCandidate.last_observed_at), desc(TopicCandidate.opportunity_score))
        if region and region.upper() != "ALL":
            stmt = stmt.where(TopicCandidate.region == region.upper())
        if language and language.lower() != "all":
            stmt = stmt.where(TopicCandidate.language == language.lower())
        if fmt and fmt.upper() in ("SINGLE", "STORY_EPISODE"):
            stmt = stmt.where(TopicCandidate.recommended_format == fmt.upper())
        if status and status.lower() != "all":
            stmt = stmt.where(TopicCandidate.status == status.lower())

        # Time window filter (1h, 6h, 24h, 7d)
        window_hours = {"1h": 1, "6h": 6, "24h": 24, "7d": 168}.get((time_window or "").lower())
        if window_hours:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
            stmt = stmt.where(TopicCandidate.last_observed_at >= cutoff)

        effective_limit = max(1, min(100, int(limit)))
        has_py_filters = any([
            bool(category and category.lower() != "all"),
            bool(source and source.lower() != "all"),
            bool(trend_direction and trend_direction.lower() != "all"),
            bool(favorite_only),
            bool(watchlist_only),
            bool(q and q.strip()),
        ])
        fetch_cap = max(200, effective_limit * 3) if has_py_filters else max(150, effective_limit * 2)
        rows = db.execute(stmt.limit(fetch_cap)).scalars().all()

        # Filter first on lightweight fields so bulk legacy tables (500+ rows) never trigger O(N^2) upgrades on read
        cl = category.strip().lower() if (category and category.lower() != "all") else None
        sl = source.strip().lower() if (source and source.lower() != "all") else None
        dl = trend_direction.strip().lower() if (trend_direction and trend_direction.lower() != "all") else None
        ql = q.strip().lower() if (q and q.strip()) else None

        matched_rows: list[TopicCandidate] = []
        for r in rows:
            first_src = (r.source_urls_json or [{}])[0] if (r.source_urls_json or []) else {}
            first_src_key = str((first_src or {}).get("source_key") or "")
            if is_editorial_noise_topic(r.title, r.why_trending or "", first_src_key)[0]:
                continue
            bd = dict(r.score_breakdown_json or {})
            eff_cat = r.category if r.category in PRIMARY_CATEGORIES else classify_topic_v4(r.title, r.why_trending, r.category)["category"]
            tags = list(bd.get("tags") or [eff_cat])
            tdir = bd.get("trend_direction") or _derive_trend_direction(r.momentum_delta_per_hour, r.snapshot_count)
            if cl and eff_cat != cl and cl not in tags:
                continue
            if sl and not any(
                sl in str(s.get("source_key", "")).lower() or sl in str(s.get("source_name", "")).lower()
                for s in (r.source_urls_json or [])
            ):
                continue
            if dl and tdir != dl:
                continue
            if favorite_only and not bool(bd.get("favorite", False)):
                continue
            if watchlist_only and not bool(bd.get("watchlist", False)):
                continue
            if ql and (ql not in r.title.lower() and ql not in (r.why_trending or "").lower()):
                continue
            matched_rows.append(r)
            if len(matched_rows) >= effective_limit:
                break

        # Upgrade only the visible page on-the-fly (bounded fast path; full 100-hook similarity dedupe runs on ingest/regenerate)
        upgraded = False
        persisted_count = 0
        filtered: list[dict[str, Any]] = []
        for r in matched_rows:
            angs = list(r.angles_json or [])
            bd0 = dict(r.score_breakdown_json or {})
            is_llm_cached = bool(angs) and angs[0].get("generator_mode") in ("local_llm","source_excerpt")
            needs_reclassify = int(bd0.get("classifier_version") or 0) < 2
            needs_upgrade = (
                (len(angs) < 5 and not is_llm_cached)
                or not all("opening_spoken_line" in a for a in angs)
                or r.category not in PRIMARY_CATEGORIES
                or (needs_reclassify and not is_llm_cached)
            )
            if needs_upgrade:
                cls = classify_topic_v4(r.title, r.why_trending, "")
                bd = dict(r.score_breakdown_json or {})
                new_cat = r.category if (bd.get("category_manual_override") and r.category in PRIMARY_CATEGORIES) else cls["category"]
                if not bd.get("category_manual_override"):
                    bd["tags"] = cls["tags"]
                    bd["category_confidence"] = cls["category_confidence"]
                bd["classifier_version"] = 2
                bd["trend_direction"] = _derive_trend_direction(r.momentum_delta_per_hour, r.snapshot_count)
                new_angles = generate_narrative_approaches(
                    title=bd.get("llm_title_tr") or r.title,
                    summary=r.why_trending,
                    category=new_cat,
                    region=r.region,
                    recent_hooks=[],
                )
                if persisted_count < 25:
                    r.category = new_cat
                    r.angles_json = new_angles
                    r.score_breakdown_json = bd
                    persisted_count += 1
                    upgraded = True
                    filtered.append(self.serialize_candidate(r))
                else:
                    item = self.serialize_candidate(r)
                    item["category"] = new_cat
                    item["category_label_tr"] = CATEGORY_LABELS_TR.get(new_cat, new_cat)
                    item["tags"] = list(bd.get("tags") or [new_cat])
                    item["angles"] = new_angles
                    item["approaches"] = new_angles
                    filtered.append(item)
            else:
                filtered.append(self.serialize_candidate(r))
        if upgraded:
            db.commit()

        sources = db.execute(select(TrendSource).order_by(TrendSource.adapter_key.asc())).scalars().all()
        sample_counts = dict(
            db.execute(select(TrendSnapshot.source_key, func.count(TrendSnapshot.id)).group_by(TrendSnapshot.source_key)).all()
        )
        return {
            "is_cached": True,
            "categories": [{"key": k, "label_tr": CATEGORY_LABELS_TR[k]} for k in PRIMARY_CATEGORIES],
            "candidates": filtered[:effective_limit],
            "sources": [
                {
                    "id": s.id,
                    "source_key": s.adapter_key,
                    "display_name": s.display_name,
                    "category": s.category,
                    "enabled": s.enabled,
                    "requires_api_key": s.requires_api_key,
                    "status": s.health_status,
                    "sample_count": int(sample_counts.get(s.adapter_key, 0)),
                    "source_url": SOURCE_URL_MAP.get(s.adapter_key, ""),
                    "last_fetched_at": s.last_success_at.isoformat() if s.last_success_at else None,
                    "last_error": s.last_error,
                }
                for s in sources
            ],
            "platform_capabilities": PLATFORM_CAPABILITY_STATUS,
            "evergreen_ideas": [
                {
                    "id": "evergreen_gunes_tutulmasi",
                    "title": "Güneş Tutulması: 5 Derecelik Yörünge Sırrı",
                    "category": "uzay",
                    "recommended_format": "SINGLE",
                    "data_origin": "OFFLINE_EVERGREEN",
                    "is_evergreen": True,
                    "note": "Çevrimdışı kalıcı fikir — canlı trend değildir.",
                },
                {
                    "id": "evergreen_michael_caine",
                    "title": "Michael Caine: 60 Yıllık Sinema Ustalığı",
                    "category": "sinema",
                    "recommended_format": "SINGLE",
                    "data_origin": "OFFLINE_EVERGREEN",
                    "is_evergreen": True,
                    "note": "Çevrimdışı kalıcı fikir — canlı trend değildir.",
                },
                {
                    "id": "evergreen_mariana_biolum",
                    "title": "Mariana Çukuru: Zifiri Karanlığın Kendi Işığı",
                    "category": "doğa",
                    "recommended_format": "SINGLE",
                    "data_origin": "OFFLINE_EVERGREEN",
                    "is_evergreen": True,
                    "note": "Çevrimdışı kalıcı örnek — yalnızca okyanus temasında kullanılır.",
                },
                {
                    "id": "evergreen_kayip_frekans",
                    "title": "Kayıp Frekans: Kar Fırtınasındaki Telsiz Sinyali",
                    "category": "gizem",
                    "recommended_format": "STORY_EPISODE",
                    "data_origin": "OFFLINE_EVERGREEN",
                    "is_evergreen": True,
                    "note": "Çevrimdışı kalıcı seri fikri — canlı trend değildir.",
                },
            ],
        }

    @staticmethod
    def serialize_candidate(c: TopicCandidate) -> dict[str, Any]:
        bd = dict(c.score_breakdown_json or {})
        src0 = (c.source_urls_json or [{}])[0] if c.source_urls_json else {}
        cat_key = c.category if c.category in PRIMARY_CATEGORIES else "diğer"
        trend_dir = bd.get("trend_direction") or _derive_trend_direction(c.momentum_delta_per_hour, c.snapshot_count)
        return {
            "id": c.id,
            "cluster_key": c.cluster_key,
            "title": c.title,
            "display_title_tr": bd.get("llm_title_tr") or _format_clean_subject(c.title, c.why_trending),
            "llm_title_tr": bd.get("llm_title_tr"),
            "generator_mode": (c.angles_json or [{}])[0].get("generator_mode") if c.angles_json else bd.get("generator_mode", "topic_grounded_structured"),
            "llm_model": bd.get("llm_model"),
            "summary": c.why_trending,
            "region": c.region,
            "language": c.language,
            "category": cat_key,
            "category_label_tr": CATEGORY_LABELS_TR.get(cat_key, cat_key),
            "tags": list(bd.get("tags") or [cat_key]),
            "category_confidence": float(bd.get("category_confidence") or 0.65),
            "category_manual_override": bool(bd.get("category_manual_override", False)),
            "trend_direction": trend_dir,
            "favorite": bool(bd.get("favorite", False)),
            "watchlist": bool(bd.get("watchlist", False)),
            "selected_hook": bd.get("selected_hook"),
            "notes": bd.get("notes", ""),
            "is_evergreen": c.is_evergreen,
            "recommended_format": c.recommended_format,
            "opportunity_score": c.opportunity_score,
            "confidence": c.confidence,
            "momentum_delta_pct": c.momentum_delta_per_hour,
            "momentum_status": c.momentum_status,
            "snapshot_count": c.snapshot_count,
            "source_name": src0.get("source_name", "Canlı Kaynak"),
            "source_url": src0.get("url", ""),
            "sources": c.source_urls_json or [],
            "data_origin": bd.get("data_origin", "LIVE_VERIFIED"),
            "metric_label": bd.get("metric_label", "signal"),
            "metric_value": bd.get("metric_value", 0),
            "score_breakdown": bd,
            "risk_flags": c.risk_flags_json or [],
            "needs_manual_review": bool(c.risk_flags_json) or c.status == "needs_review",
            "recommended_emotion": bd.get("recommended_emotion", "enerjik_belgesel"),
            "angles": c.angles_json or [],
            "approaches": c.angles_json or [],
            "status": c.status,
            "last_observed_at": c.last_observed_at.isoformat() if c.last_observed_at else None,
        }
