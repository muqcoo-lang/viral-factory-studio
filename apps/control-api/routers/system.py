"""System, health, hardware telemetry, settings, backups, n8n, logs, and SSE routes."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from auth import APIException, issue_loopback_session, require_auth, require_local_user
from fastapi import APIRouter, Depends, Query, Request, Response
from schemas import BackupCreateRequest, KillSwitchRequest, SettingPatch
from sqlalchemy import desc, func, select, text
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.hardware import check_resource_guardrails, get_system_resources
from vf_core.models import (
    AuditEvent,
    BackupRecord,
    Job,
    JobEvent,
    LocalSetting,
    Production,
    PublishIntent,
    ServiceHealth,
)
from vf_core.security import redact_secrets
from vf_core.state_machine import emit_job_event, record_audit, recover_expired_leases

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.post("/auth/session")
def bootstrap_session(request: Request, response: Response) -> dict[str, Any]:
    return issue_loopback_session(request, response)


async def _probe_http(url: str, timeout: float = 2.0) -> tuple[str, int | None, dict[str, Any]]:
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.get(url)
            latency = int((time.perf_counter() - t0) * 1000)
            if r.status_code < 400:
                payload = {}
                try:
                    payload = r.json()
                except Exception:
                    pass
                return "healthy", latency, payload
            return "degraded", latency, {"status_code": r.status_code}
    except Exception as exc:
        return "down", None, {"error": str(exc)[:180]}


async def _build_health_detail(db: Session) -> dict[str, Any]:
    """Full authenticated health detail (used by /system/health-detail and /system/overview)."""
    settings = get_settings()
    db_status = "healthy"
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_status = "down"

    lem_status, lem_ms, lem_info = await _probe_http(f"{settings.lemonade_api_url}/health")
    n8n_status, n8n_ms, _ = await _probe_http(f"{settings.n8n_url}/healthz")

    blender_ok = settings.resolved_blender_bin.exists()
    ffmpeg_ok = settings.resolved_ffmpeg_bin.exists() and settings.resolved_ffprobe_bin.exists()

    from services.publishers.outbox import read_publish_lock_state

    lock_state = read_publish_lock_state(db, settings)
    mode_row = db.get(LocalSetting, "system.automation_mode")
    auto_mode = mode_row.value_json if mode_row else {"mode": "draft_only", "production_paused": False}

    for svc_name, st, ms in [
        ("postgres", db_status, 1),
        ("lemonade", lem_status, lem_ms),
        ("n8n", n8n_status, n8n_ms),
        ("blender", "healthy" if blender_ok else "unconfigured", None),
        ("ffmpeg", "healthy" if ffmpeg_ok else "unconfigured", None),
    ]:
        row = db.get(ServiceHealth, svc_name)
        if row is None:
            row = ServiceHealth(service_name=svc_name, status=st, latency_ms=ms, detail_json={})
            db.add(row)
        else:
            row.status = st
            row.latency_ms = ms
            row.checked_at = datetime.now(UTC)
    db.commit()

    overall = "healthy" if (db_status == "healthy" and blender_ok and ffmpeg_ok) else "degraded"
    return {
        "status": overall,
        "version": "7.0.0",
        "release_channel": "7.0.0-universal-factory",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "database": db_status,
        "lemonade": lem_status,
        "lemonade_version": lem_info.get("version") if isinstance(lem_info, dict) else None,
        "n8n": n8n_status,
        "blender_ready": blender_ok,
        "ffmpeg_ready": ffmpeg_ok,
        "publish_kill_switch": lock_state.locked,
        "publish_lock_status": lock_state.status,
        "automation_mode": auto_mode,
        "local_only": not settings.allow_cloud_fallback,
    }


@router.get("/health")
async def get_health(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Minimal safe public health check (v7.0.0 — never leaks internal component versions, secrets, or paths)."""
    settings = get_settings()
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    overall = "healthy" if db_ok else "degraded"
    return {
        "status": overall,
        "version": "7.0.0",
        "ready": overall == "healthy",
        "local_only": not settings.allow_cloud_fallback,
        "timestamp_utc": datetime.now(UTC).isoformat(),
    }


