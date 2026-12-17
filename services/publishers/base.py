"""Common publisher interface, typed exceptions, and shared safety helpers.

All platform adapters (YouTube, Instagram, TikTok) implement ``BasePublisher`` so the
transactional outbox and Control Plane API interact through one strongly typed contract.
"""

from __future__ import annotations

import json
import random
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from vf_core.config import Settings, get_settings
from vf_core.enums import Platform, PublishStatus
from vf_core.models import ChannelProfile, PlatformAccount, Production, PublishIntent
from vf_core.security import (
    SecretVault,
    SecurityError,
    redact_secrets,
    validate_outbound_url,
)

# ---------------------------------------------------------------------------
# Typed Publisher Exceptions
# ---------------------------------------------------------------------------


class PublisherError(Exception):
    """Base typed exception for all platform publishing errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "publisher_error",
        http_status: int | None = None,
        retryable: bool = False,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(redact_secrets(message))
        self.code = code
        self.http_status = http_status
        self.retryable = retryable
        self.detail = detail or {}


class UnsupportedOperationError(PublisherError):
    """Raised when a platform or account login method does not support an operation."""

    def __init__(self, message: str, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="unsupported_operation", retryable=False, detail=detail)


class AuthBlockedError(PublisherError):
    """Raised on 401/403, missing OAuth config, missing scope, or expired/revoked tokens."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="auth_blocked",
            http_status=http_status,
            retryable=False,
            detail=detail,
        )


class RateLimitError(PublisherError):
    """Raised on HTTP 429 or platform quota exhaustion."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float | None = None,
        http_status: int = 429,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="rate_limited",
            http_status=http_status,
            retryable=True,
            detail=detail,
        )
        self.retry_after_seconds = retry_after_seconds


class UnknownRemoteStateError(PublisherError):
    """Raised when network/timeout failure leaves remote publication state uncertain.

    Callers MUST NOT blindly retry uploads after this error — they must invoke
    ``reconcile()`` first to inspect remote platform state.
    """

    def __init__(
        self,
        message: str,
        *,
        remote_id: str | None = None,
        http_status: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="unknown_remote_state",
            http_status=http_status,
            retryable=False,
            detail=detail,
        )
        self.remote_id = remote_id


class PublishPolicyError(PublisherError):
    """Raised when a local safety, QC, rights, kill-switch, consent, or platform policy blocks publishing."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "publish_policy_blocked",
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, retryable=False, detail=detail)


# ---------------------------------------------------------------------------
# Structured Data Contracts
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PublisherCapabilities:
    platform: Platform
    supports_direct_upload: bool
    supports_resumable_upload: bool
    supports_scheduled_publish: bool
    supports_custom_thumbnail_api: bool
    supports_analytics_api: bool
    supports_export_bundle: bool
    requires_audit_for_public_api: bool = False
    requires_per_post_consent: bool = False
    uses_browser_automation: bool = False
    login_methods: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(slots=True)
class ConnectResult:
    platform: Platform
    status: str  # authorization_required, connected, export_only_ready
    login_method: str
    authorization_url: str | None = None
    state: str | None = None
    code_verifier: str | None = None
    external_account_id: str | None = None
    display_name: str | None = None
    token_secret_ref: str | None = None
    token_expires_at: datetime | None = None
    scopes: list[str] = field(default_factory=list)
    capabilities: dict[str, Any] = field(default_factory=dict)
    audit_status: str = "unaudited"
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TokenRefreshResult:
    refreshed: bool
    token_secret_ref: str
    token_expires_at: datetime | None
    scopes: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class MediaValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    probe: dict[str, Any] = field(default_factory=dict)
    manual_guidance: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PreparedMetadata:
    platform: Platform
    title: str
    description: str
    tags: list[str]
    privacy_status: str
    ai_disclosure: bool
    sponsor_disclosure: bool
    made_for_kids: bool = False
    payload: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class UploadResult:
    platform: Platform
    outcome: str  # dry_run_ok, export_ready, uploaded, processing, published
    status: PublishStatus
    dry_run: bool
    remote_id: str | None = None
    permalink: str | None = None
    http_status: int | None = None
    verified_via_api: bool = False
    export_dir: str | None = None
    response_summary: dict[str, Any] = field(default_factory=dict)
    manual_guidance: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RemoteStatusResult:
    platform: Platform
    remote_id: str
    status: PublishStatus
    remote_status: str
    privacy_status: str | None = None
    permalink: str | None = None
    verified_via_api: bool = False
    failure_reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ReconcileResult:
    platform: Platform
    found: bool
    status: PublishStatus
    remote_id: str | None = None
    remote_status: str | None = None
    permalink: str | None = None
    safe_to_retry: bool = False
    verified_via_api: bool = False
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RemoteMetricPoint:
    platform: Platform
    remote_video_id: str
    metric_name: str
    metric_value: float | None  # None = N/A (NEVER coerced to 0)
    unit: str
    source: str
    period: str
    is_cumulative: bool = True
    api_version: str = "v1"
    definition_version: str = "1.0"
    availability_status: str = "available"  # available, unavailable, deleted_or_private, blocked_external
    note: str | None = None


