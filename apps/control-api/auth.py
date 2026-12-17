"""Local-first authentication, canonical HMAC orchestrator verification, and consistent API errors."""

from __future__ import annotations

import hmac
import time
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, Request, Response
from fastapi.responses import JSONResponse

from vf_core.config import get_settings
from vf_core.security import generate_token, verify_bearer_token, verify_hmac_request

# TTL-tracked replay-nonce cache (max 10,000 nonces, purged by expiration timestamp)
_SEEN_NONCES: dict[str, float] = {}
_MAX_NONCES = 10_000
_HMAC_MAX_SKEW = 300

# Independent server-side loopback sessions (never reuse VF_LOCAL_API_TOKEN as cookie!)
# Maps opaque session_id -> (csrf_token, expires_at)
_ACTIVE_SESSIONS: dict[str, tuple[str, float]] = {}
_SESSION_TTL_SEC = 12 * 3600
_MAX_SESSIONS = 64


def _purge_expired_nonces(now: float) -> None:
    expired = [k for k, exp in _SEEN_NONCES.items() if exp <= now]
    for k in expired:
        _SEEN_NONCES.pop(k, None)
    if len(_SEEN_NONCES) >= _MAX_NONCES:
        # Evict earliest expiring entries
        for k, _ in sorted(_SEEN_NONCES.items(), key=lambda kv: kv[1])[: len(_SEEN_NONCES) - _MAX_NONCES + 512]:
            _SEEN_NONCES.pop(k, None)


def _purge_expired_sessions(now: float) -> None:
    expired = [k for k, (_, exp) in _ACTIVE_SESSIONS.items() if exp <= now]
    for k in expired:
        _ACTIVE_SESSIONS.pop(k, None)
    if len(_ACTIVE_SESSIONS) >= _MAX_SESSIONS:
        oldest = min(_ACTIVE_SESSIONS.items(), key=lambda kv: kv[1][1])[0]
        _ACTIVE_SESSIONS.pop(oldest, None)


class APIException(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: Any = None) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        super().__init__(message)


def error_response(request: Request, status_code: int, code: str, message: str, details: Any = None) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None)
    body: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        },
        "request_id": req_id,
    }
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status_code, content=body)


def _extract_header_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    x_token = request.headers.get("X-VF-Token")
    if x_token:
        return x_token.strip()
    return None


def _verify_session_cookie(request: Request) -> tuple[bool, str]:
    sess_id = (request.cookies.get("vf_session") or "").strip()
    if not sess_id:
        return False, ""
    now = time.time()
    _purge_expired_sessions(now)
    entry = _ACTIVE_SESSIONS.get(sess_id)
    if entry is None:
        return False, ""
    csrf_expected, exp = entry
    if exp <= now:
        _ACTIVE_SESSIONS.pop(sess_id, None)
        return False, ""
    return True, csrf_expected


