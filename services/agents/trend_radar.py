"""Permitted Trend Radar with strict SSRF validation, rate-limit deactivation, and evergreen fallback.

Security & Honesty Guarantees:
- Every outbound RSS/user URL is validated by `vf_core.security.validate_outbound_url` (HTTPS only,
  blocks private/loopback/metadata IPs, enforces optional host allowlist).
- NEVER scrapes unauthorized HTML pages, NEVER bypasses paywalls/CAPTCHAs/rate limits.
- If a source returns HTTP 401, 403, or 429, it is deactivated gracefully without retry bypass.
- Unverified external metrics are ALWAYS stored as `None` (never fabricated!).
- Deduplicates signals via SHA-256 fingerprint.
- Automatically falls back to clearly labeled `evergreen` original ideas when offline or
  when no live sources are permitted/reachable — NEVER labels evergreen fallback as a live trend.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

import feedparser
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from vf_core.models import ChannelProfile, TrendSignal
from vf_core.security import (
    SecurityError,
    redact_secrets,
    sanitize_untrusted_text,
    sha256_bytes,
    validate_outbound_url,
)

_BLOCKING_HTTP_STATUSES = {401, 403, 429}
_USER_AGENT = "ViralFactoryAIStudio/1.0 (+local-rss-reader; respectful-no-scrape)"


@dataclass
class SourceCollectStatus:
    url: str
    status: str  # ok | deactivated_auth_or_rate_limit | blocked_ssrf | network_error | parse_error
    http_status: int | None = None
    items_collected: int = 0
    items_deduplicated: int = 0
    deactivated: bool = False
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TrendRadarResult:
    mode: str  # live_signals | evergreen_fallback
    signals: list[dict[str, Any]] = field(default_factory=list)
    sources: list[SourceCollectStatus] = field(default_factory=list)
    deactivated_sources: list[str] = field(default_factory=list)
    injection_warnings: list[str] = field(default_factory=list)
    evergreen_fallback_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "signals": self.signals,
            "sources": [s.to_dict() for s in self.sources],
            "deactivated_sources": self.deactivated_sources,
            "injection_warnings": self.injection_warnings,
            "evergreen_fallback_used": self.evergreen_fallback_used,
        }


def compute_signal_fingerprint(source: str, topic: str, source_url: str | None = None) -> str:
    norm_source = source.strip().lower()
    norm_topic = " ".join(topic.strip().lower().split())
    norm_url = (source_url or "").strip().lower()
    raw = f"{norm_source}|{norm_topic}|{norm_url}".encode()
    return sha256_bytes(raw)


def _parse_entry_time(entry: Any) -> datetime | None:
    published_parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if published_parsed is not None:
        try:
            return datetime(*published_parsed[:6], tzinfo=UTC)
        except (ValueError, TypeError, OverflowError):
            return None
    raw_date = entry.get("published") or entry.get("updated")
    if raw_date:
        try:
            dt = parsedate_to_datetime(str(raw_date))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except (ValueError, TypeError):
            return None
    return None


class TrendRadarService:
    """Collects permitted RSS/user trend signals with automatic evergreen offline fallback."""

    def __init__(
        self,
        *,
        http_client: httpx.Client | None = None,
        timeout_sec: float = 12.0,
        max_items_per_feed: int = 15,
    ) -> None:
        self._external_client = http_client
        self._timeout_sec = timeout_sec
        self._max_items_per_feed = max_items_per_feed
        self._deactivated_urls: set[str] = set()

    @property
    def deactivated_urls(self) -> set[str]:
        return set(self._deactivated_urls)

    def _fetch_url(self, url: str) -> httpx.Response:
        headers = {"User-Agent": _USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"}
        if self._external_client is not None:
            return self._external_client.get(url, headers=headers, timeout=self._timeout_sec, follow_redirects=False)
        with httpx.Client(timeout=self._timeout_sec, follow_redirects=False) as client:
            return client.get(url, headers=headers)

    def _persist_signal(self, db: Session | None, record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Store signal in DB if not already present by fingerprint; returns `(record, is_new)`."""
        if db is None:
            return record, True

        existing = db.execute(
            select(TrendSignal).where(TrendSignal.fingerprint == record["fingerprint"])
        ).scalar_one_or_none()
        if existing is not None:
            record["id"] = existing.id
            return record, False

        row = TrendSignal(
            topic=record["topic"],
            source=record["source"],
            source_url=record["source_url"],
            source_time=record["source_time"],
            region=record["region"],
            language=record["language"],
            metric_name=record["metric_name"],
            metric_value=record["metric_value"],
            evidence_text=record["evidence_text"],
            sample_size=record["sample_size"],
            confidence=record["confidence"],
            permission_status=record["permission_status"],
            score=record["score"],
            status=record["status"],
            fingerprint=record["fingerprint"],
            raw_metadata=record["raw_metadata"],
        )
        db.add(row)
        db.flush()
        record["id"] = row.id
        return record, True

    def collect_rss_feeds(
        self,
        feed_urls: list[str],
        *,
        db: Session | None = None,
        allowed_hosts: set[str] | None = None,
        channel: ChannelProfile | None = None,
        fallback_to_evergreen: bool = True,
        region: str = "GLOBAL",
        language: str = "en",
    ) -> TrendRadarResult:
        """Fetch permitted RSS/Atom feeds with SSRF validation, deduplication, and evergreen fallback."""
        collected: list[dict[str, Any]] = []
        seen_fingerprints: set[str] = set()
        sources_report: list[SourceCollectStatus] = []
        injection_warnings: list[str] = []

        for raw_url in feed_urls:
            if raw_url in self._deactivated_urls:
                sources_report.append(
                    SourceCollectStatus(
                        url=raw_url,
                        status="deactivated_auth_or_rate_limit",
                        deactivated=True,
                        detail="Source previously deactivated due to HTTP 401/403/429.",
                    )
                )
                continue

            try:
                safe_url = validate_outbound_url(
                    raw_url,
                    allow_local_service=False,
                    allowed_hosts=allowed_hosts,
                )
            except SecurityError as exc:
                sources_report.append(
                    SourceCollectStatus(
                        url=raw_url,
                        status="blocked_ssrf",
                        deactivated=False,
                        detail=str(exc),
                    )
                )
                continue

            try:
                resp = self._fetch_url(safe_url)
            except (httpx.HTTPError, OSError) as exc:
                sources_report.append(
                    SourceCollectStatus(
                        url=safe_url,
                        status="network_error",
                        detail=redact_secrets(str(exc)),
                    )
                )
                continue

            if resp.status_code in _BLOCKING_HTTP_STATUSES:
                self._deactivated_urls.add(safe_url)
                sources_report.append(
                    SourceCollectStatus(
                        url=safe_url,
                        status="deactivated_auth_or_rate_limit",
                        http_status=resp.status_code,
                        deactivated=True,
                        detail=f"Deactivated source cleanly on HTTP {resp.status_code} (no rate-limit bypass or scraping).",
                    )
                )
                continue

            if resp.status_code != 200:
                sources_report.append(
                    SourceCollectStatus(
                        url=safe_url,
                        status="network_error",
                        http_status=resp.status_code,
                        detail=f"Unexpected HTTP {resp.status_code}",
                    )
                )
                continue

            parsed = feedparser.parse(resp.text)
            if getattr(parsed, "bozo", False) and not parsed.entries:
                sources_report.append(
                    SourceCollectStatus(
                        url=safe_url,
                        status="parse_error",
                        http_status=200,
                        detail="Malformed RSS/Atom payload with zero entries.",
                    )
                )
                continue

            host = (urlparse(safe_url).hostname or "rss_feed").lower()
            source_name = f"rss:{host}"
            items_added = 0
            items_duped = 0

            for entry in parsed.entries[: self._max_items_per_feed]:
                raw_title = str(entry.get("title") or "").strip()
                raw_summary = str(entry.get("summary") or entry.get("description") or "").strip()
                if not raw_title:
                    continue

                clean_title, t_flags = sanitize_untrusted_text(raw_title, max_length=240)
                clean_summary, s_flags = sanitize_untrusted_text(raw_summary, max_length=600)
                flags = list(dict.fromkeys(t_flags + s_flags))
                if flags:
                    injection_warnings.append(f"Flagged prompt-injection pattern in {source_name}: {clean_title[:80]}")

                entry_link = str(entry.get("link") or safe_url)[:500]
                fp = compute_signal_fingerprint(source_name, clean_title, entry_link)
                if fp in seen_fingerprints:
                    items_duped += 1
                    continue
                seen_fingerprints.add(fp)

                record: dict[str, Any] = {
                    "id": fp[:36],
                    "topic": clean_title,
                    "source": source_name,
                    "source_url": entry_link,
                    "source_time": _parse_entry_time(entry),
                    "region": region,
                    "language": language,
                    "metric_name": None,  # Unverified external RSS metrics stay NULL
                    "metric_value": None,
                    "evidence_text": clean_summary or clean_title,
                    "sample_size": None,
                    "confidence": 0.65 if not flags else 0.25,
                    "permission_status": "allowed",
                    "score": None,
                    "status": "new",
                    "fingerprint": fp,
                    "raw_metadata": {
                        "is_verified_live_trend": True,
                        "feed_url": safe_url,
                        "injection_flags": flags,
                    },
                }
                saved_record, is_new = self._persist_signal(db, record)
                if is_new:
                    items_added += 1
                else:
                    items_duped += 1
                collected.append(saved_record)

            sources_report.append(
                SourceCollectStatus(
                    url=safe_url,
                    status="ok",
                    http_status=200,
                    items_collected=items_added,
                    items_deduplicated=items_duped,
                )
            )

        if collected:
            return TrendRadarResult(
                mode="live_signals",
                signals=collected,
                sources=sources_report,
                deactivated_sources=sorted(self._deactivated_urls),
                injection_warnings=injection_warnings,
                evergreen_fallback_used=False,
            )

        if fallback_to_evergreen:
            evergreen = self.generate_evergreen_fallback(channel=channel, db=db, language=language, region=region)
            return TrendRadarResult(
                mode="evergreen_fallback",
                signals=evergreen,
                sources=sources_report,
                deactivated_sources=sorted(self._deactivated_urls),
                injection_warnings=injection_warnings,
                evergreen_fallback_used=True,
            )

        return TrendRadarResult(
            mode="live_signals",
            signals=[],
            sources=sources_report,
            deactivated_sources=sorted(self._deactivated_urls),
            injection_warnings=injection_warnings,
            evergreen_fallback_used=False,
        )

    def ingest_user_topic(
        self,
        topic: str,
        *,
        source_url: str | None = None,
        notes: str | None = None,
        db: Session | None = None,
        region: str = "GLOBAL",
        language: str = "en",
        allowed_hosts: set[str] | None = None,
    ) -> dict[str, Any]:
        """Store a user-supplied topic or permitted reference URL with sanitization and deduplication."""
        clean_topic, t_flags = sanitize_untrusted_text(topic, max_length=240)
        if not clean_topic:
            raise ValueError("Topic must not be empty")
        clean_notes, n_flags = sanitize_untrusted_text(notes or "", max_length=800)

        validated_url: str | None = None
        if source_url:
            validated_url = validate_outbound_url(
                source_url,
                allow_local_service=False,
                allowed_hosts=allowed_hosts,
            )

        fp = compute_signal_fingerprint("user_supplied", clean_topic, validated_url)
        record: dict[str, Any] = {
            "id": fp[:36],
            "topic": clean_topic,
            "source": "user_supplied",
            "source_url": validated_url,
            "source_time": datetime.now(UTC),
            "region": region,
            "language": language,
            "metric_name": None,
            "metric_value": None,
            "evidence_text": clean_notes or f"User-supplied brief: {clean_topic}",
            "sample_size": None,
            "confidence": 0.9,
            "permission_status": "allowed",
            "score": None,
            "status": "saved",
            "fingerprint": fp,
            "raw_metadata": {
                "is_verified_live_trend": False,
                "user_provided": True,
                "injection_flags": list(dict.fromkeys(t_flags + n_flags)),
            },
        }
        saved, _ = self._persist_signal(db, record)
        return saved

    def generate_evergreen_fallback(
        self,
        *,
        channel: ChannelProfile | None = None,
        count: int = 4,
        db: Session | None = None,
        region: str = "GLOBAL",
        language: str = "en",
    ) -> list[dict[str, Any]]:
        """Generate original evergreen topics when offline or no live source is available.

        Explicitly tagged `status='evergreen'` and `is_verified_live_trend=False` — NEVER
        misrepresented as live trend data.
        """
        blocked = {b.lower() for b in (channel.blocked_topics if channel else [])}
        base_topics = (
            list(channel.allowed_topics)
            if channel and channel.allowed_topics
            else [
                "Planetary brass gear ratio alignment loop",
                "Isochronous pendulum wave resonance in 3D",
                "Logarithmic orbital scale comparison visual explainer",
                "Exploded mechanical watch escapement reassembly",
                "Architectural miniature lighting mood transition",
            ]
        )

        results: list[dict[str, Any]] = []
        for raw_topic in base_topics:
            if len(results) >= count:
                break
            if any(b in raw_topic.lower() for b in blocked):
                continue
            fp = compute_signal_fingerprint("evergreen_fallback", raw_topic, None)
            record: dict[str, Any] = {
                "id": fp[:36],
                "topic": raw_topic[:240],
                "source": "evergreen_fallback",
                "source_url": None,
                "source_time": None,
                "region": region,
                "language": language,
                "metric_name": None,
                "metric_value": None,
                "evidence_text": "Evergreen original studio concept (offline fallback — NOT a live trend signal).",
                "sample_size": None,
                "confidence": 0.5,
                "permission_status": "evergreen_offline",
                "score": None,
                "status": "evergreen",
                "fingerprint": fp,
                "raw_metadata": {
                    "is_verified_live_trend": False,
                    "offline_fallback": True,
                },
            }
            saved, _ = self._persist_signal(db, record)
            results.append(saved)
        return results
