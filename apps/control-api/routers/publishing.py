"""Social accounts OAuth, idempotent publish outbox, TikTok export, analytics, and learning routes."""

from __future__ import annotations

import csv
import html
import io
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from auth import APIException, require_auth, require_local_user
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from schemas import (
    AccountConnectRequest,
    ExperimentCreate,
    MarkUserPublishedRequest,
    PublishExecuteRequest,
    PublishIntentCreate,
)
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from services.analytics.collector import (
    PLATFORM_METRIC_DEFINITIONS,
    AnalyticsCollector,
    get_cross_platform_warnings,
)
from services.analytics.learning import (
    StrategyPolicyError,
    rollback_strategy_version,
    summarize_channel_learning,
)
from services.publishers.base import PublisherError, PublishPolicyError
from services.publishers.outbox import PublishOutboxService, check_publish_authorization
from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.enums import Platform, PublishStatus
from vf_core.models import (
    Artifact,
    ChannelProfile,
    Experiment,
    MetricSnapshot,
    OAuthPendingState,
    PlatformAccount,
    PlatformPost,
    Production,
    PublishIntent,
    StrategyVersion,
)
from vf_core.state_machine import record_audit, transition_publish_intent

router = APIRouter(prefix="/api/v1", tags=["publishing_analytics"])


def _outbox() -> PublishOutboxService:
    return PublishOutboxService()


# --- Social Accounts & OAuth ---


def _mask_identifier(val: str) -> str | None:
    s = (val or "").strip()
    if not s:
        return None
    if len(s) <= 8:
        return s[:2] + "•••"
    return f"{s[:4]}•••{s[-4:]}"


def _diagnose_redirect_uri(configured: str, expected: str) -> tuple[bool, list[str]]:
    """Compare configured vs expected OAuth Redirect URI and diagnose exact discrepancies."""
    cfg = (configured or "").strip()
    exp = (expected or "").strip()
    if not cfg:
        return False, ["Redirect URI boş — platform geliştirici konsolunda tam geri dönüş adresi tanımlanmalıdır."]
    if cfg == exp:
        return True, []

    mismatches: list[str] = []
    pc = urlparse(cfg)
    pe = urlparse(exp)
    if (pc.scheme or "").lower() != (pe.scheme or "").lower():
        mismatches.append(f"Protokol uyuşmuyor (scheme): ayarlı '{pc.scheme}' yerine '{pe.scheme}' olmalı.")
    if (pc.hostname or "").lower() != (pe.hostname or "").lower():
        mismatches.append(f"Sunucu adı uyuşmuyor (host): ayarlı '{pc.hostname}' yerine '{pe.hostname}' olmalı.")
    if (pc.port or (443 if pc.scheme == "https" else 80)) != (pe.port or (443 if pe.scheme == "https" else 80)):
        mismatches.append(f"Port uyuşmuyor (port): ayarlı '{pc.port}' yerine '{pe.port}' olmalı.")
    if pc.path != pe.path:
        if pc.path.rstrip("/") == pe.path.rstrip("/"):
            mismatches.append("Sondaki eğik çizgi uyuşmuyor (trailing_slash): son '/' karakterini tam eşleştirin.")
        else:
            mismatches.append(f"Yol uyuşmuyor (path): ayarlı '{pc.path}' yerine '{pe.path}' olmalı.")
    if not mismatches:
        mismatches.append("Redirect URI birebir eşleşmiyor (sorgu/parça farkı).")
    return False, mismatches


def _read_dev_oauth_config(settings: Any) -> dict[str, Any]:
    """Read OAuth configuration with explicit precedence: .env > Windows DPAPI SecretVault > missing."""
    from vf_core.security import SecretVault

    vault: SecretVault | None = None
    try:
        vault = SecretVault(settings.resolved_secrets_dir)
    except Exception:
        vault = None

    def _vget(key: str) -> str:
        if vault is None:
            return ""
        try:
            return (vault.get_secret(key) or "").strip()
        except Exception:
            return ""

    def _resolve_pair(env_val: str, vault_key: str) -> tuple[str, str]:
        ev = (env_val or "").strip()
        if ev:
            return ev, "env"
        vv = _vget(vault_key)
        if vv:
            return vv, "dpapi_vault"
        return "", "missing"

    yt_id, yt_id_src = _resolve_pair(settings.youtube_client_id, "oauth.dev.youtube_client_id")
    yt_sec, yt_sec_src = _resolve_pair(settings.youtube_client_secret, "oauth.dev.youtube_client_secret")
    ig_id, ig_id_src = _resolve_pair(settings.instagram_app_id, "oauth.dev.instagram_app_id")
    ig_sec, ig_sec_src = _resolve_pair(settings.instagram_app_secret, "oauth.dev.instagram_app_secret")
    tt_key, tt_key_src = _resolve_pair(settings.tiktok_client_key, "oauth.dev.tiktok_client_key")
    tt_sec, tt_sec_src = _resolve_pair(settings.tiktok_client_secret, "oauth.dev.tiktok_client_secret")

    saved_ig_method = _vget("oauth.dev.instagram_login_method").lower()
    ig_method = saved_ig_method if saved_ig_method in ("instagram_login", "facebook_login") else "instagram_login"

    def _resolve_redirect(platform: str, settings_val: str) -> tuple[str, str, str]:
        expected = f"http://127.0.0.1:{settings.api_port}/api/v1/accounts/{platform}/callback"
        vv = _vget(f"oauth.dev.{platform}_redirect_uri")
        if vv:
            return vv, "dpapi_vault", expected
        sv = (settings_val or "").strip()
        default_8787 = f"http://127.0.0.1:8787/api/v1/accounts/{platform}/callback"
        # When running on an alternate candidate port (e.g. 8788/8789) with unmodified stock default URI, track active port automatically
        if sv and sv != default_8787:
            return sv, "env" if sv != expected else "default", expected
        return expected, "default", expected

    yt_red, yt_red_src, yt_exp = _resolve_redirect("youtube", settings.youtube_redirect_uri)
    ig_red, ig_red_src, ig_exp = _resolve_redirect("instagram", settings.instagram_redirect_uri)
    tt_red, tt_red_src, tt_exp = _resolve_redirect("tiktok", settings.tiktok_redirect_uri)

    return {
        "youtube_client_id": yt_id,
        "youtube_client_id_source": yt_id_src,
        "youtube_client_secret_present": bool(yt_sec),
        "youtube_client_secret_source": yt_sec_src,
        "youtube_redirect_uri": yt_red,
        "youtube_redirect_uri_source": yt_red_src,
        "youtube_expected_redirect_uri": yt_exp,
        "instagram_app_id": ig_id,
        "instagram_app_id_source": ig_id_src,
        "instagram_app_secret_present": bool(ig_sec),
        "instagram_app_secret_source": ig_sec_src,
        "instagram_redirect_uri": ig_red,
        "instagram_redirect_uri_source": ig_red_src,
        "instagram_expected_redirect_uri": ig_exp,
        "instagram_login_method": ig_method,
        "tiktok_client_key": tt_key,
        "tiktok_client_key_source": tt_key_src,
        "tiktok_client_secret_present": bool(tt_sec),
        "tiktok_client_secret_source": tt_sec_src,
        "tiktok_redirect_uri": tt_red,
        "tiktok_redirect_uri_source": tt_red_src,
        "tiktok_expected_redirect_uri": tt_exp,
    }


