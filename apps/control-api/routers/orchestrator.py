"""HMAC/Token-authenticated orchestrator endpoints consumed by the 14 n8n workflows (WF01–WF14).

Every endpoint enforces strict auth (`require_auth`), never executes arbitrary commands,
and keeps PostgreSQL as the single source of truth.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from auth import APIException, require_auth
from routers.system import get_health
from services.analytics.collector import AnalyticsCollector
from services.analytics.learning import summarize_channel_learning
from services.publishers.base import PublishPolicyError
from services.publishers.outbox import PublishOutboxService, check_publish_authorization, is_publish_kill_switch_enabled
from vf_core.db import get_db
from vf_core.enums import JobStatus, ProductionStatus, PublishStatus
from vf_core.models import (
    Artifact,
    ChannelProfile,
    ContentIdea,
    Job,
    LocalSetting,
    Production,
    ProductionRevision,
    PublishIntent,
    TrendSignal,
)
from vf_core.security import redact_secrets
from vf_core.state_machine import (
    emit_job_event,
    record_audit,
    recover_expired_leases,
    transition_job,
    transition_production,
)

router = APIRouter(prefix="/api/v1", tags=["n8n_orchestrator"])


@router.get("/system/health")
async def n8n_system_health(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    import shutil

    from vf_core.config import get_settings
    from vf_core.hardware import query_nvidia_gpu

    base = await get_health(db)
    settings = get_settings()
    gpu = query_nvidia_gpu()
    free_gb = round(shutil.disk_usage(settings.app_root).free / (1024**3), 2)
    services = [
        {"service_name": k, "status": v.get("status", "unknown") if isinstance(v, dict) else str(v)}
        for k, v in (base.get("services") or {}).items()
    ]
    if not services:
        for key in ("database", "postgres", "lemonade", "n8n"):
            if key in base:
                val = base[key]
                st = val.get("status") if isinstance(val, dict) else (val if isinstance(val, str) else ("healthy" if val else "down"))
                services.append({"service_name": key, "status": st})
    return {
        **base,
        "services": services,
        "gpu": {
            "name": gpu.name if gpu else None,
            "temperature_c": gpu.temperature_c if gpu else 0,
            "vram_used_mb": gpu.vram_used_mb if gpu else 0,
            "vram_free_mb": gpu.vram_free_mb if gpu else 0,
        },
        "disk": {"free_gb": free_gb},
    }


@router.post("/system/alerts")
async def n8n_system_alerts(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    msg = redact_secrets(str(body.get("message") or body.get("summary") or "System health alert"))
    emit_job_event(db, event_type="system.alert", stage="health", message=msg[:500], payload=body if isinstance(body, dict) else {})
    record_audit(db, action="n8n.system_alert", entity_type="system", entity_id="health", actor=actor, detail={"message": msg[:300]})
    db.commit()
    return {"recorded": True, "message": msg[:300]}


@router.post("/system/workflow-errors")
async def n8n_workflow_errors(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    wf_name = str(body.get("workflow_name") or body.get("workflow") or "unknown_workflow")
    err_msg = redact_secrets(str(body.get("error_message") or body.get("error") or "Workflow execution error"))
    emit_job_event(
        db,
        event_type="workflow.error",
        stage="n8n",
        message=f"[{wf_name}] {err_msg[:360]}",
        payload={"workflow": wf_name, "classification": body.get("classification", "transient")},
    )
    record_audit(db, action="n8n.workflow_error", entity_type="workflow", entity_id=wf_name, actor=actor, detail={"error": err_msg[:360]})
    db.commit()
    return {"recorded": True, "workflow": wf_name}


@router.get("/system/schedule-check")
@router.post("/system/schedule-check")
def n8n_schedule_check(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    mode_row = db.get(LocalSetting, "system.automation_mode")
    sched_row = db.get(LocalSetting, "system.schedule")
    mode = (mode_row.value_json if mode_row else {"mode": "draft_only", "production_paused": False})
    sched = (sched_row.value_json if sched_row else {"timezone": "Europe/Istanbul", "daily_production_cap": 1})
    paused = bool(mode.get("production_paused", False)) or mode.get("mode") == "off"
    return {
        "eligible": not paused,
        "paused": paused,
        "mode": mode.get("mode", "draft_only"),
        "schedule": sched,
        "utc_now": datetime.now(UTC).isoformat(),
    }


@router.post("/planner/propose-ideas")
async def n8n_propose_ideas(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    ch = db.execute(select(ChannelProfile).where(ChannelProfile.deleted_at.is_(None)).limit(1)).scalar_one_or_none()
    if ch is None:
        return {"ideas": [], "reason": "no_channel"}
    signals = db.execute(select(TrendSignal).order_by(desc(TrendSignal.collected_at)).limit(5)).scalars().all()
    ideas = []
    topics = [s.topic for s in signals] or ["Precision brass escapement planetary loop", "Helical chrome marble cascade"]
    for idx, topic in enumerate(topics[:3]):
        idea = ContentIdea(
            channel_id=ch.id,
            trend_signal_id=signals[idx].id if idx < len(signals) else None,
            title=topic[:220],
            hook_promise=f"First-2s kinetic visual reveal exploring {topic[:120]}",
            category=ch.content_format,
            rationale="Selected from permitted trend/evergreen queue with channel topic compliance.",
            novelty_score=0.82,
            status="proposed",
        )
        db.add(idea)
        db.flush()
        ideas.append({"id": idea.id, "title": idea.title, "category": idea.category})
    record_audit(db, action="planner.propose_ideas", entity_type="channel_profile", entity_id=ch.id, actor=actor, detail={"count": len(ideas)})
    db.commit()
    return {"channel_id": ch.id, "ideas": ideas}


@router.post("/productions/from-top-idea", status_code=202)
async def n8n_production_from_top_idea(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    idea = db.execute(select(ContentIdea).where(ContentIdea.status == "proposed").order_by(desc(ContentIdea.created_at)).limit(1)).scalar_one_or_none()
    if idea is None:
        return {"created": False, "reason": "no_proposed_idea"}
    idea.status = "selected"
    prod = Production(
        channel_id=idea.channel_id,
        idea_id=idea.id,
        title=idea.title,
        brief_text=idea.hook_promise,
        category=idea.category,
        status=ProductionStatus.IDEA.value,
        template_name="mechanical_loop",
        seed=int(datetime.now(UTC).timestamp()) % 100000,
    )
    db.add(prod)
    db.flush()
    db.add(ProductionRevision(production_id=prod.id, revision_number=1, target_stage="full", reason="n8n WF03 planner"))
    job = Job(
        production_id=prod.id,
        job_type="full_pipeline",
        status=JobStatus.QUEUED.value,
        idempotency_key=f"wf03:{idea.id}",
        payload_json={"production_id": prod.id, "revision_number": 1, "target_stage": "full"},
    )
    db.add(job)
    db.commit()
    return {"created": True, "production_id": prod.id, "job_id": job.id}


@router.post("/productions/escalate-review")
async def n8n_escalate_review(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    prod_id = body.get("production_id")
    if not prod_id:
        raise APIException(400, "MISSING_PRODUCTION_ID", "production_id zorunludur")
    prod = db.get(Production, prod_id)
    if prod is None:
        raise APIException(404, "PRODUCTION_NOT_FOUND", "Üretim bulunamadı")
    try:
        transition_production(db, prod, ProductionStatus.NEEDS_REVIEW, actor=actor, reason=str(body.get("reason") or "n8n_escalation"))
    except Exception:
        prod.status = ProductionStatus.NEEDS_REVIEW.value
    db.commit()
    return {"production_id": prod.id, "status": prod.status}


@router.post("/jobs/enqueue", status_code=202)
async def n8n_enqueue_job(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    job_type = str(body.get("job_type") or "full_pipeline")
    allowed_types = {"full_pipeline", "preproduction", "media_production", "quality_gate", "targeted_revision"}
    if job_type not in allowed_types:
        raise APIException(400, "UNSUPPORTED_JOB_TYPE", f"İzin verilmeyen iş türü: {job_type}")
    idem = str(body.get("idempotency_key") or f"n8n:{job_type}:{uuid.uuid4()}")
    existing = db.execute(select(Job).where(Job.idempotency_key == idem)).scalar_one_or_none()
    if existing:
        return {"job_id": existing.id, "status": existing.status, "duplicate": True}
    job = Job(
        production_id=body.get("production_id"),
        job_type=job_type,
        status=JobStatus.QUEUED.value,
        priority=int(body.get("priority", 50)),
        idempotency_key=idem,
        payload_json=body if isinstance(body, dict) else {},
        requires_gpu=bool(body.get("requires_gpu", True)),
    )
    db.add(job)
    db.flush()
    record_audit(db, action="n8n.job_enqueue", entity_type="job", entity_id=job.id, actor=actor)
    db.commit()
    return {"job_id": job.id, "status": job.status, "duplicate": False}


@router.post("/jobs/recover-leases")
def n8n_recover_leases(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    recovered = recover_expired_leases(db, actor=actor)
    db.commit()
    return {"recovered_job_ids": recovered, "count": len(recovered)}


@router.get("/publish/kill-switch")
def n8n_get_kill_switch(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    enabled, reason = is_publish_kill_switch_enabled(db)
    return {"enabled": enabled, "reason": reason}


@router.get("/publish/intents")
def n8n_list_due_intents(status: str = "SCHEDULED", _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(PublishIntent).where(PublishIntent.status == status).limit(20)).scalars().all()
    items = [
        {"id": p.id, "production_id": p.production_id, "platform": p.platform, "status": p.status, "mode": p.mode}
        for p in rows
    ]
    return {"data": items, "items": items}


@router.post("/publish/plan")
async def n8n_publish_plan(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    prod_id = body.get("production_id")
    platform = str(body.get("platform") or "tiktok")
    prod = db.get(Production, prod_id) if prod_id else None
    if prod is None or not prod.master_artifact_id:
        return {"planned": False, "reason": "production_or_master_missing"}
    art = db.get(Artifact, prod.master_artifact_id)
    if art is None:
        return {"planned": False, "reason": "artifact_missing"}
    ob = PublishOutboxService()
    intent, created = ob.reserve_publish_intent(
        db=db,
        production_id=prod.id,
        artifact_id=art.id,
        platform=platform,
        intended_slot=str(body.get("intended_slot") or "manual"),
        title=prod.title,
        description=prod.brief_text,
        privacy_status="private",
        actor=actor,
    )
    db.commit()
    return {"planned": True, "intent_id": intent.id, "created": created, "status": intent.status}


@router.post("/publish/execute")
async def n8n_publish_execute(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    intent_id = body.get("intent_id") or body.get("publish_intent_id")
    if not intent_id:
        raise APIException(400, "MISSING_INTENT_ID", "intent_id zorunludur")
    dry_run = bool(body.get("dry_run", True))
    confirm_live_upload = bool(body.get("confirm_live_upload", False))
    intent = db.get(PublishIntent, str(intent_id))
    if intent is None:
        raise APIException(404, "PUBLISH_INTENT_NOT_FOUND", "Yayın kaydı bulunamadı")
    if not dry_run and intent.platform != "tiktok":
        if not confirm_live_upload:
            raise APIException(
                400,
                "LIVE_UPLOAD_CONFIRMATION_REQUIRED",
                "Gerçek dış platform yüklemesi için confirm_live_upload=true onayı gereklidir.",
            )
        try:
            check_publish_authorization(db, stage="api_ingress_orchestrator", dry_run=False)
        except PublishPolicyError as exc:
            raise APIException(423, exc.code.upper(), str(exc), exc.detail) from exc
    ob = PublishOutboxService()
    res = ob.execute_publish(db=db, intent_id=str(intent_id), dry_run=dry_run, actor=actor)
    if not dry_run:
        db.commit()
    return {
        "intent_id": res.intent_id,
        "status": res.status.value,
        "outcome": res.outcome,
        "dry_run": res.dry_run,
        "blocked_reasons": res.blocked_reasons,
    }


@router.post("/publish/reconcile-unknown")
def n8n_reconcile_unknown(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    unknowns = db.execute(select(PublishIntent).where(PublishIntent.status == PublishStatus.UNKNOWN_REMOTE_STATE.value)).scalars().all()
    record_audit(db, action="n8n.reconcile_unknown", entity_type="publish_intent", entity_id="batch", actor=actor, detail={"count": len(unknowns)})
    db.commit()
    return {"unknown_count": len(unknowns), "intent_ids": [u.id for u in unknowns]}


@router.post("/analytics/collect-due")
def n8n_analytics_collect_due(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    collector = AnalyticsCollector(outbox=PublishOutboxService())
    summary = collector.collect_due_snapshots(db=db, actor=actor)
    db.commit()
    return asdict(summary)


@router.post("/analytics/learning/run")
def n8n_learning_run(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    ch = db.execute(select(ChannelProfile).where(ChannelProfile.deleted_at.is_(None)).limit(1)).scalar_one_or_none()
    if ch is None:
        return {"cohorts_analyzed": 0}
    res = summarize_channel_learning(db=db, channel_id=ch.id)
    db.commit()
    return res


@router.post("/backups/create")
def n8n_backups_create(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from routers.system import create_backup
    from schemas import BackupCreateRequest

    return create_backup(BackupCreateRequest(include_media=False, include_encrypted_secrets=False), actor=actor, db=db)


@router.post("/orchestrator/manual-action")
async def n8n_manual_action(request: Request, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Allowlisted manual control actions only (NO arbitrary command execution)."""
    body = await request.json() if await request.body() else {}
    action = str(body.get("action") or "").lower()
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    allowed = {
        "pause",
        "resume",
        "pause_automation",
        "resume_automation",
        "cancel_job",
        "retry_job",
        "kill_publishing",
        "toggle_kill_switch",
        "run_recovery",
        "reconcile_publish",
        "collect_analytics",
        "trigger_production",
    }
    if action not in allowed:
        raise APIException(400, "FORBIDDEN_ACTION", f"İzin verilmeyen aksiyon: {action}. Yalnızca {sorted(allowed)}")

    if action in ("pause", "pause_automation"):
        from routers.system import pause_system

        return pause_system(actor=actor, db=db)
    if action in ("resume", "resume_automation"):
        from routers.system import resume_system

        return resume_system(actor=actor, db=db)
    if action in ("kill_publishing", "toggle_kill_switch"):
        from routers.system import toggle_kill_switch
        from schemas import KillSwitchRequest

        # Orchestrator may only ENABLE kill switch (fail-safe); disabling requires local_studio_user directly
        requested_enabled = bool(params.get("enabled", body.get("enabled", True)))
        if not requested_enabled and actor != "local_studio_user":
            raise APIException(403, "FORBIDDEN_FOR_ORCHESTRATOR", "Yayın kill switch kilidini yalnızca yerel kullanıcı kapatabilir.")
        return toggle_kill_switch(
            KillSwitchRequest(enabled=requested_enabled, reason="WF14 manual kill"),
            actor=actor,
            db=db,
        )
    if action == "run_recovery":
        return n8n_recover_leases(actor=actor, db=db)
    if action == "reconcile_publish":
        return n8n_reconcile_unknown(actor=actor, db=db)
    if action == "collect_analytics":
        return n8n_analytics_collect_due(actor=actor, db=db)
    if action == "trigger_production":
        return await n8n_production_from_top_idea(request=request, actor=actor, db=db)

    job_id = str(params.get("job_id") or body.get("job_id") or "")
    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    if action == "cancel_job":
        transition_job(db, job, JobStatus.CANCELLED if job.status == JobStatus.QUEUED.value else JobStatus.CANCEL_REQUESTED, actor=actor)
    elif action == "retry_job":
        transition_job(db, job, JobStatus.QUEUED, actor=actor)
    db.commit()
    return {"action": action, "job_id": job.id, "status": job.status}
