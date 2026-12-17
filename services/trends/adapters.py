"""Real, legally permitted live trend source adapters with SSRF & injection hardening.

Zero synthetic momentum, zero silent scraping, zero fake fallback numbers.
"""

from __future__ import annotations

import csv
import io
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

ALLOWED_TREND_DOMAINS: tuple[str, ...] = (
    "trends.google.com",
    "wikimedia.org",
    "tr.wikipedia.org",
    "en.wikipedia.org",
    "www.googleapis.com",
    "feeds.bbci.co.uk",
    "www.sciencedaily.com",
    "www.nasa.gov",
    "www.trthaber.com",
    "evrimagaci.org",
)

# Neutralize control characters and prompt-injection patterns from untrusted web feeds
_INJECTION_PATTERNS = re.compile(
    r"(ignore\s+previous\s+instructions|system\s*prompt|<\s*script[^>]*>|javascript:|\{\{.*?\}\})",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

USER_AGENT = "ViralFactoryCreatorStudio/3.0 (Local Research Tool; +https://localhost)"


def sanitize_untrusted_text(raw: str | None, max_len: int = 240) -> str:
    text = str(raw or "")
    text = _HTML_TAG_RE.sub(" ", text)
    text = _INJECTION_PATTERNS.sub("[filtered]", text)
    text = _CTRL_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def validate_permitted_https_url(url: str, *, allow_any_public_https: bool = False) -> str:
    """Strict SSRF guard: HTTPS only, no private/loopback/link-local/metadata IPs."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise ValueError(f"Sadece HTTPS adreslerine izin verilir: {url}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Geçersiz URL ana bilgisayar adı")
    if host in ("localhost", "127.0.0.1", "::1", "169.254.169.254", "metadata.google.internal"):
        raise ValueError(f"Yerel/metadata adreslerine erişim engellendi: {host}")
    if not allow_any_public_https and host not in ALLOWED_TREND_DOMAINS:
        raise ValueError(f"İzin listesinde olmayan kaynak alanı: {host}")
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"DNS çözümlenemedi ({host}): {exc}") from exc
    for info in infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            raise ValueError(f"Özel/yerel IP adresine erişim engellendi: {ip_str}")
    return url.strip()


def safe_https_get(
    url: str,
    *,
    timeout_sec: float = 12.0,
    params: dict[str, Any] | None = None,
    allow_any_public_https: bool = False,
    max_redirects: int = 5,
    client: httpx.Client | None = None,
) -> httpx.Response:
    """Perform SSRF-hardened HTTPS GET that re-validates EVERY 3xx redirect target hop (zero redirect-SSRF!)."""
    current_url = validate_permitted_https_url(url, allow_any_public_https=allow_any_public_https)
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout_sec, follow_redirects=False, headers={"User-Agent": USER_AGENT})
    try:
        for _hop in range(max_redirects + 1):
            resp = http.get(current_url, params=params if _hop == 0 else None)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location") or resp.headers.get("location")
                if not loc:
                    raise ValueError(f"Boş yönlendirme (HTTP {resp.status_code})")
                next_url = urljoin(current_url, loc.strip())
                current_url = validate_permitted_https_url(next_url, allow_any_public_https=allow_any_public_https)
                continue
            return resp
        raise ValueError(f"Çok fazla HTTP yönlendirmesi (>{max_redirects})")
    finally:
        if owns_client:
            http.close()


@dataclass
class RawTrendItem:
    source_key: str
    source_name: str
    source_type: str  # LIVE_RSS | LIVE_API | MANUAL_IMPORT
    title: str
    region: str
    language: str
    category: str
    url: str = ""
    summary: str = ""
    metric_label: str = "rank_signal"
    metric_value: float = 0.0
    published_at_utc: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class AdapterFetchResult:
    source_key: str
    source_name: str
    status: str  # LIVE_OK | NEEDS_API_KEY | MANUAL_ONLY | ERROR
    fetched_at_utc: str
    items: list[RawTrendItem] = field(default_factory=list)
    message: str = ""
    http_status: int | None = None


def _parse_approx_traffic(raw: str | None) -> float:
    s = re.sub(r"[^0-9]", "", str(raw or ""))
    return float(s) if s else 0.0


def _fresh_rss_date(value: str | None) -> bool:
    """Return True if an RSS pubDate falls within [-6h, +72h] UTC."""
    from email.utils import parsedate_to_datetime

    try:
        date = parsedate_to_datetime(str(value or ""))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        hours = (datetime.now(timezone.utc) - date).total_seconds() / 3600.0
        return -6.0 <= hours <= 72.0
    except (TypeError, ValueError, OverflowError):
        return False


_EDITORIAL_NOISE_SPAM_RE = re.compile(
    r"(?:\b(?:bim\s*katalo|a101|şok\s+aktüel|aktüel\s+ürün|faizsiz\s+kredi|emekli\s+promosyon|"
    r"promosyon\s+tutar|dolar\s+kaç|euro\s+kaç|altın\s+fiyat|gram\s+altın|çeyrek\s+altın|"
    r"namaz\s+vakit|ezan\s+vakti|hava\s+durumu|iddaa|canlı\s+skor|maç\s+sonucu|maç\s+özeti|"
    r"puan\s+durumu|uefa\s+ülkeler\s+sıralaması|ilk\s+11|muhtemel\s+11|hangi\s+kanalda|saat\s+kaçta|"
    r"ehliyet\s+sınav|ösym|e-devlet|yemek\s+tarifi|burç\s+yorum|şans\s+topu|sayısal\s+loto|"
    r"süper\s+loto|on\s+numara|bilet\s+fiyat|elektrik\s+kesintisi|su\s+kesintisi|nöbetçi\s+eczane|"
    r"kandil\s+mesaj|cuma\s+mesaj|bayram\s+mesaj)\b|bim\s+kataloğu)",
    re.IGNORECASE,
)

_EDITORIAL_NOISE_TRAGEDY_RE = re.compile(
    r"(?:saldırıları|terör\s+saldırı|katliam|\bintihar\b|\bcinayet\b|\btaciz\b|\bistismar\b|bombalı\s+saldırı)",
    re.IGNORECASE,
)


def is_editorial_noise_topic(title: str, summary: str = "", source_key: str = "") -> tuple[bool, str]:
    """Filter out commercial catalogs, utility search queries, tragedies, and contextless stubs."""
    clean_title = sanitize_untrusted_text(title, 220)
    clean_sum = sanitize_untrusted_text(summary, 500)
    combined = f"{clean_title} {clean_sum}".strip()
    if not clean_title or len(clean_title) < 2:
        return True, "empty_title"
    if _EDITORIAL_NOISE_SPAM_RE.search(combined):
        return True, "utility_or_commercial_spam"
    if _EDITORIAL_NOISE_TRAGEDY_RE.search(combined):
        return True, "sensitive_tragedy"
    sk = (source_key or "").lower()
    if sk.startswith("wikimedia_") or ("wikipedia" in sk and "rss" not in sk):
        low_sum = clean_sum.lower()
        if not clean_sum or "wikipedia görüntülenme:" in low_sum or len(clean_sum) < 40:
            return True, "bare_wikimedia_stub"
    return False, ""


def fetch_google_trends_rss(region: str = "TR", *, timeout_sec: float = 12.0) -> AdapterFetchResult:
    """Official Google Trends Daily Trending RSS feed (legal public XML feed)."""
    geo = "TR" if region.upper() == "TR" else "US"
    lang = "tr" if geo == "TR" else "en"
    now = datetime.now(timezone.utc).isoformat()
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    source_key = f"google_trends_rss_{geo.lower()}"
    source_name = f"Google Trends RSS ({geo})"
    try:
        resp = safe_https_get(url, timeout_sec=timeout_sec)
        if resp.status_code != 200:
            return AdapterFetchResult(
                source_key=source_key, source_name=source_name, status="ERROR",
                fetched_at_utc=now, http_status=resp.status_code,
                message=f"HTTP {resp.status_code} yanıtı alındı",
            )
        root = ET.fromstring(resp.text)
        ns = {"ht": "https://trends.google.com/trending/rss"}
        items: list[RawTrendItem] = []
        for idx, item_el in enumerate(root.findall(".//item")[:20], start=1):
            title = sanitize_untrusted_text(item_el.findtext("title"), 180)
            if not title:
                continue
            traffic_raw = item_el.findtext("ht:approx_traffic", default="", namespaces=ns)
            traffic_val = _parse_approx_traffic(traffic_raw)
            news_title = sanitize_untrusted_text(
                item_el.findtext("ht:news_item/ht:news_item_title", default="", namespaces=ns), 220
            )
            news_url = sanitize_untrusted_text(
                item_el.findtext("ht:news_item/ht:news_item_url", default="", namespaces=ns), 300
            )
            pub_date = sanitize_untrusted_text(item_el.findtext("pubDate", default=""), 80)
            if not _fresh_rss_date(pub_date):
                continue
            item_summary = news_title or f"{geo} günlük arama trendi ({traffic_raw or f'#{idx}'})"
            noisy, _ = is_editorial_noise_topic(title, item_summary, source_key)
            if noisy:
                continue
            items.append(
                RawTrendItem(
                    source_key=source_key,
                    source_name=source_name,
                    source_type="LIVE_RSS",
                    title=title,
                    region=geo,
                    language=lang,
                    category="gundem_arama",
                    url=news_url or url,
                    summary=item_summary,
                    metric_label="approx_searches",
                    metric_value=max(0.0, traffic_val),
                    published_at_utc=pub_date or now,
                    extra={"approx_traffic_raw": traffic_raw, "rank": idx},
                )
            )
        return AdapterFetchResult(
            source_key=source_key, source_name=source_name, status="LIVE_OK",
            fetched_at_utc=now, items=items, http_status=200,
            message=f"{len(items)} canlı Google Trends ({geo}) başlığı alındı.",
        )
    except Exception as exc:
        return AdapterFetchResult(
            source_key=source_key, source_name=source_name, status="ERROR",
            fetched_at_utc=now, message=f"Google Trends RSS hatası: {exc}",
        )


def fetch_wikimedia_pageviews(region: str = "TR", *, timeout_sec: float = 12.0) -> AdapterFetchResult:
    """Official Wikimedia Pageviews REST API (most-viewed Wikipedia articles yesterday & 2 days ago)."""
    wiki_proj = "tr.wikipedia" if region.upper() == "TR" else "en.wikipedia"
    lang = "tr" if region.upper() == "TR" else "en"
    geo = "TR" if region.upper() == "TR" else "GLOBAL"
    now = datetime.now(timezone.utc)
    # Wikimedia top-views lags ~1-2 UTC days; try D-1 then D-2
    source_key = f"wikimedia_top_{lang}"
    source_name = f"Wikimedia Pageviews ({wiki_proj})"
    excluded_prefixes = ("Özel:", "Special:", "Anasayfa", "Main_Page", "Wikipedia:", "Vikipedi:", "Dosya:", "File:", "Portal:")

    try:
        articles_today: list[dict[str, Any]] = []
        day_used: datetime | None = None
        prev_views: dict[str, int] = {}
        with httpx.Client(timeout=timeout_sec, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as client:
            for offset in (1, 2, 3):
                d = now - timedelta(days=offset)
                url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{wiki_proj}/all-access/{d.year:04d}/{d.month:02d}/{d.day:02d}"
                resp = safe_https_get(url, timeout_sec=timeout_sec, client=client)
                if resp.status_code == 200:
                    articles_today = resp.json()["items"][0]["articles"]
                    day_used = d
                    # Fetch previous day to compute REAL verified 24h delta!
                    d_prev = d - timedelta(days=1)
                    prev_url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{wiki_proj}/all-access/{d_prev.year:04d}/{d_prev.month:02d}/{d_prev.day:02d}"
                    p_resp = safe_https_get(prev_url, timeout_sec=timeout_sec, client=client)
                    if p_resp.status_code == 200:
                        for row in p_resp.json()["items"][0]["articles"]:
                            prev_views[str(row.get("article", ""))] = int(row.get("views", 0))
                    break

        if not articles_today or day_used is None:
            return AdapterFetchResult(
                source_key=source_key, source_name=source_name, status="ERROR",
                fetched_at_utc=now.isoformat(), message="Wikimedia son 3 gün için top-views verisi dönmedi.",
            )

        items: list[RawTrendItem] = []
        enriched_calls = 0
        for art in articles_today:
            raw_slug = str(art.get("article") or "")
            if not raw_slug or any(raw_slug.startswith(pref) for pref in excluded_prefixes):
                continue
            title = sanitize_untrusted_text(raw_slug.replace("_", " "), 160)
            views = int(art.get("views", 0))
            if views < 500:
                continue
            if _EDITORIAL_NOISE_SPAM_RE.search(title) or _EDITORIAL_NOISE_TRAGEDY_RE.search(title):
                continue
            prev = prev_views.get(raw_slug)
            delta_pct = round(((views - prev) / prev) * 100.0, 1) if (prev and prev > 0) else None
            pv_note = (
                f"{day_used.strftime('%Y-%m-%d')} Wikipedia görüntülenme: {views:,}"
                + (f" (önceki güne göre {delta_pct:+.1f}%)" if delta_pct is not None else " (ilk gözlem)")
            )
            rich_summary = ""
            if enriched_calls < 12:
                enriched_calls += 1
                wiki_info = fetch_wikipedia_topic_summary(title, lang=lang, timeout_sec=3.5)
                if wiki_info.get("extract"):
                    rich_summary = wiki_info["extract"]
            if len(rich_summary.strip()) < 40:
                continue
            if is_editorial_noise_topic(title, rich_summary, source_key)[0]:
                continue
            items.append(
                RawTrendItem(
                    source_key=source_key,
                    source_name=source_name,
                    source_type="LIVE_API",
                    title=title,
                    region=geo,
                    language=lang,
                    category="bilgi_kultur",
                    url=f"https://{wiki_proj}.org/wiki/{raw_slug}",
                    summary=rich_summary,
                    metric_label="daily_pageviews",
                    metric_value=float(views),
                    published_at_utc=day_used.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
                    extra={
                        "rank": int(art.get("rank", 0)),
                        "prev_day_views": prev,
                        "verified_24h_delta_pct": delta_pct,
                        "pageview_note": pv_note,
                    },
                )
            )
            if len(items) >= 12:
                break

        return AdapterFetchResult(
            source_key=source_key, source_name=source_name, status="LIVE_OK",
            fetched_at_utc=now.isoformat(), items=items, http_status=200,
            message=f"{len(items)} canlı Wikipedia ({wiki_proj}, {day_used.strftime('%Y-%m-%d')}) maddesi alındı.",
        )
    except Exception as exc:
        return AdapterFetchResult(
            source_key=source_key, source_name=source_name, status="ERROR",
            fetched_at_utc=now.isoformat(), message=f"Wikimedia API hatası: {exc}",
        )


PERMITTED_RSS_FEEDS: list[dict[str, str]] = [
    {
        "source_key": "bbc_turkce_rss",
        "source_name": "BBC Türkçe RSS",
        "url": "https://feeds.bbci.co.uk/turkce/rss.xml",
        "region": "TR",
        "language": "tr",
        "category": "dunya_bilim",
    },
    {
        "source_key": "trt_bilim_rss",
        "source_name": "TRT Haber Bilim-Teknoloji RSS",
        "url": "https://www.trthaber.com/bilim_teknoloji_articles.rss",
        "region": "TR",
        "language": "tr",
        "category": "bilim_teknoloji",
    },
    {
        "source_key": "nasa_breaking_rss",
        "source_name": "NASA Breaking News RSS",
        "url": "https://www.nasa.gov/rss/dyn/breaking_news.rss",
        "region": "GLOBAL",
        "language": "en",
        "category": "uzay_bilim",
    },
    {
        "source_key": "sciencedaily_top_rss",
        "source_name": "ScienceDaily Top Science RSS",
        "url": "https://www.sciencedaily.com/rss/top/science.xml",
        "region": "GLOBAL",
        "language": "en",
        "category": "bilim_kesif",
    },
]


def fetch_permitted_rss_feed(feed_cfg: dict[str, str], *, timeout_sec: float = 12.0) -> AdapterFetchResult:
    now = datetime.now(timezone.utc).isoformat()
    url = feed_cfg["url"]
    try:
        resp = safe_https_get(url, timeout_sec=timeout_sec)
        if resp.status_code != 200:
            return AdapterFetchResult(
                source_key=feed_cfg["source_key"], source_name=feed_cfg["source_name"], status="ERROR",
                fetched_at_utc=now, http_status=resp.status_code,
                message=f"HTTP {resp.status_code} yanıtı alındı",
            )
        root = ET.fromstring(resp.text)
        items: list[RawTrendItem] = []
        for idx, item_el in enumerate(root.findall(".//item")[:12], start=1):
            title = sanitize_untrusted_text(item_el.findtext("title"), 180)
            desc = sanitize_untrusted_text(item_el.findtext("description"), 240)
            link = sanitize_untrusted_text(item_el.findtext("link"), 300)
            pub_date = sanitize_untrusted_text(item_el.findtext("pubDate"), 80)
            if not _fresh_rss_date(pub_date):
                continue
            if not title:
                continue
            items.append(
                RawTrendItem(
                    source_key=feed_cfg["source_key"],
                    source_name=feed_cfg["source_name"],
                    source_type="LIVE_RSS",
                    title=title,
                    region=feed_cfg["region"],
                    language=feed_cfg["language"],
                    category=feed_cfg["category"],
                    url=link or url,
                    summary=desc or title,
                    metric_label="editorial_rank",
                    metric_value=float(max(1, 13 - idx) * 10),
                    published_at_utc=pub_date or now,
                    extra={"rank": idx},
                )
            )
        return AdapterFetchResult(
            source_key=feed_cfg["source_key"], source_name=feed_cfg["source_name"], status="LIVE_OK",
            fetched_at_utc=now, items=items, http_status=200,
            message=f"{len(items)} güncel RSS başlığı alındı.",
        )
    except Exception as exc:
        return AdapterFetchResult(
            source_key=feed_cfg["source_key"], source_name=feed_cfg["source_name"], status="ERROR",
            fetched_at_utc=now, message=f"RSS hatası: {exc}",
        )


def fetch_youtube_most_popular(api_key: str | None, region: str = "TR", *, timeout_sec: float = 12.0) -> AdapterFetchResult:
    """Official YouTube Data API v3 mostPopular chart (honest NEEDS_API_KEY when unconfigured)."""
    geo = "TR" if region.upper() == "TR" else "US"
    now = datetime.now(timezone.utc).isoformat()
    source_key = f"youtube_api_v3_{geo.lower()}"
    source_name = f"YouTube Data API v3 ({geo})"
    if not api_key or not api_key.strip():
        return AdapterFetchResult(
            source_key=source_key,
            source_name=source_name,
            status="NEEDS_API_KEY",
            fetched_at_utc=now,
            message="Resmi YouTube Data API v3 anahtarı yapılandırılmadı. Ayarlar > Trend Kaynakları bölümünden ücretsiz API anahtarı ekleyebilirsiniz.",
        )
    url = "https://www.googleapis.com/youtube/v3/videos"
    try:
        resp = safe_https_get(
            url,
            timeout_sec=timeout_sec,
            params={
                "part": "snippet,statistics",
                "chart": "mostPopular",
                "regionCode": geo,
                "maxResults": 15,
                "key": api_key.strip(),
            },
        )
        if resp.status_code != 200:
            return AdapterFetchResult(
                source_key=source_key, source_name=source_name, status="ERROR",
                fetched_at_utc=now, http_status=resp.status_code,
                message=f"YouTube API HTTP {resp.status_code}",
            )
        data = resp.json()
        items: list[RawTrendItem] = []
        for idx, v in enumerate(data.get("items", []), start=1):
            snip = v.get("snippet", {})
            stats = v.get("statistics", {})
            vid = sanitize_untrusted_text(v.get("id", ""), 32)
            views = float(stats.get("viewCount") or 0)
            items.append(
                RawTrendItem(
                    source_key=source_key,
                    source_name=source_name,
                    source_type="LIVE_API",
                    title=sanitize_untrusted_text(snip.get("title"), 180),
                    region=geo,
                    language="tr" if geo == "TR" else "en",
                    category="youtube_popular",
                    url=f"https://www.youtube.com/watch?v={vid}" if vid else "",
                    summary=sanitize_untrusted_text(snip.get("channelTitle"), 120),
                    metric_label="view_count",
                    metric_value=views,
                    published_at_utc=snip.get("publishedAt") or now,
                    extra={"rank": idx, "like_count": int(stats.get("likeCount") or 0)},
                )
            )
        return AdapterFetchResult(
            source_key=source_key, source_name=source_name, status="LIVE_OK",
            fetched_at_utc=now, items=items, http_status=200,
            message=f"{len(items)} canlı YouTube {geo} popüler videosu alındı.",
        )
    except Exception as exc:
        return AdapterFetchResult(
            source_key=source_key, source_name=source_name, status="ERROR",
            fetched_at_utc=now, message=f"YouTube API hatası: {exc}",
        )


def parse_manual_csv_trends(csv_text: str, *, region: str = "TR", language: str = "tr") -> list[RawTrendItem]:
    """Parse user-exported Google Trends / TikTok Creative Center / manual CSV safely."""
    now = datetime.now(timezone.utc).isoformat()
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    items: list[RawTrendItem] = []
    if reader.fieldnames:
        norm_fields = {f.lower().strip(): f for f in reader.fieldnames if f}
        title_col = (
            norm_fields.get("title")
            or norm_fields.get("topic")
            or norm_fields.get("query")
            or norm_fields.get("konu")
            or norm_fields.get("trend")
            or reader.fieldnames[0]
        )
        val_col = norm_fields.get("volume") or norm_fields.get("views") or norm_fields.get("score") or norm_fields.get("value")
        cat_col = norm_fields.get("category") or norm_fields.get("kategori")
        url_col = norm_fields.get("url") or norm_fields.get("link")
        for idx, row in enumerate(reader, start=1):
            title = sanitize_untrusted_text(row.get(title_col), 180)
            if not title:
                continue
            val = _parse_approx_traffic(row.get(val_col)) if val_col else float(max(1, 50 - idx))
            items.append(
                RawTrendItem(
                    source_key="manual_csv_import",
                    source_name="Manuel CSV İçe Aktarım",
                    source_type="MANUAL_IMPORT",
                    title=title,
                    region=region.upper(),
                    language=language.lower(),
                    category=sanitize_untrusted_text(row.get(cat_col), 48) or "manuel_trend",
                    url=sanitize_untrusted_text(row.get(url_col), 300) if url_col else "",
                    summary="Kullanıcı tarafından içe aktarılan CSV trend satırı",
                    metric_label="imported_metric",
                    metric_value=val,
                    published_at_utc=now,
                    extra={"row_index": idx},
                )
            )
            if len(items) >= 50:
                break
    return items


_APPROACH_SUFFIX_RE = re.compile(
    r"\s*:\s*(?:Üç Adımda Neler Oldu\??|Herkesin Gözden Kaçırdığı Ayrıntı|Karar Anı ve İnsan Hikâyesi|"
    r"Somut Verilerle Kıyaslama|Bundan Sonra Ne Olacak\??|Son Maçların Sayıları Ne Diyor\??|"
    r"Herkesin Gözü Bu İsimde|Senin Tahminin Ne\??).*$",
    re.IGNORECASE,
)


def fetch_wikipedia_topic_summary(title: str, *, lang: str = "tr", timeout_sec: float = 8.0) -> dict[str, str]:
    """Fetch a clean factual Wikipedia REST summary (with opensearch + EN fallback) for topic grounding."""
    from urllib.parse import quote

    raw = sanitize_untrusted_text(title, 180).strip()
    clean = _APPROACH_SUFFIX_RE.sub("", raw).strip()
    if not clean:
        return {}

    langs_to_try = [lang] if lang == "en" else [lang, "en"]
    try:
        with httpx.Client(timeout=timeout_sec, follow_redirects=False, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}) as client:
            for lc in langs_to_try:
                domain = f"{lc}.wikipedia.org"
                candidates = [clean]
                # If title has parenthetical like "AEK (futbol takımı)", also try base query on opensearch
                slug = quote(clean.replace(" ", "_"), safe="")
                sum_url = f"https://{domain}/api/rest_v1/page/summary/{slug}"
                try:
                    resp = safe_https_get(sum_url, timeout_sec=timeout_sec, client=client)
                    if resp.status_code == 200:
                        data = resp.json()
                        extract = sanitize_untrusted_text(data.get("extract") or "", 900)
                        if len(extract) >= 40 and data.get("type") != "disambiguation":
                            return {
                                "title": sanitize_untrusted_text(data.get("title") or clean, 140),
                                "description": sanitize_untrusted_text(data.get("description") or "", 200),
                                "extract": extract,
                                "url": str((data.get("content_urls") or {}).get("desktop", {}).get("page") or ""),
                                "lang": lc,
                            }
                except Exception:
                    pass

                # Opensearch resolution fallback
                q_term = re.sub(r"\s*\([^)]+\)\s*", " ", clean).strip() or clean
                for q in (clean, q_term):
                    if q in candidates and q == clean:
                        pass
                    try:
                        os_url = f"https://{domain}/w/api.php?action=opensearch&search={quote(q)}&limit=3&format=json"
                        oresp = safe_https_get(os_url, timeout_sec=timeout_sec, client=client)
                        if oresp.status_code == 200:
                            arr = oresp.json()
                            titles_found = arr[1] if isinstance(arr, list) and len(arr) > 1 and isinstance(arr[1], list) else []
                            for t_cand in titles_found[:2]:
                                c_slug = quote(str(t_cand).replace(" ", "_"), safe="")
                                r2 = safe_https_get(f"https://{domain}/api/rest_v1/page/summary/{c_slug}", timeout_sec=timeout_sec, client=client)
                                if r2.status_code == 200:
                                    d2 = r2.json()
                                    ext2 = sanitize_untrusted_text(d2.get("extract") or "", 900)
                                    if len(ext2) >= 40 and d2.get("type") != "disambiguation":
                                        return {
                                            "title": sanitize_untrusted_text(d2.get("title") or str(t_cand), 140),
                                            "description": sanitize_untrusted_text(d2.get("description") or "", 200),
                                            "extract": ext2,
                                            "url": str((d2.get("content_urls") or {}).get("desktop", {}).get("page") or ""),
                                            "lang": lc,
                                        }
                    except Exception:
                        continue
    except Exception:
        pass
    return {}


PLATFORM_CAPABILITY_STATUS: list[dict[str, Any]] = [
    {
        "source_key": "google_trends_rss_tr",
        "name": "Google Trends RSS (TR / US)",
        "mode": "LIVE_ACTIVE",
        "requires_key": False,
        "legal_basis": "Resmi herkese açık Google Trends Daily RSS XML beslemesi",
    },
    {
        "source_key": "wikimedia_top_tr",
        "name": "Wikimedia Pageviews API (tr.wikipedia / en.wikipedia)",
        "mode": "LIVE_ACTIVE",
        "requires_key": False,
        "legal_basis": "Resmi Wikimedia REST Analytics API (CC0 / açık veri)",
    },
    {
        "source_key": "permitted_rss_feeds",
        "name": "Bilim & Haber RSS (BBC Türkçe, TRT Bilim, NASA, ScienceDaily)",
        "mode": "LIVE_ACTIVE",
        "requires_key": False,
        "legal_basis": "Resmi açık RSS beslemeleri",
    },
    {
        "source_key": "youtube_api_v3",
        "name": "YouTube Data API v3 (mostPopular & Search)",
        "mode": "NEEDS_API_KEY",
        "requires_key": True,
        "legal_basis": "Resmi Google YouTube Data API v3 (ücretsiz kota, kullanıcı API anahtarı ile aktif)",
    },
    {
        "source_key": "tiktok_instagram_trends",
        "name": "TikTok & Instagram Trend Araştırması",
        "mode": "MANUAL_IMPORT_ONLY",
        "requires_key": False,
        "legal_basis": "Ticari uyumluluk ve ToS gereği izinsiz kazıma yapılmaz; Creative Center / CSV veya URL ile manuel içe aktarılır.",
    },
]