def _build_platform_setup_diagnostics(settings: Any, dev_cfg: dict[str, Any]) -> dict[str, Any]:
    """Return safe, secret-free setup diagnostics for YouTube, Instagram, and TikTok."""
    platforms: dict[str, Any] = {}

    specs = [
        (
            "youtube",
            "YouTube (Google Data API v3)",
            dev_cfg["youtube_client_id"],
            dev_cfg["youtube_client_id_source"],
            dev_cfg["youtube_client_secret_present"],
            dev_cfg["youtube_client_secret_source"],
            False,  # desktop PKCE can work without secret or with installed-app secret
            dev_cfg["youtube_redirect_uri"],
            dev_cfg["youtube_redirect_uri_source"],
            dev_cfg["youtube_expected_redirect_uri"],
            ["oauth2_pkce"],
            "oauth2_pkce",
            "https://console.cloud.google.com/apis/credentials",
            "https://developers.google.com/youtube/v3/guides/auth/installed-apps",
            ["youtube.upload", "youtube.readonly", "yt-analytics.readonly"],
            [
                "Google Cloud Console'da YouTube Data API v3'ü etkinleştirin.",
                "OAuth Consent Screen ayarını oluşturun (Test modunda kendi Gmail hesabınızı Test User olarak ekleyin).",
                "Desktop / Web OAuth 2.0 Client ID oluşturun ve aşağıdaki Redirect URI değerini birebir ekleyin.",
                "Client ID (ve varsa Client Secret) değerini bu sihirbaza kaydedin — Windows DPAPI ile şifrelenir.",
            ],
        ),
        (
            "instagram",
            "Instagram (Meta Platform API)",
            dev_cfg["instagram_app_id"],
            dev_cfg["instagram_app_id_source"],
            dev_cfg["instagram_app_secret_present"],
            dev_cfg["instagram_app_secret_source"],
            True,
            dev_cfg["instagram_redirect_uri"],
            dev_cfg["instagram_redirect_uri_source"],
            dev_cfg["instagram_expected_redirect_uri"],
            ["instagram_login", "facebook_login"],
            dev_cfg["instagram_login_method"],
            "https://developers.facebook.com/apps/",
            "https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing",
            (
                ["instagram_business_basic", "instagram_business_content_publish", "instagram_business_manage_insights"]
                if dev_cfg["instagram_login_method"] == "instagram_login"
                else ["instagram_basic", "instagram_content_publish", "instagram_manage_insights", "pages_show_list"]
            ),
            [
                "Instagram hesabınızın Profesyonel (İşletme veya İçerik Üreticisi) hesap olduğundan emin olun.",
                "Meta for Developers portalında bir Uygulama oluşturup Instagram API ürününü ekleyin.",
                "Facebook Sayfası bağlamadan devam etmek için 'instagram_login' yöntemini seçin; Sayfa üzerinden bağlamak için 'facebook_login' seçin.",
                "Aşağıdaki Redirect URI değerini Meta OAuth Redirect URIs listesine birebir ekleyin ve App ID + App Secret kaydedin.",
            ],
        ),
        (
            "tiktok",
            "TikTok (Login Kit & Content Posting API)",
            dev_cfg["tiktok_client_key"],
            dev_cfg["tiktok_client_key_source"],
            dev_cfg["tiktok_client_secret_present"],
            dev_cfg["tiktok_client_secret_source"],
            True,
            dev_cfg["tiktok_redirect_uri"],
            dev_cfg["tiktok_redirect_uri_source"],
            dev_cfg["tiktok_expected_redirect_uri"],
            ["oauth2_pkce", "export_center"],
            "oauth2_pkce",
            "https://developers.tiktok.com/apps/",
            "https://developers.tiktok.com/doc/content-posting-api-get-started",
            ["user.info.basic", "video.publish"],
            [
                "TikTok for Developers portalında bir uygulama oluşturun ve Login Kit + Content Posting API ürünlerini ekleyin.",
                "Aşağıdaki Redirect URI değerini TikTok Login Kit Redirect URI alanına birebir yapıştırın.",
                "Client Key ve Client Secret değerlerini bu sihirbaza kaydedin (Windows DPAPI ile şifrelenir).",
                "Not: Denetlenmemiş (unaudited) TikTok uygulamaları yalnızca SELF_ONLY destekler; Manuel Export Merkezi her zaman aktiftir.",
            ],
        ),
    ]

    for (
        pkey,
        display_title,
        cid,
        cid_src,
        csec_present,
        csec_src,
        secret_required,
        cfg_red,
        red_src,
        exp_red,
        login_methods,
        active_method,
        portal_url,
        docs_url,
        scopes,
        steps_tr,
    ) in specs:
        uri_match, uri_mismatches = _diagnose_redirect_uri(cfg_red, exp_red)
        blocking: list[str] = []
        if not cid:
            blocking.append("İstemci kimliği (Client ID / App ID / Client Key) eksik.")
        if secret_required and not csec_present:
            blocking.append("Uygulama gizli anahtarı (Client Secret / App Secret) eksik.")
        if not uri_match:
            blocking.extend(uri_mismatches)
        platforms[pkey] = {
            "platform": pkey,
            "title": display_title,
            "client_id_present": bool(cid),
            "client_id_source": cid_src,
            "client_id_masked": _mask_identifier(cid),
            "client_secret_present": bool(csec_present),
            "client_secret_source": csec_src,
            "client_secret_required": secret_required,
            "expected_redirect_uri": exp_red,
            "configured_redirect_uri": cfg_red,
            "redirect_uri_source": red_src,
            "redirect_uri_match": uri_match,
            "redirect_uri_mismatches": uri_mismatches,
            "login_methods": login_methods,
            "active_login_method": active_method,
            "required_scopes": scopes,
            "portal_url": portal_url,
            "official_docs_url": docs_url,
            "setup_steps_tr": steps_tr,
            "ready_for_oauth": len(blocking) == 0,
            "blocking_issues_tr": blocking,
        }

    return {
        "api_origin": f"http://127.0.0.1:{settings.api_port}",
        "storage_engine": "windows_dpapi_vault",
        "precedence_note_tr": "Öncelik sırası: .env ortam değişkeni > Windows DPAPI güvenli kasa > varsayılan. Gizli anahtarlar asla düz metin loglanmaz.",
        "platforms": platforms,
    }


def _account_capabilities_pills(acc: PlatformAccount) -> dict[str, Any]:
    """Compute the 3 strictly separated capability pills: Bağlı / Yayımlayabilir / Otomatik yayımlayabilir."""
    now = datetime.now(UTC)
    exp = acc.token_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    expired = bool(exp is not None and exp <= now)
    is_connected = acc.connection_status == "connected" and bool(acc.token_secret_ref) and not expired

    scopes = set(acc.scopes or [])
    if acc.platform == "youtube":
        has_pub_scope = any("youtube.upload" in s for s in scopes)
        can_publish = is_connected and has_pub_scope
        can_auto = can_publish and bool(acc.auto_publish_allowed)
    elif acc.platform == "instagram":
        has_pub_scope = any("content_publish" in s for s in scopes)
        can_publish = is_connected and has_pub_scope
        can_auto = can_publish and bool(acc.auto_publish_allowed)
    else:  # tiktok
        has_pub_scope = "video.publish" in scopes or "video.upload" in scopes
        is_audited = acc.audit_status == "audited"
        can_publish = is_connected and has_pub_scope and is_audited
        can_auto = False  # TikTok requires explicit per-post user consent!

    return {
        "connected": is_connected,
        "token_expired": expired,
        "can_publish": can_publish,
        "can_auto_publish": can_auto,
    }