async def require_auth(request: Request) -> str:
    """Authenticate Studio local token/session cookie or canonical HMAC-signed n8n orchestrator call."""
    settings = get_settings()

    # 1. Check canonical HMAC-SHA256 signature (n8n orchestrator / internal worker calls)
    sig = request.headers.get("X-VF-Signature")
    ts = request.headers.get("X-VF-Timestamp")
    nonce = (request.headers.get("X-VF-Nonce") or "").strip()
    if sig or ts:
        if not settings.worker_hmac_secret.strip():
            raise APIException(401, "SIGNING_DISABLED", "Orchestrator signing is not configured")
        if not sig or not ts:
            raise APIException(401, "INVALID_SIGNATURE", "Missing X-VF-Signature or X-VF-Timestamp")
        if not nonce or len(nonce) < 8:
            raise APIException(401, "NONCE_REQUIRED", "HMAC requests require a unique X-VF-Nonce header")
        now = time.time()
        _purge_expired_nonces(now)
        if nonce in _SEEN_NONCES:
            raise APIException(401, "REPLAY_DETECTED", "HMAC request nonce already used")
        body = await request.body()
        path_with_query = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if verify_hmac_request(
            settings.worker_hmac_secret,
            ts,
            sig,
            body,
            max_skew_seconds=_HMAC_MAX_SKEW,
            seen_nonces=_SEEN_NONCES,
            nonce=nonce,
            method=request.method,
            path=path_with_query,
            require_nonce=True,
        ):
            return "orchestrator_hmac"
        raise APIException(401, "INVALID_SIGNATURE", "HMAC signature verification failed")

    # 2. Check explicit Bearer / X-VF-Token header
    hdr_token = _extract_header_token(request)
    if hdr_token and verify_bearer_token(hdr_token, settings.local_api_token):
        return "local_studio_user"

    # 3. Check independent server-side HttpOnly session cookie + CSRF header on mutations
    ok_sess, expected_csrf = _verify_session_cookie(request)
    if ok_sess:
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            csrf_cookie = request.cookies.get("vf_csrf", "")
            csrf_header = request.headers.get("X-VF-CSRF", "")
            if (
                not csrf_cookie
                or not csrf_header
                or not hmac.compare_digest(csrf_cookie, expected_csrf)
                or not hmac.compare_digest(csrf_header, expected_csrf)
            ):
                raise APIException(403, "CSRF_FAILED", "Missing or invalid CSRF token")
        return "local_studio_user"

    raise APIException(401, "UNAUTHORIZED", "Valid local token, session, or HMAC signature required")


async def require_local_user(actor: str = Depends(require_auth)) -> str:
    """Restrict sensitive admin, kill-switch, and security endpoints strictly to local_studio_user."""
    if actor != "local_studio_user":
        raise APIException(
            403,
            "FORBIDDEN_FOR_ORCHESTRATOR",
            "Bu güvenlik/yönetim işlemi yalnızca yerel stüdyo kullanıcısı tarafından yapılabilir.",
        )
    return actor


def _is_loopback_origin(origin: str) -> bool:
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    return parsed.scheme == "http" and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


def issue_loopback_session(request: Request, response: Response) -> dict[str, Any]:
    """Issue independent opaque HttpOnly SameSite=Strict session cookie ONLY to genuine same-origin loopback clients."""
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise APIException(403, "LOOPBACK_ONLY", "Session bootstrap is restricted to local loopback")

    # Guard against DNS rebinding and cross-site session bootstrap (supports IPv6 bracketed [::1]:port)
    raw_host = (request.headers.get("Host") or "").strip()
    if raw_host:
        try:
            host_hdr = (urlparse(f"http://{raw_host}").hostname or "").lower()
        except ValueError:
            host_hdr = ""
        if host_hdr not in ("127.0.0.1", "localhost", "::1", "testserver"):
            raise APIException(403, "INVALID_HOST", "Loopback Host header required for session bootstrap")

    origin = request.headers.get("Origin")
    if origin and not _is_loopback_origin(origin):
        raise APIException(403, "INVALID_ORIGIN", "Cross-origin session bootstrap is forbidden")

    sec_fetch_site = (request.headers.get("Sec-Fetch-Site") or "").lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        raise APIException(403, "CROSS_SITE_BLOCKED", "Cross-site session bootstrap is forbidden")

    now = time.time()
    _purge_expired_sessions(now)
    session_id = generate_token(32)
    csrf = generate_token(24)
    _ACTIVE_SESSIONS[session_id] = (csrf, now + _SESSION_TTL_SEC)

    response.set_cookie(
        key="vf_session",
        value=session_id,
        httponly=True,
        samesite="strict",
        secure=False,  # Local loopback HTTP
        max_age=_SESSION_TTL_SEC,
        path="/",
    )
    response.set_cookie(
        key="vf_csrf",
        value=csrf,
        httponly=False,
        samesite="strict",
        secure=False,
        max_age=_SESSION_TTL_SEC,
        path="/",
    )
    return {"authenticated": True, "csrf_token": csrf, "actor": "local_studio_user"}


AuthActor = Depends(require_auth)
