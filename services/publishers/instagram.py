"""Official Meta Instagram Platform / Reels Graph API publisher adapter.

Key platform-accurate design choices:
- Explicitly distinguishes:
  * ``instagram_login`` (``graph.instagram.com``) — does NOT require a linked Facebook Page.
  * ``facebook_login`` (``graph.facebook.com``) — verifies linked Facebook Page -> IG Professional account.
- Rejects ``localhost`` / ``127.0.0.1`` / private / non-HTTPS media URLs for Meta server fetch.
  Supports official resumable binary upload (``rupload.facebook.com``) when enabled, or a verified
  public HTTPS media URL provided by the user.
- Implements Reels 3-stage container lifecycle: create container (``media_type=REELS``) -> poll status
  (``IN_PROGRESS`` / ``FINISHED`` / ``PUBLISHED`` / ``ERROR``) -> ``media_publish`` with explicit guard
  preventing republishing an already-published container.
- Reels insights return ``None`` (N/A) for unsupported/missing metrics — NEVER coerced to ``0``.
"""

from __future__ import annotations

import hmac
import ipaddress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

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
    UnsupportedOperationError,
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
from vf_core.security import SecurityError, generate_token, validate_outbound_url

LOGIN_METHOD_INSTAGRAM = "instagram_login"
LOGIN_METHOD_FACEBOOK = "facebook_login"
META_API_VERSION = "v21.0"

INSTAGRAM_OAUTH_URL = "https://www.instagram.com/oauth/authorize"
INSTAGRAM_TOKEN_URL = "https://api.instagram.com/oauth/access_token"
INSTAGRAM_GRAPH_BASE = f"https://graph.instagram.com/{META_API_VERSION}"
INSTAGRAM_LONG_LIVED_URL = "https://graph.instagram.com/access_token"
INSTAGRAM_REFRESH_URL = "https://graph.instagram.com/refresh_access_token"

FACEBOOK_OAUTH_URL = f"https://www.facebook.com/{META_API_VERSION}/dialog/oauth"
FACEBOOK_GRAPH_BASE = f"https://graph.facebook.com/{META_API_VERSION}"
FACEBOOK_TOKEN_URL = f"{FACEBOOK_GRAPH_BASE}/oauth/access_token"

RUPLOAD_BASE = f"https://rupload.facebook.com/ig-api-upload/{META_API_VERSION}"

INSTAGRAM_LOGIN_SCOPES: tuple[str, ...] = (
    "instagram_business_basic",
    "instagram_business_content_publish",
    "instagram_business_manage_insights",
)
FACEBOOK_LOGIN_SCOPES: tuple[str, ...] = (
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_insights",
    "pages_show_list",
)

MAX_REELS_CAPTION_CHARS = 2200
MAX_REELS_DURATION_SEC = 90.0  # Recommended standard Reels API cap (up to 15 min on some tiers, warn >90s)
MAX_REELS_HARD_DURATION_SEC = 900.0
MAX_REELS_BYTES = 1024 * 1024 * 1024  # 1 GB


def validate_meta_media_url(url: str, *, enforce_dns: bool = False) -> str:
    """Strictly reject localhost, loopback, private IPs, and non-HTTPS URLs for Meta media fetch.

    Meta's cloud servers cannot pull videos from a user's local machine (127.0.0.1/localhost).
    """
    raw = (url or "").strip()
    if not raw:
        raise PublishPolicyError("Media URL is empty; Meta cannot fetch an empty URL")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise PublishPolicyError(
            f"Meta Instagram media_url must use HTTPS (got '{parsed.scheme}'); "
            "localhost/HTTP URLs are rejected — use resumable upload or manual export"
        )
    host = (parsed.hostname or "").lower()
    if not host or host in ("localhost", "ip6-localhost", "0.0.0.0") or host.endswith(".local"):
        raise PublishPolicyError(
            f"Meta Instagram API cannot fetch local host '{host}'. "
            "Enable resumable upload (rupload.facebook.com) or supply a verified public HTTPS URL."
        )
    try:
        ip_obj = ipaddress.ip_address(host)
        if (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
            or ip_obj.is_multicast
        ):
            raise PublishPolicyError(
                f"Meta Instagram API cannot fetch private/loopback IP '{host}'. "
                "Use resumable upload or a public HTTPS media URL."
            )
    except ValueError:
        # Hostname (not an IP literal)
        pass

    if enforce_dns:
        try:
            validate_outbound_url(raw, allow_local_service=False)
        except SecurityError as exc:
            raise PublishPolicyError(f"Meta media_url blocked by SSRF policy: {exc}") from exc
    return raw


