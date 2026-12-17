"""Official YouTube Data API v3 + YouTube Analytics API publisher adapter.

Security & safety guarantees:
- OAuth 2.0 Authorization Code + PKCE (RFC 7636 S256) with constant-time state verification
- Minimum scopes only: youtube.upload, youtube.readonly, yt-analytics.readonly
- Tokens encrypted in Windows DPAPI SecretVault; DB holds only token_secret_ref
- Explicit status.privacyStatus = "private" by default (never relies on API default)
- Supports selfDeclaredMadeForKids and containsSyntheticMedia (synthetic/altered disclosure)
- HTTP 200 on upload alone NEVER transitions to PUBLISHED — processingDetails must confirm
- Network timeout / 5xx on mutating PUT raises UnknownRemoteStateError (must reconcile first)
"""

from __future__ import annotations

import hmac
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from services.publishers.base import (
    AuthBlockedError,
    BasePublisher,
    ConnectResult,
    DisconnectResult,
    MediaValidationResult,
    PreparedMetadata,
    PublisherCapabilities,
    PublisherError,
    PublishPolicyError,
    ReconcileResult,
    RemoteMetricPoint,
    RemoteStatusResult,
    TokenRefreshResult,
    UnknownRemoteStateError,
    UploadResult,
    is_token_expired,
    load_token_bundle,
    parse_iso_datetime,
    probe_media_ffprobe,
    sanitize_summary,
    save_token_bundle,
)
from vf_core.enums import Platform, PublishStatus
from vf_core.models import ChannelProfile, PlatformAccount, Production, PublishIntent
from vf_core.security import generate_pkce_pair, generate_token

YOUTUBE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
YOUTUBE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_PLAYLIST_ITEMS_URL = "https://www.googleapis.com/youtube/v3/playlistItems"
YOUTUBE_RESUMABLE_UPLOAD_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
)
YOUTUBE_ANALYTICS_REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"

SCOPE_UPLOAD = "https://www.googleapis.com/auth/youtube.upload"
SCOPE_READONLY = "https://www.googleapis.com/auth/youtube.readonly"
SCOPE_ANALYTICS = "https://www.googleapis.com/auth/yt-analytics.readonly"

YOUTUBE_MIN_SCOPES: tuple[str, ...] = (SCOPE_UPLOAD, SCOPE_READONLY, SCOPE_ANALYTICS)

ALLOWED_PRIVACY_VALUES = frozenset({"private", "unlisted", "public"})
MAX_TITLE_CHARS = 100
MAX_DESCRIPTION_CHARS = 5000
MAX_TAGS_TOTAL_CHARS = 500
MAX_SHORTS_DURATION_SEC = 180.0
RECOMMENDED_SHORTS_DURATION_SEC = 60.0
MAX_UPLOAD_BYTES = 256 * 1024 * 1024 * 1024  # 256 GB YouTube Data API limit


def _sanitize_youtube_text(text: str) -> str:
    """YouTube Data API rejects '<' and '>' in titles/descriptions."""
    return re.sub(r"[<>]", "", text or "").strip()