def _build_platform_connection_card(
    platform_key: str,
    cap: dict[str, Any],
    dev_cfg: dict[str, Any],
    accounts: list[PlatformAccount],
    *,
    has_pending_auth: bool = False,
) -> dict[str, Any]:
    """Build honest 7-state Turkish connection summary with 3 separate capability pills."""
    plat_accs = [a for a in accounts if a.platform == platform_key]
    active_acc = next((a for a in plat_accs if a.connection_status == "connected" and a.token_secret_ref), None)

    if platform_key == "youtube":
        configured = bool(dev_cfg["youtube_client_id"])
        missing_var = "VF_YOUTUBE_CLIENT_ID"
        supported_privacy = ["private", "unlisted", "public"]
        default_privacy = "private"
        docs_url = "https://developers.google.com/youtube/v3/docs/videos/insert"
        login_methods = ["oauth2_pkce"]
        default_login_method = "oauth2_pkce"
        direct_note = "Google Data API v3 (OAuth 2.0 + PKCE). Varsayılan gizlilik güvenli olarak 'private' seçilir; public/unlisted desteklenir."
    elif platform_key == "instagram":
        configured = bool(dev_cfg["instagram_app_id"] and dev_cfg["instagram_app_secret_present"])
        missing_var = "VF_INSTAGRAM_APP_ID / VF_INSTAGRAM_APP_SECRET"
        supported_privacy = ["public"]
        default_privacy = "public"
        docs_url = "https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing"
        login_methods = ["instagram_login", "facebook_login"]
        default_login_method = dev_cfg["instagram_login_method"]
        direct_note = "Meta Instagram Platform API: 'instagram_login' Facebook Sayfası gerektirmez; 'facebook_login' bağlı Sayfa doğrular. API'de özel/private taslak yoktur."
    else:  # tiktok
        configured = bool(dev_cfg["tiktok_client_key"] and dev_cfg["tiktok_client_secret_present"])
        missing_var = "VF_TIKTOK_CLIENT_KEY / VF_TIKTOK_CLIENT_SECRET"
        is_audited = bool(active_acc and active_acc.audit_status == "audited")
        supported_privacy = ["self_only", "mutual_follow_friends", "follower_of_creator", "public_to_everyone"] if is_audited else ["self_only"]
        default_privacy = "self_only"
        docs_url = "https://developers.tiktok.com/doc/content-posting-api-get-started"
        login_methods = ["oauth2_pkce", "export_center"]
        default_login_method = "oauth2_pkce"
        direct_note = "TikTok Content Posting API (PKCE S256). Denetlenmemiş uygulamalar yalnızca SELF_ONLY destekler; gözetimsiz yayın kapalıdır, Manuel Export Merkezi her zaman hazırdır."

    # 7 distinct honest states:
    # setup_missing | disconnected | awaiting_auth | connected | permission_missing | token_expired | access_restricted (or connection_error)
    pills = _account_capabilities_pills(active_acc) if active_acc else {"connected": False, "token_expired": False, "can_publish": False, "can_auto_publish": False}

    if not configured and not active_acc:
        state = "setup_missing"
        label_tr = "Kurulum eksik"
        reason_tr = f"{missing_var} tanımlı değil. Kurulum sihirbazından kişisel geliştirici bilgilerinizi ekleyebilir veya manuel dışa aktarım paketini kullanabilirsiniz."
        fix_label_tr = "Kurulum Sihirbazını Aç"
        fix_kind = "open_wizard"
    elif active_acc is not None:
        if pills["token_expired"]:
            state = "token_expired"
            label_tr = "Süresi doldu"
            reason_tr = "Oturum belirtecinin süresi dolmuş; yenileyebilir veya yeniden bağlanabilirsiniz."
            fix_label_tr = "Yeniden Bağlan"
            fix_kind = "start_oauth"
        elif platform_key == "tiktok" and active_acc.audit_status != "audited":
            state = "access_restricted"
            label_tr = "Erişim kısıtlı"
            reason_tr = "Hesap bağlı ancak TikTok uygulama denetimi (App Audit) tamamlanmadığı için yalnızca SELF_ONLY veya Manuel Export Merkezi kullanılabilir."
            fix_label_tr = "Manuel Paketi Kullan"
            fix_kind = "use_manual_export"
        elif not pills["can_publish"]:
            state = "permission_missing"
            label_tr = "İzin eksik"
            reason_tr = "Hesap bağlı ancak gerekli video yayınlama kapsamı (scope) eksik; yeniden izin verin."
            fix_label_tr = "İzinleri Yenile"
            fix_kind = "start_oauth"
        else:
            state = "connected"
            label_tr = "Bağlı"
            reason_tr = (
                "Resmî OAuth bağlantısı ve yayın izni doğrulandı."
                if pills["can_auto_publish"]
                else "Resmî OAuth bağlantısı doğrulandı. Otomatik yayın güvenlik gereği kapalıdır (onaylı yayın aktif)."
            )
            fix_label_tr = "Bağlantıyı Test Et"
            fix_kind = "test"
    elif has_pending_auth:
        state = "awaiting_auth"
        label_tr = "Yetkilendirme bekleniyor"
        reason_tr = "Tarayıcıda başlatılan OAuth izin ekranının tamamlanması bekleniyor."
        fix_label_tr = "OAuth Akışını Yenile"
        fix_kind = "start_oauth"
    elif any(a.connection_status in ("reconnect_required", "error") for a in plat_accs):
        state = "connection_error"
        label_tr = "Bağlantı hatası"
        reason_tr = "Önceki hesap oturumu geçersiz veya iptal edilmiş."
        fix_label_tr = "Yeniden Bağlan"
        fix_kind = "start_oauth"
    else:
        state = "disconnected"
        label_tr = "Bağlı değil"
        reason_tr = "OAuth istemcisi hazır; sistem tarayıcınızla resmî izin ekranından bağlanabilirsiniz."
        fix_label_tr = "Resmî OAuth ile Bağlan"
        fix_kind = "start_oauth"

    return {
        **cap,
        "platform": platform_key,
        "oauth_configured": configured,
        "missing_env_var": None if configured else missing_var,
        "state": state,
        "status_label_tr": label_tr,
        "reason_tr": reason_tr,
        "fix_action_label_tr": fix_label_tr,
        "fix_action_kind": fix_kind,
        # 3 strictly separated capability booleans (ONARIM Section 6)
        "connected": pills["connected"],
        "can_publish": pills["can_publish"],
        "can_auto_publish": pills["can_auto_publish"],
        # Legacy aliases kept for backwards UI compatibility
        "is_connected": pills["connected"],
        "can_publish_directly": pills["can_publish"],
        "supported_privacy_options": supported_privacy,
        "default_privacy": default_privacy,
        "login_methods": login_methods,
        "default_login_method": default_login_method,
        "official_docs_url": docs_url,
        "manual_export_available": True,
        "direct_note_tr": direct_note,
    }