@dataclass(slots=True)
class DisconnectResult:
    platform: Platform
    disconnected: bool
    revoked_remotely: bool
    secret_deleted: bool
    detail: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Shared Helpers (Backoff, Vault, FFprobe, Redaction, SSRF-safe HTTP)
# ---------------------------------------------------------------------------


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date)."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(0.0, secs)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = (dt - datetime.now(UTC)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError, OverflowError):
        return None


def compute_backoff_seconds(
    attempt: int,
    *,
    base: float = 2.0,
    cap: float = 300.0,
    retry_after: float | None = None,
    jitter_ratio: float = 0.25,
) -> float:
    """Compute bounded exponential backoff with jitter, honoring server Retry-After."""
    exp_delay = min(cap, base * (2 ** max(0, attempt - 1)))
    if retry_after is not None:
        exp_delay = max(exp_delay, min(cap, retry_after))
    jitter = exp_delay * jitter_ratio * random.random()
    return round(min(cap, exp_delay + jitter), 3)


def is_token_expired(expires_at: datetime | None, *, skew_seconds: int = 60) -> bool:
    """Return True if token expiration timestamp is reached within skew window."""
    if expires_at is None:
        return False
    exp = expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    return datetime.now(UTC) + timedelta(seconds=skew_seconds) >= exp


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


def load_token_bundle(vault: SecretVault, ref_id: str | None) -> dict[str, Any]:
    """Load and parse an encrypted JSON OAuth token bundle from DPAPI SecretVault."""
    if not ref_id:
        raise AuthBlockedError("Account has no encrypted token reference (token_secret_ref is empty)")
    raw = vault.get_secret(ref_id)
    if not raw:
        raise AuthBlockedError(
            f"Encrypted token not found in SecretVault for ref '{ref_id}' — reconnect required"
        )
    try:
        bundle = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuthBlockedError("Corrupted token bundle in SecretVault — reconnect required") from exc
    if not isinstance(bundle, dict) or not bundle.get("access_token"):
        raise AuthBlockedError("Token bundle missing access_token — reconnect required")
    return bundle


def save_token_bundle(vault: SecretVault, ref_id: str, bundle: dict[str, Any]) -> str:
    """Encrypt and persist an OAuth token bundle in Windows DPAPI SecretVault."""
    payload = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
    return vault.set_secret(ref_id, payload)


def sanitize_summary(data: Any, *, extra_secrets: list[str] | None = None) -> Any:
    """Recursively redact tokens/secrets before storing response summaries in DB or logs."""
    sensitive_keys = {
        "access_token",
        "refresh_token",
        "client_secret",
        "id_token",
        "authorization",
        "token",
        "secret",
        "code_verifier",
    }
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            if str(k).lower() in sensitive_keys:
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = sanitize_summary(v, extra_secrets=extra_secrets)
        return cleaned
    if isinstance(data, list):
        return [sanitize_summary(item, extra_secrets=extra_secrets) for item in data]
    if isinstance(data, str):
        return redact_secrets(data, extra_secrets=extra_secrets)
    return data