class YouTubePublisher(BasePublisher):
    """Official YouTube Data API v3 + YouTube Analytics API adapter."""

    platform = Platform.YOUTUBE
    allowed_hosts = frozenset(
        {
            "accounts.google.com",
            "oauth2.googleapis.com",
            "www.googleapis.com",
            "upload.googleapis.com",
            "youtubeanalytics.googleapis.com",
        }
    )

    def capabilities(self) -> PublisherCapabilities:
        return PublisherCapabilities(
            platform=Platform.YOUTUBE,
            supports_direct_upload=True,
            supports_resumable_upload=True,
            supports_scheduled_publish=True,
            supports_custom_thumbnail_api=False,
            supports_analytics_api=True,
            supports_export_bundle=False,
            requires_audit_for_public_api=False,
            requires_per_post_consent=False,
            uses_browser_automation=False,
            login_methods=("oauth2_pkce",),
            notes=(
                "Default privacyStatus is explicitly forced to 'private'.",
                (
                    "YouTube Shorts custom thumbnails via thumbnails.set API have platform caveats; "
                    "a local poster.png is exported alongside manual YouTube Studio guidance."
                ),
                "YouTube Analytics API reports typically lag 24-48 hours; unavailable metrics remain None.",
            ),
        )

    # ------------------------------------------------------------------
    # OAuth 2.0 + PKCE Lifecycle
    # ------------------------------------------------------------------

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
        client_id = (self.settings.youtube_client_id or "").strip()
        client_secret = (self.settings.youtube_client_secret or "").strip()
        vault_redirect = ""
        try:
            if not client_id:
                client_id = (self.vault.get_secret("oauth.dev.youtube_client_id") or "").strip()
            if not client_secret:
                client_secret = (self.vault.get_secret("oauth.dev.youtube_client_secret") or "").strip()
            vault_redirect = (self.vault.get_secret("oauth.dev.youtube_redirect_uri") or "").strip()
        except Exception:
            pass
        if not client_id:
            raise AuthBlockedError(
                "YouTube OAuth İstemci Kimliği (VF_YOUTUBE_CLIENT_ID) yapılandırılmamış. "
                "Hesap Bağlantıları sihirbazından Google Cloud OAuth 2.0 istemci kimliğini ekleyebilir veya yerel yayın paketini kullanabilirsiniz."
            )
        resolved_redirect = (redirect_uri or vault_redirect or self.settings.youtube_redirect_uri).strip()
        requested_scopes = list(YOUTUBE_MIN_SCOPES)

        # Step 1: Generate OAuth 2.0 + PKCE authorization URL
        if auth_code is None:
            verifier, challenge = generate_pkce_pair()
            oauth_state = state or generate_token(24)
            query = urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": resolved_redirect,
                    "response_type": "code",
                    "scope": " ".join(requested_scopes),
                    "access_type": "offline",
                    "prompt": "consent",
                    "include_granted_scopes": "true",
                    "state": oauth_state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
            return ConnectResult(
                platform=Platform.YOUTUBE,
                status="authorization_required",
                login_method="oauth2_pkce",
                authorization_url=f"{YOUTUBE_AUTH_URL}?{query}",
                state=oauth_state,
                code_verifier=verifier,
                scopes=requested_scopes,
                notes=[
                    "Open authorization_url in user browser and complete Google OAuth consent.",
                    "Minimum scopes requested: youtube.upload, youtube.readonly, yt-analytics.readonly.",
                ],
            )

        # Step 2: Callback verification & token exchange
        if not state or not expected_state or not hmac.compare_digest(state, expected_state):
            raise AuthBlockedError("YouTube OAuth state mismatch — possible CSRF or expired flow")
        if not code_verifier or len(code_verifier) < 43:
            raise AuthBlockedError("Missing or invalid PKCE code_verifier for YouTube token exchange")

        token_form: dict[str, str] = {
            "client_id": client_id,
            "code": auth_code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": resolved_redirect,
        }
        if client_secret:
            token_form["client_secret"] = client_secret

        resp = self._request("POST", YOUTUBE_TOKEN_URL, data=token_form, timeout=20.0)
        self._raise_for_http_error(resp, context="youtube_token_exchange")
        token_data = resp.json()
        access_token = str(token_data.get("access_token") or "")
        if not access_token:
            raise AuthBlockedError("YouTube token endpoint returned empty access_token")

        expires_in = int(token_data.get("expires_in", 3600))
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
        granted_scopes = (
            str(token_data.get("scope", "")).split()
            if token_data.get("scope")
            else requested_scopes
        )

        # Verify actual YouTube channel identity
        ch_resp = self._request(
            "GET",
            YOUTUBE_CHANNELS_URL,
            params={"part": "snippet,status", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )
        self._raise_for_http_error(ch_resp, context="youtube_channels_identity")
        ch_json = ch_resp.json()
        items = ch_json.get("items") or []
        if not items:
            raise AuthBlockedError(
                "Connected Google account has no YouTube channel (channels.list mine=true returned empty)"
            )

        channel_item = items[0]
        external_id = str(channel_item["id"])
        display_name = str(channel_item.get("snippet", {}).get("title") or external_id)
        secret_ref = f"oauth:youtube:{external_id}"

        bundle = {
            "access_token": access_token,
            "refresh_token": token_data.get("refresh_token"),
            "token_type": token_data.get("token_type", "Bearer"),
            "scopes": granted_scopes,
            "expires_at": expires_at.isoformat(),
            "external_account_id": external_id,
        }
        save_token_bundle(self.vault, secret_ref, bundle)

        return ConnectResult(
            platform=Platform.YOUTUBE,
            status="connected",
            login_method="oauth2_pkce",
            external_account_id=external_id,
            display_name=display_name,
            token_secret_ref=secret_ref,
            token_expires_at=expires_at,
            scopes=granted_scopes,
            capabilities={
                "resumable_upload": SCOPE_UPLOAD in granted_scopes,
                "analytics_readonly": SCOPE_ANALYTICS in granted_scopes,
                "shorts_custom_thumbnail_caveat": True,
            },
            audit_status="standard_oauth",
        )

    def refresh(self, account: PlatformAccount) -> TokenRefreshResult:
        client_id = (self.settings.youtube_client_id or "").strip()
        client_secret = (self.settings.youtube_client_secret or "").strip()
        try:
            if not client_id:
                client_id = (self.vault.get_secret("oauth.dev.youtube_client_id") or "").strip()
            if not client_secret:
                client_secret = (self.vault.get_secret("oauth.dev.youtube_client_secret") or "").strip()
        except Exception:
            pass
        if not client_id:
            raise AuthBlockedError("VF_YOUTUBE_CLIENT_ID is missing — cannot refresh YouTube token")
        bundle = load_token_bundle(self.vault, account.token_secret_ref)
        refresh_token = bundle.get("refresh_token")
        if not refresh_token:
            raise AuthBlockedError(
                "No refresh_token stored for YouTube account — user must re-authenticate with consent"
            )

        form: dict[str, str] = {
            "client_id": client_id,
            "refresh_token": str(refresh_token),
            "grant_type": "refresh_token",
        }
        if client_secret:
            form["client_secret"] = client_secret

        resp = self._request("POST", YOUTUBE_TOKEN_URL, data=form, timeout=20.0)
        self._raise_for_http_error(resp, context="youtube_token_refresh")
        data = resp.json()
        new_access = str(data.get("access_token") or "")
        if not new_access:
            raise AuthBlockedError("YouTube refresh response missing access_token")

        expires_in = int(data.get("expires_in", 3600))
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
        scopes = str(data.get("scope", "")).split() if data.get("scope") else list(bundle.get("scopes") or [])

        updated_bundle = {
            **bundle,
            "access_token": new_access,
            "expires_at": expires_at.isoformat(),
            "scopes": scopes,
        }
        assert account.token_secret_ref is not None
        save_token_bundle(self.vault, account.token_secret_ref, updated_bundle)

        return TokenRefreshResult(
            refreshed=True,
            token_secret_ref=account.token_secret_ref,
            token_expires_at=expires_at,
            scopes=scopes,
            detail={"expires_in": expires_in},
        )

    def _require_access_token(
        self,
        account: PlatformAccount | None,
        *,
        required_scopes: tuple[str, ...] = (),
    ) -> str:
        if account is None:
            raise AuthBlockedError("No YouTube PlatformAccount linked to publish intent")
        if account.connection_status != "connected":
            raise AuthBlockedError(
                f"YouTube account '{account.display_name}' is not connected "
                f"(status={account.connection_status})"
            )
        if is_token_expired(account.token_expires_at):
            raise AuthBlockedError(
                f"YouTube OAuth token for '{account.display_name}' is expired — refresh or reconnect required"
            )
        bundle = load_token_bundle(self.vault, account.token_secret_ref)
        bundle_exp = parse_iso_datetime(bundle.get("expires_at"))
        if is_token_expired(bundle_exp):
            raise AuthBlockedError(
                f"YouTube SecretVault token bundle for '{account.display_name}' is expired"
            )
        granted = set(account.scopes or []) | set(bundle.get("scopes") or [])
        missing = [s for s in required_scopes if s not in granted]
        if missing:
            raise AuthBlockedError(
                f"YouTube account '{account.display_name}' missing required OAuth scope(s): {', '.join(missing)}",
                detail={"missing_scopes": missing},
            )
        return str(bundle["access_token"])

    # ------------------------------------------------------------------
    # Media & Metadata Validation
    # ------------------------------------------------------------------

    def validate_media(
        self,
        media_path: Path,
        metadata: dict[str, Any] | None = None,
    ) -> MediaValidationResult:
        errors: list[str] = []
        warnings: list[str] = []
        guidance = [
            (
                "YouTube Shorts custom thumbnails via thumbnails.set API have platform caveats "
                "(custom Shorts thumbnails may be ignored or require channel verification / mobile studio). "
                "Exported poster.png is preserved locally for manual confirmation in YouTube Studio."
            )
        ]

        probe = dict(metadata) if metadata else probe_media_ffprobe(media_path)
        if not probe.get("exists", media_path.exists()):
            errors.append(f"Media file does not exist: {media_path.name}")
            return MediaValidationResult(valid=False, errors=errors, probe=probe, manual_guidance=guidance)

        size_bytes = int(probe.get("size_bytes", 0))
        if size_bytes <= 0:
            errors.append("Media file is empty (0 bytes)")
        elif size_bytes > MAX_UPLOAD_BYTES:
            errors.append(f"Media file exceeds YouTube 256 GB limit ({size_bytes} bytes)")
        elif size_bytes > 500 * 1024 * 1024:
            warnings.append("File exceeds 500 MB; verify bitrate for short-form vertical delivery")

        if probe.get("probe_available") and probe.get("decode_ok") is False:
            errors.append(f"Media failed ffprobe decode check: {probe.get('error', 'unknown')}")

        width = int(probe.get("width") or 0)
        height = int(probe.get("height") or 0)
        if width > 0 and height > 0:
            aspect = width / height
            if height < width:
                errors.append(
                    f"YouTube Shorts requires vertical 9:16 (or square <=1:1) aspect ratio; "
                    f"got landscape {width}x{height}"
                )
            elif not (0.50 <= aspect <= 0.62):
                warnings.append(
                    f"Video resolution {width}x{height} (aspect {aspect:.3f}) deviates from ideal 9:16 (0.5625)"
                )

        duration = probe.get("duration_sec")
        if duration is not None:
            dur_val = float(duration)
            if dur_val <= 0:
                errors.append("Video duration must be positive")
            elif dur_val > MAX_SHORTS_DURATION_SEC:
                errors.append(
                    f"Duration {dur_val:.1f}s exceeds YouTube Shorts 180s ceiling"
                )
            elif dur_val > RECOMMENDED_SHORTS_DURATION_SEC:
                warnings.append(
                    f"Duration {dur_val:.1f}s exceeds 60s; verify long Shorts eligibility on channel"
                )

        v_codec = (probe.get("video_codec") or "").lower()
        if v_codec and v_codec not in ("h264", "avc1", "hevc", "vp9", "av1"):
            errors.append(f"Unsupported video codec '{v_codec}'; H.264 (avc1) is required for Shorts")
        elif v_codec and v_codec not in ("h264", "avc1"):
            warnings.append(f"Video codec '{v_codec}' detected; H.264 is recommended for maximum compatibility")

        a_codec = (probe.get("audio_codec") or "").lower()
        if probe.get("has_audio") is False:
            warnings.append("No audio track detected; verify whether silent video is intentional")
        elif a_codec and a_codec != "aac":
            warnings.append(f"Audio codec '{a_codec}' detected; AAC-LC is recommended for YouTube Shorts")

        return MediaValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            probe=probe,
            manual_guidance=guidance,
        )

    def prepare_metadata(
        self,
        intent: PublishIntent,
        production: Production | None = None,
        channel: ChannelProfile | None = None,
        *,
        extra: dict[str, Any] | None = None,
    ) -> PreparedMetadata:
        extra = extra or {}
        warnings: list[str] = []

        raw_title = _sanitize_youtube_text(intent.title or (production.title if production else ""))
        if not raw_title:
            raise PublishPolicyError("YouTube title cannot be empty")
        if len(raw_title) > MAX_TITLE_CHARS:
            warnings.append(f"Title truncated from {len(raw_title)} to {MAX_TITLE_CHARS} chars")
            raw_title = raw_title[: MAX_TITLE_CHARS - 1].rstrip() + "…"

        description = _sanitize_youtube_text(intent.description or "")
        if intent.ai_disclosure and "synthetic" not in description.lower() and "ai" not in description.lower():
            disclosure_line = "\n\n[Disclosure: Contains altered or synthetic digital media.]"
            if len(description) + len(disclosure_line) <= MAX_DESCRIPTION_CHARS:
                description = (description + disclosure_line).strip()
        if intent.sponsor_disclosure and "sponsor" not in description.lower() and "paid" not in description.lower():
            sponsor_line = "\n[Disclosure: Includes paid promotion / sponsorship.]"
            if len(description) + len(sponsor_line) <= MAX_DESCRIPTION_CHARS:
                description = (description + sponsor_line).strip()
        if len(description) > MAX_DESCRIPTION_CHARS:
            warnings.append(f"Description truncated to {MAX_DESCRIPTION_CHARS} chars")
            description = description[:MAX_DESCRIPTION_CHARS]

        # Validate tags within YouTube's 500-char aggregate budget
        raw_tags = list(intent.tags_json or [])
        cleaned_tags: list[str] = []
        total_tag_chars = 0
        for tag in raw_tags:
            t = _sanitize_youtube_text(str(tag)).lstrip("#")
            if not t:
                continue
            if len(t) > 30:
                t = t[:30]
            projected = total_tag_chars + len(t) + (1 if cleaned_tags else 0)
            if projected > MAX_TAGS_TOTAL_CHARS:
                warnings.append("Some tags dropped to stay under YouTube 500-char tag limit")
                break
            cleaned_tags.append(t)
            total_tag_chars = projected

        # EXPLICIT privacyStatus default = "private" (NEVER rely on YouTube API default!)
        requested_privacy = (intent.privacy_status or "private").strip().lower()
        if requested_privacy not in ALLOWED_PRIVACY_VALUES:
            raise PublishPolicyError(
                f"Invalid YouTube privacyStatus '{requested_privacy}'; must be private, unlisted, or public"
            )

        made_for_kids = bool(extra.get("self_declared_made_for_kids", False))
        contains_synthetic = bool(intent.ai_disclosure)
        category_id = str(extra.get("category_id") or "28")  # 28 = Science & Technology
        default_language = (
            (production.language if production else None)
            or (channel.locale if channel else None)
            or "en-US"
        )

        status_obj: dict[str, Any] = {
            "privacyStatus": requested_privacy,
            "selfDeclaredMadeForKids": made_for_kids,
            "containsSyntheticMedia": contains_synthetic,
        }

        if intent.scheduled_for is not None:
            if requested_privacy != "private":
                raise PublishPolicyError(
                    "YouTube Data API requires privacyStatus='private' when setting publishAt schedule"
                )
            sched = intent.scheduled_for
            if sched.tzinfo is None:
                sched = sched.replace(tzinfo=UTC)
            status_obj["publishAt"] = sched.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        snippet_obj: dict[str, Any] = {
            "title": raw_title,
            "description": description,
            "tags": cleaned_tags,
            "categoryId": category_id,
            "defaultLanguage": default_language,
        }

        payload = {
            "snippet": snippet_obj,
            "status": status_obj,
        }

        return PreparedMetadata(
            platform=Platform.YOUTUBE,
            title=raw_title,
            description=description,
            tags=cleaned_tags,
            privacy_status=requested_privacy,
            ai_disclosure=contains_synthetic,
            sponsor_disclosure=bool(intent.sponsor_disclosure),
            made_for_kids=made_for_kids,
            payload=payload,
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # Resumable Upload, Processing Check & Reconciliation
    # ------------------------------------------------------------------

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
        extra = extra or {}
        media_check = self.validate_media(media_path, metadata=extra.get("probe_override"))
        if not media_check.valid:
            raise PublishPolicyError(
                f"YouTube media validation failed: {'; '.join(media_check.errors)}",
                code="media_validation_failed",
                detail={"errors": media_check.errors, "warnings": media_check.warnings},
            )

        # Ensure explicit privacyStatus is always present in outbound payload
        payload = dict(prepared.payload)
        status_block = dict(payload.get("status") or {})
        if "privacyStatus" not in status_block or not status_block["privacyStatus"]:
            status_block["privacyStatus"] = "private"
        payload["status"] = status_block

        # PUB-01: Dry-run MUST make ZERO external HTTP calls
        if dry_run:
            return UploadResult(
                platform=Platform.YOUTUBE,
                outcome="dry_run_ok",
                status=PublishStatus.DRAFT,
                dry_run=True,
                verified_via_api=False,
                response_summary=sanitize_summary(
                    {
                        "dry_run": True,
                        "endpoint": YOUTUBE_RESUMABLE_UPLOAD_URL,
                        "payload": payload,
                        "media_size_bytes": media_check.probe.get("size_bytes"),
                        "poster_export_available": bool(poster_path and poster_path.exists()),
                        "warnings": media_check.warnings + prepared.warnings,
                    }
                ),
                manual_guidance=media_check.manual_guidance,
            )

        access_token = self._require_access_token(account, required_scopes=(SCOPE_UPLOAD,))
        file_bytes = media_path.read_bytes()
        file_size = len(file_bytes)

        # Step 1: Initiate resumable upload session
        init_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        }
        init_resp = self._request(
            "POST",
            YOUTUBE_RESUMABLE_UPLOAD_URL,
            headers=init_headers,
            json_body=payload,
            timeout=30.0,
            is_mutating_upload=False,
        )
        self._raise_for_http_error(init_resp, context="youtube_resumable_init")

        upload_url = init_resp.headers.get("Location") or init_resp.headers.get("location")
        if not upload_url:
            raise PublisherError(
                "YouTube resumable upload initiation succeeded without Location header",
                code="missing_upload_location",
                http_status=init_resp.status_code,
                retryable=True,
            )

        # Step 2: Upload binary media to resumable session URL
        put_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "video/mp4",
            "Content-Length": str(file_size),
        }
        put_resp = self._request(
            "PUT",
            upload_url,
            headers=put_headers,
            content=file_bytes,
            timeout=120.0,
            is_mutating_upload=True,
        )
        self._raise_for_http_error(put_resp, context="youtube_resumable_upload", is_mutating_upload=True)

        body = put_resp.json() if put_resp.content else {}
        video_id = body.get("id")
        if not video_id:
            raise UnknownRemoteStateError(
                "YouTube upload PUT returned 2xx without video id; reconcile() required",
                http_status=put_resp.status_code,
                detail={"response": sanitize_summary(body)},
            )

        # CRITICAL INVARIANT:
        # HTTP 200 on videos.insert upload alone NEVER marks PUBLISHED!
        # Video stays in PROCESSING until get_status() confirms processingDetails.processingStatus == 'succeeded'.
        return UploadResult(
            platform=Platform.YOUTUBE,
            outcome="uploaded",
            status=PublishStatus.PROCESSING,
            dry_run=False,
            remote_id=str(video_id),
            permalink=f"https://www.youtube.com/shorts/{video_id}",
            http_status=put_resp.status_code,
            verified_via_api=False,
            response_summary=sanitize_summary(
                {
                    "video_id": video_id,
                    "upload_status": body.get("status", {}).get("uploadStatus", "uploaded"),
                    "privacy_status": body.get("status", {}).get("privacyStatus", status_block["privacyStatus"]),
                    "processing_confirmed": False,
                    "note": "Upload completed; remote processing confirmation via videos.list is required.",
                }
            ),
            manual_guidance=media_check.manual_guidance,
        )

    def get_status(self, account: PlatformAccount, remote_id: str) -> RemoteStatusResult:
        access_token = self._require_access_token(account, required_scopes=(SCOPE_READONLY,))
        resp = self._request(
            "GET",
            YOUTUBE_VIDEOS_URL,
            params={"part": "status,processingDetails,snippet", "id": remote_id},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )
        self._raise_for_http_error(resp, context="youtube_videos_status")
        data = resp.json()
        items = data.get("items") or []
        if not items:
            return RemoteStatusResult(
                platform=Platform.YOUTUBE,
                remote_id=remote_id,
                status=PublishStatus.UNKNOWN_REMOTE_STATE,
                remote_status="not_found",
                verified_via_api=False,
                failure_reason="Video ID not found via YouTube Data API (deleted, private to other account, or propagation delay)",
            )

        item = items[0]
        st = item.get("status") or {}
        proc = item.get("processingDetails") or {}
        upload_status = str(st.get("uploadStatus") or "unknown").lower()
        proc_status = str(proc.get("processingStatus") or "unknown").lower()
        privacy = str(st.get("privacyStatus") or "private").lower()
        failure_reason = st.get("failureReason") or st.get("rejectionReason") or proc.get("processingFailureReason")

        if upload_status in ("failed", "rejected", "deleted") or proc_status in ("failed", "terminated"):
            mapped = PublishStatus.FAILED
            verified = False
        elif proc_status == "succeeded" and upload_status == "processed":
            mapped = PublishStatus.PUBLISHED
            verified = True
        else:
            mapped = PublishStatus.PROCESSING
            verified = False

        return RemoteStatusResult(
            platform=Platform.YOUTUBE,
            remote_id=remote_id,
            status=mapped,
            remote_status=f"upload:{upload_status}|processing:{proc_status}",
            privacy_status=privacy,
            permalink=f"https://www.youtube.com/shorts/{remote_id}",
            verified_via_api=verified,
            failure_reason=str(failure_reason) if failure_reason else None,
            detail=sanitize_summary({"status": st, "processingDetails": proc}),
        )

    def reconcile(
        self,
        intent: PublishIntent,
        account: PlatformAccount,
        *,
        remote_id: str | None = None,
    ) -> ReconcileResult:
        # Case 1: We already received a remote_id -> directly check processingDetails
        if remote_id:
            status_res = self.get_status(account, remote_id)
            found = status_res.remote_status != "not_found"
            return ReconcileResult(
                platform=Platform.YOUTUBE,
                found=found,
                status=status_res.status,
                remote_id=remote_id if found else None,
                remote_status=status_res.remote_status,
                permalink=status_res.permalink if found else None,
                safe_to_retry=not found,
                verified_via_api=status_res.verified_via_api,
                detail=status_res.detail,
            )

        # Case 2: Timeout occurred before remote_id returned -> search channel uploads playlist
        access_token = self._require_access_token(account, required_scopes=(SCOPE_READONLY,))
        ch_resp = self._request(
            "GET",
            YOUTUBE_CHANNELS_URL,
            params={"part": "contentDetails", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )
        self._raise_for_http_error(ch_resp, context="youtube_reconcile_channel")
        channels = ch_resp.json().get("items") or []
        uploads_playlist = (
            channels[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if channels
            else None
        )
        if not uploads_playlist:
            return ReconcileResult(
                platform=Platform.YOUTUBE,
                found=False,
                status=PublishStatus.UNKNOWN_REMOTE_STATE,
                safe_to_retry=False,
                detail={"reason": "uploads_playlist_unavailable"},
            )

        pl_resp = self._request(
            "GET",
            YOUTUBE_PLAYLIST_ITEMS_URL,
            params={"part": "snippet,contentDetails", "playlistId": uploads_playlist, "maxResults": 15},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )
        self._raise_for_http_error(pl_resp, context="youtube_reconcile_playlist")
        target_title = _sanitize_youtube_text(intent.title).lower()
        for entry in pl_resp.json().get("items") or []:
            snip = entry.get("snippet") or {}
            cand_title = _sanitize_youtube_text(str(snip.get("title") or "")).lower()
            vid = entry.get("contentDetails", {}).get("videoId") or snip.get("resourceId", {}).get("videoId")
            if vid and cand_title == target_title:
                st = self.get_status(account, str(vid))
                return ReconcileResult(
                    platform=Platform.YOUTUBE,
                    found=True,
                    status=st.status,
                    remote_id=str(vid),
                    remote_status=st.remote_status,
                    permalink=st.permalink,
                    safe_to_retry=False,
                    verified_via_api=st.verified_via_api,
                    detail={"matched_by": "uploads_playlist_title", **st.detail},
                )

        return ReconcileResult(
            platform=Platform.YOUTUBE,
            found=False,
            status=PublishStatus.DRAFT,
            safe_to_retry=True,
            detail={"checked_playlist": uploads_playlist, "match_found": False},
        )

    # ------------------------------------------------------------------
    # Official YouTube Data + Analytics Metrics (None != 0)
    # ------------------------------------------------------------------

    def get_metrics(
        self,
        account: PlatformAccount | None,
        remote_video_id: str,
        *,
        period: str = "24h",
    ) -> list[RemoteMetricPoint]:
        base_metrics = [
            ("views", "count", True),
            ("likes", "count", True),
            ("comments", "count", True),
            ("estimated_minutes_watched", "minutes", True),
            ("average_view_duration_sec", "seconds", False),
            ("average_view_percentage", "percent", False),
            ("shares", "count", True),
        ]

        try:
            access_token = self._require_access_token(account, required_scopes=(SCOPE_READONLY,))
        except AuthBlockedError as exc:
            return [
                RemoteMetricPoint(
                    platform=Platform.YOUTUBE,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="youtube_data_api",
                    period=period,
                    is_cumulative=cum,
                    api_version="v3",
                    definition_version="yt-2026.1",
                    availability_status="blocked_external",
                    note=str(exc),
                )
                for name, unit, cum in base_metrics
            ]

        # 1. Near real-time Data API statistics
        resp = self._request(
            "GET",
            YOUTUBE_VIDEOS_URL,
            params={"part": "statistics,status", "id": remote_video_id},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )
        if resp.status_code in (401, 403):
            return [
                RemoteMetricPoint(
                    platform=Platform.YOUTUBE,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="youtube_data_api",
                    period=period,
                    is_cumulative=cum,
                    api_version="v3",
                    definition_version="yt-2026.1",
                    availability_status="blocked_external",
                    note=f"HTTP {resp.status_code} from YouTube Data API",
                )
                for name, unit, cum in base_metrics
            ]
        self._raise_for_http_error(resp, context="youtube_metrics_statistics")
        items = resp.json().get("items") or []
        if not items:
            # Video deleted or private — NEVER coerce to 0!
            return [
                RemoteMetricPoint(
                    platform=Platform.YOUTUBE,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="youtube_data_api",
                    period=period,
                    is_cumulative=cum,
                    api_version="v3",
                    definition_version="yt-2026.1",
                    availability_status="deleted_or_private",
                    note="Video not found in YouTube Data API (deleted or inaccessible)",
                )
                for name, unit, cum in base_metrics
            ]

        stats = items[0].get("statistics") or {}
        points: list[RemoteMetricPoint] = []
        stat_map = [
            ("views", "viewCount", "count"),
            ("likes", "likeCount", "count"),
            ("comments", "commentCount", "count"),
        ]
        for metric_name, api_key, unit in stat_map:
            raw_val = stats.get(api_key)
            if raw_val is None or raw_val == "":
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.YOUTUBE,
                        remote_video_id=remote_video_id,
                        metric_name=metric_name,
                        metric_value=None,
                        unit=unit,
                        source="youtube_data_api",
                        period=period,
                        is_cumulative=True,
                        api_version="v3",
                        definition_version="yt-2026.1",
                        availability_status="unavailable",
                        note=f"Field '{api_key}' omitted by YouTube Data API",
                    )
                )
            else:
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.YOUTUBE,
                        remote_video_id=remote_video_id,
                        metric_name=metric_name,
                        metric_value=float(raw_val),
                        unit=unit,
                        source="youtube_data_api",
                        period=period,
                        is_cumulative=True,
                        api_version="v3",
                        definition_version="yt-2026.1",
                        availability_status="available",
                    )
                )

        # 2. YouTube Analytics API v2 (watch time, retention, shares)
        analytics_specs = [
            ("estimated_minutes_watched", "estimatedMinutesWatched", "minutes", True),
            ("average_view_duration_sec", "averageViewDuration", "seconds", False),
            ("average_view_percentage", "averageViewPercentage", "percent", False),
            ("shares", "shares", "count", True),
        ]
        granted_scopes = set(account.scopes or []) if account else set()
        if SCOPE_ANALYTICS not in granted_scopes:
            for m_name, _, unit, cum in analytics_specs:
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.YOUTUBE,
                        remote_video_id=remote_video_id,
                        metric_name=m_name,
                        metric_value=None,
                        unit=unit,
                        source="youtube_analytics_api",
                        period=period,
                        is_cumulative=cum,
                        api_version="v2",
                        definition_version="yt-analytics-2026.1",
                        availability_status="blocked_external",
                        note="Missing yt-analytics.readonly OAuth scope",
                    )
                )
            return points

        end_date = datetime.now(UTC).date()
        start_date = end_date - timedelta(days=30)
        an_resp = self._request(
            "GET",
            YOUTUBE_ANALYTICS_REPORTS_URL,
            params={
                "ids": "channel==MINE",
                "startDate": start_date.isoformat(),
                "endDate": end_date.isoformat(),
                "metrics": ",".join(spec[1] for spec in analytics_specs),
                "filters": f"video=={remote_video_id}",
            },
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20.0,
        )

        if an_resp.status_code in (401, 403):
            for m_name, _, unit, cum in analytics_specs:
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.YOUTUBE,
                        remote_video_id=remote_video_id,
                        metric_name=m_name,
                        metric_value=None,
                        unit=unit,
                        source="youtube_analytics_api",
                        period=period,
                        is_cumulative=cum,
                        api_version="v2",
                        definition_version="yt-analytics-2026.1",
                        availability_status="blocked_external",
                        note=f"YouTube Analytics API HTTP {an_resp.status_code}",
                    )
                )
            return points

        if 200 <= an_resp.status_code < 300:
            report = an_resp.json()
            headers = [h.get("name") for h in (report.get("columnHeaders") or [])]
            rows = report.get("rows") or []
            row_map = dict(zip(headers, rows[0], strict=False)) if rows else {}
            for m_name, col_name, unit, cum in analytics_specs:
                val = row_map.get(col_name)
                if val is None:
                    points.append(
                        RemoteMetricPoint(
                            platform=Platform.YOUTUBE,
                            remote_video_id=remote_video_id,
                            metric_name=m_name,
                            metric_value=None,
                            unit=unit,
                            source="youtube_analytics_api",
                            period=period,
                            is_cumulative=cum,
                            api_version="v2",
                            definition_version="yt-analytics-2026.1",
                            availability_status="unavailable",
                            note="Analytics row not yet available (typical 24-48h YouTube Analytics lag)",
                        )
                    )
                else:
                    points.append(
                        RemoteMetricPoint(
                            platform=Platform.YOUTUBE,
                            remote_video_id=remote_video_id,
                            metric_name=m_name,
                            metric_value=float(val),
                            unit=unit,
                            source="youtube_analytics_api",
                            period=period,
                            is_cumulative=cum,
                            api_version="v2",
                            definition_version="yt-analytics-2026.1",
                            availability_status="available",
                        )
                    )
        else:
            for m_name, _, unit, cum in analytics_specs:
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.YOUTUBE,
                        remote_video_id=remote_video_id,
                        metric_name=m_name,
                        metric_value=None,
                        unit=unit,
                        source="youtube_analytics_api",
                        period=period,
                        is_cumulative=cum,
                        api_version="v2",
                        definition_version="yt-analytics-2026.1",
                        availability_status="unavailable",
                        note=f"YouTube Analytics returned HTTP {an_resp.status_code}",
                    )
                )

        return points

    def disconnect(self, account: PlatformAccount) -> DisconnectResult:
        revoked = False
        secret_deleted = False
        if account.token_secret_ref:
            raw_token: str | None = None
            try:
                bundle = load_token_bundle(self.vault, account.token_secret_ref)
                raw_token = str(bundle.get("refresh_token") or bundle.get("access_token") or "")
            except AuthBlockedError:
                raw_token = None

            if raw_token:
                try:
                    resp = self._request(
                        "POST",
                        YOUTUBE_REVOKE_URL,
                        data={"token": raw_token},
                        timeout=15.0,
                    )
                    revoked = 200 <= resp.status_code < 300
                except PublisherError:
                    revoked = False

            secret_deleted = self.vault.delete_secret(account.token_secret_ref)

        return DisconnectResult(
            platform=Platform.YOUTUBE,
            disconnected=True,
            revoked_remotely=revoked,
            secret_deleted=secret_deleted,
        )
