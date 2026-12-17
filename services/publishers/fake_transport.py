"""In-memory Fake Publish Transport & Outbound Network Guard for zero-side-effect testing.

NEVER touches external networks, external OAuth endpoints, or live social media accounts.
Supports deterministic scripting of 200, 429 Retry-After, 5xx, 401 reconnect, permanent 4xx,
and ambiguous timeout responses, plus remote state reconciliation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.publishers.base import (
    AuthBlockedError,
    BasePublisher,
    ConnectResult,
    DisconnectResult,
    MediaValidationResult,
    PreparedMetadata,
    PublisherCapabilities,
    PublisherError,
    RateLimitError,
    ReconcileResult,
    RemoteMetricPoint,
    RemoteStatusResult,
    TokenRefreshResult,
    UnknownRemoteStateError,
    UploadResult,
    sanitize_summary,
)
from vf_core.config import Settings, get_settings
from vf_core.enums import Platform, PublishStatus
from vf_core.models import ChannelProfile, PlatformAccount, Production, PublishIntent
from vf_core.security import SecurityError


def assert_outbound_publish_allowed(settings: Settings | None = None) -> None:
    """Block any real outbound network publish attempt when sandbox network block or fake transport is enabled."""
    cfg = settings or get_settings()
    if cfg.block_outbound_publish_network or cfg.publish_transport.lower() == "fake":
        raise SecurityError(
            "OUTBOUND_PUBLISH_NETWORK_BLOCKED: İzole test ortamında gerçek dış yayın ağ çıkışı engellendi."
        )


@dataclass
class FakeDeliveryRecord:
    delivery_id: str
    platform: str
    intent_id: str
    idempotency_key: str
    channel_id: str | None
    content_version: int
    schedule_occurrence_utc: str | None
    title: str
    remote_id: str
    delivered_at_utc: str
    masked_headers: dict[str, str] = field(default_factory=dict)


class FakePublishTransport:
    """Deterministic in-memory transport recording deliveries and simulating platform errors."""

    def __init__(
        self,
        *,
        script: list[dict[str, Any]] | None = None,
        reconcile_outcomes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._script: list[dict[str, Any]] = list(script or [])
        self._reconcile_outcomes: dict[str, dict[str, Any]] = dict(reconcile_outcomes or {})
        self.deliveries: list[FakeDeliveryRecord] = []
        self.call_count: int = 0
        self.last_masked_request: dict[str, Any] | None = None

    def send(
        self,
        *,
        platform: Platform,
        intent: PublishIntent,
        account: PlatformAccount | None,
        metadata: PreparedMetadata,
    ) -> UploadResult:
        self.call_count += 1
        masked_headers = {
            "Authorization": "Bearer [REDACTED]",
            "Idempotency-Key": intent.idempotency_key,
            "X-Fake-Transport": "true",
        }
        self.last_masked_request = sanitize_summary(
            {
                "transport": "fake_in_memory",
                "platform": platform.value,
                "endpoint": f"fake://{platform.value}/v1/videos",
                "headers": masked_headers,
                "intent_id": intent.id,
                "idempotency_key": intent.idempotency_key,
                "channel_id": intent.channel_id,
                "content_version": intent.content_version,
                "schedule_occurrence_utc": (
                    intent.schedule_occurrence_utc.isoformat() if intent.schedule_occurrence_utc else None
                ),
                "title": metadata.title,
                "privacy_status": metadata.privacy_status,
            }
        )

        step = self._script.pop(0) if self._script else {"status": 200}
        status = step.get("status", 200)

        if status in ("timeout", "ambiguous"):
            raise UnknownRemoteStateError(
                "Sahte taşıyıcı zaman aşımı: uzak durum belirsiz, uzlaştırma (reconcile) gerekli.",
                remote_id=step.get("remote_id"),
                http_status=504,
                detail={"fake_transport": True, "needs_reconciliation": True},
            )
        if status == 429:
            raise RateLimitError(
                "Sahte taşıyıcı HTTP 429 kota sınırı",
                retry_after_seconds=float(step.get("retry_after", 2.0)),
                http_status=429,
                detail={"fake_transport": True},
            )
        if status == 401:
            raise AuthBlockedError(
                "Sahte taşıyıcı HTTP 401: hesap yeniden bağlanmalı.",
                http_status=401,
                detail={"fake_transport": True, "reconnect_required": True},
            )
        if isinstance(status, int) and 500 <= status <= 599:
            raise PublisherError(
                f"Sahte taşıyıcı geçici sunucu hatası HTTP {status}",
                code=f"http_{status}",
                http_status=status,
                retryable=True,
                detail={"fake_transport": True},
            )
        if isinstance(status, int) and 400 <= status <= 499:
            raise PublisherError(
                f"Sahte taşıyıcı kalıcı red HTTP {status}: {step.get('error', 'permanent_error')}",
                code="permanent_platform_rejection",
                http_status=status,
                retryable=False,
                detail={"fake_transport": True, "manual_review_required": True, "reason": step.get("error", "permanent_error")},
            )

        remote_id = str(step.get("remote_id") or f"fake_{platform.value}_{uuid.uuid4().hex[:10]}")
        rec = FakeDeliveryRecord(
            delivery_id=uuid.uuid4().hex[:12],
            platform=platform.value,
            intent_id=intent.id,
            idempotency_key=intent.idempotency_key,
            channel_id=intent.channel_id,
            content_version=int(intent.content_version or 1),
            schedule_occurrence_utc=(
                intent.schedule_occurrence_utc.isoformat() if intent.schedule_occurrence_utc else None
            ),
            title=metadata.title,
            remote_id=remote_id,
            delivered_at_utc=datetime.now(UTC).isoformat(),
            masked_headers=masked_headers,
        )
        self.deliveries.append(rec)
        return UploadResult(
            platform=platform,
            outcome="fake_delivered",
            status=PublishStatus.PUBLISHED,
            dry_run=False,
            remote_id=remote_id,
            permalink=f"fake://{platform.value}/watch/{remote_id}",
            http_status=200,
            verified_via_api=False,
            response_summary={
                "transport": "fake_in_memory",
                "fake_delivery_id": rec.delivery_id,
                "remote_id": remote_id,
                "masked_request_summary": self.last_masked_request,
            },
        )

    def reconcile(self, platform: Platform, intent: PublishIntent, remote_id: str | None) -> ReconcileResult:
        spec = self._reconcile_outcomes.get(intent.id) or self._reconcile_outcomes.get("default")
        if spec:
            return ReconcileResult(
                platform=platform,
                found=bool(spec.get("found", False)),
                status=PublishStatus(spec.get("status", PublishStatus.FAILED.value)),
                remote_id=spec.get("remote_id", remote_id),
                permalink=spec.get("permalink"),
                remote_status=spec.get("remote_status", "reconciled"),
                safe_to_retry=bool(spec.get("safe_to_retry", not spec.get("found", False))),
                verified_via_api=False,
                detail={"transport": "fake_in_memory"},
            )
        existing = next((d for d in self.deliveries if d.idempotency_key == intent.idempotency_key), None)
        if existing:
            return ReconcileResult(
                platform=platform,
                found=True,
                status=PublishStatus.PUBLISHED,
                remote_id=existing.remote_id,
                permalink=f"fake://{platform.value}/watch/{existing.remote_id}",
                remote_status="PUBLISHED",
                safe_to_retry=False,
                verified_via_api=False,
                detail={"transport": "fake_in_memory", "matched_delivery": existing.delivery_id},
            )
        return ReconcileResult(
            platform=platform,
            found=False,
            status=PublishStatus.FAILED,
            remote_id=None,
            remote_status="not_found_on_fake_transport",
            safe_to_retry=True,
            verified_via_api=False,
            detail={"transport": "fake_in_memory"},
        )


class FakePlatformPublisher(BasePublisher):
    """BasePublisher adapter wired exclusively to FakePublishTransport (0 outbound network calls)."""

    def __init__(self, platform: Platform, transport: FakePublishTransport, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.platform = platform
        self.transport = transport

    def capabilities(self) -> PublisherCapabilities:
        return PublisherCapabilities(
            platform=self.platform,
            supports_direct_upload=True,
            supports_resumable_upload=True,
            supports_scheduled_publish=True,
            supports_custom_thumbnail_api=True,
            supports_analytics_api=False,
            supports_export_bundle=True,
            login_methods=("fake_sandbox",),
            notes=("Sahte taşıyıcı aktif — sıfır dış ağ çağrısı.",),
        )

    def connect(self, **kwargs: Any) -> ConnectResult:
        method = str(kwargs.get("login_method") or "fake_sandbox").strip().lower()
        if self.platform == Platform.TIKTOK and method == "export_center":
            return ConnectResult(
                platform=self.platform,
                status="export_only_ready",
                login_method="export_center",
                audit_status="export_only",
                authorization_url=None,
                notes=["TikTok Dışa Aktarım ve Onay Merkezi yerel paket üretimine hazırdır (dış ağ çağrısı yapılmaz)."],
            )
        return ConnectResult(
            platform=self.platform,
            status="setup_missing",
            login_method=method,
            authorization_url=None,
            notes=["İzole test ortamında canlı OAuth devre dışıdır; yerel dışa aktarım paketi kullanılabilir."],
        )

    def refresh(self, account: PlatformAccount) -> TokenRefreshResult:
        return TokenRefreshResult(
            refreshed=False,
            token_secret_ref=account.token_secret_ref or "",
            token_expires_at=account.token_expires_at,
            detail={"transport": "fake_in_memory"},
        )

    def validate_media(self, media_path: Path, metadata: dict[str, Any] | None = None) -> MediaValidationResult:
        exists = media_path.exists()
        return MediaValidationResult(
            valid=exists,
            errors=[] if exists else [f"Medya bulunamadı: {media_path}"],
            probe={"exists": exists, "size_bytes": media_path.stat().st_size if exists else 0},
        )

    def disconnect(self, account: PlatformAccount) -> DisconnectResult:
        return DisconnectResult(
            platform=self.platform,
            disconnected=True,
            revoked_remotely=False,
            secret_deleted=False,
            detail={"transport": "fake_in_memory"},
        )

    def prepare_metadata(
        self,
        intent: PublishIntent,
        production: Production | None = None,
        channel: ChannelProfile | None = None,
        *,
        extra: dict[str, Any] | None = None,
    ) -> PreparedMetadata:
        return PreparedMetadata(
            platform=self.platform,
            title=intent.title[:100],
            description=intent.description or "",
            tags=list(intent.tags_json or []),
            privacy_status=intent.privacy_status or "private",
            ai_disclosure=bool(intent.ai_disclosure),
            sponsor_disclosure=bool(intent.sponsor_disclosure),
            payload={"transport": "fake_in_memory", **(extra or {})},
        )

    def upload(
        self,
        intent: PublishIntent,
        account: PlatformAccount | None,
        media_path: Path,
        prepared: PreparedMetadata,
        *,
        dry_run: bool = True,
        poster_path: Path | None = None,
        extra: dict[str, Any] | None = None,
    ) -> UploadResult:
        if dry_run:
            return UploadResult(
                platform=self.platform,
                outcome="dry_run_ok",
                status=PublishStatus(intent.status),
                dry_run=True,
                verified_via_api=False,
                response_summary={
                    "transport": "fake_in_memory",
                    "dry_run": True,
                    "masked_request_summary": {
                        "endpoint": f"fake://{self.platform.value}/v1/videos",
                        "headers": {"Authorization": "Bearer [REDACTED]", "Idempotency-Key": intent.idempotency_key},
                        "title": prepared.title,
                        "privacy_status": prepared.privacy_status,
                        "media_exists": media_path.exists(),
                    },
                },
            )
        return self.transport.send(platform=self.platform, intent=intent, account=account, metadata=prepared)

    def get_status(self, account: PlatformAccount, remote_id: str) -> RemoteStatusResult:
        return RemoteStatusResult(
            platform=self.platform,
            remote_id=remote_id,
            status=PublishStatus.PUBLISHED,
            remote_status="FAKE_PUBLISHED",
            verified_via_api=False,
        )

    def reconcile(
        self,
        intent: PublishIntent,
        account: PlatformAccount,
        *,
        remote_id: str | None = None,
    ) -> ReconcileResult:
        return self.transport.reconcile(self.platform, intent, remote_id)

    def get_metrics(
        self,
        account: PlatformAccount | None,
        remote_video_id: str,
        *,
        period: str = "24h",
    ) -> list[RemoteMetricPoint]:
        return []


def build_fake_adapters(transport: FakePublishTransport | None = None) -> dict[Platform, BasePublisher]:
    t = transport or FakePublishTransport()
    return {
        Platform.YOUTUBE: FakePlatformPublisher(Platform.YOUTUBE, t),
        Platform.INSTAGRAM: FakePlatformPublisher(Platform.INSTAGRAM, t),
        Platform.TIKTOK: FakePlatformPublisher(Platform.TIKTOK, t),
    }
