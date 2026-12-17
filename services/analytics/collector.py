"""Analytics metric snapshot collector, platform definitions, and CSV/JSON import/export.

Core guarantees (MET-01, MET-02):
- Schedules real collection windows: ``1h``, ``6h``, ``24h``, ``72h``, ``7d``.
- Strictly separates ``None`` (N/A / unavailable / deleted_or_private / blocked_external)
  from numeric ``0.0`` — missing or inaccessible video metrics are NEVER coerced to ``0``.
- Maintains a versioned platform metric definition dictionary and explicit cross-platform
  comparison warnings so Shorts, Reels, and TikTok figures are never blindly equated.
- Supports manual CSV and JSON import/export with lossless NULL preservation.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from services.publishers.base import AuthBlockedError, BasePublisher, PublisherError, RemoteMetricPoint
from services.publishers.outbox import PublishOutboxService
from vf_core.enums import Platform
from vf_core.models import MetricSnapshot, PlatformAccount, PlatformPost, utcnow
from vf_core.state_machine import record_audit

SNAPSHOT_WINDOWS: tuple[str, ...] = ("1h", "6h", "24h", "72h", "7d")

SNAPSHOT_WINDOW_DELTAS: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
    "72h": timedelta(hours=72),
    "7d": timedelta(days=7),
}

VALID_AVAILABILITY_STATUSES: frozenset[str] = frozenset(
    {"available", "unavailable", "deleted_or_private", "blocked_external"}
)

NULL_TOKENS: frozenset[str] = frozenset({"", "n/a", "na", "null", "none", "nan", "-"})

# ---------------------------------------------------------------------------
# Platform Metric Definition Dictionary & Cross-Platform Warnings
# ---------------------------------------------------------------------------

PLATFORM_METRIC_DEFINITIONS: dict[str, dict[str, dict[str, Any]]] = {
    "youtube": {
        "views": {
            "platform_field": "statistics.viewCount",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v3",
            "definition_version": "yt-2026.1",
            "description": "YouTube Shorts engaged/total view count reported by YouTube Data API v3.",
            "comparable_across_platforms": False,
        },
        "likes": {
            "platform_field": "statistics.likeCount",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v3",
            "definition_version": "yt-2026.1",
            "description": "Total public likes on the Short.",
            "comparable_across_platforms": True,
        },
        "comments": {
            "platform_field": "statistics.commentCount",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v3",
            "definition_version": "yt-2026.1",
            "description": "Total comment count on the Short.",
            "comparable_across_platforms": True,
        },
        "estimated_minutes_watched": {
            "platform_field": "estimatedMinutesWatched",
            "unit": "minutes",
            "is_cumulative": True,
            "api_version": "v2",
            "definition_version": "yt-analytics-2026.1",
            "description": "Cumulative watch time in minutes from YouTube Analytics API (24-48h lag typical).",
            "comparable_across_platforms": False,
        },
        "average_view_duration_sec": {
            "platform_field": "averageViewDuration",
            "unit": "seconds",
            "is_cumulative": False,
            "api_version": "v2",
            "definition_version": "yt-analytics-2026.1",
            "description": "Average playback duration per view in seconds (YouTube Analytics API).",
            "comparable_across_platforms": False,
        },
        "average_view_percentage": {
            "platform_field": "averageViewPercentage",
            "unit": "percent",
            "is_cumulative": False,
            "api_version": "v2",
            "definition_version": "yt-analytics-2026.1",
            "description": "Average percentage of video watched per view (can exceed 100% on loops).",
            "comparable_across_platforms": False,
        },
        "shares": {
            "platform_field": "shares",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v2",
            "definition_version": "yt-analytics-2026.1",
            "description": "Times the Short was shared via the YouTube share button.",
            "comparable_across_platforms": True,
        },
    },
    "instagram": {
        "views": {
            "platform_field": "views",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Instagram Reels views (unified Meta metric replacing legacy 'plays', includes replays).",
            "comparable_across_platforms": False,
        },
        "reach": {
            "platform_field": "reach",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Unique accounts that saw the Reel at least once.",
            "comparable_across_platforms": False,
        },
        "likes": {
            "platform_field": "likes",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Total likes on the Reel.",
            "comparable_across_platforms": True,
        },
        "comments": {
            "platform_field": "comments",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Total comments on the Reel.",
            "comparable_across_platforms": True,
        },
        "shares": {
            "platform_field": "shares",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Total shares/sends of the Reel.",
            "comparable_across_platforms": True,
        },
        "saved": {
            "platform_field": "saved",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Unique saves/bookmarks of the Reel.",
            "comparable_across_platforms": False,
        },
        "avg_watch_time_sec": {
            "platform_field": "ig_reels_avg_watch_time",
            "unit": "seconds",
            "is_cumulative": False,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Average watch time per play normalized from ms to seconds (includes replays).",
            "comparable_across_platforms": False,
        },
        "total_watch_time_sec": {
            "platform_field": "ig_reels_video_view_total_time",
            "unit": "seconds",
            "is_cumulative": True,
            "api_version": "v21.0",
            "definition_version": "ig-reels-2026.1",
            "description": "Total watch time across all views normalized from ms to seconds.",
            "comparable_across_platforms": False,
        },
    },
    "tiktok": {
        "views": {
            "platform_field": "video_views",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v2",
            "definition_version": "tiktok-2026.1",
            "description": "TikTok video plays (triggers immediately on autoplay start; manual import unless Display/Research approved).",
            "comparable_across_platforms": False,
        },
        "likes": {
            "platform_field": "likes",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v2",
            "definition_version": "tiktok-2026.1",
            "description": "Total likes (USER_REPORTED if imported via manual CSV/JSON).",
            "comparable_across_platforms": True,
        },
        "comments": {
            "platform_field": "comments",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v2",
            "definition_version": "tiktok-2026.1",
            "description": "Total comments.",
            "comparable_across_platforms": True,
        },
        "shares": {
            "platform_field": "shares",
            "unit": "count",
            "is_cumulative": True,
            "api_version": "v2",
            "definition_version": "tiktok-2026.1",
            "description": "Total shares.",
            "comparable_across_platforms": True,
        },
        "average_watch_time_sec": {
            "platform_field": "average_time_watched",
            "unit": "seconds",
            "is_cumulative": False,
            "api_version": "v2",
            "definition_version": "tiktok-2026.1",
            "description": "Average watch time exported manually from TikTok Studio.",
            "comparable_across_platforms": False,
        },
    },
}


def get_cross_platform_warnings(
    platforms: list[str],
    metric_names: list[str] | None = None,
) -> list[dict[str, str]]:
    """Return explicit analytical caveats when viewing or comparing multiple platforms."""
    norm_plats = sorted({p.strip().lower() for p in platforms if p})
    norm_metrics = {m.strip().lower() for m in (metric_names or [])}
    warnings: list[dict[str, str]] = []

    if len(norm_plats) > 1:
        warnings.append(
            {
                "code": "CROSS_PLATFORM_VIEW_DEFINITION_MISMATCH",
                "severity": "warning",
                "message": (
                    "YouTube Shorts, Instagram Reels, and TikTok define 'views' differently "
                    "(autoplay threshold, replay inclusion, and deduplication differ). "
                    "Always compare performance within the same platform cohort."
                ),
            }
        )
        if not norm_metrics or any("watch" in m or "duration" in m or "percentage" in m for m in norm_metrics):
            warnings.append(
                {
                    "code": "CROSS_PLATFORM_WATCH_TIME_MISMATCH",
                    "severity": "warning",
                    "message": (
                        "Watch-time & retention formulas differ: Instagram Reels avg watch time includes replays, "
                        "while YouTube Analytics reports lag 24-48h behind Data API view counts."
                    ),
                }
            )

    if "youtube" in norm_plats:
        warnings.append(
            {
                "code": "YOUTUBE_ANALYTICS_REPORTING_LAG",
                "severity": "info",
                "message": (
                    "YouTube Analytics watch-time/retention fields typically lag 24-48 hours; "
                    "missing values remain NULL (N/A) rather than 0."
                ),
            }
        )
    if "tiktok" in norm_plats:
        warnings.append(
            {
                "code": "TIKTOK_MANUAL_IMPORT_PROVENANCE",
                "severity": "info",
                "message": (
                    "TikTok metrics imported via CSV/JSON carry source='manual_csv'/'manual_json' "
                    "and are not API-verified."
                ),
            }
        )
    return warnings


# ---------------------------------------------------------------------------
# Dataclasses & Helper Functions
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class DueSnapshotTask:
    platform_post_id: str
    production_id: str
    platform: str
    remote_video_id: str
    period: str
    due_at: datetime


@dataclass(slots=True)
class CollectionSummary:
    posts_checked: int
    windows_collected: int
    snapshots_written: int
    available_count: int
    unavailable_count: int
    blocked_count: int
    deleted_or_private_count: int
    details: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class MetricImportResult:
    imported: int
    skipped: int
    null_preserved: int
    errors: list[str] = field(default_factory=list)


def _parse_optional_float(raw: Any) -> float | None:
    """Parse numeric metric value strictly preserving None/N/A (NEVER coercing missing -> 0)."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise TypeError("Boolean is not a valid metric_value")
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if text.lower() in NULL_TOKENS:
        return None
    return float(text)