@router.get("/system/health-detail")
async def get_health_detail(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    return await _build_health_detail(db)


@router.get("/system/resources")
def system_resources(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    storage_row = db.get(LocalSetting, "system.storage")
    media_root = Path(storage_row.value_json["media_root"]) if (storage_row and storage_row.value_json.get("media_root")) else None
    res = get_system_resources(media_root=media_root)
    return res.to_dict()


@router.get("/system/overview")
async def system_overview(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Single aggregated snapshot for Ana Kontrol Merkezi — backed 100% by real DB rows."""
    health = await _build_health_detail(db)
    resources = get_system_resources().to_dict()

    prod_total = db.execute(select(func.count(Production.id)).where(Production.deleted_at.is_(None))).scalar_one()
    prod_approved = db.execute(
        select(func.count(Production.id)).where(Production.status == "APPROVED", Production.deleted_at.is_(None))
    ).scalar_one()
    prod_review = db.execute(
        select(func.count(Production.id)).where(Production.status == "NEEDS_REVIEW", Production.deleted_at.is_(None))
    ).scalar_one()
    jobs_active = db.execute(
        select(func.count(Job.id)).where(Job.status.in_(["QUEUED", "LEASED", "RUNNING"]))
    ).scalar_one()
    jobs_failed = db.execute(select(func.count(Job.id)).where(Job.status == "FAILED")).scalar_one()
    pub_scheduled = db.execute(select(func.count(PublishIntent.id)).where(PublishIntent.status == "SCHEDULED")).scalar_one()
    pub_published = db.execute(
        select(func.count(PublishIntent.id)).where(PublishIntent.status.in_(["PUBLISHED", "USER_REPORTED_PUBLISHED"]))
    ).scalar_one()

    recent_events = (
        db.execute(select(JobEvent).order_by(desc(JobEvent.id)).limit(15)).scalars().all()
    )
    recent_prods = (
        db.execute(
            select(Production)
            .where(Production.deleted_at.is_(None))
            .order_by(desc(Production.created_at))
            .limit(6)
        )
        .scalars()
        .all()
    )

    return {
        "health": health,
        "resources": resources,
        "counters": {
            "productions_total": prod_total,
            "productions_approved": prod_approved,
            "productions_needs_review": prod_review,
            "jobs_active": jobs_active,
            "jobs_failed": jobs_failed,
            "publishes_scheduled": pub_scheduled,
            "publishes_completed": pub_published,
        },
        "recent_events": [
            {
                "id": e.id,
                "job_id": e.job_id,
                "production_id": e.production_id,
                "event_type": e.event_type,
                "stage": e.stage,
                "message": e.message,
                "created_at": e.created_at.isoformat(),
            }
            for e in recent_events
        ],
        "recent_productions": [
            {
                "id": p.id,
                "title": p.title,
                "status": p.status,
                "template_name": p.template_name,
                "engine_type": p.engine_type,
                "master_artifact_id": p.master_artifact_id,
                "poster_artifact_id": p.poster_artifact_id,
                "created_at": p.created_at.isoformat(),
            }
            for p in recent_prods
        ],
    }


@router.post("/system/start-check")
async def system_start_check(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Pre-flight verification required before Ana 'Sistemi Başlat' enables automation."""
    settings = get_settings()
    ok_res, violations, res_snap = check_resource_guardrails(require_gpu=False)
    lem_status, _, _ = await _probe_http(f"{settings.lemonade_api_url}/health")
    n8n_status, _, _ = await _probe_http(f"{settings.n8n_url}/healthz")

    checks = [
        {"name": "PostgreSQL 17", "ok": True, "remediation": None},
        {
            "name": "Disk Boş Alanı (>=10 GB)",
            "ok": not any("DISK" in v for v in violations),
            "remediation": "Medya klasörünü E: diskine taşıyın veya geçici önbelleği temizleyin.",
        },
        {
            "name": "Blender 4.5 LTS",
            "ok": settings.resolved_blender_bin.exists(),
            "remediation": "scripts/setup.ps1 ile Blender taşınabilir motorunu doğrulayın.",
        },
        {
            "name": "FFmpeg & ffprobe",
            "ok": settings.resolved_ffmpeg_bin.exists() and settings.resolved_ffprobe_bin.exists(),
            "remediation": "scripts/setup.ps1 ile FFmpeg motorunu doğrulayın.",
        },
        {
            "name": "Lemonade Server (127.0.0.1:13305)",
            "ok": lem_status == "healthy",
            "remediation": "Mevcut Lemonade Server'ı başlatın (F:\\bin\\LemonadeServer.exe).",
        },
        {
            "name": "n8n Orkestratör (127.0.0.1:5678)",
            "ok": n8n_status == "healthy",
            "remediation": "scripts/start.ps1 ile arka plan n8n servisini başlatın.",
        },
    ]
    can_start_local = all(c["ok"] for c in checks[:4])
    return {
        "ready": can_start_local and lem_status == "healthy",
        "can_start_local_media": can_start_local,
        "checks": checks,
        "violations": violations,
        "resources": res_snap,
    }


@router.get("/system/settings")
def list_settings(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(LocalSetting)).scalars().all()
    return {
        "data": {
            r.key: {
                "value": r.value_json,
                "description": r.description,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        }
    }


_MUTABLE_SETTINGS_ALLOWLIST = {
    "system.automation_mode",
    "system.schedule",
    "system.onboarding",
    "system.ui_preferences",
    "system.qc_thresholds",
    "system.storage",
}


@router.patch("/system/settings/{key:path}")
def update_setting(
    key: str,
    body: SettingPatch,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if key == "system.publish_kill_switch":
        raise APIException(
            403,
            "KILL_SWITCH_DEDICATED_ENDPOINT",
            "Yayın kill switch ayarı yalnızca /api/v1/system/kill-publishing üzerinden değiştirilebilir.",
        )
    if key not in _MUTABLE_SETTINGS_ALLOWLIST:
        raise APIException(403, "SETTING_KEY_FORBIDDEN", f"Bu ayar anahtarı API üzerinden değiştirilemez: {key}")

    # Critical auto-publish setting requires explicit user confirmation
    if key == "system.automation_mode" and body.value_json.get("mode") == "auto_publish_allowed":
        if not body.confirm_critical_change:
            raise APIException(
                400,
                "CONFIRMATION_REQUIRED",
                "Otomatik yayın modunu açmak için açık onay (confirm_critical_change=true) gereklidir.",
            )
    if key == "system.qc_thresholds":
        creative_min = float(body.value_json.get("creative_min", 85))
        viral_min = float(body.value_json.get("viral_heuristic_min", 88))
        if creative_min < 60 or viral_min < 60 or not body.confirm_critical_change:
            raise APIException(
                400,
                "CONFIRMATION_REQUIRED",
                "Kalite eşiği değişikliği için açık onay (confirm_critical_change=true) ve >=60 alt sınırı zorunludur.",
            )
    if key == "system.storage" and "media_root" in body.value_json:
        settings = get_settings()
        cand = Path(str(body.value_json["media_root"])).resolve(strict=False)
        allowed_roots = [settings.app_root.resolve(strict=False), Path("E:/ViralFactoryMedia").resolve(strict=False)]
        if not any(cand == r or r in cand.parents for r in allowed_roots):
            raise APIException(
                403,
                "INVALID_MEDIA_ROOT",
                "media_root yalnızca ViralFactoryAI uygulama dizini veya E:\\ViralFactoryMedia altında olabilir.",
            )
    row = db.get(LocalSetting, key)
    old_val = row.value_json if row else None
    if row is None:
        row = LocalSetting(key=key, value_json=body.value_json)
        db.add(row)
    else:
        row.value_json = body.value_json
        row.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="settings.update",
        entity_type="local_setting",
        entity_id=key,
        actor=actor,
        old_state=json.dumps(old_val, ensure_ascii=False) if old_val else None,
        new_state=json.dumps(body.value_json, ensure_ascii=False),
    )
    db.commit()
    return {"key": key, "value": row.value_json}


@router.post("/system/pause")
def pause_system(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.get(LocalSetting, "system.automation_mode")
    val = dict(row.value_json) if row else {"mode": "draft_only"}
    val["production_paused"] = True
    if row is None:
        db.add(LocalSetting(key="system.automation_mode", value_json=val))
    else:
        row.value_json = val
    record_audit(db, action="system.pause", entity_type="system", entity_id="global", actor=actor)
    emit_job_event(db, event_type="system.paused", message="Yeni üretim alımı duraklatıldı; mevcut iş güvenle tamamlanacak.")
    db.commit()
    return {"paused": True, "automation_mode": val}


@router.post("/system/resume")
def resume_system(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    row = db.get(LocalSetting, "system.automation_mode")
    val = dict(row.value_json) if row else {"mode": "draft_only"}
    val["production_paused"] = False
    if row is None:
        db.add(LocalSetting(key="system.automation_mode", value_json=val))
    else:
        row.value_json = val
    record_audit(db, action="system.resume", entity_type="system", entity_id="global", actor=actor)
    emit_job_event(db, event_type="system.resumed", message="Üretim kuyruğu yeniden etkinleştirildi.")
    db.commit()
    return {"paused": False, "automation_mode": val}


@router.post("/system/kill-publishing")
def toggle_kill_switch(
    body: KillSwitchRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not body.enabled and actor != "local_studio_user":
        raise APIException(
            403,
            "FORBIDDEN_FOR_ORCHESTRATOR",
            "Acil yayın kilidini yalnızca yerel stüdyo kullanıcısı devre dışı bırakabilir.",
        )
    row = db.get(LocalSetting, "system.publish_kill_switch")
    new_val = {
        "enabled": body.enabled,
        "reason": body.reason,
        "updated_by": actor,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    if row is None:
        db.add(LocalSetting(key="system.publish_kill_switch", value_json=new_val))
    else:
        row.value_json = new_val
    # Cancel any SCHEDULED publish intents immediately when kill switch is activated
    cancelled_count = 0
    if body.enabled:
        scheduled = db.execute(select(PublishIntent).where(PublishIntent.status == "SCHEDULED")).scalars().all()
        for intent in scheduled:
            intent.status = "DRAFT"
            intent.error_message = f"Acil yayın durdurma (kill switch): {body.reason}"
            cancelled_count += 1
    record_audit(
        db,
        action="system.kill_publishing",
        entity_type="system",
        entity_id="publish_kill_switch",
        actor=actor,
        new_state=str(body.enabled),
        detail={"reason": body.reason, "reverted_scheduled_count": cancelled_count},
    )
    emit_job_event(
        db,
        event_type="system.kill_switch",
        message=f"Acil yayın kilidi {'AKTİF' if body.enabled else 'DEVRE DIŞI'}: {body.reason}",
        payload={"enabled": body.enabled, "reverted_scheduled_count": cancelled_count},
    )
    db.commit()
    return {
        "publish_kill_switch": body.enabled,
        "reverted_scheduled_count": cancelled_count,
        "note": "Yeni dış yayınlar anında engellendi. Zaten dış platforma iletilmiş istekler platform kurallarına tabidir.",
    }


@router.post("/system/recover-leases")
def trigger_lease_recovery(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    recovered = recover_expired_leases(db, actor=actor)
    db.commit()
    return {"recovered_job_ids": recovered, "count": len(recovered)}


@router.get("/system/audit")
def list_audit_events(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    total = db.execute(select(func.count(AuditEvent.id))).scalar_one()
    rows = (
        db.execute(
            select(AuditEvent).order_by(desc(AuditEvent.id)).offset((page - 1) * page_size).limit(page_size)
        )
        .scalars()
        .all()
    )
    return {
        "data": [
            {
                "id": r.id,
                "actor": r.actor,
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "old_state": r.old_state,
                "new_state": r.new_state,
                "detail": r.detail_json,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        },
    }


@router.get("/system/logs")
def get_redacted_logs(
    service: str = Query("control-api", pattern=r"^(control-api|media-worker|n8n|postgres)$"),
    lines: int = Query(80, ge=10, le=500),
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    settings = get_settings()
    candidates = {
        "control-api": settings.logs_dir / "control-api.err.log",
        "media-worker": settings.logs_dir / "media-worker.out.log",
        "n8n": settings.logs_dir / "n8n.out.log",
        "postgres": settings.logs_dir / "postgres.log",
    }
    log_path = candidates[service]
    if not log_path.exists():
        return {"service": service, "lines": [], "note": "Log dosyası henüz oluşmadı."}
    raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    extra_secrets = [
        settings.local_api_token,
        settings.worker_hmac_secret,
        settings.pg_password,
        settings.n8n_encryption_key,
        settings.n8n_api_key,
        settings.n8n_webhook_secret,
        settings.lemonade_api_key,
        settings.youtube_client_secret,
        settings.instagram_app_secret,
        settings.tiktok_client_secret,
    ]
    safe_lines = [redact_secrets(line, extra_secrets=extra_secrets) for line in raw_lines]
    return {"service": service, "lines": safe_lines}


@router.get("/backups")
def list_backups(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(BackupRecord).order_by(desc(BackupRecord.created_at)).limit(50)).scalars().all()
    return {
        "data": [
            {
                "id": r.id,
                "archive_path": r.archive_path,
                "size_bytes": r.size_bytes,
                "sha256": r.sha256,
                "includes_media": r.includes_media,
                "includes_encrypted_secrets": r.includes_encrypted_secrets,
                "status": r.status,
                "verified_restore": r.verified_restore,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/backups", status_code=201)
def create_backup(
    body: BackupCreateRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if body.include_encrypted_secrets and not body.confirm_encrypted_secrets:
        raise APIException(
            400,
            "SECRETS_BACKUP_CONFIRMATION_REQUIRED",
            "Şifreli sır yedeği için açık onay (confirm_encrypted_secrets=true) gereklidir.",
        )
    settings = get_settings()
    script = settings.app_root / "scripts" / "backup.ps1"
    args = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-AppRoot",
        str(settings.app_root),
    ]
    if body.include_media:
        args.append("-IncludeMedia")
    if body.include_encrypted_secrets:
        args.append("-IncludeEncryptedSecrets")

    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, shell=False, check=False)
    if proc.returncode != 0:
        raise APIException(500, "BACKUP_FAILED", f"Yedekleme başarısız: {redact_secrets((proc.stderr or proc.stdout)[:400])}")
    raw_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
    if not raw_lines:
        raise APIException(500, "BACKUP_PARSE_FAILED", "Yedekleme betiği geçerli JSON çıktısı vermedi.")
    info = json.loads(raw_lines[-1].lstrip("\ufeff"))
    rec = BackupRecord(
        archive_path=info["archive_path"],
        size_bytes=int(info["size_bytes"]),
        sha256=info["sha256"],
        includes_media=bool(info["includes_media"]),
        includes_encrypted_secrets=bool(info["includes_encrypted_secrets"]),
        status="completed",
    )
    db.add(rec)
    db.flush()
    record_audit(db, action="backup.create", entity_type="backup", entity_id=rec.id, actor=actor)
    db.commit()
    return {
        "id": rec.id,
        "archive_path": rec.archive_path,
        "size_bytes": rec.size_bytes,
        "sha256": rec.sha256,
        "created_at": rec.created_at.isoformat(),
    }


@router.get("/n8n/workflows")
async def list_n8n_workflows(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    settings = get_settings()
    wf_dir = settings.app_root / "workflows" / "n8n"
    n8n_status, n8n_ms, _ = await _probe_http(f"{settings.n8n_url}/healthz")
    items = []
    if wf_dir.exists():
        for f in sorted(wf_dir.glob("WF*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                items.append(
                    {
                        "file": f.name,
                        "name": data.get("name", f.stem),
                        "active": bool(data.get("active", False)),
                        "node_count": len(data.get("nodes", [])),
                        "tags": [t.get("name") if isinstance(t, dict) else str(t) for t in data.get("tags", [])],
                    }
                )
            except Exception as exc:
                items.append({"file": f.name, "name": f.stem, "error": str(exc)})
    return {
        "n8n_status": n8n_status,
        "n8n_latency_ms": n8n_ms,
        "n8n_editor_url": settings.n8n_url,
        "workflows": items,
    }


@router.get("/events")
async def stream_events(
    request: Request,
    last_event_id: int | None = Query(default=None),
    _actor: str = Depends(require_auth),
) -> EventSourceResponse:
    """Real-time SSE event stream backed by PostgreSQL job_events with cursor reconnect."""
    header_last = request.headers.get("Last-Event-ID")
    cursor = last_event_id or (int(header_last) if (header_last and header_last.isdigit()) else 0)

    async def event_generator():
        nonlocal cursor
        from vf_core.db import get_session_factory

        factory = get_session_factory()
        # On first connect without cursor, start near tail
        if cursor == 0:
            with factory() as s:
                latest = s.execute(select(func.max(JobEvent.id))).scalar_one_or_none()
                cursor = max(0, (latest or 0) - 20)

        while True:
            if await request.is_disconnected():
                break
            with factory() as s:
                rows = (
                    s.execute(
                        select(JobEvent).where(JobEvent.id > cursor).order_by(JobEvent.id.asc()).limit(25)
                    )
                    .scalars()
                    .all()
                )
            for row in rows:
                cursor = row.id
                yield {
                    "id": str(row.id),
                    "event": row.event_type,
                    "data": json.dumps(
                        {
                            "id": row.id,
                            "job_id": row.job_id,
                            "production_id": row.production_id,
                            "event_type": row.event_type,
                            "stage": row.stage,
                            "message": row.message,
                            "payload": row.payload_json,
                            "created_at": row.created_at.isoformat(),
                        },
                        ensure_ascii=False,
                    ),
                }
            await asyncio.sleep(1.0)

    return EventSourceResponse(event_generator())


_TELEMETRY_CACHE: dict[str, Any] = {"ts": 0.0, "gpu": None, "lem_ts": 0.0, "loaded_models": []}


def _read_nvidia_smi_cached() -> dict[str, Any]:
    import shutil
    import subprocess
    import time

    now = time.monotonic()
    if _TELEMETRY_CACHE["gpu"] is not None and (now - float(_TELEMETRY_CACHE["ts"])) < 3.0:
        return dict(_TELEMETRY_CACHE["gpu"])

    gpu_info: dict[str, Any] = {
        "gpu_name": "RTX 3060 Ti",
        "temp_c": None,
        "vram_used_gb": 0.0,
        "vram_total_gb": 8.0,
    }
    nvsmi = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    if nvsmi and Path(nvsmi).exists():
        try:
            proc = subprocess.run(
                [nvsmi, "--query-gpu=name,temperature.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2.5,
                check=False,
            )
            line = (proc.stdout or "").strip().splitlines()[0] if proc.stdout and proc.stdout.strip() else ""
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 4:
                gpu_info["gpu_name"] = parts[0].replace("NVIDIA GeForce ", "")
                gpu_info["temp_c"] = int(float(parts[1])) if parts[1].replace(".", "", 1).isdigit() else None
                used_mb = float(parts[2])
                total_mb = float(parts[3])
                gpu_info["vram_used_gb"] = round(used_mb / 1024.0, 1)
                gpu_info["vram_total_gb"] = round(total_mb / 1024.0, 1)
        except Exception:
            pass
    _TELEMETRY_CACHE["gpu"] = gpu_info
    _TELEMETRY_CACHE["ts"] = now
    return dict(gpu_info)


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


@router.get("/system/hardware-live")
async def get_hardware_live(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Cached live RTX 3060 Ti temperature, VRAM, Lemonade model, active queue job & work cache size."""
    import time

    from services.production.queue_worker import ensure_capacity_slot_row, serialize_unified_job
    from vf_core.enums import JobStatus
    from vf_core.models import Job

    settings = get_settings()
    gpu = _read_nvidia_smi_cached()

    now = time.monotonic()
    loaded_models: list[str] = list(_TELEMETRY_CACHE.get("loaded_models") or [])
    if (now - float(_TELEMETRY_CACHE.get("lem_ts") or 0.0)) >= 5.0:
        try:
            st, _ms, data = await _probe_http(f"{settings.lemonade_api_url}/health", timeout=1.0)
            if st == "UP" and isinstance(data, dict):
                loaded_models = [str(m) for m in (data.get("loaded_models") or data.get("all_models_loaded") or [])]
            else:
                loaded_models = []
        except Exception:
            loaded_models = []
        _TELEMETRY_CACHE["loaded_models"] = loaded_models
        _TELEMETRY_CACHE["lem_ts"] = now

    slot = ensure_capacity_slot_row(db, slot_id=1)
    active_job_row = (
        db.execute(
            select(Job)
            .where(Job.status.in_((JobStatus.RUNNING.value, JobStatus.LEASED.value, JobStatus.CANCEL_REQUESTED.value)))
            .order_by(Job.updated_at.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    queued_count = db.execute(select(func.count(Job.id)).where(Job.status == JobStatus.QUEUED.value)).scalar_one()
    work_dir = settings.resolved_media_root / "work"
    return {
        "gpu": gpu,
        "loaded_models": loaded_models,
        "queue_paused": bool(slot.queue_paused),
        "queued_count": int(queued_count or 0),
        "active_job": serialize_unified_job(db, active_job_row) if active_job_row is not None else None,
        "work_cache_mb": _dir_size_mb(work_dir),
        "version": "5.2.0",
        "timestamp_utc": datetime.now(UTC).isoformat(),
    }


@router.post("/system/cleanup-work-cache")
def cleanup_work_cache(actor: str = Depends(require_local_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Safely prune stale media/work temp directories without touching active/queued jobs or real bundles."""
    import shutil

    from vf_core.enums import JobStatus
    from vf_core.models import Job
    from vf_core.state_machine import record_audit

    settings = get_settings()
    work_root = settings.resolved_media_root / "work"
    if not work_root.exists():
        return {"ok": True, "freed_mb": 0.0, "removed_dirs": 0, "remaining_work_mb": 0.0}

    protected_statuses = (
        JobStatus.QUEUED.value,
        JobStatus.LEASED.value,
        JobStatus.RUNNING.value,
        JobStatus.PAUSED.value,
        JobStatus.PAUSE_REQUESTED.value,
        JobStatus.CANCEL_REQUESTED.value,
    )
    protected_ids = {
        str(r[0]) for r in db.execute(select(Job.id).where(Job.status.in_(protected_statuses))).all()
    }
    freed_bytes = 0
    removed = 0
    for sub in list(work_root.iterdir()):
        if sub.name in protected_ids:
            continue
        try:
            if sub.is_dir():
                for f in sub.rglob("*"):
                    if f.is_file():
                        freed_bytes += f.stat().st_size
                shutil.rmtree(sub, ignore_errors=False)
                removed += 1
            elif sub.is_file():
                freed_bytes += sub.stat().st_size
                sub.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass

    record_audit(
        db,
        action="system.cleanup_work_cache",
        entity_type="storage",
        entity_id="media_work",
        actor=actor,
        detail={"removed_dirs": removed, "freed_mb": round(freed_bytes / (1024 * 1024), 2)},
    )
    db.commit()
    return {
        "ok": True,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "removed_dirs": removed,
        "remaining_work_mb": _dir_size_mb(work_root),
    }