def probe_media_ffprobe(media_path: Path, ffprobe_bin: Path | None = None) -> dict[str, Any]:
    """Inspect a local video file with ffprobe (shell=False, strict timeout).

    Returns normalized video/audio metadata dictionary. If ffprobe is unavailable,
    returns minimal file-stat metadata with ``probe_available=False``.
    """
    if not media_path.exists() or not media_path.is_file():
        return {"exists": False, "probe_available": False, "error": "file_not_found"}

    size_bytes = media_path.stat().st_size
    settings = get_settings()
    probe_exe = ffprobe_bin or settings.resolved_ffprobe_bin
    if not probe_exe.exists():
        return {
            "exists": True,
            "size_bytes": size_bytes,
            "probe_available": False,
            "error": "ffprobe_not_installed",
        }

    cmd = [
        str(probe_exe),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(media_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "exists": True,
            "size_bytes": size_bytes,
            "probe_available": False,
            "error": f"ffprobe_exec_error:{type(exc).__name__}",
        }

    if proc.returncode != 0:
        return {
            "exists": True,
            "size_bytes": size_bytes,
            "probe_available": True,
            "decode_ok": False,
            "error": proc.stderr.strip()[:300] or f"ffprobe_exit_{proc.returncode}",
        }

    try:
        raw = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "exists": True,
            "size_bytes": size_bytes,
            "probe_available": True,
            "decode_ok": False,
            "error": "ffprobe_invalid_json",
        }

    streams = raw.get("streams", [])
    fmt = raw.get("format", {})
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(video_stream.get("width", 0)) if video_stream else 0
    height = int(video_stream.get("height", 0)) if video_stream else 0
    duration_sec: float | None = None
    raw_dur = fmt.get("duration") or (video_stream.get("duration") if video_stream else None)
    if raw_dur is not None:
        try:
            duration_sec = round(float(raw_dur), 3)
        except (TypeError, ValueError):
            duration_sec = None

    aspect_ratio = round(width / height, 4) if width > 0 and height > 0 else None

    return {
        "exists": True,
        "probe_available": True,
        "decode_ok": video_stream is not None,
        "size_bytes": size_bytes,
        "duration_sec": duration_sec,
        "width": width,
        "height": height,
        "aspect_ratio": aspect_ratio,
        "video_codec": (video_stream.get("codec_name") or "").lower() if video_stream else None,
        "audio_codec": (audio_stream.get("codec_name") or "").lower() if audio_stream else None,
        "has_audio": audio_stream is not None,
        "format_name": fmt.get("format_name"),
    }