# ---------------------------------------------------------------------------
# Collector Service
# ---------------------------------------------------------------------------


class AnalyticsCollector:
    """Collects scheduled 1h/6h/24h/72h/7d metric snapshots and manages CSV/JSON I/O."""

    def __init__(self, outbox: PublishOutboxService | None = None) -> None:
        self.outbox = outbox or PublishOutboxService()

    def find_due_snapshot_windows(
        self,
        db: Session,
        *,
        now: datetime | None = None,
    ) -> list[DueSnapshotTask]:
        """Identify all (platform_post, period) windows elapsed and not yet collected."""
        ref_now = now or utcnow()
        if ref_now.tzinfo is None:
            ref_now = ref_now.replace(tzinfo=UTC)

        posts = (
            db.execute(
                select(PlatformPost).where(
                    PlatformPost.remote_video_id.is_not(None),
                )
            )
            .scalars()
            .all()
        )
        due: list[DueSnapshotTask] = []
        for post in posts:
            anchor = post.published_at or post.created_at
            if anchor is None:
                continue
            if anchor.tzinfo is None:
                anchor = anchor.replace(tzinfo=UTC)

            existing_periods = set(
                db.execute(
                    select(MetricSnapshot.period)
                    .where(MetricSnapshot.platform_post_id == post.id)
                    .distinct()
                )
                .scalars()
                .all()
            )
            for window in SNAPSHOT_WINDOWS:
                if window in existing_periods:
                    continue
                due_at = anchor + SNAPSHOT_WINDOW_DELTAS[window]
                if ref_now >= due_at:
                    due.append(
                        DueSnapshotTask(
                            platform_post_id=post.id,
                            production_id=post.production_id,
                            platform=post.platform,
                            remote_video_id=str(post.remote_video_id),
                            period=window,
                            due_at=due_at,
                        )
                    )
        return due

    def collect_for_post(
        self,
        db: Session,
        post: PlatformPost,
        period: str,
        *,
        publisher: BasePublisher | None = None,
        account: PlatformAccount | None = None,
        actor: str = "analytics_collector",
    ) -> list[MetricSnapshot]:
        """Collect one snapshot window for a PlatformPost, preserving NULL vs 0 strictly."""
        if period not in SNAPSHOT_WINDOW_DELTAS:
            raise ValueError(f"Unsupported snapshot period '{period}'; expected one of {SNAPSHOT_WINDOWS}")
        if not post.remote_video_id:
            raise ValueError(f"PlatformPost '{post.id}' has no remote_video_id")

        plat = Platform(post.platform)
        resolved_account = account or (db.get(PlatformAccount, post.account_id) if post.account_id else None)
        resolved_pub = publisher or self.outbox.get_adapter(plat)

        points: list[RemoteMetricPoint]
        # If post is not API-verified or has no connected account, record explicit unavailable/blocked_external NULLs
        if not post.verified_via_api or resolved_account is None or resolved_account.connection_status != "connected":
            defs = PLATFORM_METRIC_DEFINITIONS.get(plat.value, {})
            reason_status = "blocked_external" if resolved_account is None or not post.verified_via_api else "unavailable"
            points = [
                RemoteMetricPoint(
                    platform=plat,
                    remote_video_id=post.remote_video_id,
                    metric_name=m_name,
                    metric_value=None,  # STRICT NULL — NEVER 0!
                    unit=str(meta["unit"]),
                    source="unavailable",
                    period=period,
                    is_cumulative=bool(meta["is_cumulative"]),
                    api_version=str(meta["api_version"]),
                    definition_version=str(meta["definition_version"]),
                    availability_status=reason_status,
                )
                for m_name, meta in defs.items()
            ]
        else:
            try:
                points = resolved_pub.get_metrics(resolved_account, post.remote_video_id, period=period)
            except AuthBlockedError:
                defs = PLATFORM_METRIC_DEFINITIONS.get(plat.value, {})
                points = [
                    RemoteMetricPoint(
                        platform=plat,
                        remote_video_id=post.remote_video_id,
                        metric_name=m_name,
                        metric_value=None,
                        unit=str(meta["unit"]),
                        source="unavailable",
                        period=period,
                        is_cumulative=bool(meta["is_cumulative"]),
                        api_version=str(meta["api_version"]),
                        definition_version=str(meta["definition_version"]),
                        availability_status="blocked_external",
                    )
                    for m_name, meta in defs.items()
                ]
            except PublisherError:
                defs = PLATFORM_METRIC_DEFINITIONS.get(plat.value, {})
                points = [
                    RemoteMetricPoint(
                        platform=plat,
                        remote_video_id=post.remote_video_id,
                        metric_name=m_name,
                        metric_value=None,
                        unit=str(meta["unit"]),
                        source="unavailable",
                        period=period,
                        is_cumulative=bool(meta["is_cumulative"]),
                        api_version=str(meta["api_version"]),
                        definition_version=str(meta["definition_version"]),
                        availability_status="unavailable",
                    )
                    for m_name, meta in defs.items()
                ]

        snapshots: list[MetricSnapshot] = []
        now = utcnow()
        for pt in points:
            # Guard invariant: non-available status MUST always store metric_value=None
            status = pt.availability_status if pt.availability_status in VALID_AVAILABILITY_STATUSES else "unavailable"
            val = float(pt.metric_value) if (status == "available" and pt.metric_value is not None) else None
            if val is None and status == "available":
                status = "unavailable"

            snap = MetricSnapshot(
                platform_post_id=post.id,
                production_id=post.production_id,
                platform=plat.value,
                remote_video_id=post.remote_video_id,
                metric_name=pt.metric_name,
                metric_value=val,
                unit=pt.unit,
                source=pt.source,
                period=period,
                is_cumulative=pt.is_cumulative,
                api_version=pt.api_version,
                definition_version=pt.definition_version,
                availability_status=status,
                collected_at=now,
            )
            db.add(snap)
            snapshots.append(snap)

        record_audit(
            db,
            action="analytics.snapshot_collected",
            entity_type="platform_post",
            entity_id=post.id,
            actor=actor,
            detail={
                "platform": plat.value,
                "period": period,
                "snapshot_count": len(snapshots),
                "available_count": sum(1 for s in snapshots if s.availability_status == "available"),
            },
        )
        db.flush()
        return snapshots

    def collect_due_snapshots(
        self,
        db: Session,
        *,
        now: datetime | None = None,
        actor: str = "analytics_collector",
    ) -> CollectionSummary:
        """Collect all due 1h/6h/24h/72h/7d metric windows across all published posts."""
        tasks = self.find_due_snapshot_windows(db, now=now)
        seen_posts: set[str] = set()
        total_snaps = 0
        avail = 0
        unavail = 0
        blocked = 0
        deleted = 0
        details: list[dict[str, Any]] = []

        for task in tasks:
            post = db.get(PlatformPost, task.platform_post_id)
            if post is None:
                continue
            seen_posts.add(post.id)
            snaps = self.collect_for_post(db, post, task.period, actor=actor)
            total_snaps += len(snaps)
            for s in snaps:
                if s.availability_status == "available":
                    avail += 1
                elif s.availability_status == "blocked_external":
                    blocked += 1
                elif s.availability_status == "deleted_or_private":
                    deleted += 1
                else:
                    unavail += 1
            details.append(
                {
                    "platform_post_id": post.id,
                    "platform": post.platform,
                    "period": task.period,
                    "snapshots": len(snaps),
                }
            )

        return CollectionSummary(
            posts_checked=len(seen_posts),
            windows_collected=len(tasks),
            snapshots_written=total_snaps,
            available_count=avail,
            unavailable_count=unavail,
            blocked_count=blocked,
            deleted_or_private_count=deleted,
            details=details,
        )

    # ------------------------------------------------------------------
    # Manual CSV & JSON Import / Export (Lossless NULL Preservation)
    # ------------------------------------------------------------------

    def import_metrics_csv(
        self,
        db: Session,
        csv_text: str,
        *,
        actor: str = "local_studio_user",
    ) -> MetricImportResult:
        """Import metric rows from CSV text. Blank/'N/A'/'null' values stay NULL (never 0)."""
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        records = [dict(row) for row in reader]
        return self._import_records(db, records, default_source="manual_csv", actor=actor)

    def import_metrics_json(
        self,
        db: Session,
        payload: list[dict[str, Any]] | str,
        *,
        actor: str = "local_studio_user",
    ) -> MetricImportResult:
        """Import metric rows from JSON string or list of dicts. NULL values stay NULL."""
        if isinstance(payload, str):
            parsed = json.loads(payload)
        else:
            parsed = payload
        if not isinstance(parsed, list):
            raise TypeError("JSON metrics import payload must be a list of metric objects")
        return self._import_records(db, parsed, default_source="manual_json", actor=actor)

    def _import_records(
        self,
        db: Session,
        records: list[dict[str, Any]],
        *,
        default_source: str,
        actor: str,
    ) -> MetricImportResult:
        imported = 0
        skipped = 0
        null_preserved = 0
        errors: list[str] = []

        for idx, rec in enumerate(records, start=1):
            try:
                platform = str(rec.get("platform") or "").strip().lower()
                if platform not in ("youtube", "instagram", "tiktok"):
                    raise ValueError(f"Unsupported platform '{platform}'")
                remote_video_id = str(rec.get("remote_video_id") or "").strip()
                metric_name = str(rec.get("metric_name") or "").strip()
                if not remote_video_id or not metric_name:
                    raise ValueError("Missing remote_video_id or metric_name")

                period = str(rec.get("period") or "24h").strip()
                if period not in SNAPSHOT_WINDOW_DELTAS:
                    raise ValueError(f"Invalid period '{period}' (expected {SNAPSHOT_WINDOWS})")

                metric_value = _parse_optional_float(rec.get("metric_value"))
                raw_status = str(rec.get("availability_status") or "").strip().lower()
                if metric_value is None:
                    availability = raw_status if raw_status in VALID_AVAILABILITY_STATUSES - {"available"} else "unavailable"
                    null_preserved += 1
                else:
                    availability = raw_status if raw_status in VALID_AVAILABILITY_STATUSES else "available"
                    if availability != "available":
                        metric_value = None
                        null_preserved += 1

                defn = PLATFORM_METRIC_DEFINITIONS.get(platform, {}).get(metric_name, {})
                unit = str(rec.get("unit") or defn.get("unit") or "count").strip()
                is_cumulative = bool(defn.get("is_cumulative", True))
                api_version = str(rec.get("api_version") or defn.get("api_version") or "manual")
                def_version = str(rec.get("definition_version") or defn.get("definition_version") or "manual-1.0")

                snap = MetricSnapshot(
                    platform_post_id=rec.get("platform_post_id") or None,
                    production_id=rec.get("production_id") or None,
                    platform=platform,
                    remote_video_id=remote_video_id,
                    metric_name=metric_name,
                    metric_value=metric_value,
                    unit=unit,
                    source=str(rec.get("source") or default_source),
                    period=period,
                    is_cumulative=is_cumulative,
                    api_version=api_version,
                    definition_version=def_version,
                    availability_status=availability,
                    collected_at=utcnow(),
                )
                db.add(snap)
                imported += 1
            except (ValueError, TypeError, KeyError) as exc:
                skipped += 1
                errors.append(f"Row {idx}: {exc}")

        if imported > 0:
            record_audit(
                db,
                action="analytics.manual_import",
                entity_type="metric_snapshot",
                entity_id="batch",
                actor=actor,
                detail={
                    "source": default_source,
                    "imported": imported,
                    "skipped": skipped,
                    "null_preserved": null_preserved,
                },
            )
            db.flush()

        return MetricImportResult(
            imported=imported,
            skipped=skipped,
            null_preserved=null_preserved,
            errors=errors,
        )

    def _query_snapshots(
        self,
        db: Session,
        *,
        production_id: str | None = None,
        platform: str | None = None,
        period: str | None = None,
    ) -> list[MetricSnapshot]:
        filters = []
        if production_id:
            filters.append(MetricSnapshot.production_id == production_id)
        if platform:
            filters.append(MetricSnapshot.platform == platform.lower())
        if period:
            filters.append(MetricSnapshot.period == period)
        stmt = select(MetricSnapshot)
        if filters:
            stmt = stmt.where(and_(*filters))
        stmt = stmt.order_by(MetricSnapshot.collected_at.asc())
        return list(db.execute(stmt).scalars().all())

    def export_metrics_json(
        self,
        db: Session,
        *,
        production_id: str | None = None,
        platform: str | None = None,
        period: str | None = None,
    ) -> dict[str, Any]:
        """Export metric snapshots as JSON with explicit NULL preservation and platform warnings."""
        rows = self._query_snapshots(db, production_id=production_id, platform=platform, period=period)
        platforms_seen = sorted({r.platform for r in rows})
        metrics_seen = sorted({r.metric_name for r in rows})
        return {
            "exported_at_utc": utcnow().isoformat(),
            "count": len(rows),
            "warnings": get_cross_platform_warnings(platforms_seen, metrics_seen),
            "records": [
                {
                    "id": r.id,
                    "platform_post_id": r.platform_post_id,
                    "production_id": r.production_id,
                    "platform": r.platform,
                    "remote_video_id": r.remote_video_id,
                    "metric_name": r.metric_name,
                    "metric_value": r.metric_value,  # None serializes cleanly to JSON null
                    "unit": r.unit,
                    "source": r.source,
                    "period": r.period,
                    "is_cumulative": r.is_cumulative,
                    "api_version": r.api_version,
                    "definition_version": r.definition_version,
                    "availability_status": r.availability_status,
                    "collected_at": r.collected_at.isoformat() if r.collected_at else None,
                }
                for r in rows
            ],
        }

    def export_metrics_csv(
        self,
        db: Session,
        *,
        production_id: str | None = None,
        platform: str | None = None,
        period: str | None = None,
    ) -> str:
        """Export metric snapshots as CSV; NULL metric_value is written as empty string (NEVER 0)."""
        rows = self._query_snapshots(db, production_id=production_id, platform=platform, period=period)
        fieldnames = [
            "id",
            "platform_post_id",
            "production_id",
            "platform",
            "remote_video_id",
            "metric_name",
            "metric_value",
            "unit",
            "source",
            "period",
            "is_cumulative",
            "api_version",
            "definition_version",
            "availability_status",
            "collected_at",
        ]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "id": r.id,
                    "platform_post_id": r.platform_post_id or "",
                    "production_id": r.production_id or "",
                    "platform": r.platform,
                    "remote_video_id": r.remote_video_id,
                    "metric_name": r.metric_name,
                    "metric_value": "" if r.metric_value is None else r.metric_value,
                    "unit": r.unit,
                    "source": r.source,
                    "period": r.period,
                    "is_cumulative": r.is_cumulative,
                    "api_version": r.api_version,
                    "definition_version": r.definition_version,
                    "availability_status": r.availability_status,
                    "collected_at": r.collected_at.isoformat() if r.collected_at else "",
                }
            )
        return buf.getvalue()