class DevOAuthConfigWizardRequest(BaseModel):
    # Modern per-platform shape (ONARIM P0)
    platform: str | None = Field(default=None, pattern=r"^(youtube|instagram|tiktok)$")
    client_id: str | None = Field(default=None, max_length=240)
    client_secret: str | None = Field(default=None, max_length=240)
    redirect_uri: str | None = Field(default=None, max_length=400)
    clear_platform: bool = False
    # Legacy flat shape (preserved for full backward compatibility)
    youtube_client_id: str | None = Field(default=None, max_length=240)
    youtube_client_secret: str | None = Field(default=None, max_length=240)
    youtube_redirect_uri: str | None = Field(default=None, max_length=400)
    instagram_app_id: str | None = Field(default=None, max_length=240)
    instagram_app_secret: str | None = Field(default=None, max_length=240)
    instagram_redirect_uri: str | None = Field(default=None, max_length=400)
    instagram_login_method: str | None = Field(default=None, pattern=r"^(instagram_login|facebook_login)$")
    tiktok_client_key: str | None = Field(default=None, max_length=240)
    tiktok_client_secret: str | None = Field(default=None, max_length=240)
    tiktok_redirect_uri: str | None = Field(default=None, max_length=400)


class AccountPermissionsPatchRequest(BaseModel):
    auto_publish_allowed: bool | None = None
    channel_id: str | None = Field(default=None, max_length=80)
    audit_status: str | None = Field(default=None, pattern=r"^(unaudited|audited|standard_oauth|export_only)$")


