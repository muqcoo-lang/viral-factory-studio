"""Channels, models, agents, trends, productions, jobs, QC, approvals, licenses, and Range artifact streaming."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from auth import APIException, require_auth
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from schemas import (
    AgentPatch,
    ApprovalCreate,
    BatchProductionCreate,
    ChannelCreate,
    ChannelUpdate,
    LicenseCreate,
    ProductionCreate,
    ProductionReviseRequest,
    ProductionUpdate,
    PromptVersionCreate,
    TrendManualCreate,
    TrendPatch,
)
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.enums import JobStatus, ProductionStatus
from vf_core.models import (
    AgentDefinition,
    Approval,
    Artifact,
    AssetLicense,
    ChannelProfile,
    Job,
    JobAttempt,
    JobEvent,
    LocalSetting,
    ModelRegistry,
    Production,
    ProductionRevision,
    PromptVersion,
    QCFinding,
    QCReport,
    StrategyVersion,
    TrendSignal,
)
from vf_core.security import SecurityError, safe_resolve_under, sanitize_untrusted_text, validate_outbound_url
from vf_core.state_machine import (
    InvalidTransitionError,
    emit_job_event,
    record_audit,
    transition_job,
    transition_production,
)

router = APIRouter(prefix="/api/v1", tags=["production"])


def _serialize_channel(c: ChannelProfile) -> dict[str, Any]:
    return {
        "id": c.id,
        "brand_name": c.brand_name,
        "locale": c.locale,
        "audience": c.audience,
        "niches": c.niches,
        "allowed_topics": c.allowed_topics,
        "blocked_topics": c.blocked_topics,
        "brand_palette": c.brand_palette,
        "typeface": c.typeface,
        "content_format": c.content_format,
        "duration_min_sec": c.duration_min_sec,
        "duration_max_sec": c.duration_max_sec,
        "voice_id": c.voice_id,
        "music_policy": c.music_policy,
        "quality_policy": c.quality_policy,
        "daily_publish_cap": c.daily_publish_cap,
        "publish_mode": c.publish_mode,
        "schedule": c.schedule_json,
        "ai_disclosure_policy": c.ai_disclosure_policy,
        "is_active": c.is_active,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _serialize_production(p: Production, latest_qc: QCReport | None = None) -> dict[str, Any]:
    return {
        "id": p.id,
        "channel_id": p.channel_id,
        "title": p.title,
        "brief_text": p.brief_text,
        "category": p.category,
        "language": p.language,
        "target_duration_sec": p.target_duration_sec,
        "render_profile": p.render_profile,
        "engine_type": p.engine_type,
        "template_name": p.template_name,
        "seed": p.seed,
        "status": p.status,
        "current_revision": p.current_revision,
        "max_revisions": p.max_revisions,
        "strategy_version_id": p.strategy_version_id,
        "config_snapshot": p.config_snapshot,
        "master_artifact_id": p.master_artifact_id,
        "poster_artifact_id": p.poster_artifact_id,
        "latest_qc": (
            {
                "id": latest_qc.id,
                "decision": latest_qc.decision,
                "technical_pass": latest_qc.technical_pass,
                "rights_pass": latest_qc.rights_pass,
                "policy_pass": latest_qc.policy_pass,
                "vlm_available": latest_qc.vlm_available,
                "creative_score": latest_qc.creative_score,
                "viral_heuristic_score": latest_qc.viral_heuristic_score,
                "confidence": latest_qc.confidence,
            }
            if latest_qc
            else None
        ),
        "created_at": p.created_at.isoformat(),
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def _serialize_job(j: Job) -> dict[str, Any]:
    return {
        "id": j.id,
        "production_id": j.production_id,
        "job_type": j.job_type,
        "status": j.status,
        "priority": j.priority,
        "idempotency_key": j.idempotency_key,
        "progress_pct": j.progress_pct,
        "current_stage": j.current_stage,
        "frames_completed": j.frames_completed,
        "frames_total": j.frames_total,
        "eta_seconds": j.eta_seconds,
        "lease_owner": j.lease_owner,
        "lease_expires_at": j.lease_expires_at.isoformat() if j.lease_expires_at else None,
        "attempt_count": j.attempt_count,
        "max_attempts": j.max_attempts,
        "requires_gpu": j.requires_gpu,
        "error_code": j.error_code,
        "error_message": j.error_message,
        "result": j.result_json,
        "created_at": j.created_at.isoformat(),
        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
    }


# --- Channels ---


@router.get("/channels")
def list_channels(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = (
        db.execute(select(ChannelProfile).where(ChannelProfile.deleted_at.is_(None)).order_by(ChannelProfile.created_at.asc()))
        .scalars()
        .all()
    )
    return {"data": [_serialize_channel(r) for r in rows]}


@router.post("/channels", status_code=201)
def create_channel(body: ChannelCreate, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    ch = ChannelProfile(**body.model_dump())
    db.add(ch)
    db.flush()
    db.add(
        StrategyVersion(
            channel_id=ch.id,
            version_number=1,
            status="active",
            config_json={"hook_style": "immediate_kinetic_reveal", "duration_band": f"{ch.duration_min_sec}-{ch.duration_max_sec}s"},
            evidence_summary="Initial baseline channel strategy (v1).",
            approved_by=actor,
        )
    )
    record_audit(db, action="channel.create", entity_type="channel_profile", entity_id=ch.id, actor=actor)
    db.commit()
    return _serialize_channel(ch)


@router.patch("/channels/{channel_id}")
def update_channel(
    channel_id: str,
    body: ChannelUpdate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ch = db.get(ChannelProfile, channel_id)
    if ch is None or ch.deleted_at is not None:
        raise APIException(404, "CHANNEL_NOT_FOUND", "Kanal profili bulunamadı")
    if body.publish_mode == "AUTO_WHERE_ALLOWED" and not body.confirm_critical_change:
        raise APIException(
            400,
            "CONFIRMATION_REQUIRED",
            "Otomatik yayın politikası için açık onay (confirm_critical_change=true) gereklidir.",
        )
    updates = body.model_dump(exclude_unset=True, exclude={"confirm_critical_change"})
    for k, v in updates.items():
        setattr(ch, k, v)
    ch.updated_at = datetime.now(UTC)
    record_audit(db, action="channel.update", entity_type="channel_profile", entity_id=ch.id, actor=actor, detail=updates)
    db.commit()
    return _serialize_channel(ch)


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    ch = db.get(ChannelProfile, channel_id)
    if ch is None or ch.deleted_at is not None:
        raise APIException(404, "CHANNEL_NOT_FOUND", "Kanal profili bulunamadı")
    ch.deleted_at = datetime.now(UTC)
    ch.is_active = False
    record_audit(db, action="channel.soft_delete", entity_type="channel_profile", entity_id=ch.id, actor=actor)
    db.commit()
    return {"deleted": True, "id": channel_id}


# --- Models & Lemonade Integration ---


@router.get("/models")
def list_models(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(ModelRegistry).order_by(desc(ModelRegistry.downloaded), ModelRegistry.id.asc())).scalars().all()
    return {
        "data": [
            {
                "id": m.id,
                "provider": m.provider,
                "recipe": m.recipe,
                "checkpoint": m.checkpoint,
                "size_gb": m.size_gb,
                "context_length": m.context_length,
                "supports_json": m.supports_json,
                "supports_vision": m.supports_vision,
                "local_only": m.local_only,
                "downloaded": m.downloaded,
                "license_name": m.license_name,
                "vram_profile_mb": m.vram_profile_mb,
                "last_test_status": m.last_test_status,
                "last_test_latency_ms": m.last_test_latency_ms,
                "last_tested_at": m.last_tested_at.isoformat() if m.last_tested_at else None,
                "metadata": m.metadata_json,
            }
            for m in rows
        ]
    }


@router.post("/models/sync")
def sync_models(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.model_router import ModelRouter

    mr = ModelRouter()
    res = mr.sync_model_registry(db)
    record_audit(
        db,
        action="models.sync",
        entity_type="model_registry",
        entity_id="lemonade",
        actor=actor,
        detail={"count": res["synced_models"], "healthy": res["healthy"]},
    )
    db.commit()
    return {"synced_count": res["synced_models"], **res}


@router.post("/models/{model_id}/test")
def test_model(model_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.model_router import LemonadeError, ModelRouter

    mr = ModelRouter()
    reg = db.get(ModelRegistry, model_id)
    is_vision = bool(reg.supports_vision) if reg else ("vl" in model_id.lower() or "vision" in model_id.lower())
    result: dict[str, Any]
    if is_vision:
        probe = mr.probe_vision(model_id=model_id)
        result = probe.to_dict()
        status_tag = "pass" if probe.supported else probe.status.lower()
        latency_ms = probe.latency_ms
    else:
        try:
            comp = mr.lemonade.chat_completion(
                model=model_id,
                messages=[
                    {"role": "system", "content": 'Respond ONLY with valid JSON: {"ok": true}'},
                    {"role": "user", "content": "ping"},
                ],
                temperature=0.0,
                max_tokens=32,
                timeout_sec=120.0,
            )
            status_tag = "pass"
            latency_ms = comp.latency_ms
            result = {
                "status": "pass",
                "model_id": comp.model_id,
                "latency_ms": comp.latency_ms,
                "content": comp.content[:200],
                "total_tokens": comp.total_tokens,
            }
        except LemonadeError as exc:
            status_tag = "fail"
            latency_ms = None
            result = {"status": "fail", "model_id": model_id, "error": str(exc)}

    if reg is not None:
        reg.last_test_status = status_tag
        reg.last_test_latency_ms = latency_ms
        reg.last_tested_at = datetime.now(UTC)
    record_audit(db, action="models.test", entity_type="model_registry", entity_id=model_id, actor=actor, detail=result)
    db.commit()
    return result


@router.post("/models/unload")
def unload_models(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.gpu_orchestrator import unload_all_gpu_consumers

    report = unload_all_gpu_consumers(include_lemonade=True, include_tts=True)
    ok = bool(report.get("lemonade", {}).get("unloaded", False) or report.get("tts_unloaded", False))
    record_audit(db, action="models.unload", entity_type="model_registry", entity_id="gpu_all", actor=actor, detail=report)
    db.commit()
    return {"unloaded": ok, "detail": report}


# --- Agents & Versioned Prompts ---


@router.get("/agents")
def list_agents(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(AgentDefinition).order_by(AgentDefinition.role.asc())).scalars().all()
    return {
        "data": [
            {
                "role": a.role,
                "display_name": a.display_name,
                "description": a.description,
                "default_model_id": a.default_model_id,
                "requires_vision": a.requires_vision,
                "temperature": a.temperature,
                "max_tokens": a.max_tokens,
                "timeout_sec": a.timeout_sec,
                "max_concurrency": a.max_concurrency,
                "schema_path": a.schema_path,
                "active_prompt_version": a.active_prompt_version,
                "enabled": a.enabled,
            }
            for a in rows
        ]
    }


@router.patch("/agents/{role}")
def update_agent(role: str, body: AgentPatch, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    agent = db.get(AgentDefinition, role)
    if agent is None:
        raise APIException(404, "AGENT_NOT_FOUND", f"Ajan bulunamadı: {role}")
    updates = body.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(agent, k, v)
    record_audit(db, action="agent.update", entity_type="agent_definition", entity_id=role, actor=actor, detail=updates)
    db.commit()
    return {"role": agent.role, "updated": updates}


@router.get("/agents/{role}/prompts")
def list_agent_prompts(role: str, _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = (
        db.execute(select(PromptVersion).where(PromptVersion.agent_role == role).order_by(desc(PromptVersion.created_at)))
        .scalars()
        .all()
    )
    return {
        "data": [
            {
                "id": p.id,
                "version": p.version,
                "content": p.content,
                "content_sha256": p.content_sha256,
                "approved_by_user": p.approved_by_user,
                "notes": p.notes,
                "created_at": p.created_at.isoformat(),
            }
            for p in rows
        ]
    }


@router.post("/agents/{role}/prompts", status_code=201)
def create_agent_prompt(
    role: str,
    body: PromptVersionCreate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    agent = db.get(AgentDefinition, role)
    if agent is None:
        raise APIException(404, "AGENT_NOT_FOUND", f"Ajan bulunamadı: {role}")
    if not body.approved_by_user:
        raise APIException(400, "USER_APPROVAL_REQUIRED", "Prompt değişikliği kullanıcı onayı gerektirir.")
    sha = hashlib.sha256(body.content.encode("utf-8")).hexdigest()
    pv = PromptVersion(
        agent_role=role,
        version=body.version,
        content=body.content,
        content_sha256=sha,
        approved_by_user=True,
        notes=body.notes,
    )
    db.add(pv)
    agent.active_prompt_version = body.version
    record_audit(db, action="prompt.create", entity_type="agent_definition", entity_id=role, actor=actor, new_state=body.version)
    db.commit()
    return {"id": pv.id, "role": role, "version": pv.version, "sha256": sha}


# --- Trends ---


@router.get("/trends")
def list_trends(
    status: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(TrendSignal)
    count_stmt = select(func.count(TrendSignal.id))
    if status:
        stmt = stmt.where(TrendSignal.status == status)
        count_stmt = count_stmt.where(TrendSignal.status == status)
    total = db.execute(count_stmt).scalar_one()
    rows = (
        db.execute(stmt.order_by(desc(TrendSignal.collected_at)).offset((page - 1) * page_size).limit(page_size))
        .scalars()
        .all()
    )
    return {
        "data": [
            {
                "id": t.id,
                "topic": t.topic,
                "source": t.source,
                "source_url": t.source_url,
                "source_time": t.source_time.isoformat() if t.source_time else None,
                "collected_at": t.collected_at.isoformat(),
                "region": t.region,
                "language": t.language,
                "metric_name": t.metric_name,
                "metric_value": t.metric_value,
                "evidence_text": t.evidence_text,
                "sample_size": t.sample_size,
                "confidence": t.confidence,
                "permission_status": t.permission_status,
                "score": t.score,
                "status": t.status,
            }
            for t in rows
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        },
    }


@router.post("/trends/ingest")
def ingest_trends(
    offline_evergreen: bool = False,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.agents.trend_radar import TrendRadarService

    radar = TrendRadarService()
    ch = db.execute(select(ChannelProfile).where(ChannelProfile.deleted_at.is_(None)).limit(1)).scalar_one_or_none()
    if offline_evergreen:
        sigs = radar.generate_evergreen_fallback(channel=ch, count=4, db=db)
        result = {"mode": "evergreen_fallback", "inserted": len(sigs), "signals": sigs}
    else:
        # Permitted public science/design RSS feeds with automatic evergreen fallback if unreachable
        permitted_feeds = [
            "https://www.nasa.gov/rss/dyn/breaking_news.rss",
            "https://feeds.feedburner.com/sciencedaily/top_science",
        ]
        res = radar.collect_rss_feeds(permitted_feeds, db=db, channel=ch, fallback_to_evergreen=True)
        result = {"mode": res.mode, "inserted": len(res.signals), "evergreen_fallback_used": res.evergreen_fallback_used, "sources": [s.to_dict() for s in res.sources]}
    record_audit(db, action="trends.ingest", entity_type="trend_signal", entity_id="batch", actor=actor, detail={"mode": result["mode"], "inserted": result["inserted"]})
    db.commit()
    return result


@router.post("/trends/manual", status_code=201)
def create_manual_trend(
    body: TrendManualCreate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if body.source_url:
        try:
            validate_outbound_url(body.source_url, allow_local_service=False)
        except SecurityError as exc:
            raise APIException(400, "INVALID_SOURCE_URL", str(exc)) from exc
    clean_topic, flags = sanitize_untrusted_text(body.topic, max_length=240)
    clean_ev, ev_flags = sanitize_untrusted_text(body.evidence_text or "", max_length=2000)
    fp = hashlib.sha256(f"{body.source}|{clean_topic.lower()}|{body.region}".encode()).hexdigest()
    existing = db.execute(select(TrendSignal).where(TrendSignal.fingerprint == fp)).scalar_one_or_none()
    if existing:
        return {"id": existing.id, "duplicate": True, "topic": existing.topic}
    sig = TrendSignal(
        topic=clean_topic,
        source=body.source,
        source_url=body.source_url,
        region=body.region,
        language=body.language,
        evidence_text=clean_ev or None,
        confidence=0.65,
        permission_status="user_supplied",
        score=72.0,
        status="saved",
        fingerprint=fp,
        raw_metadata={"injection_flags": flags + ev_flags},
    )
    db.add(sig)
    record_audit(db, action="trends.manual_add", entity_type="trend_signal", entity_id=sig.id, actor=actor)
    db.commit()
    return {"id": sig.id, "topic": sig.topic, "injection_flags": flags + ev_flags}


@router.patch("/trends/{trend_id}")
def patch_trend(trend_id: str, body: TrendPatch, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    sig = db.get(TrendSignal, trend_id)
    if sig is None:
        raise APIException(404, "TREND_NOT_FOUND", "Trend sinyali bulunamadı")
    sig.status = body.status
    record_audit(db, action="trends.update", entity_type="trend_signal", entity_id=sig.id, actor=actor, new_state=body.status)
    db.commit()
    return {"id": sig.id, "status": sig.status}


# --- Productions & Jobs ---


def _enqueue_production(db: Session, body: ProductionCreate, actor: str) -> tuple[Production, Job]:
    channel: ChannelProfile | None = None
    if body.channel_id:
        channel = db.get(ChannelProfile, body.channel_id)
        if channel is None or channel.deleted_at is not None:
            raise APIException(404, "CHANNEL_NOT_FOUND", "Seçilen kanal bulunamadı")
    else:
        channel = db.execute(select(ChannelProfile).where(ChannelProfile.deleted_at.is_(None)).limit(1)).scalar_one_or_none()
        if channel is None:
            raise APIException(400, "NO_CHANNEL", "Önce bir kanal profili oluşturun")

    idem_key = body.idempotency_key or f"prod:{uuid.uuid4()}"
    existing_job = db.execute(select(Job).where(Job.idempotency_key == idem_key)).scalar_one_or_none()
    if existing_job and existing_job.production_id:
        existing_prod = db.get(Production, existing_job.production_id)
        assert existing_prod is not None
        return existing_prod, existing_job

    # Snapshot active settings & prompt versions at job start (never silently mutate in-flight jobs)
    qc_row = db.get(LocalSetting, "system.qc_thresholds")
    active_strat = db.execute(
        select(StrategyVersion)
        .where(StrategyVersion.channel_id == channel.id, StrategyVersion.status == "active")
        .order_by(desc(StrategyVersion.version_number))
        .limit(1)
    ).scalar_one_or_none()
    agents = db.execute(select(AgentDefinition)).scalars().all()
    snapshot = {
        "qc_thresholds": qc_row.value_json if qc_row else {},
        "agent_versions": {a.role: {"model": a.default_model_id, "prompt_version": a.active_prompt_version} for a in agents},
        "channel_palette": channel.brand_palette,
        "voice_mode": body.voice_mode,
        "use_llm": body.use_llm,
    }

    # Enforce Story Mode isolation: legacy 2D HUD/infographic templates are disabled for narrative/story productions
    story_categories = {"story", "story_mode", "mystery", "mystery_thriller", "interactive_story", "thriller", "drama"}
    if (body.category or "").strip().lower() in story_categories and body.engine_type in {"animation_2d", "hud_infographic", "infographic"}:
        raise APIException(
            400,
            "LEGACY_HUD_DISABLED_IN_STORY_MODE",
            "Eski basit HUD/infografik modu Hikâye Modu'nda devre dışıdır. Çok-planlı sinematik karakter motoru için /api/v1/story/episodes/{id}/render veya Hikâye Stüdyosu'nu kullanın.",
        )

    clean_title, _ = sanitize_untrusted_text(body.title, max_length=240)
    clean_brief, _ = sanitize_untrusted_text(body.brief_text, max_length=4000)

    prod = Production(
        channel_id=channel.id,
        title=clean_title,
        brief_text=clean_brief,
        category=body.category,
        language=body.language,
        target_duration_sec=body.target_duration_sec,
        render_profile=body.render_profile,
        engine_type=body.engine_type,
        template_name=body.template_name,
        seed=body.seed,
        status=ProductionStatus.IDEA.value,
        current_revision=1,
        max_revisions=int(channel.quality_policy.get("max_revisions", 3)),
        strategy_version_id=active_strat.id if active_strat else None,
        config_snapshot=snapshot,
    )
    db.add(prod)
    db.flush()

    rev = ProductionRevision(
        production_id=prod.id,
        revision_number=1,
        target_stage="full",
        reason="Initial production run",
    )
    db.add(rev)

    job = Job(
        production_id=prod.id,
        job_type="full_pipeline",
        status=JobStatus.QUEUED.value,
        priority=body.priority,
        idempotency_key=idem_key,
        payload_json={
            "production_id": prod.id,
            "revision_number": 1,
            "target_stage": "full",
            "use_llm": body.use_llm,
            "voice_mode": body.voice_mode,
        },
        requires_gpu=(body.engine_type != "animation_2d"),
    )
    db.add(job)
    db.flush()

    record_audit(db, action="production.create", entity_type="production", entity_id=prod.id, actor=actor, new_state=prod.status)
    emit_job_event(db, job_id=job.id, production_id=prod.id, event_type="job.queued", stage="queued", message=f"Yeni üretim kuyruğa alındı: {prod.title}")
    return prod, job


@router.get("/productions")
def list_productions(
    status: str | None = None,
    channel_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Production).where(Production.deleted_at.is_(None))
    count_stmt = select(func.count(Production.id)).where(Production.deleted_at.is_(None))
    if status:
        stmt = stmt.where(Production.status == status)
        count_stmt = count_stmt.where(Production.status == status)
    if channel_id:
        stmt = stmt.where(Production.channel_id == channel_id)
        count_stmt = count_stmt.where(Production.channel_id == channel_id)

    total = db.execute(count_stmt).scalar_one()
    rows = db.execute(stmt.order_by(desc(Production.created_at)).offset((page - 1) * page_size).limit(page_size)).scalars().all()
    items = []
    for p in rows:
        latest_qc = (
            db.execute(select(QCReport).where(QCReport.production_id == p.id).order_by(desc(QCReport.created_at)).limit(1))
            .scalar_one_or_none()
        )
        items.append(_serialize_production(p, latest_qc))
    return {
        "data": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        },
    }


@router.post("/productions", status_code=202)
def create_production(body: ProductionCreate, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    prod, job = _enqueue_production(db, body, actor)
    db.commit()
    return {
        "production": _serialize_production(prod),
        "job_id": job.id,
        "job_status": job.status,
    }


@router.post("/productions/batch", status_code=202)
def create_batch_productions(
    body: BatchProductionCreate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    results = []
    for item in body.items:
        prod, job = _enqueue_production(db, item, actor)
        results.append({"production_id": prod.id, "job_id": job.id, "title": prod.title})
    db.commit()
    return {"created": results, "count": len(results)}


@router.get("/productions/{production_id}")
def get_production(production_id: str, _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    prod = db.get(Production, production_id)
    if prod is None or prod.deleted_at is not None:
        raise APIException(404, "PRODUCTION_NOT_FOUND", "Üretim kaydı bulunamadı")
    revs = (
        db.execute(select(ProductionRevision).where(ProductionRevision.production_id == prod.id).order_by(ProductionRevision.revision_number.asc()))
        .scalars()
        .all()
    )
    artifacts = (
        db.execute(select(Artifact).where(Artifact.production_id == prod.id).order_by(desc(Artifact.created_at))).scalars().all()
    )
    latest_qc = (
        db.execute(select(QCReport).where(QCReport.production_id == prod.id).order_by(desc(QCReport.created_at)).limit(1))
        .scalar_one_or_none()
    )
    data = _serialize_production(prod, latest_qc)
    data["revisions"] = [
        {
            "id": r.id,
            "revision_number": r.revision_number,
            "target_stage": r.target_stage,
            "reason": r.reason,
            "script": r.script_json,
            "storyboard": r.storyboard_json,
            "scene_dsl": r.scene_dsl_json,
            "master_sha256": r.master_sha256,
            "created_at": r.created_at.isoformat(),
        }
        for r in revs
    ]
    data["artifacts"] = [
        {
            "id": a.id,
            "revision_number": a.revision_number,
            "artifact_type": a.artifact_type,
            "mime_type": a.mime_type,
            "size_bytes": a.size_bytes,
            "sha256": a.sha256,
            "parent_artifact_id": a.parent_artifact_id,
            "metadata": a.metadata_json,
            "preview_url": f"/api/v1/artifacts/{a.id}/preview",
            "download_url": f"/api/v1/artifacts/{a.id}/download",
            "created_at": a.created_at.isoformat(),
        }
        for a in artifacts
    ]
    return data


@router.patch("/productions/{production_id}")
def update_production(
    production_id: str,
    body: ProductionUpdate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    prod = db.get(Production, production_id)
    if prod is None or prod.deleted_at is not None:
        raise APIException(404, "PRODUCTION_NOT_FOUND", "Üretim kaydı bulunamadı")
    if body.title is not None:
        prod.title = body.title
    if body.brief_text is not None:
        prod.brief_text = body.brief_text
    latest_rev = (
        db.execute(
            select(ProductionRevision)
            .where(ProductionRevision.production_id == prod.id)
            .order_by(desc(ProductionRevision.revision_number))
            .limit(1)
        )
        .scalar_one_or_none()
    )
    if latest_rev:
        if body.script_json is not None:
            latest_rev.script_json = body.script_json
        if body.storyboard_json is not None:
            latest_rev.storyboard_json = body.storyboard_json
    record_audit(db, action="production.update", entity_type="production", entity_id=prod.id, actor=actor)
    db.commit()
    return _serialize_production(prod)


@router.post("/productions/{production_id}/revise", status_code=202)
def revise_production(
    production_id: str,
    body: ProductionReviseRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    prod = db.get(Production, production_id)
    if prod is None or prod.deleted_at is not None:
        raise APIException(404, "PRODUCTION_NOT_FOUND", "Üretim kaydı bulunamadı")
    if prod.current_revision >= prod.max_revisions + 1:
        raise APIException(
            409,
            "REVISION_LIMIT_REACHED",
            f"Maksimum otomatik/hedefli revizyon sınırına ({prod.max_revisions}) ulaşıldı.",
        )

    parent_rev = (
        db.execute(
            select(ProductionRevision)
            .where(ProductionRevision.production_id == prod.id, ProductionRevision.revision_number == prod.current_revision)
            .limit(1)
        )
        .scalar_one_or_none()
    )
    next_rev_num = prod.current_revision + 1
    prod.current_revision = next_rev_num
    prod.seed = prod.seed + body.seed_offset
    try:
        transition_production(db, prod, ProductionStatus.REVISION, actor=actor, reason=body.reason)
    except InvalidTransitionError:
        prod.status = ProductionStatus.REVISION.value

    rev = ProductionRevision(
        production_id=prod.id,
        revision_number=next_rev_num,
        parent_revision_id=parent_rev.id if parent_rev else None,
        target_stage=body.target_stage,
        reason=body.reason,
        script_json=parent_rev.script_json if parent_rev else None,
        storyboard_json=parent_rev.storyboard_json if parent_rev else None,
        scene_dsl_json=parent_rev.scene_dsl_json if parent_rev else None,
    )
    db.add(rev)

    job = Job(
        production_id=prod.id,
        job_type="targeted_revision",
        status=JobStatus.QUEUED.value,
        priority=40,
        idempotency_key=f"rev:{prod.id}:{next_rev_num}",
        payload_json={
            "production_id": prod.id,
            "revision_number": next_rev_num,
            "target_stage": body.target_stage,
            "reason": body.reason,
        },
        requires_gpu=(prod.engine_type != "animation_2d"),
    )
    db.add(job)
    db.flush()
    emit_job_event(
        db,
        job_id=job.id,
        production_id=prod.id,
        event_type="production.revision_queued",
        stage=body.target_stage,
        message=f"Revizyon #{next_rev_num} ({body.target_stage}) kuyruğa alındı: {body.reason}",
    )
    db.commit()
    return {"production_id": prod.id, "revision_number": next_rev_num, "job_id": job.id}


@router.get("/productions/{production_id}/qc")
def get_production_qc(production_id: str, _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    reports = (
        db.execute(select(QCReport).where(QCReport.production_id == production_id).order_by(desc(QCReport.created_at)))
        .scalars()
        .all()
    )
    out = []
    for rep in reports:
        findings = db.execute(select(QCFinding).where(QCFinding.qc_report_id == rep.id)).scalars().all()
        out.append(
            {
                "id": rep.id,
                "revision_number": rep.revision_number,
                "artifact_id": rep.artifact_id,
                "artifact_sha256": rep.artifact_sha256,
                "technical_pass": rep.technical_pass,
                "rights_pass": rep.rights_pass,
                "policy_pass": rep.policy_pass,
                "vlm_available": rep.vlm_available,
                "evidence_complete": rep.evidence_complete,
                "creative_score": rep.creative_score,
                "viral_heuristic_score": rep.viral_heuristic_score,
                "viral_score_disclaimer": "Heuristic kalite/etkileşim puanıdır; gerçek viral olma olasılığı veya izlenme garantisi değildir.",
                "confidence": rep.confidence,
                "decision": rep.decision,
                "recommended_fix_stage": rep.recommended_fix_stage,
                "technical_metrics": rep.technical_metrics_json,
                "viral_breakdown": rep.viral_breakdown_json,
                "sampled_frames": rep.sampled_frames_json,
                "summary": rep.summary,
                "created_at": rep.created_at.isoformat(),
                "findings": [
                    {
                        "id": f.id,
                        "category": f.category,
                        "severity": f.severity,
                        "timestamp_ms": f.timestamp_ms,
                        "frame_id": f.frame_id,
                        "description": f.description,
                        "fix_stage": f.fix_stage,
                        "confidence": f.confidence,
                        "evidence": f.evidence_json,
                    }
                    for f in findings
                ],
            }
        )
    return {"data": out}


# --- Jobs (Unified 4.0 Persistent Queue) ---


@router.get("/jobs/active-capsule")
def get_active_job_capsule(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return currently running or top queued job for the 4.0 Top Dynamic Capsule across all screens."""
    from services.production.queue_worker import compute_queue_positions, serialize_unified_job

    positions = compute_queue_positions(db)
    active = (
        db.execute(
            select(Job)
            .where(Job.status.in_((JobStatus.RUNNING.value, JobStatus.LEASED.value, JobStatus.PAUSE_REQUESTED.value, JobStatus.CANCEL_REQUESTED.value)))
            .order_by(desc(Job.updated_at))
            .limit(1)
        )
        .scalar_one_or_none()
    )
    queued_count = len(positions)
    if active is None and queued_count > 0:
        first_id = next(iter(positions.keys()))
        active = db.get(Job, first_id)
    return {
        "has_active": active is not None,
        "queued_count": queued_count,
        "active_job": serialize_unified_job(db, active, queue_position=positions.get(active.id)) if active else None,
    }


