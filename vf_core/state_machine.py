"""State machine guards, audit logging, and PostgreSQL SKIP LOCKED durable job queue."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from vf_core.enums import (
    ALLOWED_JOB_TRANSITIONS,
    ALLOWED_PRODUCTION_TRANSITIONS,
    ALLOWED_PUBLISH_TRANSITIONS,
    JobStatus,
    ProductionStatus,
    PublishStatus,
)
from vf_core.models import (
    AuditEvent,
    Job,
    JobAttempt,
    JobEvent,
    Production,
    PublishIntent,
)


class InvalidTransitionError(ValueError):
    """Raised when a forbidden state machine transition is attempted."""


def record_audit(
    db: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: str,
    actor: str = "system",
    old_state: str | None = None,
    new_state: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditEvent:
    ev = AuditEvent(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        old_state=old_state,
        new_state=new_state,
        detail_json=detail or {},
    )
    db.add(ev)
    return ev


def emit_job_event(
    db: Session,
    *,
    event_type: str,
    message: str,
    job_id: str | None = None,
    production_id: str | None = None,
    stage: str | None = None,
    payload: dict[str, Any] | None = None,
) -> JobEvent:
    ev = JobEvent(
        job_id=job_id,
        production_id=production_id,
        event_type=event_type,
        stage=stage,
        message=message,
        payload_json=payload or {},
    )
    db.add(ev)
    return ev


def transition_job(
    db: Session,
    job: Job,
    target: JobStatus,
    *,
    actor: str = "system",
    reason: str | None = None,
) -> Job:
    current = JobStatus(job.status)
    if current == target:
        return job
    if target not in ALLOWED_JOB_TRANSITIONS[current]:
        raise InvalidTransitionError(f"Job transition {current} -> {target} is forbidden")
    job.status = target.value
    job.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="job.transition",
        entity_type="job",
        entity_id=job.id,
        actor=actor,
        old_state=current.value,
        new_state=target.value,
        detail={"reason": reason} if reason else {},
    )
    emit_job_event(
        db,
        job_id=job.id,
        production_id=job.production_id,
        event_type="job.status",
        stage=job.current_stage,
        message=f"Job {current.value} -> {target.value}" + (f" ({reason})" if reason else ""),
        payload={"old_status": current.value, "new_status": target.value, "progress_pct": job.progress_pct},
    )
    return job


def transition_production(
    db: Session,
    production: Production,
    target: ProductionStatus,
    *,
    actor: str = "system",
    reason: str | None = None,
) -> Production:
    current = ProductionStatus(production.status)
    if current == target:
        return production
    if target not in ALLOWED_PRODUCTION_TRANSITIONS[current]:
        raise InvalidTransitionError(f"Production transition {current} -> {target} is forbidden")
    production.status = target.value
    production.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="production.transition",
        entity_type="production",
        entity_id=production.id,
        actor=actor,
        old_state=current.value,
        new_state=target.value,
        detail={"reason": reason} if reason else {},
    )
    return production


def transition_publish_intent(
    db: Session,
    intent: PublishIntent,
    target: PublishStatus,
    *,
    actor: str = "system",
    reason: str | None = None,
) -> PublishIntent:
    current = PublishStatus(intent.status)
    if current == target:
        return intent
    if target not in ALLOWED_PUBLISH_TRANSITIONS[current]:
        raise InvalidTransitionError(f"PublishIntent transition {current} -> {target} is forbidden")
    intent.status = target.value
    intent.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="publish_intent.transition",
        entity_type="publish_intent",
        entity_id=intent.id,
        actor=actor,
        old_state=current.value,
        new_state=target.value,
        detail={"reason": reason} if reason else {},
    )
    return intent


def claim_next_job(
    db: Session,
    *,
    worker_id: str,
    lease_seconds: int = 120,
    allow_gpu: bool = True,
) -> tuple[Job, JobAttempt] | None:
    """Atomically claim the highest-priority eligible job using PostgreSQL SKIP LOCKED.

    Enforces single active GPU job concurrency globally across workers.
    """
    now = datetime.now(UTC)

    # Respect global QueueCapacityLease pause flag across all workers
    try:
        from vf_core.models import QueueCapacityLease

        cap_lease = db.get(QueueCapacityLease, 1)
        if cap_lease is not None and cap_lease.queue_paused:
            return None
        if allow_gpu and cap_lease is not None and cap_lease.job_id:
            exp = cap_lease.lease_expires_at
            if exp is None or (exp.replace(tzinfo=UTC) if exp.tzinfo is None else exp) > now:
                allow_gpu = False
    except Exception:
        pass

    # First check if a GPU job is already running/leased so we never exceed 1 heavy GPU job
    if allow_gpu:
        active_gpu = db.execute(
            select(Job.id).where(
                and_(
                    Job.requires_gpu.is_(True),
                    Job.status.in_([JobStatus.LEASED.value, JobStatus.RUNNING.value]),
                    or_(Job.lease_expires_at.is_(None), Job.lease_expires_at > now),
                )
            ).limit(1)
        ).first()
        if active_gpu is not None:
            allow_gpu = False

    filters = [
        Job.status == JobStatus.QUEUED.value,
        Job.production_id.is_not(None),
        or_(Job.next_retry_at.is_(None), Job.next_retry_at <= now),
    ]
    if not allow_gpu:
        filters.append(Job.requires_gpu.is_(False))

    stmt = (
        select(Job)
        .where(and_(*filters))
        .order_by(Job.priority.asc(), Job.created_at.asc())
        .limit(1)
    )
    if db.bind and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    job = db.execute(stmt).scalar_one_or_none()
    if job is None:
        return None

    job.lease_owner = worker_id
    job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    job.heartbeat_at = now
    job.attempt_count += 1
    transition_job(db, job, JobStatus.LEASED, actor=worker_id, reason="claimed")

    attempt = JobAttempt(
        job_id=job.id,
        attempt_number=job.attempt_count,
        worker_id=worker_id,
        status=JobStatus.RUNNING.value,
    )
    db.add(attempt)
    db.flush()
    return job, attempt


def renew_job_lease(db: Session, job_id: str, worker_id: str, lease_seconds: int = 120) -> bool:
    job = db.get(Job, job_id)
    if job is None or job.lease_owner != worker_id:
        return False
    now = datetime.now(UTC)
    job.heartbeat_at = now
    job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    job.updated_at = now
    return True


def recover_expired_leases(db: Session, *, actor: str = "recovery_sweeper") -> list[str]:
    """Re-queue jobs whose worker crashed and missed heartbeat past lease_expires_at."""
    now = datetime.now(UTC)
    expired = (
        db.execute(
            select(Job).where(
                and_(
                    Job.status.in_([JobStatus.LEASED.value, JobStatus.RUNNING.value]),
                    Job.lease_expires_at.is_not(None),
                    Job.lease_expires_at < now,
                )
            )
        )
        .scalars()
        .all()
    )
    recovered_ids: list[str] = []
    for job in expired:
        old_owner = job.lease_owner
        job.lease_owner = None
        job.lease_expires_at = None
        if job.attempt_count >= job.max_attempts:
            job.error_code = "LEASE_EXPIRED_MAX_ATTEMPTS"
            job.error_message = f"Worker {old_owner} lease expired after {job.attempt_count} attempts"
            transition_job(db, job, JobStatus.FAILED, actor=actor, reason="lease_expired_max_attempts")
        else:
            transition_job(db, job, JobStatus.QUEUED, actor=actor, reason=f"lease_recovered_from_{old_owner}")
        recovered_ids.append(job.id)
    return recovered_ids