@router.get("/accounts/setup-diagnostics")
def get_accounts_setup_diagnostics(
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    """Return secret-free OAuth setup status, precedence, and Redirect URI mismatch diagnostics."""
    settings = get_settings()
    dev_cfg = _read_dev_oauth_config(settings)
    return _build_platform_setup_diagnostics(settings, dev_cfg)


@router.post("/accounts/config-wizard")
def save_dev_oauth_config_wizard(
    body: DevOAuthConfigWizardRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Save optional personal developer OAuth client configuration encrypted in Windows DPAPI SecretVault (never leaks secrets)."""
    from vf_core.security import SecretVault

    settings = get_settings()
    vault = SecretVault(settings.resolved_secrets_dir)
    updated: list[str] = []

    if body.platform and body.clear_platform:
        key_map = {
            "youtube": ["oauth.dev.youtube_client_id", "oauth.dev.youtube_client_secret", "oauth.dev.youtube_redirect_uri"],
            "instagram": ["oauth.dev.instagram_app_id", "oauth.dev.instagram_app_secret", "oauth.dev.instagram_redirect_uri"],
            "tiktok": ["oauth.dev.tiktok_client_key", "oauth.dev.tiktok_client_secret", "oauth.dev.tiktok_redirect_uri"],
        }
        for k in key_map[body.platform]:
            vault.delete_secret(k)
            updated.append(f"cleared:{k}")

    pairs: list[tuple[str, str | None]] = [
        ("oauth.dev.youtube_client_id", body.youtube_client_id),
        ("oauth.dev.youtube_client_secret", body.youtube_client_secret),
        ("oauth.dev.youtube_redirect_uri", body.youtube_redirect_uri),
        ("oauth.dev.instagram_app_id", body.instagram_app_id),
        ("oauth.dev.instagram_app_secret", body.instagram_app_secret),
        ("oauth.dev.instagram_redirect_uri", body.instagram_redirect_uri),
        ("oauth.dev.instagram_login_method", body.instagram_login_method),
        ("oauth.dev.tiktok_client_key", body.tiktok_client_key),
        ("oauth.dev.tiktok_client_secret", body.tiktok_client_secret),
        ("oauth.dev.tiktok_redirect_uri", body.tiktok_redirect_uri),
    ]

    if body.platform == "youtube":
        pairs.extend(
            [
                ("oauth.dev.youtube_client_id", body.client_id),
                ("oauth.dev.youtube_client_secret", body.client_secret),
                ("oauth.dev.youtube_redirect_uri", body.redirect_uri),
            ]
        )
    elif body.platform == "instagram":
        pairs.extend(
            [
                ("oauth.dev.instagram_app_id", body.client_id),
                ("oauth.dev.instagram_app_secret", body.client_secret),
                ("oauth.dev.instagram_redirect_uri", body.redirect_uri),
            ]
        )
    elif body.platform == "tiktok":
        pairs.extend(
            [
                ("oauth.dev.tiktok_client_key", body.client_id),
                ("oauth.dev.tiktok_client_secret", body.client_secret),
                ("oauth.dev.tiktok_redirect_uri", body.redirect_uri),
            ]
        )

    for key, val in pairs:
        if val is not None and val.strip():
            vault.set_secret(key, val.strip())
            updated.append(key)

    record_audit(
        db,
        action="account.dev_config_wizard",
        entity_type="platform_account",
        entity_id=body.platform or "dev_oauth_config",
        actor=actor,
        detail={"updated_keys": updated, "storage": "windows_dpapi_vault"},
    )
    db.commit()
    dev_cfg = _read_dev_oauth_config(settings)
    return {
        "ok": True,
        "updated_keys": updated,
        "storage": "windows_dpapi_vault",
        "diagnostics": _build_platform_setup_diagnostics(settings, dev_cfg),
    }


@router.get("/accounts")
def list_accounts(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    ob = _outbox()
    settings = get_settings()
    dev_cfg = _read_dev_oauth_config(settings)
    rows = db.execute(select(PlatformAccount).order_by(PlatformAccount.platform.asc())).scalars().all()
    now = datetime.now(UTC)
    pending_rows = (
        db.execute(
            select(OAuthPendingState).where(
                OAuthPendingState.used_at.is_(None),
                OAuthPendingState.expires_at > now,
            )
        )
        .scalars()
        .all()
    )
    pending_platforms = {p.platform for p in pending_rows}

    platform_caps: dict[str, Any] = {}
    for p in (Platform.YOUTUBE, Platform.INSTAGRAM, Platform.TIKTOK):
        cap_obj = ob.get_adapter(p).capabilities()
        cap_d = asdict(cap_obj) if hasattr(cap_obj, "__dataclass_fields__") else dict(cap_obj)
        platform_caps[p.value] = _build_platform_connection_card(
            p.value,
            cap_d,
            dev_cfg,
            list(rows),
            has_pending_auth=(p.value in pending_platforms),
        )
    account_items = []
    for a in rows:
        pills = _account_capabilities_pills(a)
        account_items.append(
            {
                "id": a.id,
                "channel_id": a.channel_id,
                "platform": a.platform,
                "external_account_id": a.external_account_id,
                "display_name": a.display_name,
                "login_method": (
                    "instagram_login"
                    if a.platform == "instagram" and (not a.login_method or a.login_method == "oauth2_pkce")
                    else a.login_method
                ),
                "scopes": a.scopes,
                "capabilities": a.capabilities,
                "has_token": bool(a.token_secret_ref),
                "token_expires_at": a.token_expires_at.isoformat() if a.token_expires_at else None,
                "audit_status": a.audit_status,
                "connection_status": "token_expired" if pills["token_expired"] else a.connection_status,
                "auto_publish_allowed": a.auto_publish_allowed,
                "connected": pills["connected"],
                "can_publish": pills["can_publish"],
                "can_auto_publish": pills["can_auto_publish"],
                "last_verified_at": a.last_verified_at.isoformat() if a.last_verified_at else None,
            }
        )
    return {
        "data": account_items,
        "platform_capabilities": platform_caps,
        "platform_statuses": platform_caps,
        "setup_diagnostics": _build_platform_setup_diagnostics(settings, dev_cfg),
    }


_OAUTH_STATE_TTL_SEC = 600


def _purge_expired_oauth_states_db(db: Session, settings: Any) -> int:
    """Clean expired OAuthPendingState rows and their DPAPI PKCE verifiers."""
    from vf_core.security import SecretVault

    now = datetime.now(UTC)
    expired = (
        db.execute(
            select(OAuthPendingState).where(OAuthPendingState.expires_at <= now)
        )
        .scalars()
        .all()
    )
    if not expired:
        return 0
    vault = SecretVault(settings.resolved_secrets_dir)
    for row in expired:
        if row.verifier_secret_ref:
            try:
                vault.delete_secret(row.verifier_secret_ref)
            except Exception:
                pass
        db.delete(row)
    return len(expired)


@router.post("/accounts/{platform}/connect")
def connect_account(
    platform: str,
    body: AccountConnectRequest,
    request: Request,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.security import SecretVault

    if platform not in ("youtube", "instagram", "tiktok"):
        raise APIException(400, "UNSUPPORTED_PLATFORM", f"Desteklenmeyen platform: {platform}")
    settings = get_settings()
    dev_cfg = _read_dev_oauth_config(settings)
    eff_login_method = (body.login_method or "").strip().lower() or None

    # Strict platform isolation: never apply Instagram login_method to YouTube/TikTok!
    if platform == "instagram":
        if not eff_login_method or eff_login_method == "oauth2_pkce":
            eff_login_method = dev_cfg["instagram_login_method"]
    elif platform == "youtube":
        eff_login_method = "oauth2_pkce"
    elif platform == "tiktok":
        if not eff_login_method or eff_login_method not in ("oauth2_pkce", "export_center"):
            eff_login_method = "oauth2_pkce"

    resolved_redirect = dev_cfg[f"{platform}_redirect_uri"]
    adapter = _outbox().get_adapter(platform)
    try:
        res = adapter.connect(login_method=eff_login_method, redirect_uri=resolved_redirect)
        payload = asdict(res) if hasattr(res, "__dataclass_fields__") else dict(res)
        state_val = payload.get("state")
        verifier_val = payload.pop("code_verifier", None)
        if state_val:
            _purge_expired_oauth_states_db(db, settings)
            verifier_ref: str | None = None
            if verifier_val:
                verifier_ref = f"oauth.pkce.{state_val}"
                SecretVault(settings.resolved_secrets_dir).set_secret(verifier_ref, str(verifier_val))
            session_cookie = (request.cookies.get("vf_session") or "").strip()[:120] or None
            db.add(
                OAuthPendingState(
                    state=str(state_val),
                    platform=platform,
                    login_method=eff_login_method or "oauth2_pkce",
                    session_id=session_cookie,
                    verifier_secret_ref=verifier_ref,
                    redirect_uri=resolved_redirect,
                    expires_at=datetime.now(UTC) + timedelta(seconds=_OAUTH_STATE_TTL_SEC),
                )
            )
    except PublisherError as exc:
        cap_obj = adapter.capabilities()
        cap_d = asdict(cap_obj) if hasattr(cap_obj, "__dataclass_fields__") else dict(cap_obj)
        card = _build_platform_connection_card(platform, cap_d, dev_cfg, [])
        payload = {
            "platform": platform,
            "status": card["state"],
            "status_label_tr": card["status_label_tr"],
            "authorization_url": None,
            "authorize_url": None,
            "login_method": eff_login_method,
            "message": str(exc),
            "fix_action_label_tr": card["fix_action_label_tr"],
            "fix_action_kind": card["fix_action_kind"],
            "manual_export_available": True,
        }
    record_audit(
        db,
        action="account.connect_init",
        entity_type="platform_account",
        entity_id=platform,
        actor=actor,
        detail={"status": payload.get("status", "initiated"), "login_method": eff_login_method},
    )
    db.commit()
    return payload


@router.get("/accounts/{platform}/callback")
def oauth_callback(
    platform: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    format: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    from vf_core.security import SecretVault

    if platform not in ("youtube", "instagram", "tiktok"):
        raise APIException(400, "UNSUPPORTED_PLATFORM", f"Desteklenmeyen platform: {platform}")
    if error:
        desc_msg = f" ({error_description})" if error_description else ""
        raise APIException(400, "OAUTH_DENIED", f"Platform yetkilendirme reddedildi: {error}{desc_msg}")
    if not code or not state:
        raise APIException(400, "OAUTH_PARAMS_MISSING", "code ve state parametreleri zorunludur.")

    settings = get_settings()
    pending = db.get(OAuthPendingState, state)
    if pending is None:
        raise APIException(400, "OAUTH_STATE_INVALID", "Geçersiz veya bulunamayan OAuth state değeri.")
    if pending.platform != platform:
        raise APIException(400, "OAUTH_STATE_PLATFORM_MISMATCH", "OAuth state başka bir platform için oluşturulmuş.")
    if pending.used_at is not None:
        raise APIException(400, "OAUTH_STATE_REPLAY", "Bu OAuth state daha önce kullanıldı (tekrar kullanım engellendi).")

    now = datetime.now(UTC)
    exp = pending.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    if exp <= now:
        raise APIException(400, "OAUTH_STATE_EXPIRED", "OAuth yetkilendirme oturumunun süresi dolmuş; bağlantıyı yeniden başlatın.")

    # Session binding check when browser sends a different local session cookie
    req_cookie = (request.cookies.get("vf_session") or "").strip()[:120]
    if pending.session_id and req_cookie and pending.session_id != req_cookie:
        raise APIException(400, "OAUTH_SESSION_MISMATCH", "OAuth callback farklı bir yerel oturumdan geldi.")

    vault = SecretVault(settings.resolved_secrets_dir)
    code_verifier: str | None = None
    if pending.verifier_secret_ref:
        code_verifier = vault.get_secret(pending.verifier_secret_ref)
        vault.delete_secret(pending.verifier_secret_ref)

    # Mark single-use state consumed immediately BEFORE outbound token exchange
    pending.used_at = now
    db.commit()

    adapter = _outbox().get_adapter(platform)
    try:
        res = adapter.connect(
            auth_code=code,
            state=state,
            expected_state=state,
            code_verifier=code_verifier,
            redirect_uri=pending.redirect_uri,
            login_method=pending.login_method or "oauth2_pkce",
        )
        out = asdict(res) if hasattr(res, "__dataclass_fields__") else dict(res)
        out.pop("code_verifier", None)
    except PublisherError as exc:
        raise APIException(400, "OAUTH_CALLBACK_FAILED", str(exc)) from exc

    # Persist real connected PlatformAccount record in DB!
    ext_id = str(out.get("external_account_id") or "")
    if ext_id and out.get("status") == "connected":
        existing = (
            db.execute(
                select(PlatformAccount).where(
                    PlatformAccount.platform == platform,
                    PlatformAccount.external_account_id == ext_id,
                )
            )
            .scalars()
            .first()
        )
        if existing is None:
            existing = PlatformAccount(
                platform=platform,
                external_account_id=ext_id,
                display_name=str(out.get("display_name") or ext_id),
                login_method=str(out.get("login_method") or pending.login_method or "oauth2_pkce"),
                scopes=list(out.get("scopes") or []),
                capabilities=dict(out.get("capabilities") or {}),
                token_secret_ref=out.get("token_secret_ref"),
                token_expires_at=out.get("token_expires_at"),
                audit_status=str(out.get("audit_status") or ("unaudited" if platform == "tiktok" else "standard_oauth")),
                connection_status="connected",
                auto_publish_allowed=False,  # Always safe default!
                last_verified_at=now,
            )
            db.add(existing)
        else:
            existing.display_name = str(out.get("display_name") or existing.display_name)
            existing.login_method = str(out.get("login_method") or pending.login_method or existing.login_method)
            existing.scopes = list(out.get("scopes") or existing.scopes or [])
            existing.capabilities = dict(out.get("capabilities") or existing.capabilities or {})
            existing.token_secret_ref = out.get("token_secret_ref") or existing.token_secret_ref
            existing.token_expires_at = out.get("token_expires_at")
            existing.connection_status = "connected"
            existing.last_verified_at = now
        db.flush()
        record_audit(
            db,
            action="account.oauth_connected",
            entity_type="platform_account",
            entity_id=existing.id,
            actor="oauth_callback",
            new_state="connected",
            detail={"platform": platform, "login_method": existing.login_method, "scopes_count": len(existing.scopes or [])},
        )
        db.commit()
        pills = _account_capabilities_pills(existing)
        out["account_id"] = existing.id
        out["connected"] = pills["connected"]
        out["can_publish"] = pills["can_publish"]
        out["can_auto_publish"] = pills["can_auto_publish"]

    accept = (request.headers.get("accept") or "").lower()
    if format != "json" and "text/html" in accept and "application/json" not in accept:
        safe_name = html.escape(str(out.get("display_name") or platform))
        safe_plat = html.escape(platform.upper())
        page = f"""<!doctype html><html lang="tr"><head><meta charset="utf-8"><title>Hesap Bağlandı · Viral Factory AI Studio</title>
<style>body{{margin:0;background:#090b10;color:#f3f5f8;font-family:'Segoe UI',system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh}}
.card{{background:#121621;border:1px solid rgba(255,255,255,.12);border-radius:18px;padding:28px 32px;max-width:440px;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,.55)}}
.badge{{display:inline-block;padding:5px 12px;border-radius:999px;background:rgba(48,209,88,.18);color:#30d158;font-weight:600;font-size:13px;margin-bottom:14px}}
a.btn{{display:inline-block;margin-top:18px;padding:10px 20px;border-radius:10px;background:#0a84ff;color:#fff;text-decoration:none;font-weight:600}}</style></head>
<body><div class="card"><div class="badge">{safe_plat} · BAĞLANDI</div><h2>{safe_name}</h2>
<p style="color:#a0a8b8;font-size:14px">Resmî OAuth yetkilendirmesi tamamlandı ve belirteçler Windows DPAPI kasasına şifreli kaydedildi.</p>
<a class="btn" href="/#/hesaplar">Stüdyoya Dön</a></div>
<script>try{{if(window.opener){{window.opener.postMessage({{type:'vf_oauth_connected',platform:'{platform}'}},'*');}}}}catch(e){{}}</script></body></html>"""
        return HTMLResponse(content=page, status_code=200)
    return out


@router.post("/accounts/{account_id}/test")
def test_account(account_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from vf_core.security import SecretVault

    acc = db.get(PlatformAccount, account_id)
    if acc is None:
        raise APIException(404, "ACCOUNT_NOT_FOUND", "Hesap bulunamadı")
    adapter = _outbox().get_adapter(acc.platform)
    caps = adapter.capabilities()
    vault = SecretVault(get_settings().resolved_secrets_dir)
    token_present_in_vault = bool(acc.token_secret_ref and vault.get_secret(acc.token_secret_ref))
    pills = _account_capabilities_pills(acc)
    healthy = bool(pills["connected"] and token_present_in_vault)
    if healthy:
        acc.last_verified_at = datetime.now(UTC)
        record_audit(db, action="account.test", entity_type="platform_account", entity_id=acc.id, actor=actor, detail={"healthy": True})
        db.commit()
    return {
        "account_id": acc.id,
        "platform": acc.platform,
        "display_name": acc.display_name,
        "healthy": healthy,
        "connection_status": "token_expired" if pills["token_expired"] else acc.connection_status,
        "audit_status": acc.audit_status,
        "has_token": token_present_in_vault,
        "token_expires_at": acc.token_expires_at.isoformat() if acc.token_expires_at else None,
        "connected": pills["connected"] and token_present_in_vault,
        "can_publish": pills["can_publish"] and token_present_in_vault,
        "can_auto_publish": pills["can_auto_publish"] and token_present_in_vault,
        "scopes": acc.scopes or [],
        "last_verified_at": acc.last_verified_at.isoformat() if acc.last_verified_at else None,
        "capabilities": asdict(caps) if hasattr(caps, "__dataclass_fields__") else caps,
    }


@router.post("/accounts/{account_id}/refresh")
def refresh_account_token(
    account_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    acc = db.get(PlatformAccount, account_id)
    if acc is None:
        raise APIException(404, "ACCOUNT_NOT_FOUND", "Hesap bulunamadı")
    adapter = _outbox().get_adapter(acc.platform)
    try:
        res = adapter.refresh(acc)
    except PublisherError as exc:
        raise APIException(400, "TOKEN_REFRESH_FAILED", str(exc)) from exc
    acc.token_expires_at = res.token_expires_at
    if res.scopes:
        acc.scopes = list(res.scopes)
    acc.connection_status = "connected"
    acc.last_verified_at = datetime.now(UTC)
    record_audit(db, action="account.refresh", entity_type="platform_account", entity_id=acc.id, actor=actor)
    db.commit()
    pills = _account_capabilities_pills(acc)
    return {
        "ok": True,
        "account_id": acc.id,
        "token_expires_at": acc.token_expires_at.isoformat() if acc.token_expires_at else None,
        **pills,
    }


@router.patch("/accounts/{account_id}/permissions")
def update_account_permissions(
    account_id: str,
    body: AccountPermissionsPatchRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    acc = db.get(PlatformAccount, account_id)
    if acc is None:
        raise APIException(404, "ACCOUNT_NOT_FOUND", "Hesap bulunamadı")
    if body.auto_publish_allowed is not None:
        if acc.platform == "tiktok" and body.auto_publish_allowed:
            raise APIException(
                409,
                "TIKTOK_AUTO_PUBLISH_FORBIDDEN",
                "TikTok gözetimsiz otomatik yayın politika gereği kapalıdır; her gönderide kullanıcı onayı veya Manuel Export Merkezi gerekir.",
            )
        acc.auto_publish_allowed = bool(body.auto_publish_allowed)
    if body.channel_id is not None:
        acc.channel_id = body.channel_id.strip() or None
    if body.audit_status is not None:
        acc.audit_status = body.audit_status
    record_audit(
        db,
        action="account.permissions_update",
        entity_type="platform_account",
        entity_id=acc.id,
        actor=actor,
        detail={"auto_publish_allowed": acc.auto_publish_allowed, "audit_status": acc.audit_status},
    )
    db.commit()
    pills = _account_capabilities_pills(acc)
    return {"ok": True, "account_id": acc.id, "auto_publish_allowed": acc.auto_publish_allowed, **pills}


@router.post("/accounts/{account_id}/disconnect")
def disconnect_account(account_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    acc = db.get(PlatformAccount, account_id)
    if acc is None:
        raise APIException(404, "ACCOUNT_NOT_FOUND", "Hesap bulunamadı")
    adapter = _outbox().get_adapter(acc.platform)
    res = adapter.disconnect(acc)
    acc.connection_status = "disconnected"
    acc.token_secret_ref = None
    acc.token_expires_at = None
    acc.auto_publish_allowed = False
    record_audit(db, action="account.disconnect", entity_type="platform_account", entity_id=account_id, actor=actor)
    db.commit()
    return asdict(res) if hasattr(res, "__dataclass_fields__") else {"disconnected": True, "id": account_id}


# --- Publish Intents & Outbox ---


@router.get("/publish-intents")
def list_publish_intents(
    platform: str | None = None,
    status: str | None = None,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(PublishIntent)
    if platform:
        stmt = stmt.where(PublishIntent.platform == platform)
    if status:
        stmt = stmt.where(PublishIntent.status == status)
    rows = db.execute(stmt.order_by(desc(PublishIntent.created_at)).limit(100)).scalars().all()
    return {
        "data": [
            {
                "id": p.id,
                "production_id": p.production_id,
                "artifact_id": p.artifact_id,
                "artifact_sha256": p.artifact_sha256,
                "platform": p.platform,
                "account_id": p.account_id,
                "intended_slot": p.intended_slot,
                "idempotency_key": p.idempotency_key,
                "mode": p.mode,
                "status": p.status,
                "title": p.title,
                "description": p.description,
                "tags": p.tags_json,
                "privacy_status": p.privacy_status,
                "ai_disclosure": p.ai_disclosure,
                "sponsor_disclosure": p.sponsor_disclosure,
                "user_consent_confirmed": p.user_consent_confirmed,
                "scheduled_for": p.scheduled_for.isoformat() if p.scheduled_for else None,
                "export_dir": p.export_dir,
                "error_message": p.error_message,
                "created_at": p.created_at.isoformat(),
            }
            for p in rows
        ]
    }


@router.post("/publish-intents", status_code=201)
def create_publish_intent(
    body: PublishIntentCreate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    prod = db.get(Production, body.production_id)
    if prod is None or not prod.master_artifact_id:
        raise APIException(400, "MASTER_VIDEO_REQUIRED", "Yayın niyeti oluşturmak için önce üretilmiş bir master MP4 gereklidir.")
    art = db.get(Artifact, prod.master_artifact_id)
    if art is None:
        raise APIException(404, "ARTIFACT_NOT_FOUND", "Master MP4 artifact kaydı bulunamadı.")

    ob = _outbox()
    intent, created = ob.reserve_publish_intent(
        db=db,
        production_id=prod.id,
        artifact_id=art.id,
        platform=body.platform,
        account_id=body.account_id,
        intended_slot=body.intended_slot,
        title=body.title,
        description=body.description,
        tags=body.tags,
        privacy_status=body.privacy_status,
        ai_disclosure=body.ai_disclosure,
        sponsor_disclosure=body.sponsor_disclosure,
        user_consent_confirmed=body.user_consent_confirmed,
        scheduled_for=body.scheduled_for,
        actor=actor,
    )
    db.commit()
    return {
        "id": intent.id,
        "idempotency_key": intent.idempotency_key,
        "status": intent.status,
        "created": created,
        "export_dir": intent.export_dir,
    }


@router.post("/publish-intents/{intent_id}/execute")
def execute_publish_intent(
    intent_id: str,
    body: PublishExecuteRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    intent = db.get(PublishIntent, intent_id)
    if intent is None:
        raise APIException(404, "PUBLISH_INTENT_NOT_FOUND", "Yayın kaydı bulunamadı")
    if not body.dry_run and intent.platform != "tiktok":
        if not body.confirm_live_upload:
            raise APIException(
                400,
                "LIVE_UPLOAD_CONFIRMATION_REQUIRED",
                "Gerçek dış platform yüklemesi için confirm_live_upload=true onayı gereklidir.",
            )
        # Point-1 API Ingress Fail-Closed Publish Authorization Gate
        try:
            check_publish_authorization(db, stage="api_ingress", dry_run=False)
        except PublishPolicyError as exc:
            raise APIException(423, exc.code.upper(), str(exc), exc.detail) from exc
    ob = _outbox()
    res = ob.execute_publish(
        db=db,
        intent_id=intent.id,
        dry_run=body.dry_run,
        actor=actor,
    )
    if not body.dry_run:
        db.commit()
    return {
        "intent_id": res.intent_id,
        "platform": res.platform.value,
        "status": res.status.value,
        "outcome": res.outcome,
        "dry_run": res.dry_run,
        "attempts": res.attempts,
        "remote_id": res.remote_id,
        "permalink": res.permalink,
        "export_dir": res.export_dir,
        "verified_via_api": res.verified_via_api,
        "blocked_reasons": res.blocked_reasons,
        "detail": res.detail,
    }


@router.post("/publish-intents/{intent_id}/mark-user-published")
def mark_user_published(
    intent_id: str,
    body: MarkUserPublishedRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Used by TikTok Export & Approval Center when the user manually uploads via TikTok."""
    intent = db.get(PublishIntent, intent_id)
    if intent is None:
        raise APIException(404, "PUBLISH_INTENT_NOT_FOUND", "Yayın kaydı bulunamadı")
    transition_publish_intent(
        db,
        intent,
        PublishStatus.USER_REPORTED_PUBLISHED,
        actor=actor,
        reason=body.notes or "manual_tiktok_publish",
    )
    post = PlatformPost(
        publish_intent_id=intent.id,
        production_id=intent.production_id,
        platform=intent.platform,
        account_id=intent.account_id,
        remote_video_id=body.remote_video_id,
        permalink=body.permalink,
        remote_status="USER_REPORTED_PUBLISHED",
        privacy_status=intent.privacy_status,
        verified_via_api=False,
        published_at=datetime.now(UTC),
    )
    db.add(post)
    db.commit()
    return {"id": intent.id, "status": intent.status, "verified_via_api": False, "platform_post_id": post.id}


@router.post("/publish-intents/{intent_id}/cancel")
def cancel_publish_intent(intent_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    intent = db.get(PublishIntent, intent_id)
    if intent is None:
        raise APIException(404, "PUBLISH_INTENT_NOT_FOUND", "Yayın kaydı bulunamadı")
    if intent.status in (
        PublishStatus.PUBLISHED.value,
        PublishStatus.UPLOADING.value,
        PublishStatus.UNKNOWN_REMOTE_STATE.value,
    ):
        raise APIException(
            409,
            "CANNOT_RETRACT_IN_FLIGHT",
            "Yola çıkmış, yayınlanmış veya uzak durumu belirsiz istek yerel iptalle geri alınmış gösterilemez; önce uzlaştırma (reconcile) veya hedef platform işlemi gerekir.",
        )
    intent.status = PublishStatus.DRAFT.value
    intent.scheduled_for = None
    record_audit(db, action="publish_intent.cancel", entity_type="publish_intent", entity_id=intent.id, actor=actor)
    db.commit()
    return {"id": intent.id, "status": intent.status}


# --- Analytics, Experiments & Strategy Rollback ---


@router.get("/analytics")
def get_analytics(
    platform: str | None = None,
    channel_id: str | None = None,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(MetricSnapshot)
    if platform:
        stmt = stmt.where(MetricSnapshot.platform == platform)
    if channel_id:
        prod_ids = [
            row[0]
            for row in db.execute(select(Production.id).where(Production.channel_id == channel_id)).all()
        ]
        if prod_ids:
            stmt = stmt.where(MetricSnapshot.production_id.in_(prod_ids))
        else:
            stmt = stmt.where(MetricSnapshot.id == "__none__")

    snaps = db.execute(stmt.order_by(desc(MetricSnapshot.collected_at)).limit(200)).scalars().all()
    posts_count = len(db.execute(select(PlatformPost.id)).all())

    # Aggregate ONLY available (non-None) metrics; never coerce missing to 0
    views_vals = [s.metric_value for s in snaps if s.metric_name == "views" and s.metric_value is not None]
    avd_vals = [
        s.metric_value
        for s in snaps
        if s.metric_name in ("average_view_duration_sec", "avg_watch_time_sec") and s.metric_value is not None
    ]
    platforms_present = sorted({s.platform for s in snaps}) or ["youtube", "instagram", "tiktok"]
    warnings = get_cross_platform_warnings(platforms_present)

    return {
        "total_snapshots": len(snaps),
        "posts_count": posts_count,
        "summary": {
            "views": sum(views_vals) if views_vals else None,
            "avg_view_duration_sec": round(sum(avd_vals) / len(avd_vals), 2) if avd_vals else None,
        },
        "cross_platform_warning": warnings[0] if warnings else "Platform metrik tanımları farklıdır; doğrudan toplanmamalıdır.",
        "metric_definitions": PLATFORM_METRIC_DEFINITIONS,
        "snapshots": [
            {
                "id": s.id,
                "platform": s.platform,
                "remote_video_id": s.remote_video_id,
                "metric_name": s.metric_name,
                "metric_value": s.metric_value,
                "unit": s.unit,
                "source": s.source,
                "period": s.period,
                "availability_status": s.availability_status,
                "collected_at": s.collected_at.isoformat(),
            }
            for s in snaps
        ],
    }


@router.post("/analytics/collect")
def collect_analytics(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    collector = AnalyticsCollector(outbox=_outbox())
    summary = collector.collect_due_snapshots(db=db, actor=actor)
    db.commit()
    return asdict(summary)


@router.get("/analytics/export")
def export_analytics(
    fmt: str = Query("json", pattern=r"^(json|csv)$"),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    rows = db.execute(select(MetricSnapshot).order_by(desc(MetricSnapshot.collected_at)).limit(1000)).scalars().all()
    records = [
        {
            "id": r.id,
            "platform": r.platform,
            "remote_video_id": r.remote_video_id,
            "metric_name": r.metric_name,
            "metric_value": r.metric_value,
            "unit": r.unit,
            "source": r.source,
            "period": r.period,
            "availability_status": r.availability_status,
            "collected_at": r.collected_at.isoformat(),
        }
        for r in rows
    ]
    if fmt == "json":
        return {"data": records, "note": "NULL değerler erişilemeyen (N/A) metrikleri gösterir; sıfır izlenme değildir."}
    buf = io.StringIO()
    fieldnames = [
        "id",
        "platform",
        "remote_video_id",
        "metric_name",
        "metric_value",
        "unit",
        "source",
        "period",
        "availability_status",
        "collected_at",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for rec in records:
        writer.writerow({k: ("N/A" if rec[k] is None else rec[k]) for k in fieldnames})
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=viralfactory_analytics.csv"},
    )


@router.get("/experiments")
def list_experiments(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    exps = db.execute(select(Experiment).order_by(desc(Experiment.created_at))).scalars().all()
    strats = db.execute(select(StrategyVersion).order_by(desc(StrategyVersion.version_number))).scalars().all()
    return {
        "experiments": [
            {
                "id": e.id,
                "channel_id": e.channel_id,
                "name": e.name,
                "hypothesis": e.hypothesis,
                "variable_name": e.variable_name,
                "control_value": e.control_value,
                "variant_value": e.variant_value,
                "target_metric": e.target_metric,
                "min_sample_size": e.min_sample_size,
                "current_sample_size": e.current_sample_size,
                "status": e.status,
                "result_summary": e.result_summary_json,
                "created_at": e.created_at.isoformat(),
            }
            for e in exps
        ],
        "strategies": [
            {
                "id": s.id,
                "channel_id": s.channel_id,
                "version_number": s.version_number,
                "parent_version_id": s.parent_version_id,
                "status": s.status,
                "config": s.config_json,
                "evidence_summary": s.evidence_summary,
                "approved_by": s.approved_by,
                "created_at": s.created_at.isoformat(),
            }
            for s in strats
        ],
    }


@router.post("/experiments", status_code=201)
def create_experiment_endpoint(
    body: ExperimentCreate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    exp = Experiment(**body.model_dump(), status="active")
    db.add(exp)
    record_audit(db, action="experiment.create", entity_type="experiment", entity_id=exp.id, actor=actor)
    db.commit()
    return {"id": exp.id, "name": exp.name, "status": exp.status}


@router.post("/experiments/evaluate")
def evaluate_learning(
    channel_id: str | None = None,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not channel_id:
        ch = db.execute(select(ChannelProfile).where(ChannelProfile.deleted_at.is_(None)).limit(1)).scalar_one_or_none()
        if ch is None:
            return {"summary": "Aktif kanal bulunamadı.", "cohorts_analyzed": 0, "reports": []}
        channel_id = ch.id
    res = summarize_channel_learning(db=db, channel_id=channel_id)
    res["summary"] = f"{res['cohorts_analyzed']} kohort incelendi (Aktif strateji: v{res['active_strategy_version']})."
    db.commit()
    return res


@router.post("/strategies/{strategy_id}/rollback")
def rollback_strategy(
    strategy_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = db.get(StrategyVersion, strategy_id)
    if target is None:
        raise APIException(404, "STRATEGY_NOT_FOUND", "Strateji sürümü bulunamadı")
    try:
        restored = rollback_strategy_version(
            db=db,
            channel_id=target.channel_id,
            target_version_id=target.id,
            actor=actor,
        )
    except (ValueError, StrategyPolicyError) as exc:
        raise APIException(400, "ROLLBACK_FAILED", str(exc)) from exc
    db.commit()
    return {
        "id": restored.id,
        "version_number": restored.version_number,
        "status": restored.status,
        "config": restored.config_json,
    }