@router.get("/jobs")
def list_jobs(
    status: str | None = None,
    job_type: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, serialize_unified_job

    stmt = select(Job)
    count_stmt = select(func.count(Job.id))
    if status:
        stmt = stmt.where(Job.status == status)
        count_stmt = count_stmt.where(Job.status == status)
    if job_type:
        stmt = stmt.where(Job.job_type == job_type)
        count_stmt = count_stmt.where(Job.job_type == job_type)
    total = db.execute(count_stmt).scalar_one()
    rows = db.execute(stmt.order_by(desc(Job.created_at)).offset((page - 1) * page_size).limit(page_size)).scalars().all()
    positions = compute_queue_positions(db)
    active_count = db.execute(select(func.count(Job.id)).where(Job.status.in_(("RUNNING", "LEASED")))).scalar_one()
    return {
        "data": [serialize_unified_job(db, j, queue_position=positions.get(j.id)) for j in rows],
        "summary": {
            "total": total,
            "active_running": active_count,
            "queued": len(positions),
            "max_gpu_workers": 1,
        },
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        },
    }


@router.get("/jobs/worker-status")
def api_get_worker_status(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import get_worker_diagnostics

    return get_worker_diagnostics(db)


@router.post("/jobs/worker/start-repair")
def api_start_or_repair_worker(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import get_queue_worker, get_worker_diagnostics, reconcile_crashed_jobs, set_global_queue_paused

    rec = reconcile_crashed_jobs(db, actor=actor)
    set_global_queue_paused(db, paused=False, actor=actor)
    w = get_queue_worker()
    w.start()
    w.notify()
    return {"ok": True, "reconciled": rec, "worker": get_worker_diagnostics(db)}


@router.post("/jobs/queue/pause")
def api_pause_global_queue(
    body: dict[str, Any] | None = None,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.production.queue_worker import set_global_queue_paused

    reason = str((body or {}).get("reason") or "Kullanıcı tüm kuyruğu duraklattı")
    return set_global_queue_paused(db, paused=True, reason=reason, actor=actor)


@router.post("/jobs/queue/resume")
def api_resume_global_queue(
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.production.queue_worker import set_global_queue_paused

    return set_global_queue_paused(db, paused=False, actor=actor)


@router.post("/jobs/reorder")
def api_reorder_queued_jobs(
    body: dict[str, Any],
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.production.queue_worker import reorder_queued_jobs

    job_ids = body.get("job_ids")
    if not isinstance(job_ids, list) or not job_ids:
        raise APIException(422, "INVALID_JOB_IDS", "Sıralamak için job_ids listesi gereklidir.")
    return reorder_queued_jobs(db, [str(x) for x in job_ids], actor=actor)


@router.delete("/jobs/history")
def api_clear_finished_job_history(
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Clear finished (SUCCEEDED/FAILED/CANCELLED) job log rows ONLY — NEVER deletes videos or Library bundles!"""
    terminal = (JobStatus.SUCCEEDED.value, JobStatus.FAILED.value, JobStatus.CANCELLED.value)
    rows = db.execute(select(Job).where(Job.status.in_(terminal))).scalars().all()
    count = len(rows)
    for j in rows:
        db.delete(j)
    record_audit(db, action="queue.clear_history", entity_type="queue", entity_id="history", actor=actor, detail={"deleted_job_rows": count, "media_touched": False})
    db.commit()
    return {"ok": True, "cleared_jobs": count, "deleted_jobs": count, "videos_deleted": 0}


# --- Video Wizard Drafts & Reusable Presets (NEVER auto-starts render!) ---


@router.get("/drafts")
def api_list_video_drafts(
    is_preset: bool | None = None,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.models import VideoDraft

    stmt = select(VideoDraft).order_by(desc(VideoDraft.updated_at))
    if is_preset is not None:
        stmt = stmt.where(VideoDraft.is_preset.is_(is_preset))
    rows = db.execute(stmt.limit(100)).scalars().all()
    return {
        "ok": True,
        "drafts": [
            {
                "id": d.id,
                "title": d.title,
                "control_mode": d.control_mode,
                "channel_id": d.channel_id,
                "is_preset": d.is_preset,
                "config": d.config_json,
                "locked_fields": d.locked_fields_json,
                "created_at": d.created_at.isoformat(),
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
            for d in rows
        ],
    }


@router.post("/drafts", status_code=201)
def api_create_video_draft(
    body: dict[str, Any],
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.models import VideoDraft

    raw_mode = body.get("control_mode") or body.get("mode") or "manual"
    raw_cfg = body.get("config") if isinstance(body.get("config"), dict) else (body.get("data") if isinstance(body.get("data"), dict) else {})
    raw_locks = body.get("locked_fields")
    if isinstance(raw_locks, dict):
        locks_list = [str(k) for k, v in raw_locks.items() if v]
    elif isinstance(raw_locks, list):
        locks_list = [str(x) for x in raw_locks]
    else:
        locks_list = []

    d = VideoDraft(
        title=str(body.get("title") or "Yeni Video Taslağı").strip()[:240],
        control_mode=str(raw_mode) if raw_mode in ("manual", "assisted", "auto") else "manual",
        channel_id=str(body.get("channel_id") or "") or None,
        step_index=int(body.get("step_index") or 0),
        is_preset=bool(body.get("is_preset", False)),
        config_json=dict(raw_cfg),
        locked_fields_json=locks_list,
    )
    db.add(d)
    db.flush()
    record_audit(db, action="draft.save", entity_type="video_draft", entity_id=d.id, actor=actor, detail={"title": d.title, "is_preset": d.is_preset})
    db.commit()
    return {
        "ok": True,
        "id": d.id,
        "title": d.title,
        "control_mode": d.control_mode,
        "channel_id": d.channel_id,
        "step_index": d.step_index,
        "is_preset": d.is_preset,
        "config": d.config_json,
        "locked_fields": d.locked_fields_json,
        "production_started": False,
    }


@router.put("/drafts/{draft_id}")
def api_update_video_draft(
    draft_id: str,
    body: dict[str, Any],
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.models import VideoDraft

    d = db.get(VideoDraft, draft_id)
    if d is None:
        raise APIException(404, "DRAFT_NOT_FOUND", "Taslak bulunamadı")
    if body.get("title") is not None:
        d.title = str(body["title"]).strip()[:240]
    if body.get("control_mode") in ("manual", "assisted", "auto"):
        d.control_mode = str(body["control_mode"])
    if "channel_id" in body:
        d.channel_id = str(body["channel_id"] or "") or None
    if "is_preset" in body:
        d.is_preset = bool(body["is_preset"])
    if isinstance(body.get("config"), dict):
        d.config_json = dict(body["config"])
    if isinstance(body.get("locked_fields"), list):
        d.locked_fields_json = [str(x) for x in body["locked_fields"]]
    record_audit(db, action="draft.update", entity_type="video_draft", entity_id=d.id, actor=actor)
    db.commit()
    return {"ok": True, "id": d.id, "title": d.title, "control_mode": d.control_mode, "config": d.config_json, "locked_fields": d.locked_fields_json, "is_preset": d.is_preset}


@router.post("/drafts/{draft_id}/duplicate", status_code=201)
def api_duplicate_video_draft(
    draft_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.models import VideoDraft

    src = db.get(VideoDraft, draft_id)
    if src is None:
        raise APIException(404, "DRAFT_NOT_FOUND", "Taslak bulunamadı")
    copy_d = VideoDraft(
        title=f"{src.title[:220]} (Kopya)",
        control_mode=src.control_mode,
        channel_id=src.channel_id,
        is_preset=False,
        config_json=dict(src.config_json or {}),
        locked_fields_json=list(src.locked_fields_json or []),
    )
    db.add(copy_d)
    db.flush()
    record_audit(db, action="draft.duplicate", entity_type="video_draft", entity_id=copy_d.id, actor=actor, detail={"source_id": src.id})
    db.commit()
    return {"ok": True, "id": copy_d.id, "title": copy_d.title, "control_mode": copy_d.control_mode, "config": copy_d.config_json, "locked_fields": copy_d.locked_fields_json}


@router.delete("/drafts/{draft_id}")
def api_delete_video_draft(
    draft_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.models import VideoDraft

    d = db.get(VideoDraft, draft_id)
    if d is None:
        raise APIException(404, "DRAFT_NOT_FOUND", "Taslak bulunamadı")
    db.delete(d)
    record_audit(db, action="draft.delete", entity_type="video_draft", entity_id=draft_id, actor=actor)
    db.commit()
    return {"ok": True, "deleted_id": draft_id}


@router.get("/jobs/{job_id}")
@router.get("/jobs/{job_id}/detail")
def get_job(job_id: str, _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, serialize_unified_job

    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    positions = compute_queue_positions(db)
    attempts = db.execute(select(JobAttempt).where(JobAttempt.job_id == job_id).order_by(JobAttempt.attempt_number.asc())).scalars().all()
    events = db.execute(select(JobEvent).where(JobEvent.job_id == job_id).order_by(JobEvent.id.asc()).limit(100)).scalars().all()
    data = serialize_unified_job(db, job, queue_position=positions.get(job.id), include_logs=True)
    data["attempts"] = [
        {
            "id": a.id,
            "attempt_number": a.attempt_number,
            "worker_id": a.worker_id,
            "status": a.status,
            "started_at": a.started_at.isoformat(),
            "finished_at": a.finished_at.isoformat() if a.finished_at else None,
            "duration_ms": a.duration_ms,
            "peak_vram_mb": a.peak_vram_mb,
            "error_class": a.error_class,
            "error_detail": a.error_detail,
        }
        for a in attempts
    ]
    data["events"] = [
        {"id": e.id, "event_type": e.event_type, "stage": e.stage, "message": e.message, "created_at": e.created_at.isoformat()}
        for e in events
    ]
    return data


@router.post("/jobs/{job_id}/pause")
def pause_job(job_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, serialize_unified_job

    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    target = JobStatus.PAUSED if job.status == JobStatus.QUEUED.value else JobStatus.PAUSE_REQUESTED
    try:
        transition_job(db, job, target, actor=actor, reason="user_pause")
    except InvalidTransitionError as exc:
        raise APIException(409, "INVALID_TRANSITION", str(exc)) from exc
    db.commit()
    return serialize_unified_job(db, job, queue_position=compute_queue_positions(db).get(job.id))


@router.post("/jobs/{job_id}/resume")
def resume_job(job_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, get_queue_worker, serialize_unified_job

    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    try:
        transition_job(db, job, JobStatus.QUEUED, actor=actor, reason="user_resume")
    except InvalidTransitionError as exc:
        raise APIException(409, "INVALID_TRANSITION", str(exc)) from exc
    job.lease_owner = None
    job.lease_expires_at = None
    cp_path = get_settings().resolved_media_root / "work" / job.id / "checkpoint.json"
    if cp_path.is_file():
        try:
            import json as _json

            cp_data = _json.loads(cp_path.read_text(encoding="utf-8"))
            res_cur = dict(job.result_json or {})
            res_cur["_resume_checkpoint"] = cp_data
            job.result_json = res_cur
        except Exception:
            pass
    emit_job_event(db, job_id=job.id, event_type="job.resumed", stage=job.current_stage, message="İş kaldığı aşamadan yeniden sıraya alındı.")
    db.commit()
    get_queue_worker().notify()
    return serialize_unified_job(db, job, queue_position=compute_queue_positions(db).get(job.id))


@router.post("/jobs/{job_id}/priority")
def update_job_priority(
    job_id: str,
    priority: int = Query(..., ge=1, le=100),
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, serialize_unified_job

    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    old_prio = job.priority
    job.priority = int(priority)
    record_audit(db, action="job.priority", entity_type="job", entity_id=job.id, actor=actor, old_state=str(old_prio), new_state=str(job.priority))
    db.commit()
    return serialize_unified_job(db, job, queue_position=compute_queue_positions(db).get(job.id))


@router.post("/jobs/{job_id}/open-folder")
def get_job_output_folder(job_id: str, _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return validated local output folder path for the job (never opens arbitrary external paths)."""
    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    res = dict(job.result_json or {})
    out_dir = res.get("output_dir")
    if not out_dir and res.get("bundle_id"):
        from vf_core.models import PublishBundle

        b = db.get(PublishBundle, str(res["bundle_id"]))
        if b and b.video_path:
            out_dir = str(Path(b.video_path).parent)
    if not out_dir and res.get("master_mp4"):
        out_dir = str(Path(str(res["master_mp4"])).parent)
    if not out_dir or not Path(out_dir).exists():
        raise APIException(404, "OUTPUT_FOLDER_MISSING", "Bu iş için diskte henüz çıktı klasörü oluşmamış.")
    settings = get_settings()
    allowed_roots = (settings.app_root.resolve(), settings.resolved_media_root.resolve())
    out_resolved = Path(out_dir).resolve()
    resolved: Path | None = None
    for root in allowed_roots:
        try:
            rel = out_resolved.relative_to(root)
            resolved = safe_resolve_under(root, str(rel))
            break
        except (ValueError, SecurityError):
            continue
    if resolved is None:
        raise APIException(403, "PATH_DENIED", "Çıktı klasörü izinli depolama kökleri dışında.")
    opened_explorer = False
    if "PYTEST_CURRENT_TEST" not in os.environ and hasattr(os, "startfile"):
        try:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            opened_explorer = True
        except OSError:
            opened_explorer = False
    return {"job_id": job.id, "output_dir": str(resolved), "exists": True, "opened_in_explorer": opened_explorer}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, get_queue_worker, serialize_unified_job

    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    target = JobStatus.CANCEL_REQUESTED if job.status in (JobStatus.LEASED.value, JobStatus.RUNNING.value) else JobStatus.CANCELLED
    try:
        transition_job(db, job, target, actor=actor, reason="user_cancel")
    except InvalidTransitionError as exc:
        raise APIException(409, "INVALID_TRANSITION", str(exc)) from exc
    db.commit()
    get_queue_worker().request_instant_cancel(job.id)
    return serialize_unified_job(db, job, queue_position=compute_queue_positions(db).get(job.id))


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    from services.production.queue_worker import compute_queue_positions, get_queue_worker, serialize_unified_job

    job = db.get(Job, job_id)
    if job is None:
        raise APIException(404, "JOB_NOT_FOUND", "İş bulunamadı")
    try:
        transition_job(db, job, JobStatus.QUEUED, actor=actor, reason="user_retry")
    except InvalidTransitionError as exc:
        raise APIException(409, "INVALID_TRANSITION", str(exc)) from exc
    job.error_code = None
    job.error_message = None
    job.next_retry_at = None
    job.lease_owner = None
    job.lease_expires_at = None
    job.progress_pct = 0.0
    job.current_stage = "Konu analizi"
    if job.attempt_count >= job.max_attempts:
        job.max_attempts = job.attempt_count + 1
    db.commit()
    get_queue_worker().notify()
    return serialize_unified_job(db, job, queue_position=compute_queue_positions(db).get(job.id))


# --- Safe Registered Artifact Streaming (HTTP Range + Path Traversal Guard) ---


def _resolve_artifact_file(db: Session, artifact_id: str) -> tuple[Artifact, Path]:
    art = db.get(Artifact, artifact_id)
    if art is None:
        raise APIException(404, "ARTIFACT_NOT_FOUND", "Kayıtlı medya dosyası bulunamadı")
    settings = get_settings()
    storage_row = db.get(LocalSetting, "system.storage")
    media_root = Path(storage_row.value_json["media_root"]) if (storage_row and storage_row.value_json.get("media_root")) else settings.resolved_media_root
    try:
        resolved = safe_resolve_under(media_root, art.relative_path)
    except SecurityError as exc:
        raise APIException(403, "PATH_TRAVERSAL_BLOCKED", str(exc)) from exc
    if not resolved.exists() or not resolved.is_file():
        raise APIException(404, "ARTIFACT_FILE_MISSING", "Medya dosyası diskte bulunamadı")
    return art, resolved


@router.get("/artifacts/{artifact_id}/preview")
def preview_artifact(
    artifact_id: str,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Serve registered artifacts safely with HTTP Range (206 Partial Content) support for video scrubbing."""
    art, file_path = _resolve_artifact_file(db, artifact_id)
    file_size = file_path.stat().st_size
    mime = art.mime_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"

    if not range_header:
        return FileResponse(
            path=str(file_path),
            media_type=mime,
            headers={"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff"},
        )

    m = re.match(r"bytes=(\d+)-(\d*)", range_header)
    if not m:
        raise APIException(416, "INVALID_RANGE", "Geçersiz Range başlığı")
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else min(start + 2 * 1024 * 1024 - 1, file_size - 1)
    if start >= file_size or end >= file_size or start > end:
        raise APIException(416, "RANGE_NOT_SATISFIABLE", "İstenen bayt aralığı dosya boyutunu aşıyor")

    chunk_len = end - start + 1

    def file_iterator():
        with file_path.open("rb") as f:
            f.seek(start)
            remaining = chunk_len
            while remaining > 0:
                buf = f.read(min(65536, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                yield buf

    return StreamingResponse(
        file_iterator(),
        status_code=206,
        media_type=mime,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_len),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(
    artifact_id: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> FileResponse:
    art, file_path = _resolve_artifact_file(db, artifact_id)
    return FileResponse(
        path=str(file_path),
        media_type=art.mime_type or "application/octet-stream",
        filename=file_path.name,
        headers={"X-Content-Type-Options": "nosniff"},
    )


# --- Approvals (Immutable SHA-256 Binding + Hard QC Block Enforcement) ---


@router.get("/approvals")
def list_approvals(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(Approval).order_by(desc(Approval.created_at)).limit(100)).scalars().all()
    return {
        "data": [
            {
                "id": a.id,
                "entity_type": a.entity_type,
                "entity_id": a.entity_id,
                "artifact_sha256": a.artifact_sha256,
                "decision": a.decision,
                "actor": a.actor,
                "notes": a.notes,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
    }


@router.post("/approvals", status_code=201)
def create_approval(
    body: ApprovalCreate,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    resolved_sha = body.artifact_sha256

    if body.entity_type == "production":
        prod = db.get(Production, body.entity_id)
        if prod is None:
            raise APIException(404, "PRODUCTION_NOT_FOUND", "Üretim kaydı bulunamadı")
        latest_qc = (
            db.execute(select(QCReport).where(QCReport.production_id == prod.id).order_by(desc(QCReport.created_at)).limit(1))
            .scalar_one_or_none()
        )
        if body.decision == "approved":
            if latest_qc is None:
                raise APIException(409, "QC_REQUIRED", "Kalite kontrol raporu olmadan üretim onaylanamaz.")
            # CRITICAL RULE (Section 7.3): Manual approval CANNOT override technical hard fail or rights/policy block!
            if not latest_qc.technical_pass or not latest_qc.rights_pass or not latest_qc.policy_pass:
                raise APIException(
                    409,
                    "HARD_BLOCK_CANNOT_OVERRIDE",
                    "Teknik arıza veya hak/lisans/politika engeli manuel onayla aşılamaz; sorun çözülüp yeni QC çalıştırılmalıdır.",
                )
            if resolved_sha and resolved_sha != latest_qc.artifact_sha256:
                raise APIException(
                    409,
                    "ARTIFACT_HASH_MISMATCH",
                    "Onay yalnızca aynı artifact SHA-256 için geçerlidir; dosya değiştiyse yeniden QC gerekir.",
                )
            resolved_sha = latest_qc.artifact_sha256
            try:
                transition_production(db, prod, ProductionStatus.APPROVED, actor=actor, reason=body.notes or "manual_approval")
            except InvalidTransitionError:
                prod.status = ProductionStatus.APPROVED.value
        else:
            try:
                transition_production(db, prod, ProductionStatus.REVISION, actor=actor, reason=body.notes or "manual_rejected")
            except InvalidTransitionError:
                prod.status = ProductionStatus.REVISION.value

    appr = Approval(
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        artifact_sha256=resolved_sha,
        decision=body.decision,
        actor=actor,
        notes=body.notes,
    )
    db.add(appr)
    record_audit(
        db,
        action=f"approval.{body.decision}",
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        actor=actor,
        detail={"artifact_sha256": resolved_sha, "notes": body.notes},
    )
    db.commit()
    return {
        "id": appr.id,
        "entity_type": appr.entity_type,
        "entity_id": appr.entity_id,
        "artifact_sha256": appr.artifact_sha256,
        "decision": appr.decision,
        "created_at": appr.created_at.isoformat(),
    }


# --- Asset Licenses ---


@router.get("/licenses")
def list_licenses(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.execute(select(AssetLicense).order_by(AssetLicense.asset_id.asc())).scalars().all()
    return {
        "data": [
            {
                "id": lic.id,
                "asset_id": lic.asset_id,
                "asset_type": lic.asset_type,
                "name": lic.name,
                "source_url": lic.source_url,
                "license_spdx": lic.license_spdx,
                "version": lic.version,
                "sha256": lic.sha256,
                "attribution_required": lic.attribution_required,
                "attribution_text": lic.attribution_text,
                "commercial_allowed": lic.commercial_allowed,
                "derivative_allowed": lic.derivative_allowed,
                "license_uncertain": lic.license_uncertain,
                "notes": lic.notes,
            }
            for lic in rows
        ]
    }


@router.post("/licenses", status_code=201)
def create_license(body: LicenseCreate, actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    lic = AssetLicense(**body.model_dump())
    db.add(lic)
    record_audit(db, action="license.create", entity_type="asset_license", entity_id=body.asset_id, actor=actor)
    db.commit()
    return {"id": lic.id, "asset_id": lic.asset_id}