class InstagramPublisher(BasePublisher):
    """Official Meta Instagram Platform / Reels API adapter."""

    platform = Platform.INSTAGRAM
    allowed_hosts = frozenset(
        {
            "www.instagram.com",
            "api.instagram.com",
            "graph.instagram.com",
            "www.facebook.com",
            "graph.facebook.com",
            "rupload.facebook.com",
        }
    )

    def capabilities(self) -> PublisherCapabilities:
        return PublisherCapabilities(
            platform=Platform.INSTAGRAM,
            supports_direct_upload=True,
            supports_resumable_upload=True,
            supports_scheduled_publish=False,
            supports_custom_thumbnail_api=False,
            supports_analytics_api=True,
            supports_export_bundle=False,
            requires_audit_for_public_api=False,
            requires_per_post_consent=False,
            uses_browser_automation=False,
            login_methods=(LOGIN_METHOD_INSTAGRAM, LOGIN_METHOD_FACEBOOK),
            notes=(
                "instagram_login uses graph.instagram.com and does NOT require a linked Facebook Page.",
                "facebook_login uses graph.facebook.com and verifies a linked Facebook Page + IG Professional account.",
                (
                    "localhost/127.0.0.1 video URLs are strictly rejected; resumable upload (rupload.facebook.com) "
                    "or a public HTTPS video_url is required."
                ),
                "Reels API publishes directly to the account once media_publish executes — no native draft/private toggle.",
            ),
        )

    @staticmethod
    def _graph_base_for(login_method: str) -> str:
        if login_method == LOGIN_METHOD_FACEBOOK:
            return FACEBOOK_GRAPH_BASE
        return INSTAGRAM_GRAPH_BASE

    # ------------------------------------------------------------------
    # OAuth Connection (Instagram Login vs Facebook Login)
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
        raw_method = (login_method or "").strip().lower()
        # Graceful v4.0 migration: legacy default 'oauth2_pkce' or empty maps cleanly to official 'instagram_login'
        if not raw_method or raw_method == "oauth2_pkce":
            method = LOGIN_METHOD_INSTAGRAM
        else:
            method = raw_method
        if method not in (LOGIN_METHOD_INSTAGRAM, LOGIN_METHOD_FACEBOOK):
            raise UnsupportedOperationError(
                f"Geçersiz Instagram giriş yöntemi '{method}'; yalnızca '{LOGIN_METHOD_INSTAGRAM}' "
                f"veya '{LOGIN_METHOD_FACEBOOK}' desteklenir."
            )

        app_id = (self.settings.instagram_app_id or "").strip()
        app_secret = (self.settings.instagram_app_secret or "").strip()
        vault_redirect = ""
        # Also allow personal developer credentials saved securely in Windows DPAPI SecretVault
        try:
            if not app_id:
                app_id = (self.vault.get_secret("oauth.dev.instagram_app_id") or "").strip()
            if not app_secret:
                app_secret = (self.vault.get_secret("oauth.dev.instagram_app_secret") or "").strip()
            vault_redirect = (self.vault.get_secret("oauth.dev.instagram_redirect_uri") or "").strip()
        except Exception:
            pass
        if not app_id:
            raise AuthBlockedError(
                "Meta Instagram Uygulama Kimliği (VF_INSTAGRAM_APP_ID) yapılandırılmamış. "
                "Hesap Bağlantıları sihirbazından kişisel geliştirici kimliğini girebilir veya manuel dışa aktarım paketini kullanabilirsiniz."
            )
        resolved_redirect = (redirect_uri or vault_redirect or self.settings.instagram_redirect_uri).strip()

        scopes = list(INSTAGRAM_LOGIN_SCOPES if method == LOGIN_METHOD_INSTAGRAM else FACEBOOK_LOGIN_SCOPES)

        # Step 1: Build authorization URL
        if auth_code is None:
            oauth_state = state or generate_token(24)
            base_auth = INSTAGRAM_OAUTH_URL if method == LOGIN_METHOD_INSTAGRAM else FACEBOOK_OAUTH_URL
            query = urlencode(
                {
                    "client_id": app_id,
                    "redirect_uri": resolved_redirect,
                    "response_type": "code",
                    "scope": ",".join(scopes),
                    "state": oauth_state,
                }
            )
            notes = (
                ["Instagram Business Login (graph.instagram.com): No linked Facebook Page required."]
                if method == LOGIN_METHOD_INSTAGRAM
                else ["Facebook Login for Business (graph.facebook.com): Requires linked Facebook Page + IG Professional account."]
            )
            return ConnectResult(
                platform=Platform.INSTAGRAM,
                status="authorization_required",
                login_method=method,
                authorization_url=f"{base_auth}?{query}",
                state=oauth_state,
                scopes=scopes,
                notes=notes,
            )

        # Step 2: Callback verification & token exchange
        if not state or not expected_state or not hmac.compare_digest(state, expected_state):
            raise AuthBlockedError("Instagram OAuth state mismatch — possible CSRF or expired session")
        if not app_secret:
            raise AuthBlockedError("Meta Instagram App Secret (VF_INSTAGRAM_APP_SECRET) is required for token exchange")

        if method == LOGIN_METHOD_INSTAGRAM:
            return self._complete_instagram_login(
                app_id=app_id,
                app_secret=app_secret,
                auth_code=auth_code,
                redirect_uri=resolved_redirect,
                scopes=scopes,
            )
        return self._complete_facebook_login(
            app_id=app_id,
            app_secret=app_secret,
            auth_code=auth_code,
            redirect_uri=resolved_redirect,
            scopes=scopes,
        )

    def _complete_instagram_login(
        self,
        *,
        app_id: str,
        app_secret: str,
        auth_code: str,
        redirect_uri: str,
        scopes: list[str],
    ) -> ConnectResult:
        resp = self._request(
            "POST",
            INSTAGRAM_TOKEN_URL,
            data={
                "client_id": app_id,
                "client_secret": app_secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": auth_code,
            },
            timeout=20.0,
        )
        self._raise_for_http_error(resp, context="instagram_login_token_exchange")
        short_data = resp.json()
        access_token = str(short_data.get("access_token") or "")
        if not access_token:
            raise AuthBlockedError("Instagram Login token exchange returned empty access_token")

        expires_in = int(short_data.get("expires_in", 3600))
        # Upgrade to long-lived token when supported
        ll_resp = self._request(
            "GET",
            INSTAGRAM_LONG_LIVED_URL,
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": app_secret,
                "access_token": access_token,
            },
            timeout=20.0,
        )
        if 200 <= ll_resp.status_code < 300:
            ll_data = ll_resp.json()
            if ll_data.get("access_token"):
                access_token = str(ll_data["access_token"])
                expires_in = int(ll_data.get("expires_in", 5184000))

        # Fetch IG Professional identity directly on graph.instagram.com (NO Facebook Page needed!)
        me_resp = self._request(
            "GET",
            f"{INSTAGRAM_GRAPH_BASE}/me",
            params={"fields": "user_id,id,username,account_type", "access_token": access_token},
            timeout=20.0,
        )
        self._raise_for_http_error(me_resp, context="instagram_login_me")
        me = me_resp.json()
        ig_user_id = str(me.get("user_id") or me.get("id") or short_data.get("user_id") or "")
        if not ig_user_id:
            raise AuthBlockedError("Could not determine Instagram Business user_id from graph.instagram.com/me")
        username = str(me.get("username") or ig_user_id)
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)

        secret_ref = f"oauth:instagram:{ig_user_id}"
        save_token_bundle(
            self.vault,
            secret_ref,
            {
                "access_token": access_token,
                "login_method": LOGIN_METHOD_INSTAGRAM,
                "graph_base": INSTAGRAM_GRAPH_BASE,
                "scopes": scopes,
                "expires_at": expires_at.isoformat(),
                "external_account_id": ig_user_id,
            },
        )
        return ConnectResult(
            platform=Platform.INSTAGRAM,
            status="connected",
            login_method=LOGIN_METHOD_INSTAGRAM,
            external_account_id=ig_user_id,
            display_name=f"@{username}",
            token_secret_ref=secret_ref,
            token_expires_at=expires_at,
            scopes=scopes,
            capabilities={
                "graph_host": "graph.instagram.com",
                "facebook_page_required": False,
                "resumable_upload": True,
                "reels_publish": True,
                "account_type": me.get("account_type", "BUSINESS"),
            },
            audit_status="standard_oauth",
        )

    def _complete_facebook_login(
        self,
        *,
        app_id: str,
        app_secret: str,
        auth_code: str,
        redirect_uri: str,
        scopes: list[str],
    ) -> ConnectResult:
        resp = self._request(
            "GET",
            FACEBOOK_TOKEN_URL,
            params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": auth_code,
            },
            timeout=20.0,
        )
        self._raise_for_http_error(resp, context="facebook_login_token_exchange")
        tok = resp.json()
        access_token = str(tok.get("access_token") or "")
        if not access_token:
            raise AuthBlockedError("Facebook Login token exchange returned empty access_token")
        expires_in = int(tok.get("expires_in", 3600))

        # Explicitly verify linked Facebook Page -> instagram_business_account
        pages_resp = self._request(
            "GET",
            f"{FACEBOOK_GRAPH_BASE}/me/accounts",
            params={
                "fields": "id,name,instagram_business_account{id,username}",
                "access_token": access_token,
            },
            timeout=20.0,
        )
        self._raise_for_http_error(pages_resp, context="facebook_pages_ig_check")
        pages = pages_resp.json().get("data") or []
        linked_ig: dict[str, Any] | None = None
        linked_page_id: str | None = None
        for page in pages:
            ig_acc = page.get("instagram_business_account")
            if isinstance(ig_acc, dict) and ig_acc.get("id"):
                linked_ig = ig_acc
                linked_page_id = str(page.get("id"))
                break

        if linked_ig is None:
            raise AuthBlockedError(
                "Facebook Login found no linked Facebook Page with an Instagram Professional account. "
                "Link your Instagram account to a Facebook Page, or switch to 'instagram_login' "
                "(graph.instagram.com) which does not require a Facebook Page."
            )

        ig_user_id = str(linked_ig["id"])
        username = str(linked_ig.get("username") or ig_user_id)
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)

        secret_ref = f"oauth:instagram:{ig_user_id}"
        save_token_bundle(
            self.vault,
            secret_ref,
            {
                "access_token": access_token,
                "login_method": LOGIN_METHOD_FACEBOOK,
                "graph_base": FACEBOOK_GRAPH_BASE,
                "linked_facebook_page_id": linked_page_id,
                "scopes": scopes,
                "expires_at": expires_at.isoformat(),
                "external_account_id": ig_user_id,
            },
        )
        return ConnectResult(
            platform=Platform.INSTAGRAM,
            status="connected",
            login_method=LOGIN_METHOD_FACEBOOK,
            external_account_id=ig_user_id,
            display_name=f"@{username}",
            token_secret_ref=secret_ref,
            token_expires_at=expires_at,
            scopes=scopes,
            capabilities={
                "graph_host": "graph.facebook.com",
                "facebook_page_required": True,
                "linked_facebook_page_id": linked_page_id,
                "resumable_upload": True,
                "reels_publish": True,
            },
            audit_status="standard_oauth",
        )

    def refresh(self, account: PlatformAccount) -> TokenRefreshResult:
        bundle = load_token_bundle(self.vault, account.token_secret_ref)
        login_method = str(account.login_method or bundle.get("login_method") or LOGIN_METHOD_INSTAGRAM)
        access_token = str(bundle["access_token"])

        if login_method == LOGIN_METHOD_INSTAGRAM:
            resp = self._request(
                "GET",
                INSTAGRAM_REFRESH_URL,
                params={"grant_type": "ig_refresh_token", "access_token": access_token},
                timeout=20.0,
            )
            self._raise_for_http_error(resp, context="instagram_token_refresh")
            data = resp.json()
        else:
            app_id = self.settings.instagram_app_id.strip()
            app_secret = self.settings.instagram_app_secret.strip()
            if not app_id or not app_secret:
                raise AuthBlockedError("VF_INSTAGRAM_APP_ID/SECRET required to refresh Facebook Login token")
            resp = self._request(
                "GET",
                FACEBOOK_TOKEN_URL,
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": app_id,
                    "client_secret": app_secret,
                    "fb_exchange_token": access_token,
                },
                timeout=20.0,
            )
            self._raise_for_http_error(resp, context="facebook_token_refresh")
            data = resp.json()

        new_token = str(data.get("access_token") or "")
        if not new_token:
            raise AuthBlockedError("Meta token refresh response missing access_token")
        expires_in = int(data.get("expires_in", 5184000))
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)

        assert account.token_secret_ref is not None
        save_token_bundle(
            self.vault,
            account.token_secret_ref,
            {**bundle, "access_token": new_token, "expires_at": expires_at.isoformat()},
        )
        return TokenRefreshResult(
            refreshed=True,
            token_secret_ref=account.token_secret_ref,
            token_expires_at=expires_at,
            scopes=list(account.scopes or bundle.get("scopes") or []),
            detail={"login_method": login_method, "expires_in": expires_in},
        )

    def _require_auth_context(
        self,
        account: PlatformAccount | None,
        *,
        require_publish_scope: bool = False,
    ) -> tuple[str, str, str]:
        """Return (access_token, graph_base, ig_user_id) after validating connection & scopes."""
        if account is None:
            raise AuthBlockedError("No Instagram PlatformAccount linked to publish intent")
        if account.connection_status != "connected":
            raise AuthBlockedError(
                f"Instagram account '{account.display_name}' is not connected "
                f"(status={account.connection_status})"
            )
        if is_token_expired(account.token_expires_at):
            raise AuthBlockedError(
                f"Instagram token for '{account.display_name}' has expired — refresh or reconnect required"
            )
        bundle = load_token_bundle(self.vault, account.token_secret_ref)
        bundle_exp = parse_iso_datetime(bundle.get("expires_at"))
        if is_token_expired(bundle_exp):
            raise AuthBlockedError("Instagram SecretVault token bundle is expired")

        login_method = str(account.login_method or bundle.get("login_method") or LOGIN_METHOD_INSTAGRAM)
        graph_base = self._graph_base_for(login_method)
        granted = set(account.scopes or []) | set(bundle.get("scopes") or [])
        if require_publish_scope:
            needed = (
                "instagram_business_content_publish"
                if login_method == LOGIN_METHOD_INSTAGRAM
                else "instagram_content_publish"
            )
            if needed not in granted:
                raise AuthBlockedError(
                    f"Instagram account '{account.display_name}' missing required scope '{needed}'",
                    detail={"missing_scope": needed, "login_method": login_method},
                )
        return str(bundle["access_token"]), graph_base, str(account.external_account_id)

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
            "Instagram Reels API uses a 3-step container flow (create -> poll FINISHED -> media_publish).",
            (
                "Localhost/127.0.0.1 URLs cannot be fetched by Meta servers; enable resumable upload "
                "(rupload.facebook.com) or supply a verified public HTTPS URL."
            ),
        ]

        probe = dict(metadata) if metadata else probe_media_ffprobe(media_path)
        if not probe.get("exists", media_path.exists()):
            errors.append(f"Media file does not exist: {media_path.name}")
            return MediaValidationResult(valid=False, errors=errors, probe=probe, manual_guidance=guidance)

        size_bytes = int(probe.get("size_bytes", 0))
        if size_bytes <= 0:
            errors.append("Media file is empty (0 bytes)")
        elif size_bytes > MAX_REELS_BYTES:
            errors.append(f"Media file exceeds Instagram Reels 1 GB limit ({size_bytes} bytes)")

        if probe.get("probe_available") and probe.get("decode_ok") is False:
            errors.append(f"Media failed ffprobe decode check: {probe.get('error', 'unknown')}")

        width = int(probe.get("width") or 0)
        height = int(probe.get("height") or 0)
        if width > 0 and height > 0:
            aspect = width / height
            if height < width:
                errors.append(f"Instagram Reels expects vertical 9:16 video; got landscape {width}x{height}")
            elif not (0.50 <= aspect <= 0.62):
                warnings.append(f"Aspect ratio {aspect:.3f} ({width}x{height}) deviates from 9:16 (0.5625)")

        duration = probe.get("duration_sec")
        if duration is not None:
            dur = float(duration)
            if dur < 3.0:
                errors.append(f"Instagram Reels minimum duration is 3 seconds (got {dur:.2f}s)")
            elif dur > MAX_REELS_HARD_DURATION_SEC:
                errors.append(f"Duration {dur:.1f}s exceeds Instagram Reels maximum limit")
            elif dur > MAX_REELS_DURATION_SEC:
                warnings.append(f"Duration {dur:.1f}s exceeds 90s optimal Reels discovery window")

        v_codec = (probe.get("video_codec") or "").lower()
        if v_codec and v_codec not in ("h264", "avc1", "hevc"):
            errors.append(f"Unsupported video codec '{v_codec}'; Instagram Reels requires H.264/HEVC MP4")
        a_codec = (probe.get("audio_codec") or "").lower()
        if a_codec and a_codec != "aac":
            errors.append(f"Unsupported audio codec '{a_codec}'; Instagram Reels requires AAC audio")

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

        title = (intent.title or (production.title if production else "")).strip()
        desc = (intent.description or "").strip()
        tags = [f"#{str(t).strip().lstrip('#')}" for t in (intent.tags_json or []) if str(t).strip()]
        caption_parts = [p for p in (title, desc, " ".join(tags)) if p]
        caption = "\n\n".join(caption_parts)

        if intent.ai_disclosure and "ai" not in caption.lower() and "synthetic" not in caption.lower():
            caption = (caption + "\n\n[AI-generated / synthetic visual media]").strip()
        if intent.sponsor_disclosure and "ad" not in caption.lower() and "sponsor" not in caption.lower():
            caption = (caption + "\n[Paid partnership / sponsored]").strip()

        if len(caption) > MAX_REELS_CAPTION_CHARS:
            warnings.append(f"Caption truncated to Instagram {MAX_REELS_CAPTION_CHARS}-char limit")
            caption = caption[: MAX_REELS_CAPTION_CHARS - 1].rstrip() + "…"

        # Validate transport mode: either resumable upload or verified public HTTPS media_url
        use_resumable = bool(extra.get("use_resumable_upload", True))
        media_url = extra.get("media_url")
        if media_url is not None:
            media_url = validate_meta_media_url(str(media_url), enforce_dns=self._enforce_dns_ssrf)
        elif not use_resumable:
            raise PublishPolicyError(
                "Instagram Reels upload requires either resumable upload enabled (use_resumable_upload=True) "
                "or a verified public HTTPS media_url (localhost URLs are forbidden)."
            )

        payload: dict[str, Any] = {
            "media_type": "REELS",
            "caption": caption,
            "share_to_feed": bool(extra.get("share_to_feed", True)),
            "use_resumable_upload": use_resumable and media_url is None,
        }
        if media_url:
            payload["video_url"] = media_url
        if extra.get("thumb_offset_ms") is not None:
            payload["thumb_offset"] = int(extra["thumb_offset_ms"])

        return PreparedMetadata(
            platform=Platform.INSTAGRAM,
            title=title or "Reel",
            description=caption,
            tags=[t.lstrip("#") for t in tags],
            privacy_status=intent.privacy_status or "private",
            ai_disclosure=bool(intent.ai_disclosure),
            sponsor_disclosure=bool(intent.sponsor_disclosure),
            payload=payload,
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # Reels Container Creation -> Status Poll -> Media Publish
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
                f"Instagram media validation failed: {'; '.join(media_check.errors)}",
                code="media_validation_failed",
                detail={"errors": media_check.errors},
            )

        payload = dict(prepared.payload)
        if "video_url" in payload:
            validate_meta_media_url(str(payload["video_url"]), enforce_dns=self._enforce_dns_ssrf)

        # PUB-01: Dry-run makes ZERO external HTTP requests
        if dry_run:
            login_method = account.login_method if account else LOGIN_METHOD_INSTAGRAM
            graph_base = self._graph_base_for(login_method)
            return UploadResult(
                platform=Platform.INSTAGRAM,
                outcome="dry_run_ok",
                status=PublishStatus.DRAFT,
                dry_run=True,
                verified_via_api=False,
                response_summary=sanitize_summary(
                    {
                        "dry_run": True,
                        "login_method": login_method,
                        "graph_base": graph_base,
                        "payload": payload,
                        "media_size_bytes": media_check.probe.get("size_bytes"),
                        "warnings": media_check.warnings + prepared.warnings,
                    }
                ),
                manual_guidance=media_check.manual_guidance,
            )

        access_token, graph_base, ig_user_id = self._require_auth_context(
            account, require_publish_scope=True
        )

        # Step 1: Create Reels container (resumable OR validated public HTTPS video_url)
        use_resumable = bool(payload.get("use_resumable_upload")) and not payload.get("video_url")
        container_params: dict[str, Any] = {
            "media_type": "REELS",
            "caption": payload["caption"],
            "share_to_feed": "true" if payload.get("share_to_feed", True) else "false",
            "access_token": access_token,
        }
        if use_resumable:
            container_params["upload_type"] = "resumable"
        else:
            container_params["video_url"] = validate_meta_media_url(
                str(payload["video_url"]), enforce_dns=self._enforce_dns_ssrf
            )
        if "thumb_offset" in payload:
            container_params["thumb_offset"] = str(payload["thumb_offset"])

        create_resp = self._request(
            "POST",
            f"{graph_base}/{ig_user_id}/media",
            data=container_params,
            timeout=30.0,
            is_mutating_upload=False,
        )
        self._raise_for_http_error(create_resp, context="instagram_create_reels_container")
        create_data = create_resp.json()
        container_id = str(create_data.get("id") or "")
        if not container_id:
            raise PublisherError(
                "Instagram container creation succeeded without container id",
                code="missing_container_id",
                http_status=create_resp.status_code,
            )

        # Step 1b: If resumable upload enabled, stream binary bytes directly to rupload.facebook.com
        if use_resumable:
            upload_uri = str(create_data.get("uri") or f"{RUPLOAD_BASE}/{container_id}")
            file_bytes = media_path.read_bytes()
            rupload_resp = self._request(
                "POST",
                upload_uri,
                headers={
                    "Authorization": f"OAuth {access_token}",
                    "offset": "0",
                    "file_size": str(len(file_bytes)),
                    "Content-Type": "application/octet-stream",
                },
                content=file_bytes,
                timeout=120.0,
                is_mutating_upload=True,
                remote_id_hint=container_id,
            )
            self._raise_for_http_error(
                rupload_resp,
                context="instagram_resumable_binary_upload",
                is_mutating_upload=True,
                remote_id_hint=container_id,
            )

        # Step 2: Check container processing status immediately (optional auto_publish_if_finished)
        status_check = self.get_status(account, container_id)  # type: ignore[arg-type]
        if status_check.status == PublishStatus.FAILED:
            raise PublisherError(
                f"Instagram Reels container processing failed: {status_check.failure_reason}",
                code="container_processing_failed",
                detail=status_check.detail,
            )
        if status_check.remote_status == "PUBLISHED":
            # Guard against republishing an already-published container
            return UploadResult(
                platform=Platform.INSTAGRAM,
                outcome="published",
                status=PublishStatus.PUBLISHED,
                dry_run=False,
                remote_id=container_id,
                permalink=status_check.permalink,
                http_status=200,
                verified_via_api=True,
                response_summary=sanitize_summary(
                    {"container_id": container_id, "already_published": True}
                ),
            )

        if status_check.remote_status == "FINISHED" and bool(extra.get("publish_when_finished", True)):
            return self.publish_container(account, container_id)  # type: ignore[arg-type]

        # Container still IN_PROGRESS -> stay in PROCESSING; caller polls get_status / publish_container
        return UploadResult(
            platform=Platform.INSTAGRAM,
            outcome="processing",
            status=PublishStatus.PROCESSING,
            dry_run=False,
            remote_id=container_id,
            http_status=create_resp.status_code,
            verified_via_api=False,
            response_summary=sanitize_summary(
                {
                    "container_id": container_id,
                    "container_status": status_check.remote_status,
                    "note": "Container still processing; call publish_container() once status_code == FINISHED.",
                }
            ),
            manual_guidance=media_check.manual_guidance,
        )

    def publish_container(self, account: PlatformAccount, container_id: str) -> UploadResult:
        """Publish a FINISHED Reels container while strictly guarding against double-publishing."""
        access_token, graph_base, ig_user_id = self._require_auth_context(
            account, require_publish_scope=True
        )

        # Guard: inspect container status before calling media_publish
        current = self.get_status(account, container_id)
        if current.remote_status == "PUBLISHED":
            return UploadResult(
                platform=Platform.INSTAGRAM,
                outcome="published",
                status=PublishStatus.PUBLISHED,
                dry_run=False,
                remote_id=container_id,
                permalink=current.permalink,
                http_status=200,
                verified_via_api=True,
                response_summary=sanitize_summary(
                    {
                        "container_id": container_id,
                        "republish_prevented": True,
                        "note": "Container was already PUBLISHED; skipped duplicate media_publish call.",
                    }
                ),
            )
        if current.remote_status in ("ERROR", "EXPIRED"):
            raise PublisherError(
                f"Cannot publish Instagram container {container_id} in state {current.remote_status}: "
                f"{current.failure_reason}",
                code="container_not_publishable",
                detail=current.detail,
            )
        if current.remote_status != "FINISHED":
            return UploadResult(
                platform=Platform.INSTAGRAM,
                outcome="processing",
                status=PublishStatus.PROCESSING,
                dry_run=False,
                remote_id=container_id,
                verified_via_api=False,
                response_summary=sanitize_summary(
                    {"container_id": container_id, "container_status": current.remote_status}
                ),
            )

        pub_resp = self._request(
            "POST",
            f"{graph_base}/{ig_user_id}/media_publish",
            data={"creation_id": container_id, "access_token": access_token},
            timeout=30.0,
            is_mutating_upload=True,
            remote_id_hint=container_id,
        )
        self._raise_for_http_error(
            pub_resp,
            context="instagram_media_publish",
            is_mutating_upload=True,
            remote_id_hint=container_id,
        )
        pub_data = pub_resp.json()
        media_id = str(pub_data.get("id") or "")
        if not media_id:
            raise UnknownRemoteStateError(
                "Instagram media_publish returned 2xx without media id; reconcile() required",
                remote_id=container_id,
                http_status=pub_resp.status_code,
            )

        return UploadResult(
            platform=Platform.INSTAGRAM,
            outcome="published",
            status=PublishStatus.PUBLISHED,
            dry_run=False,
            remote_id=media_id,
            permalink=None,
            http_status=pub_resp.status_code,
            verified_via_api=True,
            response_summary=sanitize_summary(
                {"container_id": container_id, "media_id": media_id, "status": "PUBLISHED"}
            ),
        )

    def get_status(self, account: PlatformAccount, remote_id: str) -> RemoteStatusResult:
        access_token, graph_base, _ = self._require_auth_context(account, require_publish_scope=False)
        resp = self._request(
            "GET",
            f"{graph_base}/{remote_id}",
            params={
                "fields": "id,status_code,status,error_message,permalink",
                "access_token": access_token,
            },
            timeout=20.0,
        )
        self._raise_for_http_error(resp, context="instagram_container_status")
        data = resp.json()
        code = str(data.get("status_code") or "").upper()
        permalink = data.get("permalink")

        if code == "PUBLISHED" or (not code and permalink):
            mapped = PublishStatus.PUBLISHED
            verified = True
            remote_st = "PUBLISHED"
        elif code == "FINISHED":
            mapped = PublishStatus.PROCESSING
            verified = False
            remote_st = "FINISHED"
        elif code in ("ERROR", "EXPIRED"):
            mapped = PublishStatus.FAILED
            verified = False
            remote_st = code
        else:
            mapped = PublishStatus.PROCESSING
            verified = False
            remote_st = code or "IN_PROGRESS"

        return RemoteStatusResult(
            platform=Platform.INSTAGRAM,
            remote_id=remote_id,
            status=mapped,
            remote_status=remote_st,
            permalink=str(permalink) if permalink else None,
            verified_via_api=verified,
            failure_reason=data.get("error_message") or data.get("status") if mapped == PublishStatus.FAILED else None,
            detail=sanitize_summary(data),
        )

    def reconcile(
        self,
        intent: PublishIntent,
        account: PlatformAccount,
        *,
        remote_id: str | None = None,
    ) -> ReconcileResult:
        if remote_id:
            st = self.get_status(account, remote_id)
            if st.remote_status == "FINISHED":
                # Container exists and is finished; do NOT recreate container, publish existing container
                return ReconcileResult(
                    platform=Platform.INSTAGRAM,
                    found=True,
                    status=PublishStatus.PROCESSING,
                    remote_id=remote_id,
                    remote_status="FINISHED",
                    permalink=st.permalink,
                    safe_to_retry=False,
                    verified_via_api=False,
                    detail={"action": "call_publish_container", **st.detail},
                )
            return ReconcileResult(
                platform=Platform.INSTAGRAM,
                found=st.status != PublishStatus.UNKNOWN_REMOTE_STATE,
                status=st.status,
                remote_id=remote_id,
                remote_status=st.remote_status,
                permalink=st.permalink,
                safe_to_retry=st.status == PublishStatus.FAILED,
                verified_via_api=st.verified_via_api,
                detail=st.detail,
            )

        # Fallback: inspect recent account media for matching caption prefix
        access_token, graph_base, ig_user_id = self._require_auth_context(account, require_publish_scope=False)
        resp = self._request(
            "GET",
            f"{graph_base}/{ig_user_id}/media",
            params={"fields": "id,caption,permalink,timestamp", "limit": 15, "access_token": access_token},
            timeout=20.0,
        )
        self._raise_for_http_error(resp, context="instagram_reconcile_recent_media")
        target_title = (intent.title or "").strip().lower()
        for item in resp.json().get("data") or []:
            cap = str(item.get("caption") or "").lower()
            if target_title and target_title in cap:
                return ReconcileResult(
                    platform=Platform.INSTAGRAM,
                    found=True,
                    status=PublishStatus.PUBLISHED,
                    remote_id=str(item["id"]),
                    remote_status="PUBLISHED",
                    permalink=item.get("permalink"),
                    safe_to_retry=False,
                    verified_via_api=True,
                    detail={"matched_by": "recent_media_caption"},
                )

        return ReconcileResult(
            platform=Platform.INSTAGRAM,
            found=False,
            status=PublishStatus.DRAFT,
            safe_to_retry=True,
            detail={"match_found": False},
        )

    # ------------------------------------------------------------------
    # Reels Insights (Unsupported/Missing -> None, NEVER 0)
    # ------------------------------------------------------------------

    def get_metrics(
        self,
        account: PlatformAccount | None,
        remote_video_id: str,
        *,
        period: str = "24h",
    ) -> list[RemoteMetricPoint]:
        metric_specs = [
            ("views", "views", "count", True),
            ("reach", "reach", "count", True),
            ("likes", "likes", "count", True),
            ("comments", "comments", "count", True),
            ("shares", "shares", "count", True),
            ("saved", "saved", "count", True),
            ("avg_watch_time_sec", "ig_reels_avg_watch_time", "seconds", False),
            ("total_watch_time_sec", "ig_reels_video_view_total_time", "seconds", True),
        ]

        try:
            access_token, graph_base, _ = self._require_auth_context(account, require_publish_scope=False)
        except AuthBlockedError as exc:
            return [
                RemoteMetricPoint(
                    platform=Platform.INSTAGRAM,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="instagram_insights",
                    period=period,
                    is_cumulative=cum,
                    api_version=META_API_VERSION,
                    definition_version="ig-reels-2026.1",
                    availability_status="blocked_external",
                    note=str(exc),
                )
                for name, _, unit, cum in metric_specs
            ]

        resp = self._request(
            "GET",
            f"{graph_base}/{remote_video_id}/insights",
            params={
                "metric": ",".join(spec[1] for spec in metric_specs),
                "access_token": access_token,
            },
            timeout=20.0,
        )
        if resp.status_code in (401, 403):
            return [
                RemoteMetricPoint(
                    platform=Platform.INSTAGRAM,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="instagram_insights",
                    period=period,
                    is_cumulative=cum,
                    api_version=META_API_VERSION,
                    definition_version="ig-reels-2026.1",
                    availability_status="blocked_external",
                    note=f"Instagram Insights HTTP {resp.status_code}",
                )
                for name, _, unit, cum in metric_specs
            ]
        if resp.status_code == 404:
            return [
                RemoteMetricPoint(
                    platform=Platform.INSTAGRAM,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="instagram_insights",
                    period=period,
                    is_cumulative=cum,
                    api_version=META_API_VERSION,
                    definition_version="ig-reels-2026.1",
                    availability_status="deleted_or_private",
                    note="Instagram media not found (deleted or inaccessible)",
                )
                for name, _, unit, cum in metric_specs
            ]
        if not (200 <= resp.status_code < 300):
            return [
                RemoteMetricPoint(
                    platform=Platform.INSTAGRAM,
                    remote_video_id=remote_video_id,
                    metric_name=name,
                    metric_value=None,
                    unit=unit,
                    source="instagram_insights",
                    period=period,
                    is_cumulative=cum,
                    api_version=META_API_VERSION,
                    definition_version="ig-reels-2026.1",
                    availability_status="unavailable",
                    note=f"Instagram Insights error HTTP {resp.status_code}",
                )
                for name, _, unit, cum in metric_specs
            ]

        raw_items = resp.json().get("data") or []
        by_api_name: dict[str, Any] = {}
        for item in raw_items:
            m_key = str(item.get("name") or "")
            vals = item.get("values") or []
            if vals and isinstance(vals[0], dict) and "value" in vals[0]:
                by_api_name[m_key] = vals[0]["value"]

        points: list[RemoteMetricPoint] = []
        for canonical, api_name, unit, cum in metric_specs:
            val = by_api_name.get(api_name)
            if val is None or isinstance(val, (dict, list)):
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.INSTAGRAM,
                        remote_video_id=remote_video_id,
                        metric_name=canonical,
                        metric_value=None,
                        unit=unit,
                        source="instagram_insights",
                        period=period,
                        is_cumulative=cum,
                        api_version=META_API_VERSION,
                        definition_version="ig-reels-2026.1",
                        availability_status="unavailable",
                        note=f"Metric '{api_name}' not returned or unsupported on this media/account tier",
                    )
                )
            else:
                num = float(val)
                # Meta returns ig_reels_avg_watch_time / video_view_total_time in milliseconds
                if api_name in ("ig_reels_avg_watch_time", "ig_reels_video_view_total_time"):
                    num = round(num / 1000.0, 3)
                points.append(
                    RemoteMetricPoint(
                        platform=Platform.INSTAGRAM,
                        remote_video_id=remote_video_id,
                        metric_name=canonical,
                        metric_value=num,
                        unit=unit,
                        source="instagram_insights",
                        period=period,
                        is_cumulative=cum,
                        api_version=META_API_VERSION,
                        definition_version="ig-reels-2026.1",
                        availability_status="available",
                    )
                )
        return points

    def disconnect(self, account: PlatformAccount) -> DisconnectResult:
        secret_deleted = False
        if account.token_secret_ref:
            secret_deleted = self.vault.delete_secret(account.token_secret_ref)
        return DisconnectResult(
            platform=Platform.INSTAGRAM,
            disconnected=True,
            revoked_remotely=False,
            secret_deleted=secret_deleted,
            detail={"note": "Local DPAPI token removed; revoke app access in Meta Account Center if desired."},
        )