def verify_platform_endpoint(
    url: str,
    allowed_hosts: frozenset[str],
    *,
    enforce_dns: bool = True,
) -> str:
    """Validate that an outbound platform API URL is HTTPS and strictly in allowed_hosts."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        raise PublishPolicyError(f"Outbound platform URL must use HTTPS (got {parsed.scheme!r})")
    if host not in allowed_hosts:
        raise PublishPolicyError(f"Outbound platform host not allowed: {host}")
    if enforce_dns:
        try:
            validate_outbound_url(url, allow_local_service=False, allowed_hosts=set(allowed_hosts))
        except SecurityError as exc:
            raise PublishPolicyError(f"Outbound SSRF check blocked URL: {exc}") from exc
    return url


# ---------------------------------------------------------------------------
# BasePublisher Abstract Contract
# ---------------------------------------------------------------------------


class BasePublisher(ABC):
    """Unified interface for official platform publishers and export centers."""

    platform: Platform
    allowed_hosts: frozenset[str] = frozenset()

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        vault: SecretVault | None = None,
        http_client: httpx.Client | None = None,
        enforce_dns_ssrf: bool | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.vault = vault or SecretVault(self.settings.secrets_dir)
        self._external_client = http_client is not None
        self._http_client = http_client
        # Default to strict DNS SSRF verification in production; if a custom test client/transport
        # is explicitly injected, still enforce HTTPS + host allowlist without flaking offline DNS.
        if enforce_dns_ssrf is None:
            self._enforce_dns_ssrf = http_client is None
        else:
            self._enforce_dns_ssrf = enforce_dns_ssrf

    def _get_client(self, timeout: float = 30.0) -> httpx.Client:
        if self._http_client is not None:
            return self._http_client
        return httpx.Client(timeout=timeout, follow_redirects=False)

    def _request(
        self,
        method: str,
        url: str,
        *,
        timeout: float = 30.0,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | bytes | None = None,
        content: bytes | None = None,
        is_mutating_upload: bool = False,
        remote_id_hint: str | None = None,
        allowed_hosts_override: frozenset[str] | None = None,
    ) -> httpx.Response:
        """Execute an SSRF-validated HTTPS request with unified error classification."""
        if self.settings.block_outbound_publish_network or self.settings.publish_transport.lower() == "fake":
            if self._http_client is None:
                raise SecurityError(
                    "OUTBOUND_PUBLISH_NETWORK_BLOCKED: İzole ortamda gerçek dış platform HTTP çağrısı engellendi."
                )
        hosts = allowed_hosts_override if allowed_hosts_override is not None else self.allowed_hosts
        verify_platform_endpoint(url, hosts, enforce_dns=self._enforce_dns_ssrf)

        client = self._get_client(timeout=timeout)
        close_after = not self._external_client
        try:
            resp = client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
                data=data,
                content=content,
                timeout=timeout,
            )
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            if is_mutating_upload:
                raise UnknownRemoteStateError(
                    f"Network/timeout error during mutating {self.platform.value} request; "
                    f"reconcile() required before any retry: {type(exc).__name__}",
                    remote_id=remote_id_hint,
                    detail={"exception": type(exc).__name__},
                ) from exc
            raise PublisherError(
                f"Transient network error contacting {self.platform.value}: {type(exc).__name__}",
                code="network_error",
                retryable=True,
                detail={"exception": type(exc).__name__},
            ) from exc
        finally:
            if close_after:
                client.close()

        return resp

    def _raise_for_http_error(
        self,
        resp: httpx.Response,
        *,
        context: str,
        is_mutating_upload: bool = False,
        remote_id_hint: str | None = None,
    ) -> None:
        """Map HTTP error codes consistently to typed PublisherError subclasses."""
        if 200 <= resp.status_code < 300:
            return
        body_snippet = redact_secrets(resp.text[:500])
        detail = {"status_code": resp.status_code, "context": context, "body": body_snippet}

        if resp.status_code in (401, 403):
            raise AuthBlockedError(
                f"{self.platform.value} authentication/permission rejected during {context} "
                f"(HTTP {resp.status_code})",
                http_status=resp.status_code,
                detail=detail,
            )
        if resp.status_code == 429:
            retry_after = parse_retry_after(resp.headers.get("Retry-After"))
            raise RateLimitError(
                f"{self.platform.value} rate limit exceeded during {context} (HTTP 429)",
                retry_after_seconds=retry_after,
                http_status=429,
                detail=detail,
            )
        if 500 <= resp.status_code < 600:
            if is_mutating_upload:
                raise UnknownRemoteStateError(
                    f"{self.platform.value} returned HTTP {resp.status_code} after mutating {context}; "
                    "reconcile() required before retrying",
                    remote_id=remote_id_hint,
                    http_status=resp.status_code,
                    detail=detail,
                )
            raise PublisherError(
                f"{self.platform.value} upstream server error during {context} (HTTP {resp.status_code})",
                code="upstream_5xx",
                http_status=resp.status_code,
                retryable=True,
                detail=detail,
            )
        raise PublisherError(
            f"{self.platform.value} rejected {context} with HTTP {resp.status_code}: {body_snippet}",
            code="http_client_error",
            http_status=resp.status_code,
            retryable=False,
            detail=detail,
        )

    @abstractmethod
    def capabilities(self) -> PublisherCapabilities:
        """Describe honest platform capabilities and caveats."""

    @abstractmethod
    def connect(
        self,
        *,
        auth_code: str | None = None,
        code_verifier: str | None = None,
        state: str | None = None,
        expected_state: str | None = None,
        redirect_uri: str | None = None,
        login_method: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> ConnectResult:
        """Initiate OAuth 2.0 + PKCE connection or complete token exchange."""

    @abstractmethod
    def refresh(self, account: PlatformAccount) -> TokenRefreshResult:
        """Refresh an expiring OAuth access token via SecretVault."""

    @abstractmethod
    def validate_media(
        self,
        media_path: Path,
        metadata: dict[str, Any] | None = None,
    ) -> MediaValidationResult:
        """Validate technical media specifications for the target platform."""

    @abstractmethod
    def prepare_metadata(
        self,
        intent: PublishIntent,
        production: Production | None = None,
        channel: ChannelProfile | None = None,
        *,
        extra: dict[str, Any] | None = None,
    ) -> PreparedMetadata:
        """Build and validate platform-compliant metadata payload."""

    @abstractmethod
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
        """Execute dry-run validation, local export, or official platform upload."""

    @abstractmethod
    def get_status(self, account: PlatformAccount, remote_id: str) -> RemoteStatusResult:
        """Query live remote processing and publication status."""

    @abstractmethod
    def reconcile(
        self,
        intent: PublishIntent,
        account: PlatformAccount,
        *,
        remote_id: str | None = None,
    ) -> ReconcileResult:
        """Resolve UNKNOWN_REMOTE_STATE before ever allowing a retry."""

    @abstractmethod
    def get_metrics(
        self,
        account: PlatformAccount | None,
        remote_video_id: str,
        *,
        period: str = "24h",
    ) -> list[RemoteMetricPoint]:
        """Fetch official metrics; missing/unsupported values MUST be None (never 0)."""

    @abstractmethod
    def disconnect(self, account: PlatformAccount) -> DisconnectResult:
        """Revoke token (best-effort) and remove encrypted credentials from SecretVault."""
