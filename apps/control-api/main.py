"""Viral Factory AI Studio — Local-First FastAPI Control Plane."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from auth import APIException, error_response
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from routers import (
    content_factory,
    creator_studio_3,
    nextgen_v6,
    orchestrator,
    production,
    publishing,
    story_voice,
    studio_v4,
    system,
    universal_v7,
)

from services.automation.scheduler import AutomationSchedulerService
from services.production.queue_worker import get_queue_worker
from vf_core.config import get_settings
from vf_core.db import db_session, ensure_schema_columns, init_engine
from vf_core.security import SecurityError, redact_secrets, safe_resolve_under
from vf_core.seed import seed_database

logger = logging.getLogger("viralfactory.api")
MAX_REQUEST_BODY_BYTES = 20 * 1024 * 1024  # 20 MB guard for standard API calls
MAX_MEDIA_UPLOAD_BYTES = 520 * 1024 * 1024  # 520 MB guard for multipart video & voice uploads


async def _native_scheduler_loop() -> None:
    svc = AutomationSchedulerService()
    while True:
        try:
            with db_session() as db:
                svc.tick_due_rules(db)
        except Exception as exc:
            logger.debug("Native scheduler tick warning: %s", redact_secrets(str(exc)))
        await asyncio.sleep(30.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    eng = init_engine(settings.resolved_database_url)
    try:
        added_cols = ensure_schema_columns(eng)
        if added_cols:
            logger.info("Auto-migrated missing DB columns safely: %s", ", ".join(added_cols))
    except Exception as exc:
        logger.warning("Schema column auto-migration warning: %s", redact_secrets(str(exc)))
    try:
        with db_session() as db:
            seed_database(db)
    except Exception as exc:
        logger.warning("Startup seed skipped or failed: %s", redact_secrets(str(exc)))
    sched_task = asyncio.create_task(_native_scheduler_loop())
    queue_worker = get_queue_worker()
    queue_worker.start()
    tg_bot = None
    try:
        from services.telegram_bot.bot_service import get_telegram_bot
        tg_bot = get_telegram_bot()
        st = tg_bot.get_status()
        if st.get("enabled") and st.get("has_token") and st.get("allowed_chat_ids"):
            tg_bot.start_polling()
    except Exception as exc:
        logger.debug("Telegram bot auto-start skipped: %s", redact_secrets(str(exc)))
    try:
        yield
    finally:
        if tg_bot is not None:
            try:
                tg_bot.stop_polling()
            except Exception:
                pass
        queue_worker.stop()
        sched_task.cancel()


app = FastAPI(
    title="Viral Factory AI Studio 7.0",
    version="7.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

# Strict loopback CORS allowlist
_settings = get_settings()
_allowed_origins = [
    f"http://127.0.0.1:{_settings.api_port}",
    f"http://localhost:{_settings.api_port}",
    _settings.studio_origin,
]
if _settings.env == "development":
    _allowed_origins.extend(["http://127.0.0.1:5173", "http://localhost:5173"])

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(_allowed_origins)),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-VF-Token", "X-VF-CSRF", "X-VF-Signature", "X-VF-Timestamp", "X-VF-Nonce", "Idempotency-Key"],
)


@app.middleware("http")
async def security_and_request_id_middleware(request: Request, call_next):
    request.state.request_id = str(uuid.uuid4())
    # Defense-in-depth: reject any mutating API call carrying a forged non-loopback Origin header
    if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = (request.headers.get("Origin") or "").strip()
        if origin:
            from urllib.parse import urlparse
            parsed_o = urlparse(origin)
            if parsed_o.scheme != "http" or (parsed_o.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
                return error_response(request, 403, "INVALID_ORIGIN", "Yerel loopback dışı Origin reddedildi.")
    content_length = request.headers.get("content-length")
    is_media_upload = (
        request.url.path in ("/api/v1/media/upload", "/api/v1/voice/clones", "/api/v1/voice/profiles", "/api/v1/v4/reference-analyze")
        or request.url.path.startswith("/api/v1/factory/assets")
    )
    limit_bytes = MAX_MEDIA_UPLOAD_BYTES if is_media_upload else MAX_REQUEST_BODY_BYTES
    if content_length and content_length.isdigit() and int(content_length) > limit_bytes:
        return error_response(request, 413, "PAYLOAD_TOO_LARGE", f"İstek boyutu {limit_bytes // (1024*1024)} MB sınırını aşıyor.")
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
        "font-src 'self' data:; object-src 'none'; frame-ancestors 'self'; base-uri 'self'"
    )
    return response


@app.exception_handler(APIException)
async def api_exception_handler(request: Request, exc: APIException):
    return error_response(request, exc.status_code, exc.code, exc.message, exc.details)


@app.exception_handler(SecurityError)
async def security_exception_handler(request: Request, exc: SecurityError):
    return error_response(request, 403, "SECURITY_VIOLATION", str(exc))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    details = [
        {
            "type": err.get("type", "validation_error"),
            "loc": [v for v in err.get("loc", ()) if isinstance(v, int) or v in ("body", "query", "path", "cookie", "header")],
        }
        for err in exc.errors()
    ]
    return error_response(request, 422, "VALIDATION_ERROR", "Geçersiz istek verisi", details)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled API error [%s]: %s", getattr(request.state, "request_id", "-"), type(exc).__name__)
    return error_response(request, 500, "INTERNAL_ERROR", "Beklenmeyen bir sunucu hatası oluştu.")


app.include_router(system.router)
app.include_router(production.router)
app.include_router(publishing.router)
app.include_router(orchestrator.router)
app.include_router(story_voice.router)
app.include_router(creator_studio_3.router)
app.include_router(studio_v4.router)
app.include_router(content_factory.router)
app.include_router(nextgen_v6.router)
app.include_router(universal_v7.router)


# Serve built Studio SPA cleanly when dist/ exists
_studio_dist = Path(__file__).resolve().parent.parent / "studio" / "dist"
if _studio_dist.exists():
    assets_dir = _studio_dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="studio-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": "API endpoint bulunamadı"}})
        # Strictly reject path traversal, backslashes, or leading slashes before resolving under _studio_dist
        if full_path:
            if ".." in full_path or "\\" in full_path or full_path.startswith("/"):
                return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": "Dosya bulunamadı"}})
            try:
                candidate = safe_resolve_under(_studio_dist, full_path)
            except SecurityError:
                return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": "Dosya bulunamadı"}})
            if candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
        return FileResponse(
            str(_studio_dist / "index.html"),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
else:
    @app.get("/", include_in_schema=False)
    def root_placeholder():
        return {"service": "Viral Factory AI Studio Control API", "status": "running", "docs": "/api/docs"}
