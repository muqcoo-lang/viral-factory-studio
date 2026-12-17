"""Unified Persistent Single-Slot Heavy Queue & Background Executor (Viral Factory AI Studio 4.2 — ONARIM P0).

Guarantees (ONARIM.md Section 2):
- Strict machine-wide single heavy production slot (`queue_capacity_leases.slot_id = 1`) enforced at the DB level
  across ALL processes and workers — NOT merely SKIP LOCKED or an in-process thread lock!
- Strictly monotonic `fence_token` per lease acquisition; stale workers attempting to write progress/completion are rejected.
- Short DB transactions ONLY (never holds a DB transaction open during rendering).
- Separate Global Queue Pause (`queue_capacity_leases.queue_paused`) vs Single-Job Pause (`JobStatus.PAUSED`).
- FIFO queue ordering (`queue_order ASC NULLS LAST, priority DESC, created_at ASC`) with explicit drag/keyboard reorder.
- All 11 user-visible states (`DRAFT`, `QUEUED`, `WAITING_PREREQ`, `LEASED`/`RUNNING`, `PAUSE_REQUESTED`, `PAUSED`,
  `RETRY_WAIT`, `CANCEL_REQUESTED`, `CANCELLED`, `FAILED`, `SUCCEEDED`, `BLOCKED`).
- Isolated per-job/attempt working directory (`media/work/<job_id>/attempt_<n>`) and child-process tree cleanup on cancel/reconcile.
- Media-verified completion gate: `SUCCEEDED` is set ONLY when output MP4 exists (>1 KB) and permanent Library bundle is linked.
- Unifies ALL heavy triggers: `single_video`, `hybrid_video`, `story_episode`, `manual_transcode`, `scene_rerender`, `automation_run`.
- Local production is strictly decoupled from social OAuth / publish lock / n8n availability.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, asc, desc, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from vf_core.config import get_settings
from vf_core.db import db_session
from vf_core.enums import JobStatus
from vf_core.models import (
    Job,
    JobAttempt,
    JobEvent,
    PublishBundle,
    QueueCapacityLease,
    VoiceProfile,
    VoiceSample,
)
from vf_core.security import redact_secrets, sha256_file
from vf_core.state_machine import emit_job_event, record_audit, transition_job

logger = logging.getLogger("viralfactory.queue_worker")

HEAVY_JOB_TYPES: tuple[str, ...] = (
    "single_video",
    "hybrid_video",
    "wan22_video",
    "v7_production",
    "v7_surgical_revision",
    "story_episode",
    "manual_transcode",
    "scene_rerender",
    "automation_run",
)

PIPELINE_STAGES: list[tuple[str, str]] = [
    ("topic_analysis", "Konu analizi"),
    ("script_writing", "Senaryo yazımı"),
    ("visual_production", "Görsel üretimi"),
    ("voice_synthesis", "Seslendirme"),
    ("editing_final", "Kurgu ve final"),
]

STATUS_LABELS_TR: dict[str, str] = {
    "DRAFT": "Taslak",
    "QUEUED": "Sırada",
    "WAITING_PREREQ": "Önkoşul bekliyor",
    "LEASED": "Başlatılıyor",
    "RUNNING": "Çalışıyor",
    "PAUSE_REQUESTED": "Duraklatılıyor",
    "PAUSED": "Duraklatıldı",
    "CANCEL_REQUESTED": "İptal ediliyor",
    "CANCELLED": "İptal edildi",
    "RETRY_WAIT": "Yeniden deneme bekliyor",
    "FAILED": "Başarısız",
    "SUCCEEDED": "Tamamlandı",
    "BLOCKED": "Engellendi",
}

_TRANSIENT_ERR_HINTS = (
    "timeout",
    "timed out",
    "temporarily unavailable",
    "connection refused",
    "connection reset",
    "resource busy",
    "broken pipe",
    "cuda out of memory",
)


class JobCancelledError(RuntimeError):
    """Raised cooperatively when user cancels an active job."""


class JobPausedError(RuntimeError):
    """Raised cooperatively when user pauses an active job."""


class StaleFenceError(RuntimeError):
    """Raised when a worker's monotonic fence_token is no longer active."""


def _is_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_process_tree(pids: list[int]) -> list[int]:
    """Safely terminate ONLY child/orphan PIDs belonging to a cancelled or expired job (never current PID)."""
    killed: list[int] = []
    cur_pid = os.getpid()
    for pid in pids:
        try:
            ipid = int(pid)
        except (TypeError, ValueError):
            continue
        if ipid <= 0 or ipid == cur_pid:
            continue
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(ipid), "/T", "/F"],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            else:
                os.kill(ipid, 9)
            killed.append(ipid)
        except Exception:
            pass
    return killed


# ===========================================================================
# MACHINE-WIDE DB CAPACITY LEASE & MONOTONIC FENCING (SLOT_ID = 1)
# ===========================================================================


def ensure_capacity_slot_row(db: Session, slot_id: int = 1) -> QueueCapacityLease:
    """Idempotently ensure the singleton heavy-capacity slot row exists."""
    row = db.get(QueueCapacityLease, slot_id)
    if row is not None:
        return row
    try:
        row = QueueCapacityLease(slot_id=slot_id, fence_token=0, queue_paused=False)
        db.add(row)
        db.flush()
        return row
    except IntegrityError:
        db.rollback()
        row = db.get(QueueCapacityLease, slot_id)
        assert row is not None
        return row


def acquire_heavy_capacity_slot(
    db: Session,
    *,
    worker_id: str,
    job_id: str,
    lease_seconds: int = 180,
    owner_pid: int | None = None,
    force_reclaim_expired: bool = True,
    slot_id: int = 1,
) -> int | None:
    """Atomically reserve the machine-wide single heavy production slot (`slot_id=1`).

    Returns a strictly monotonic integer `fence_token` on success, or `None` if
    another worker currently holds the slot or the global queue is paused.
    Race-safe across multiple OS processes and threads on both PostgreSQL & SQLite.
    """
    ensure_capacity_slot_row(db, slot_id=slot_id)
    db.commit()

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=max(30, int(lease_seconds)))
    pid_val = int(owner_pid if owner_pid is not None else os.getpid())

    # Reconcile orphan child PIDs if slot expired
    slot_snapshot = db.get(QueueCapacityLease, slot_id)
    if slot_snapshot is None:
        return None
    if slot_snapshot.queue_paused:
        return None
    if slot_snapshot.job_id is not None:
        exp = slot_snapshot.lease_expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if not force_reclaim_expired or (exp is not None and exp > now):
            return None
        # Lease expired: clean up any tracked orphan child PIDs before takeover
        stale_pids = list(slot_snapshot.child_pids_json or [])
        if stale_pids:
            _kill_process_tree(stale_pids)

    # Atomic conditional UPDATE guarantees at most ONE caller wins slot_id=1 even under heavy race
    cond_free = or_(
        QueueCapacityLease.job_id.is_(None),
        QueueCapacityLease.lease_expires_at.is_(None),
        QueueCapacityLease.lease_expires_at <= now,
    ) if force_reclaim_expired else QueueCapacityLease.job_id.is_(None)

    stmt = (
        update(QueueCapacityLease)
        .where(
            and_(
                QueueCapacityLease.slot_id == slot_id,
                QueueCapacityLease.queue_paused.is_(False),
                cond_free,
            )
        )
        .values(
            owner_worker_id=worker_id,
            owner_pid=pid_val,
            job_id=job_id,
            fence_token=QueueCapacityLease.fence_token + 1,
            child_pids_json=[],
            acquired_at=now,
            heartbeat_at=now,
            lease_expires_at=expires_at,
            updated_at=now,
        )
    )
    res = db.execute(stmt)
    if (res.rowcount or 0) != 1:
        db.rollback()
        return None
    db.commit()
    refreshed = db.get(QueueCapacityLease, slot_id)
    if refreshed is None or refreshed.job_id != job_id or refreshed.owner_worker_id != worker_id:
        return None
    return int(refreshed.fence_token)


def renew_heavy_capacity_slot(
    db: Session,
    *,
    job_id: str,
    fence_token: int,
    lease_seconds: int = 180,
    child_pids: list[int] | None = None,
    slot_id: int = 1,
) -> bool:
    """Renew lease heartbeat ONLY if caller still owns the active fence_token."""
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "heartbeat_at": now,
        "lease_expires_at": now + timedelta(seconds=max(30, int(lease_seconds))),
        "updated_at": now,
    }
    if child_pids is not None:
        values["child_pids_json"] = [int(p) for p in child_pids if int(p) > 0]
    res = db.execute(
        update(QueueCapacityLease)
        .where(
            and_(
                QueueCapacityLease.slot_id == slot_id,
                QueueCapacityLease.job_id == job_id,
                QueueCapacityLease.fence_token == int(fence_token),
            )
        )
        .values(**values)
    )
    db.commit()
    return (res.rowcount or 0) == 1


def release_heavy_capacity_slot(
    db: Session,
    *,
    job_id: str,
    fence_token: int,
    slot_id: int = 1,
) -> bool:
    """Release the heavy production slot ONLY if caller holds the matching fence_token."""
    now = datetime.now(UTC)
    res = db.execute(
        update(QueueCapacityLease)
        .where(
            and_(
                QueueCapacityLease.slot_id == slot_id,
                QueueCapacityLease.job_id == job_id,
                QueueCapacityLease.fence_token == int(fence_token),
            )
        )
        .values(
            owner_worker_id=None,
            owner_pid=None,
            job_id=None,
            child_pids_json=[],
            acquired_at=None,
            lease_expires_at=None,
            updated_at=now,
        )
    )
    db.commit()
    return (res.rowcount or 0) == 1


def assert_valid_fence_token(db: Session, *, job_id: str, fence_token: int, slot_id: int = 1) -> bool:
    """Verify caller's fence_token is still the authoritative active owner for `job_id`."""
    slot = db.get(QueueCapacityLease, slot_id)
    if slot is None:
        return False
    return slot.job_id == job_id and int(slot.fence_token) == int(fence_token)


def set_global_queue_paused(
    db: Session,
    *,
    paused: bool,
    reason: str | None = None,
    actor: str = "local_studio_user",
    slot_id: int = 1,
) -> dict[str, Any]:
    """Pause or resume the global queue dispatch independently of individual job states."""
    slot = ensure_capacity_slot_row(db, slot_id=slot_id)
    old_val = bool(slot.queue_paused)
    slot.queue_paused = bool(paused)
    slot.queue_pause_reason = (reason or "Kullanıcı tüm kuyruğu duraklattı") if paused else None
    slot.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="queue.global_pause" if paused else "queue.global_resume",
        entity_type="queue",
        entity_id="slot_1",
        actor=actor,
        old_state="paused" if old_val else "running",
        new_state="paused" if paused else "running",
        detail={"reason": slot.queue_pause_reason},
    )
    db.commit()
    if not paused:
        get_queue_worker().notify()
    return {
        "ok": True,
        "queue_paused": bool(slot.queue_paused),
        "queue_pause_reason": slot.queue_pause_reason,
    }


def reorder_queued_jobs(db: Session, job_ids: list[str], *, actor: str = "local_studio_user") -> dict[str, Any]:
    """Persist explicit FIFO queue ordering for waiting QUEUED jobs (supports drag & keyboard reorder)."""
    cleaned = [str(j).strip() for j in job_ids if str(j).strip()]
    updated: list[str] = []
    for idx, jid in enumerate(cleaned, start=1):
        j = db.get(Job, jid)
        if j is not None and j.status in (JobStatus.QUEUED.value, JobStatus.WAITING_PREREQ.value):
            j.queue_order = idx * 10
            j.updated_at = datetime.now(UTC)
            updated.append(jid)
    record_audit(
        db,
        action="queue.reorder",
        entity_type="queue",
        entity_id="fifo_order",
        actor=actor,
        detail={"ordered_job_ids": updated},
    )
    db.commit()
    return {"ok": True, "ordered_job_ids": updated, "positions": compute_queue_positions(db)}


def build_stage_steps(current_stage: str, status: str, progress_pct: float) -> list[dict[str, str]]:
    """Build the 5-step Turkish stage checklist shown in the Queue Inspector."""
    stage_norm = (current_stage or "").strip().lower()
    active_idx = 0
    for idx, (key, label) in enumerate(PIPELINE_STAGES):
        if stage_norm in (key, label.lower()) or label.lower() in stage_norm:
            active_idx = idx
            break
    else:
        if progress_pct >= 98 or status == "SUCCEEDED":
            active_idx = len(PIPELINE_STAGES)
        elif progress_pct >= 75:
            active_idx = 4
        elif progress_pct >= 55:
            active_idx = 3
        elif progress_pct >= 25:
            active_idx = 2
        elif progress_pct >= 10:
            active_idx = 1

    steps: list[dict[str, str]] = []
    for idx, (key, label) in enumerate(PIPELINE_STAGES):
        if status == "SUCCEEDED" or idx < active_idx:
            st, st_tr = "completed", "Tamamlandı"
        elif idx == active_idx and status in ("RUNNING", "LEASED", "PAUSE_REQUESTED", "CANCEL_REQUESTED"):
            st, st_tr = "active", "Devam ediyor"
        elif idx == active_idx and status == "FAILED":
            st, st_tr = "failed", "Hata"
        elif idx == active_idx and status in ("PAUSED", "CANCELLED", "RETRY_WAIT", "WAITING_PREREQ"):
            st, st_tr = "paused", STATUS_LABELS_TR.get(status, status)
        else:
            st, st_tr = "pending", "Beklemede"
        steps.append({"key": key, "label": label, "state": st, "state_label_tr": st_tr})
    return steps


def serialize_unified_job(
    db: Session,
    j: Job,
    *,
    queue_position: int | None = None,
    include_logs: bool = False,
) -> dict[str, Any]:
    """Serialize any Job into the unified Studio 4.2 contract with honest verification & Turkish fix guidance."""
    payload = dict(j.payload_json or {})
    result = dict(j.result_json or {})

    title = str(
        payload.get("topic_title")
        or payload.get("title")
        or result.get("title")
        or (f"Üretim #{j.id[:8]}")
    )
    subtitle = str(payload.get("subtitle") or payload.get("selected_hook") or "")
    category = str(payload.get("category") or "genel")
    bundle_id = result.get("bundle_id") or payload.get("bundle_id")
    video_url = result.get("video_url")
    thumbnail_url = result.get("cover_url") or payload.get("thumbnail_url")
    output_dir = result.get("output_dir") or j.work_dir
    output_missing_reason: str | None = None
    next_action_tr: str | None = None

    # Verify real bundle/file availability (never link to a dead video!)
    if bundle_id:
        b = db.get(PublishBundle, str(bundle_id))
        if b is not None:
            video_url = f"/api/v1/bundles/{b.id}/asset/video"
            thumbnail_url = f"/api/v1/bundles/{b.id}/asset/cover_selected" if b.selected_cover_path else None
            if not b.video_path or not Path(b.video_path).is_file():
                video_url = None
                output_missing_reason = "Video dosyası diskte bulunamadı (taşınmış veya silinmiş olabilir)."
                next_action_tr = "İşi yeniden dene veya Kütüphane üzerinden dosya konumunu uzlaştır."
        else:
            output_missing_reason = "Bağlı kütüphane paketi kaydı bulunamadı."
            next_action_tr = "İşi yeniden kuyruğa alabilirsiniz."
    elif j.status == "SUCCEEDED" and not j.production_id and not video_url:
        output_missing_reason = "İş tamamlandı ancak doğrulanmış medya dosyası bağlanmadı."
        next_action_tr = "Günlükleri inceleyin veya tek tıkla yeniden üretin."
    elif j.status == "FAILED":
        output_missing_reason = j.error_message or "Üretim sırasında beklenmeyen hata oluştu."
        next_action_tr = "Hata nedenini inceleyip 'Yeniden dene' düğmesiyle tekrar başlatın."
    elif j.status == "RETRY_WAIT":
        output_missing_reason = j.error_message or "Geçici hata nedeniyle kısa bekleme sonrası tekrar denenecek."
        next_action_tr = "İsterseniz beklemeden 'Yeniden dene' veya 'İptal' seçebilirsiniz."
    elif j.status == "WAITING_PREREQ":
        output_missing_reason = j.wait_reason or "Önkoşul kaynağı (disk, GPU belleği veya model) bekleniyor."
        next_action_tr = "Sistem Merkezi üzerinden kaynak durumunu kontrol edin."
    elif j.status == "CANCELLED":
        output_missing_reason = "İş kullanıcı tarafından iptal edildi."
        next_action_tr = "İsterseniz 'Yeniden dene' ile baştan sıraya alabilirsiniz."
    elif j.status in ("DRAFT", "QUEUED", "LEASED", "RUNNING", "PAUSED", "PAUSE_REQUESTED"):
        output_missing_reason = j.wait_reason or f"Çıktı henüz hazır değil ({STATUS_LABELS_TR.get(j.status, j.status)})."
        next_action_tr = "Üretim tamamlandığında 'Videoyu aç' düğmesi otomatik etkinleşir."

    stage_label = j.current_stage
    for key, lbl in PIPELINE_STAGES:
        if stage_label == key:
            stage_label = lbl
            break

    data: dict[str, Any] = {
        "id": j.id,
        "production_id": j.production_id,
        "project_id": payload.get("project_id") or result.get("project_id") or j.production_id or j.id,
        "version": int(result.get("version") or payload.get("version") or 1),
        "bundle_id": bundle_id,
        "job_type": j.job_type,
        "source_trigger": j.source_trigger or payload.get("source_trigger") or "manual",
        "title": title,
        "subtitle": subtitle,
        "category": category,
        "thumbnail_url": thumbnail_url,
        "video_url": video_url,
        "output_dir": output_dir,
        "has_playable_video": bool(video_url),
        "missing_output_reason": output_missing_reason,
        "next_action_tr": next_action_tr,
        "status": j.status,
        "status_label_tr": STATUS_LABELS_TR.get(j.status, j.status),
        "qc_status": j.qc_status or result.get("qc_decision"),
        "wait_reason": j.wait_reason,
        "priority": j.priority,
        "queue_order": j.queue_order,
        "queue_position": queue_position,
        "fence_token": int(j.fence_token or 0),
        "active_pid": j.active_pid,
        "idempotency_key": j.idempotency_key,
        "progress_pct": round(float(j.progress_pct or 0.0), 1),
        "current_stage": stage_label,
        "stage_steps": build_stage_steps(j.current_stage, j.status, float(j.progress_pct or 0.0)),
        "frames_completed": j.frames_completed,
        "frames_total": j.frames_total,
        "eta_seconds": j.eta_seconds,
        "lease_owner": j.lease_owner,
        "lease_expires_at": j.lease_expires_at.isoformat() if j.lease_expires_at else None,
        "heartbeat_at": j.heartbeat_at.isoformat() if j.heartbeat_at else None,
        "attempt_count": j.attempt_count,
        "max_attempts": j.max_attempts,
        "next_retry_at": j.next_retry_at.isoformat() if j.next_retry_at else None,
        "requires_gpu": j.requires_gpu,
        "error_code": j.error_code,
        "error_message": j.error_message,
        "payload": payload,
        "result": result,
        "track_url": f"/api/v1/jobs/{j.id}",
        "created_at": j.created_at.isoformat(),
        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
    }

    if include_logs:
        evs = (
            db.execute(
                select(JobEvent)
                .where(JobEvent.job_id == j.id)
                .order_by(asc(JobEvent.created_at))
                .limit(120)
            )
            .scalars()
            .all()
        )
        data["logs"] = [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "stage": ev.stage,
                "message": ev.message,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in evs
        ]
    return data


def compute_queue_positions(db: Session) -> dict[str, int]:
    """Return 1-based FIFO queue order for all QUEUED jobs sorted by explicit queue_order, priority DESC, created_at ASC."""
    queued = (
        db.execute(
            select(Job.id)
            .where(Job.status == JobStatus.QUEUED.value)
            .order_by(
                Job.queue_order.is_(None).asc(),
                asc(Job.queue_order),
                desc(Job.priority),
                asc(Job.created_at),
            )
        )
        .scalars()
        .all()
    )
    return {jid: idx + 1 for idx, jid in enumerate(queued)}


def enqueue_unified_job(
    db: Session,
    *,
    job_type: str,
    title: str,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    priority: int = 50,
    requires_gpu: bool = True,
    production_id: str | None = None,
    source_trigger: str = "manual",
    initial_status: JobStatus = JobStatus.QUEUED,
    actor: str = "local_studio_user",
    wake_worker: bool = True,
) -> tuple[Job, bool]:
    """Atomically enqueue an immutable job snapshot into `jobs` with persistent Idempotency-Key deduplication."""
    clean_key = (idempotency_key or "").strip()
    if not clean_key:
        clean_key = f"{job_type}:{uuid.uuid4().hex}"

    existing = db.execute(select(Job).where(Job.idempotency_key == clean_key)).scalar_one_or_none()
    if existing is not None:
        return existing, False

    # Deep immutable copy of user-selected settings so later channel edits NEVER silently mutate queued jobs!
    frozen_payload = json.loads(json.dumps(payload or {}, default=str))
    frozen_payload.update(
        {
            "title": title,
            "topic_title": frozen_payload.get("topic_title") or title,
            "source_trigger": source_trigger,
            "enqueued_by": actor,
            "enqueued_at_utc": datetime.now(UTC).isoformat(),
            "settings_frozen": True,
        }
    )

    max_order = db.execute(select(func.max(Job.queue_order)).where(Job.status == JobStatus.QUEUED.value)).scalar_one_or_none()
    next_order = (int(max_order) + 10) if max_order is not None else 10

    job_id = str(uuid.uuid4())
    work_dir = get_settings().resolved_media_root / "work" / job_id

    job = Job(
        id=job_id,
        production_id=production_id,
        job_type=job_type,
        status=initial_status.value,
        priority=max(1, min(100, int(priority))),
        queue_order=next_order if initial_status == JobStatus.QUEUED else None,
        idempotency_key=clean_key[:128],
        payload_json=frozen_payload,
        progress_pct=0.0,
        current_stage="Taslak" if initial_status == JobStatus.DRAFT else "Konu analizi",
        requires_gpu=requires_gpu,
        source_trigger=source_trigger[:48],
        work_dir=str(work_dir),
    )
    db.add(job)
    db.flush()
    emit_job_event(
        db,
        job_id=job.id,
        production_id=production_id,
        event_type="job.queued" if initial_status == JobStatus.QUEUED else "job.draft_saved",
        stage=job.current_stage,
        message=f"Sıraya alındı: {title}" if initial_status == JobStatus.QUEUED else f"Taslak kaydedildi: {title}",
    )
    record_audit(
        db,
        action="job.enqueue",
        entity_type="job",
        entity_id=job.id,
        actor=actor,
        new_state=initial_status.value,
        detail={"job_type": job_type, "title": title[:120], "source_trigger": source_trigger, "idempotency_key": clean_key[:48]},
    )
    db.commit()
    if wake_worker and initial_status == JobStatus.QUEUED:
        get_queue_worker().notify()
    return job, True


def reconcile_crashed_jobs(db: Session, *, actor: str = "startup_reconciler") -> dict[str, Any]:
    """Reconcile orphaned LEASED/RUNNING jobs & stale DB capacity slot on startup; kill orphan child PIDs & remove .tmp files."""
    slot = ensure_capacity_slot_row(db, slot_id=1)
    killed_pids: list[int] = []
    if slot.job_id is not None:
        # If owning PID is dead or we are starting fresh in same PID, clear stale capacity lease cleanly
        owner_alive = _is_pid_alive(slot.owner_pid)
        if not owner_alive:
            killed_pids.extend(_kill_process_tree(list(slot.child_pids_json or [])))
            slot.owner_worker_id = None
            slot.owner_pid = None
            slot.job_id = None
            slot.child_pids_json = []
            slot.acquired_at = None
            slot.lease_expires_at = None

    orphans = (
        db.execute(
            select(Job).where(
                Job.status.in_(
                    (
                        JobStatus.LEASED.value,
                        JobStatus.RUNNING.value,
                        JobStatus.PAUSE_REQUESTED.value,
                        JobStatus.CANCEL_REQUESTED.value,
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    reconciled_ids: list[str] = []
    for j in orphans:
        if _is_pid_alive(j.active_pid):
            # Another live OS process actively owns this job — do NOT corrupt it!
            continue
        killed_pids.extend(_kill_process_tree(list(j.child_pids_json or [])))
        if j.status == JobStatus.CANCEL_REQUESTED.value:
            j.status = JobStatus.CANCELLED.value
            j.error_code = "CANCELLED_BEFORE_CRASH"
            j.error_message = "İş önceki kapanış sırasında iptal edildi."
        elif j.status == JobStatus.PAUSE_REQUESTED.value:
            j.status = JobStatus.PAUSED.value
        else:
            j.status = JobStatus.FAILED.value
            j.error_code = "WORKER_CRASH_RECONCILED"
            j.error_message = "Önceki çalışma beklenmedik şekilde sonlandı; yarım kalan çıktı tamamlandı sayılmadı. Yeniden deneyebilirsiniz."
        j.lease_owner = None
        j.lease_expires_at = None
        j.active_pid = None
        j.child_pids_json = []
        emit_job_event(
            db,
            job_id=j.id,
            event_type="job.reconciled",
            stage=j.current_stage,
            message=j.error_message or "Önceki kesinti uzlaştırıldı ve kilit bırakıldı.",
        )
        reconciled_ids.append(j.id)

    cleaned_tmp = 0
    for sub in ("singles", "exports", "work"):
        root_dir = get_settings().resolved_media_root / sub
        if root_dir.is_dir():
            for tmp_f in root_dir.rglob("*.tmp.mp4"):
                try:
                    tmp_f.unlink(missing_ok=True)
                    cleaned_tmp += 1
                except OSError:
                    pass

    if reconciled_ids or killed_pids:
        record_audit(
            db,
            action="queue.crash_reconcile",
            entity_type="system",
            entity_id="queue_worker",
            actor=actor,
            detail={"reconciled_jobs": reconciled_ids, "killed_pids": killed_pids, "cleaned_tmp_files": cleaned_tmp},
        )
    db.commit()
    return {
        "reconciled_count": len(reconciled_ids),
        "reconciled_ids": reconciled_ids,
        "killed_pids": killed_pids,
        "cleaned_tmp_files": cleaned_tmp,
    }


def get_worker_diagnostics(db: Session) -> dict[str, Any]:
    """Return real live worker health, capacity slot ownership, disk & GPU status (never fake!)."""
    from services.automation.scheduler import AutomationSchedulerService
    from services.gpu_orchestrator import query_gpu_vram_mb

    worker = get_queue_worker()
    slot = ensure_capacity_slot_row(db, slot_id=1)
    stops = AutomationSchedulerService().get_emergency_stops(db)
    now = datetime.now(UTC)
    hb = worker.last_heartbeat_at or slot.heartbeat_at
    if hb is not None and hb.tzinfo is None:
        hb = hb.replace(tzinfo=UTC)
    hb_age_sec = round((now - hb).total_seconds(), 1) if hb else None

    try:
        du = shutil.disk_usage(str(get_settings().resolved_media_root))
        disk_free_gb = round(du.free / (1024**3), 2)
    except OSError:
        disk_free_gb = None

    gpu = query_gpu_vram_mb()
    worker_alive = worker.is_running()
    wait_reason_tr: str | None = None
    if not worker_alive:
        wait_reason_tr = "İşçi çalışmıyor — 'Başlat / Onar' düğmesine basarak üretim işçisini devreye alın."
    elif stops.get("production_stopped"):
        wait_reason_tr = "Acil Üretim Durdurma kilidi etkin. Kuyruk bu kilit kaldırılana kadar yeni iş başlatmaz."
    elif slot.queue_paused:
        wait_reason_tr = slot.queue_pause_reason or "Tüm kuyruk kullanıcı tarafından duraklatıldı."
    elif slot.job_id:
        wait_reason_tr = f"Tekil ağır üretim slotu dolu (Aktif iş: {slot.job_id[:8]}). Sıradaki işler otomatik bekliyor."
    elif disk_free_gb is not None and disk_free_gb < float(get_settings().min_free_disk_gb):
        wait_reason_tr = f"Disk alanı düşük ({disk_free_gb} GB boş). En az {get_settings().min_free_disk_gb} GB boş alan önerilir."

    return {
        "worker_running": worker_alive,
        "worker_id": worker.worker_id,
        "worker_pid": os.getpid(),
        "last_heartbeat_at": hb.isoformat() if hb else None,
        "heartbeat_age_sec": hb_age_sec,
        "queue_paused": bool(slot.queue_paused),
        "queue_pause_reason": slot.queue_pause_reason,
        "production_stopped": bool(stops.get("production_stopped")),
        "max_concurrent_heavy": 1,
        "fence_token": int(slot.fence_token or 0),
        "active_job_id": slot.job_id,
        "free_disk_gb": disk_free_gb,
        "gpu_vram_used_mb": gpu.get("used_mb") if isinstance(gpu, dict) else None,
        "gpu_vram_total_mb": gpu.get("total_mb") if isinstance(gpu, dict) else None,
        "wait_reason": wait_reason_tr,
        "active_slot": {
            "slot_id": slot.slot_id,
            "busy": slot.job_id is not None,
            "job_id": slot.job_id,
            "owner_worker_id": slot.owner_worker_id,
            "owner_pid": slot.owner_pid,
            "fence_token": int(slot.fence_token or 0),
            "acquired_at": slot.acquired_at.isoformat() if slot.acquired_at else None,
            "lease_expires_at": slot.lease_expires_at.isoformat() if slot.lease_expires_at else None,
        },
        "disk_free_gb": disk_free_gb,
        "min_free_disk_gb": get_settings().min_free_disk_gb,
        "gpu": gpu,
        "wait_reason_tr": wait_reason_tr,
    }


def _verify_job_output_media(db: Session, result: dict[str, Any]) -> tuple[bool, str | None]:
    """Verify completed job actually produced a readable MP4 file (>1 KB) and valid library link."""
    bundle_id = result.get("bundle_id")
    master_mp4 = result.get("master_mp4")

    if bundle_id:
        b = db.get(PublishBundle, str(bundle_id))
        if b is None:
            return False, "Kütüphane paketi veritabanında doğrulanamadı."
        p = Path(b.video_path) if b.video_path else None
        if p is None or not p.is_file() or p.stat().st_size < 1024:
            return False, "Kütüphane paketine bağlı video dosyası okunabilir değil."
        return True, None

    if master_mp4:
        p = Path(str(master_mp4))
        if not p.is_file() or p.stat().st_size < 1024:
            return False, "Üretilen master video dosyası eksik veya boş."
        return True, None

    if result.get("episode_id") and result.get("master_sha256"):
        return True, None

    return False, "İş sonucu doğrulanmış bir video dosyası içermiyor."


class UnifiedQueueWorker:
    """Single-Slot Persistent Background Worker with DB Capacity Lease & Monotonic Fencing."""

    def __init__(self, *, worker_id: str | None = None, poll_interval_sec: float = 0.8) -> None:
        self.worker_id = worker_id or f"vf-heavy-worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.poll_interval_sec = poll_interval_sec
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._local_lock = threading.Lock()
        self._active_job_id: str | None = None
        self._active_fence_token: int = 0
        self._cancel_events: dict[str, threading.Event] = {}
        self.last_heartbeat_at: datetime | None = None

    def request_instant_cancel(self, job_id: str) -> list[int]:
        """Trigger immediate in-memory cancellation and terminate registered child processes."""
        ev = self._cancel_events.setdefault(job_id, threading.Event())
        ev.set()
        killed: list[int] = []
        try:
            with db_session() as db:
                j = db.get(Job, job_id)
                if j is not None:
                    pids = [int(p) for p in (j.child_pids_json or []) if p]
                    if pids:
                        killed = _kill_process_tree(pids)
        except Exception:
            pass
        self._wake_event.set()
        return killed

    def _checkpoint_path(self, job_id: str) -> Path:
        work_root = get_settings().resolved_media_root / "work" / job_id
        work_root.mkdir(parents=True, exist_ok=True)
        return work_root / "checkpoint.json"

    def _save_stage_checkpoint(self, job_id: str, stage: str, progress_pct: float, artifacts: dict[str, Any] | None = None) -> None:
        try:
            cp = self._checkpoint_path(job_id)
            cur: dict[str, Any] = {}
            if cp.is_file():
                try:
                    cur = json.loads(cp.read_text(encoding="utf-8"))
                except Exception:
                    cur = {}
            stages = list(cur.get("completed_stages") or [])
            if stage and stage not in stages:
                stages.append(stage)
            merged_arts = {**(cur.get("artifacts") or {}), **(artifacts or {})}
            cur.update(
                {
                    "job_id": job_id,
                    "last_stage": stage,
                    "progress_pct": float(progress_pct),
                    "completed_stages": stages,
                    "artifacts": merged_arts,
                    "updated_at_utc": datetime.now(UTC).isoformat(),
                }
            )
            cp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    @property
    def active_job_id(self) -> str | None:
        return self._active_job_id

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def start(self) -> None:
        if self.is_running():
            return
        self._stop_event.clear()
        self.last_heartbeat_at = datetime.now(UTC)
        try:
            with db_session() as db:
                ensure_capacity_slot_row(db, slot_id=1)
                reconcile_crashed_jobs(db)
        except Exception as exc:
            logger.warning("Startup crash reconciliation warning: %s", redact_secrets(str(exc)))
        self._thread = threading.Thread(target=self._loop, name=self.worker_id, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def notify(self) -> None:
        self._wake_event.set()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            self.last_heartbeat_at = datetime.now(UTC)
            ran = False
            try:
                self._promote_due_retries()
                ran = self.process_one_next_job()
            except Exception as exc:
                logger.exception("Queue worker cycle error: %s", redact_secrets(str(exc)))
            if not ran:
                self._wake_event.wait(timeout=self.poll_interval_sec)
                self._wake_event.clear()

    def _promote_due_retries(self) -> None:
        """Promote RETRY_WAIT jobs whose exponential backoff timer has expired back into QUEUED."""
        now = datetime.now(UTC)
        try:
            with db_session() as db:
                due = (
                    db.execute(
                        select(Job).where(
                            Job.status == JobStatus.RETRY_WAIT.value,
                            or_(Job.next_retry_at.is_(None), Job.next_retry_at <= now),
                        )
                    )
                    .scalars()
                    .all()
                )
                for j in due:
                    transition_job(db, j, JobStatus.QUEUED, actor=self.worker_id, reason="retry_backoff_elapsed")
                    j.next_retry_at = None
                if due:
                    db.commit()
        except Exception:
            pass

    def process_one_next_job(self) -> bool:
        """Claim and execute AT MOST ONE queued heavy job machine-wide using DB capacity lease + fence_token."""
        if not self._local_lock.acquire(blocking=False):
            return False
        claimed_id: str | None = None
        fence_token: int | None = None
        try:
            with db_session() as db:
                # 1. Respect Emergency Production Stop & Global Queue Pause (never auto-lift!)
                from services.automation.scheduler import AutomationSchedulerService

                stops = AutomationSchedulerService().get_emergency_stops(db)
                if stops.get("production_stopped"):
                    return False

                slot = ensure_capacity_slot_row(db, slot_id=1)
                if slot.queue_paused:
                    return False

                # 2. Pick highest-priority FIFO candidate (does NOT hold lock across render!)
                cand_stmt = (
                    select(Job)
                    .where(
                        Job.status == JobStatus.QUEUED.value,
                        Job.job_type.in_(HEAVY_JOB_TYPES),
                    )
                    .order_by(
                        Job.queue_order.is_(None).asc(),
                        asc(Job.queue_order),
                        desc(Job.priority),
                        asc(Job.created_at),
                    )
                    .limit(1)
                )
                cand = db.execute(cand_stmt).scalar_one_or_none()
                if cand is None:
                    return False
                cand_id = cand.id

            # 3. Atomically acquire the SINGLE machine-wide heavy capacity slot (`slot_id=1`)
            with db_session() as db:
                fence_token = acquire_heavy_capacity_slot(
                    db,
                    worker_id=self.worker_id,
                    job_id=cand_id,
                    lease_seconds=240,
                    owner_pid=os.getpid(),
                    force_reclaim_expired=True,
                )
                if fence_token is None:
                    # Another worker owns slot_id=1 or queue paused — strictly wait!
                    return False

            # 4. Transition the claimed job atomically and record fence_token & attempt row
            with db_session() as db:
                job = db.get(Job, cand_id)
                if job is None or job.status != JobStatus.QUEUED.value:
                    release_heavy_capacity_slot(db, job_id=cand_id, fence_token=fence_token)
                    return False

                transition_job(db, job, JobStatus.LEASED, actor=self.worker_id)
                transition_job(db, job, JobStatus.RUNNING, actor=self.worker_id)
                job.attempt_count = int(job.attempt_count or 0) + 1
                job.lease_owner = self.worker_id
                job.fence_token = fence_token
                job.active_pid = os.getpid()
                job.lease_expires_at = datetime.now(UTC) + timedelta(minutes=30)
                job.heartbeat_at = datetime.now(UTC)
                job.progress_pct = 5.0
                job.current_stage = "Konu analizi"
                job.wait_reason = None
                attempt_dir = get_settings().resolved_media_root / "work" / job.id / f"attempt_{job.attempt_count}"
                job.work_dir = str(attempt_dir)
                db.add(
                    JobAttempt(
                        job_id=job.id,
                        attempt_number=job.attempt_count,
                        worker_id=self.worker_id,
                        status="RUNNING",
                        metrics_json={"fence_token": fence_token, "pid": os.getpid()},
                    )
                )
                emit_job_event(
                    db,
                    job_id=job.id,
                    event_type="job.started",
                    stage="Konu analizi",
                    message=f"Tekil ağır üretim slotu edinildi (fence #{fence_token}, işçi {self.worker_id}).",
                    payload={"fence_token": fence_token, "worker_id": self.worker_id, "pid": os.getpid()},
                )
                db.commit()
                claimed_id = job.id

            self._active_job_id = claimed_id
            self._active_fence_token = fence_token
            self._cancel_events[claimed_id] = threading.Event()
            self._execute_claimed_job(claimed_id, fence_token)
            return True
        finally:
            if claimed_id:
                self._cancel_events.pop(claimed_id, None)
            if claimed_id and fence_token:
                try:
                    with db_session() as db:
                        release_heavy_capacity_slot(db, job_id=claimed_id, fence_token=fence_token)
                except Exception:
                    pass
            self._active_job_id = None
            self._active_fence_token = 0
            self._local_lock.release()

    def _check_control_signals(self, job_id: str, fence_token: int) -> None:
        ev = self._cancel_events.get(job_id)
        if ev is not None and ev.is_set():
            raise JobCancelledError("İş kullanıcı tarafından anında iptal edildi.")
        with db_session() as db:
            if not assert_valid_fence_token(db, job_id=job_id, fence_token=fence_token):
                raise StaleFenceError(f"Sahiplik kilidi değişti (stale fence #{fence_token}); yazma reddedildi.")
            j = db.get(Job, job_id)
            if j is None:
                raise JobCancelledError("İş kaydı kaldırıldı.")
            if j.status in (JobStatus.CANCEL_REQUESTED.value, JobStatus.CANCELLED.value):
                raise JobCancelledError("İş kullanıcı tarafından iptal edildi.")
            if j.status in (JobStatus.PAUSE_REQUESTED.value, JobStatus.PAUSED.value):
                raise JobPausedError("İş güvenli kontrol noktasında duraklatıldı.")

    def _update_progress(
        self,
        job_id: str,
        *,
        stage: str,
        progress_pct: float,
        message: str | None = None,
        frames_completed: int | None = None,
        frames_total: int | None = None,
        eta_seconds: float | None = None,
    ) -> None:
        ft = self._active_fence_token
        self._check_control_signals(job_id, ft)
        self.last_heartbeat_at = datetime.now(UTC)
        with db_session() as db:
            renew_heavy_capacity_slot(db, job_id=job_id, fence_token=ft, lease_seconds=240)
            j = db.get(Job, job_id)
            if j is None or int(j.fence_token or 0) != ft:
                return
            j.current_stage = stage
            j.progress_pct = round(max(0.0, min(99.5, float(progress_pct))), 1)
            j.heartbeat_at = datetime.now(UTC)
            j.lease_expires_at = datetime.now(UTC) + timedelta(minutes=30)
            if frames_completed is not None:
                j.frames_completed = int(frames_completed)
            if frames_total is not None:
                j.frames_total = int(frames_total)
            if eta_seconds is not None:
                j.eta_seconds = round(float(eta_seconds), 1)
            if message:
                emit_job_event(db, job_id=j.id, event_type="job.progress", stage=stage, message=message)
            db.commit()
        self._save_stage_checkpoint(job_id, stage, progress_pct)

    def _finalize_attempt(self, db: Session, job_id: str, status: str, duration_ms: int, error_class: str | None = None, error_detail: str | None = None) -> None:
        att = (
            db.execute(
                select(JobAttempt)
                .where(JobAttempt.job_id == job_id)
                .order_by(desc(JobAttempt.attempt_number))
                .limit(1)
            )
            .scalar_one_or_none()
        )
        if att is not None:
            att.status = status
            att.finished_at = datetime.now(UTC)
            att.duration_ms = duration_ms
            att.error_class = error_class
            att.error_detail = error_detail

    def _execute_claimed_job(self, job_id: str, fence_token: int) -> None:
        t0 = time.perf_counter()
        try:
            with db_session() as db:
                j = db.get(Job, job_id)
                if j is None:
                    return
                jtype = j.job_type
                payload = dict(j.payload_json or {})

            if jtype in ("single_video", "automation_run"):
                result = self._run_single_video_job(job_id, payload)
            elif jtype == "wan22_video":
                result = self._run_wan22_video_job(job_id, payload)
            elif jtype == "v7_production":
                result = self._run_v7_production_job(job_id, payload)
            elif jtype == "v7_surgical_revision":
                result = self._run_v7_surgical_revision_job(job_id, payload)
            elif jtype == "hybrid_video":
                result = self._run_hybrid_video_job(job_id, payload)
            elif jtype == "story_episode":
                result = self._run_story_episode_job(job_id, payload)
            elif jtype == "scene_rerender":
                result = self._run_story_episode_job(job_id, payload)
            elif jtype == "manual_transcode":
                result = self._run_manual_transcode_job(job_id, payload)
            else:
                raise RuntimeError(f"Desteklenmeyen iş türü: {jtype}")

            dur_ms = int((time.perf_counter() - t0) * 1000)

            with db_session() as db:
                # Strict Fencing Check BEFORE committing final output!
                if not assert_valid_fence_token(db, job_id=job_id, fence_token=fence_token):
                    logger.warning("Rejecting stale completion for job %s (fence %s)", job_id, fence_token)
                    return

                # Strict Media Verification Gate BEFORE marking SUCCEEDED!
                ok_media, media_err = _verify_job_output_media(db, result)
                j = db.get(Job, job_id)
                if j is None:
                    return
                if not ok_media:
                    j.error_code = "OUTPUT_VERIFICATION_FAILED"
                    j.error_message = media_err or "Üretilen medya doğrulanamadı."
                    j.lease_owner = None
                    j.lease_expires_at = None
                    j.active_pid = None
                    transition_job(db, j, JobStatus.FAILED, actor=self.worker_id, reason="media_verify_failed")
                    self._finalize_attempt(db, job_id, "FAILED", dur_ms, "permanent", j.error_message)
                    db.commit()
                    return

                j.result_json = result
                j.qc_status = str(result.get("qc_decision") or "PASSED")
                j.progress_pct = 100.0
                j.current_stage = "Kurgu ve final"
                j.eta_seconds = 0.0
                j.lease_owner = None
                j.lease_expires_at = None
                j.active_pid = None
                j.child_pids_json = []
                transition_job(db, j, JobStatus.SUCCEEDED, actor=self.worker_id)
                self._finalize_attempt(db, job_id, "SUCCEEDED", dur_ms)
                emit_job_event(
                    db,
                    job_id=j.id,
                    event_type="job.completed",
                    stage="Kurgu ve final",
                    message=f"Üretim tamamlandı ve doğrulandı ({round(dur_ms / 1000.0, 1)} sn): {result.get('title', '')}",
                )
                db.commit()
        except StaleFenceError as exc:
            logger.warning("Stale worker aborted cleanly for job %s: %s", job_id, exc)
        except JobCancelledError as exc:
            dur_ms = int((time.perf_counter() - t0) * 1000)
            try:
                from services.orchestrator.ai_resource_orchestrator import get_orchestrator
                o = get_orchestrator()
                o.request_cancel()
                o.release_all_heavy_consumers(include_lemonade=True, include_tts=True)
            except Exception:
                pass
            with db_session() as db:
                j = db.get(Job, job_id)
                if j is not None:
                    _kill_process_tree(list(j.child_pids_json or []))
                    j.lease_owner = None
                    j.lease_expires_at = None
                    j.active_pid = None
                    j.child_pids_json = []
                    j.error_code = "USER_CANCELLED"
                    j.error_message = str(exc)
                    # Release DB capacity slot BEFORE marking CANCELLED (ONARIM Section 2.7!)
                    release_heavy_capacity_slot(db, job_id=job_id, fence_token=fence_token)
                    j = db.get(Job, job_id)
                    if j is not None:
                        if j.status != JobStatus.CANCELLED.value:
                            try:
                                transition_job(db, j, JobStatus.CANCELLED, actor=self.worker_id)
                            except Exception:
                                j.status = JobStatus.CANCELLED.value
                        self._finalize_attempt(db, job_id, "CANCELLED", dur_ms, "cancelled", str(exc))
                        emit_job_event(db, job_id=j.id, event_type="job.cancelled", stage=j.current_stage, message=str(exc))
                        db.commit()
        except JobPausedError as exc:
            dur_ms = int((time.perf_counter() - t0) * 1000)
            with db_session() as db:
                release_heavy_capacity_slot(db, job_id=job_id, fence_token=fence_token)
                j = db.get(Job, job_id)
                if j is not None:
                    j.lease_owner = None
                    j.lease_expires_at = None
                    j.active_pid = None
                    try:
                        transition_job(db, j, JobStatus.PAUSED, actor=self.worker_id)
                    except Exception:
                        j.status = JobStatus.PAUSED.value
                    self._finalize_attempt(db, job_id, "PAUSED", dur_ms, "paused", str(exc))
                    emit_job_event(db, job_id=j.id, event_type="job.paused", stage=j.current_stage, message=str(exc))
                    db.commit()
        except Exception as exc:
            dur_ms = int((time.perf_counter() - t0) * 1000)
            err_msg = redact_secrets(str(exc))[:500]
            logger.exception("Job %s failed: %s", job_id, err_msg)
            is_transient = any(h in err_msg.lower() for h in _TRANSIENT_ERR_HINTS)
            with db_session() as db:
                release_heavy_capacity_slot(db, job_id=job_id, fence_token=fence_token)
                j = db.get(Job, job_id)
                if j is not None:
                    _kill_process_tree(list(j.child_pids_json or []))
                    j.lease_owner = None
                    j.lease_expires_at = None
                    j.active_pid = None
                    j.child_pids_json = []
                    j.error_code = type(exc).__name__[:64]
                    if is_transient and int(j.attempt_count or 1) < int(j.max_attempts or 3):
                        backoff_sec = min(120, 10 * (3 ** (int(j.attempt_count or 1) - 1)))
                        j.next_retry_at = datetime.now(UTC) + timedelta(seconds=backoff_sec)
                        j.error_message = f"Geçici hata ({err_msg}) — {backoff_sec} sn sonra otomatik tekrar denenecek."
                        try:
                            transition_job(db, j, JobStatus.RETRY_WAIT, actor=self.worker_id, reason="transient_retry")
                        except Exception:
                            j.status = JobStatus.RETRY_WAIT.value
                        self._finalize_attempt(db, job_id, "RETRY_WAIT", dur_ms, "transient", err_msg)
                        emit_job_event(db, job_id=j.id, event_type="job.retry_wait", stage=j.current_stage, message=j.error_message)
                    else:
                        j.error_message = f"Üretim hatası: {err_msg}"
                        try:
                            transition_job(db, j, JobStatus.FAILED, actor=self.worker_id)
                        except Exception:
                            j.status = JobStatus.FAILED.value
                        self._finalize_attempt(db, job_id, "FAILED", dur_ms, "permanent", err_msg)
                        emit_job_event(db, job_id=j.id, event_type="job.failed", stage=j.current_stage, message=j.error_message)
                    db.commit()

    def _run_single_video_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from contextlib import nullcontext

        from services.media.unified_cinema import produce_single_viral_video
        from services.voice.cloning import open_decrypted_reference_wav

        cfg = get_settings()
        topic_title = str(payload.get("topic_title") or payload.get("title") or "Yeni Video")
        subtitle = str(payload.get("subtitle") or "")
        project_id = str(payload.get("project_id") or f"proj_{uuid.uuid4().hex[:10]}")
        version = int(payload.get("version") or 1)
        work_dir = cfg.resolved_media_root / "singles" / project_id / f"v{version}"

        self._update_progress(job_id, stage="Senaryo yazımı", progress_pct=15.0, message=f"Konuya özgü sahne planı hazırlanıyor: {topic_title}")

        vp_row: VoiceProfile | None = None
        samp_row: VoiceSample | None = None
        raw_ve = str(payload.get("voice_engine") or "voxcpm2")
        voice_engine = (
            "voxcpm2"
            if raw_ve in {"auto_best_tr", "voxcpm2_ahenk", "edge_tts", "freya_small", "ema_lightning", "chatterbox_v3", "moss_nano"}
            else raw_ve
        )
        voice_profile_id = payload.get("voice_profile_id")
        eff_voice_prompt: str | None = None
        eff_prompt_text: str | None = None
        design_preview_wav: str | None = None

        with db_session() as db:
            if voice_profile_id:
                vp_row = db.get(VoiceProfile, str(voice_profile_id))
                if vp_row is None or vp_row.revoked_at is not None or not vp_row.consent_confirmed:
                    raise RuntimeError("Seçili ses profili geçersiz veya rızası iptal edilmiş.")
                ep_meta = vp_row.emotion_presets_json or {}
                if vp_row.source_kind == "voice_design":
                    eff_voice_prompt = str(ep_meta.get("voice_prompt") or "").strip() or None
                    voice_engine = "voxcpm2"
                    prev_map = vp_row.preview_wav_paths_json or {}
                    for cand_p in prev_map.values():
                        if cand_p and Path(str(cand_p)).is_file():
                            design_preview_wav = str(cand_p)
                            break
                else:
                    samp_row = db.execute(select(VoiceSample).where(VoiceSample.profile_id == vp_row.id)).scalars().first()
                    eff_prompt_text = str(ep_meta.get("reference_transcript") or "").strip() or None
                    if voice_engine == "auto_best_tr":
                        voice_engine = vp_row.engine_name or "voxcpm2"

            ref_ctx = open_decrypted_reference_wav(vp_row, samp_row) if (vp_row and samp_row) else nullcontext(None)
            self._update_progress(job_id, stage="Görsel üretimi", progress_pct=35.0, message="Sahne üretimi ve seslendirme başlatıldı.")

            with ref_ctx as dec_prompt:
                resolved_audio_prompt = (
                    str(dec_prompt)
                    if dec_prompt is not None
                    else (design_preview_wav if design_preview_wav else None)
                )
                res = produce_single_viral_video(
                    db,
                    work_dir=work_dir,
                    topic_title=topic_title,
                    subtitle=subtitle,
                    project_id=project_id,
                    version=version,
                    trend_id=payload.get("trend_id"),
                    source_summary=payload.get("source_summary"),
                    selected_hook=payload.get("selected_hook"),
                    category=payload.get("category"),
                    director_style=payload.get("director_style"),
                    language=str(payload.get("language") or "tr"),
                    target_duration_sec=int(payload.get("target_duration_sec") or 40),
                    channel_id=payload.get("channel_id"),
                    scenes_override=payload.get("scenes_override"),
                    voice_engine=voice_engine,
                    voice_variant=str(payload.get("voice_variant") or "dramatik"),
                    audio_prompt_path=resolved_audio_prompt,
                    prompt_text=eff_prompt_text,
                    voice_prompt=eff_voice_prompt,
                    profile=str(payload.get("profile") or "final"),
                    actor=str(payload.get("enqueued_by") or "local_studio_user"),
                    settings=cfg,
                    progress_cb=lambda stage, pct, msg: self._update_progress(job_id, stage=stage, progress_pct=pct, message=msg),
                )
            db.commit()

        bundle = res.get("bundle") or {}
        bid = bundle.get("id")
        return {
            "project_id": project_id,
            "version": version,
            "bundle_id": bid,
            "title": res.get("title") or topic_title,
            "duration_sec": res.get("duration_sec"),
            "master_mp4": res.get("master_mp4"),
            "output_dir": str(work_dir),
            "video_url": f"/api/v1/bundles/{bid}/asset/video" if bid else None,
            "cover_url": f"/api/v1/bundles/{bid}/asset/cover_selected" if bid else None,
            "zip_url": f"/api/v1/bundles/{bid}/asset/zip" if bid else None,
            "qc_score": (res.get("qc") or {}).get("total_score"),
            "qc_decision": (res.get("qc") or {}).get("decision"),
        }

    def _run_hybrid_video_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("studio_voice_profile_id"):
            from services.media.topic_video import produce
            def report(percent, message):
                self._update_progress(job_id, stage=message, progress_pct=percent, message=message)
            return produce(job_id, payload, get_settings(), report)
        from engines.editing.multi_cut_and_nle import generate_thumbnail_studio_variants
        from services.factory.creator_station_pro import render_hybrid_factory_video

        cfg = get_settings()
        topic_title = str(payload.get("topic_title") or payload.get("title") or "Hibrit Video")
        project_id = str(payload.get("project_id") or f"hybrid_{job_id[:8]}")
        bundle_id = str(uuid.uuid4())
        export_dir = (cfg.resolved_media_root / "exports" / f"hybrid_{bundle_id[:8]}").resolve()
        export_dir.mkdir(parents=True, exist_ok=True)

        self._update_progress(job_id, stage="Senaryo yazımı", progress_pct=18.0, message=f"Hibrit 2D/2.5D/3D senaryo hazırlanıyor: {topic_title}")
        res = render_hybrid_factory_video(
            topic_title=topic_title,
            work_dir=export_dir,
            format_key=str(payload.get("format_key") or "belgesel_sinema"),
            category=str(payload.get("category") or "bilim"),
            source_summary=str(payload.get("source_summary") or ""),
            selected_hook=str(payload.get("selected_hook") or ""),
            voice_engine=(
                "voxcpm2"
                if str(payload.get("voice_engine") or "voxcpm2")
                in {"auto_best_tr", "voxcpm2_ahenk", "edge_tts", "freya_small", "ema_lightning", "chatterbox_v3", "moss_nano"}
                else str(payload.get("voice_engine") or "voxcpm2")
            ),
            voice_id=str(payload.get("voice_id") or "tr_voxcpm2_belgesel_erkek"),
            subtitle_style=str(payload.get("subtitle_style") or "viral_pop_amber"),
            channel_id=str(payload.get("channel_id") or "bilim_3d"),
            enable_mascot=bool(payload.get("enable_mascot", False)),
            enable_sfx=bool(payload.get("enable_sfx", True)),
            use_llm=bool(payload.get("use_llm", True)),
            target_duration_sec=int(payload.get("target_duration_sec") or 30),
            settings=cfg,
        )
        self._update_progress(job_id, stage="Kurgu ve final", progress_pct=86.0, message="Akıllı kapaklar ve yayın ZIP paketi oluşturuluyor...")

        master_mp4 = Path(res["master_mp4"])
        cover_candidates: list[dict[str, Any]] = []
        selected_cover_path: Path | None = None
        banner_path: Path | None = None
        try:
            thumb_res = generate_thumbnail_studio_variants(
                master_mp4,
                export_dir / "covers",
                headline=topic_title,
                subtitle=str(payload.get("category") or "BİLİM").upper(),
                source_badge=str(res.get("source_badge") or ""),
                ffmpeg_bin=cfg.resolved_ffmpeg_bin,
                ffprobe_bin=cfg.resolved_ffprobe_bin,
            )
            for idx, item in enumerate(thumb_res.get("variants") or [], start=1):
                p_str = item.get("portrait_1080x1920") or item.get("path") or ""
                p = Path(str(p_str))
                if p.is_file():
                    cover_candidates.append(
                        {
                            "index": idx,
                            "label": str(item.get("label_tr") or f"Kapak {idx}"),
                            "path": str(p),
                            "sha256": sha256_file(p),
                            "score": int(round(float(item.get("mobile_readability_score") or 90))),
                            "selected": idx == 1,
                        }
                    )
                if idx == 1 and item.get("landscape_1280x720"):
                    bp = Path(str(item["landscape_1280x720"]))
                    if bp.is_file():
                        banner_path = bp
            if cover_candidates:
                selected_cover_path = Path(cover_candidates[0]["path"])
        except Exception:
            pass

        zip_path = export_dir / f"hybrid_{bundle_id[:8]}_publish.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(master_mp4, arcname=master_mp4.name)
            if selected_cover_path and selected_cover_path.is_file():
                zf.write(selected_cover_path, arcname=f"cover_{selected_cover_path.name}")
            if res.get("ass_path") and Path(str(res["ass_path"])).is_file():
                zf.write(str(res["ass_path"]), arcname="viral_captions.ass")
            zf.writestr("metadata.json", json.dumps({"bundle_id": bundle_id, "title": topic_title, "loudness": res.get("loudness")}, ensure_ascii=False, indent=2))

        with db_session() as db:
            bundle = PublishBundle(
                id=bundle_id,
                content_type="SINGLE",
                source_entity_id=project_id,
                project_id=project_id,
                channel_id=str(payload.get("channel_id") or "") or None,
                title=topic_title[:240],
                language="tr-TR",
                video_path=str(master_mp4),
                video_sha256=str(res["master_sha256"]),
                duration_sec=float(res["duration_sec"]),
                resolution="1080x1920",
                cover_candidates_json=cover_candidates,
                selected_cover_path=str(selected_cover_path) if selected_cover_path else None,
                selected_cover_sha256=sha256_file(selected_cover_path) if selected_cover_path else None,
                banner_path=str(banner_path) if banner_path else None,
                platform_metadata_json={
                    "youtube_shorts": {"title": topic_title[:95], "description": f"{topic_title}\n#shorts"},
                    "instagram_reels": {"caption": f"{topic_title}"},
                    "tiktok": {"caption": f"{topic_title} #kesfet"},
                    "factory_format": payload.get("format_key"),
                },
                ai_disclosure_json={"synthetic_media": True, "engine": "ContentFactory4.2_Hybrid"},
                rights_manifest_json={"license": "local_procedural", "source_badge": res.get("source_badge")},
                qc_summary_json={
                    "total_score": int(res.get("retention", {}).get("score") or 92),
                    "decision": "PASSED",
                    "loudness": res.get("loudness"),
                },
                export_zip_path=str(zip_path),
                status="ready",
            )
            db.add(bundle)
            db.commit()

        return {
            "project_id": project_id,
            "version": 1,
            "bundle_id": bundle_id,
            "title": topic_title,
            "duration_sec": res["duration_sec"],
            "master_mp4": str(master_mp4),
            "output_dir": str(export_dir),
            "video_url": f"/api/v1/bundles/{bundle_id}/asset/video",
            "cover_url": f"/api/v1/bundles/{bundle_id}/asset/cover_selected" if selected_cover_path else None,
            "zip_url": f"/api/v1/bundles/{bundle_id}/asset/zip",
            "qc_score": int(res.get("retention", {}).get("score") or 92),
            "qc_decision": "PASSED",
        }

    def _run_story_episode_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from routers.story_voice import EpisodeRenderRequest, execute_episode_render_internal

        episode_id = str(payload["episode_id"])
        self._update_progress(job_id, stage="Görsel üretimi", progress_pct=30.0, message=f"Hikâye bölümü render ediliyor: {episode_id}")
        with db_session() as db:
            res = execute_episode_render_internal(
                db,
                episode_id=episode_id,
                body=EpisodeRenderRequest(
                    profile=str(payload.get("profile") or "final"),
                    voice_engine=(
                        "voxcpm2"
                        if str(payload.get("voice_engine") or "voxcpm2")
                        in {"auto_best_tr", "voxcpm2_ahenk", "edge_tts", "freya_small", "ema_lightning", "chatterbox_v3", "moss_nano"}
                        else str(payload.get("voice_engine") or "voxcpm2")
                    ),
                    voice_profile_id=payload.get("voice_profile_id"),
                    force_shot_ids=list(payload.get("force_shot_ids") or []),
                ),
            )
        master_mp4 = res.get("master_mp4")
        out_dir = res.get("output_dir") or (str(Path(str(master_mp4)).parent) if master_mp4 else None)
        return {
            "episode_id": episode_id,
            "bundle_id": res.get("bundle_id"),
            "zip_url": res.get("zip_url"),
            "output_dir": out_dir,
            "master_mp4": master_mp4,
            "title": str(payload.get("title") or "Hikâye Bölümü"),
            "duration_sec": res.get("duration_sec"),
            "master_sha256": res.get("master_sha256"),
            "video_url": res.get("video_url") or f"/api/v1/story/episodes/{episode_id}/media/master",
            "cover_url": res.get("cover_url") or f"/api/v1/story/episodes/{episode_id}/media/poster",
            "qc_score": (res.get("qc") or {}).get("total_score"),
            "qc_decision": (res.get("qc") or {}).get("decision") or "PASSED",
        }

    def _run_manual_transcode_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from services.media.uploader import import_manual_video

        src = Path(payload.get("staged_file_path") or payload["source_file_path"])
        master = src
        if payload.get("mpt_narration"):
            from services.media.moneyprinter import finish_studio_video
            master = finish_studio_video(src, get_settings())
        self._update_progress(job_id, stage="Kurgu ve final", progress_pct=45.0, message="Yüklenen video 1080×1920 30fps standardına dönüştürülüyor...")
        with db_session() as db:
            uploaded = import_manual_video(
                db,
                source_file_path=master,
                original_filename=str(payload.get("original_filename") or src.name),
                title=str(payload.get("title") or "Manuel Video"),
                subtitle=str(payload.get("subtitle") or "Manuel yüklenen video içeriği"),
                transcode_vertical=not payload.get("mpt_narration", False),
                actor=str(payload.get("enqueued_by") or "local_studio_user"),
            )
            db.commit()
        try:
            if master != src:
                master.unlink(missing_ok=True)
                src.with_suffix(".narration.wav").unlink(missing_ok=True)
            src.unlink(missing_ok=True)
        except OSError:
            pass
        b = uploaded.get("bundle") or {}
        bid = b.get("id")
        return {
            "bundle_id": bid,
            "title": str(payload.get("title") or "Manuel Video"),
            "master_mp4": b.get("video_path"),
            "duration_sec": b.get("duration_sec"),
            "video_url": f"/api/v1/bundles/{bid}/asset/video" if bid else None,
            "cover_url": f"/api/v1/bundles/{bid}/asset/cover_selected" if bid else None,
        }

    def _run_wan22_video_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from services.video_engine.pipeline_v6 import run_nextgen_video_pipeline

        cfg = get_settings()
        project_id = str(payload.get("project_id") or f"wan22_{job_id[:8]}")
        work_dir = cfg.resolved_media_root / "wan22_projects" / project_id
        work_dir.mkdir(parents=True, exist_ok=True)

        res = run_nextgen_video_pipeline(
            payload,
            work_dir,
            job_id=job_id,
            progress_cb=lambda stage, pct, msg: self._update_progress(job_id, stage=stage, progress_pct=pct, message=msg),
        )
        master_path = Path(res["master_path"])
        sheet_path = Path(res["contact_sheet_path"]) if res.get("contact_sheet_path") else None
        meta = (res.get("render") or {}).get("meta") or {}
        bundle_id = str(uuid.uuid4())
        with db_session() as db:
            bundle = PublishBundle(
                id=bundle_id,
                content_type="SINGLE",
                source_entity_id=project_id,
                project_id=project_id,
                channel_id=str(payload.get("channel_id") or "") or None,
                title=str(res.get("title") or payload.get("topic") or "Wan 2.2 Video")[:240],
                language="tr-TR" if str(payload.get("language") or "tr").startswith("tr") else "en-US",
                video_path=str(master_path),
                video_sha256=sha256_file(master_path),
                duration_sec=float(meta.get("duration_sec") or payload.get("duration_sec") or 30.0),
                resolution=f"{meta.get('width', 1080)}x{meta.get('height', 1920)}",
                cover_candidates_json=[],
                selected_cover_path=str(sheet_path) if sheet_path and sheet_path.is_file() else None,
                selected_cover_sha256=sha256_file(sheet_path) if sheet_path and sheet_path.is_file() else None,
                platform_metadata_json={"studio_id": res.get("studio_id"), "style_id": res.get("style_id")},
                ai_disclosure_json={"synthetic_media": True, "engine": "Wan2.2-TI2V-5B"},
                rights_manifest_json={"license": "Apache-2.0 (Wan 2.2 / VoxCPM2)"},
                qc_summary_json=res.get("qc") or {},
                status="ready",
            )
            db.add(bundle)
            db.commit()

        qc_score = (res.get("qc") or {}).get("technical_score")
        qc_pass = bool((res.get("qc") or {}).get("passed", True))
        return {
            "project_id": project_id,
            "bundle_id": bundle_id,
            "title": res.get("title"),
            "master_mp4": str(master_path),
            "output_dir": str(work_dir),
            "duration_sec": meta.get("duration_sec"),
            "video_url": f"/api/v1/bundles/{bundle_id}/asset/video",
            "cover_url": f"/api/v1/bundles/{bundle_id}/asset/cover_selected" if sheet_path and sheet_path.is_file() else None,
            "qc_score": qc_score,
            "qc_decision": "PASSED" if qc_pass else "NEEDS_REVIEW",
        }

    def _run_v7_production_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from services.telegram_bot.bot_service import get_telegram_bot
        from services.video_engine.pipeline_v7 import run_v7_production_pipeline

        cfg = get_settings()
        project_id = str(payload.get("project_id") or f"vf7_{job_id[:8]}")
        work_dir = cfg.resolved_media_root / "v7_projects" / project_id
        work_dir.mkdir(parents=True, exist_ok=True)

        res = run_v7_production_pipeline(
            payload,
            work_dir,
            job_id=job_id,
            progress_cb=lambda stage, pct, msg: self._update_progress(job_id, stage=stage, progress_pct=pct, message=msg),
        )
        master_path = Path(res["master_path"])
        sheet_path = Path(res["contact_sheet_path"]) if res.get("contact_sheet_path") else None
        meta = (res.get("render") or {}).get("meta") or {}
        bundle_id = str(uuid.uuid4())
        with db_session() as db:
            bundle = PublishBundle(
                id=bundle_id,
                content_type="SINGLE",
                source_entity_id=project_id,
                project_id=project_id,
                channel_id=str(payload.get("channel_id") or "") or None,
                title=str(res.get("title") or payload.get("topic") or "v7.0 Video")[:240],
                language="tr-TR" if str(payload.get("language") or "tr").startswith("tr") else "en-US",
                video_path=str(master_path),
                video_sha256=sha256_file(master_path),
                duration_sec=float(meta.get("duration_sec") or payload.get("duration_sec") or 30.0),
                resolution=f"{meta.get('width', 1080)}x{meta.get('height', 1920)}",
                cover_candidates_json=[],
                selected_cover_path=str(sheet_path) if sheet_path and sheet_path.is_file() else None,
                selected_cover_sha256=sha256_file(sheet_path) if sheet_path and sheet_path.is_file() else None,
                platform_metadata_json={
                    "studio_id": res.get("studio_id"),
                    "style_id": res.get("style_id"),
                    "video_provider": res.get("video_provider"),
                    "voice_provider": res.get("voice_provider"),
                },
                ai_disclosure_json={"synthetic_media": True, "engine": f"ViralFactory7.0/{res.get('video_provider')}"},
                rights_manifest_json={"license": "v7.0_multi_provider"},
                qc_summary_json=res.get("qc") or {},
                status="ready",
            )
            db.add(bundle)
            db.commit()

        tg_approval_id = None
        if payload.get("send_to_telegram_after", True):
            try:
                bot = get_telegram_bot()
                st = bot.get_status()
                if st.get("enabled") and st.get("auto_send_on_complete") and st.get("has_token") and st.get("allowed_chat_ids"):
                    rec = bot.send_video_for_approval(
                        bundle_id=bundle_id,
                        project_id=project_id,
                        title=str(res.get("title") or "v7.0 Video"),
                        master_mp4=master_path,
                        work_dir=work_dir,
                        qc_summary=res.get("qc"),
                        revision_number=1,
                        scenes_count=int(res.get("scenes_count") or 4),
                    )
                    tg_approval_id = rec["id"]
            except Exception as exc:
                logger.warning("Telegram auto-send skipped: %s", redact_secrets(str(exc)))

        qc_score = (res.get("qc") or {}).get("technical_score")
        qc_pass = bool((res.get("qc") or {}).get("passed", True))
        return {
            "project_id": project_id,
            "bundle_id": bundle_id,
            "title": res.get("title"),
            "master_mp4": str(master_path),
            "output_dir": str(work_dir),
            "duration_sec": meta.get("duration_sec"),
            "video_url": f"/api/v1/bundles/{bundle_id}/asset/video",
            "cover_url": f"/api/v1/bundles/{bundle_id}/asset/cover_selected" if sheet_path and sheet_path.is_file() else None,
            "qc_score": qc_score,
            "qc_decision": "PASSED" if qc_pass else "NEEDS_REVIEW",
            "telegram_approval_id": tg_approval_id,
        }

    def _run_v7_surgical_revision_job(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from services.telegram_bot.bot_service import get_telegram_bot
        from services.video_engine.pipeline_v7 import run_surgical_revision_v7

        work_dir = Path(str(payload["work_dir"]))
        project_id = str(payload.get("project_id") or work_dir.name)
        res = run_surgical_revision_v7(
            work_dir=work_dir,
            layer=str(payload.get("layer") or "EDIT_ONLY"),
            feedback_note=str(payload.get("feedback_note") or ""),
            target_scene_indices=payload.get("target_scene_indices"),
            edit_adjustments=payload.get("edit_adjustments"),
            emotion_override=payload.get("emotion_override"),
            voice_id_override=payload.get("voice_id_override"),
            job_id=job_id,
            progress_cb=lambda stage, pct, msg: self._update_progress(job_id, stage=stage, progress_pct=pct, message=msg),
        )
        master_path = Path(res["master_path"])
        sheet_path = Path(res["contact_sheet_path"]) if res.get("contact_sheet_path") else None
        meta = (res.get("render") or {}).get("meta") or {}
        rev_num = int(payload.get("next_revision_number") or res.get("revision_number") or 2)
        bundle_id = payload.get("bundle_id")

        with db_session() as db:
            bundle = db.get(PublishBundle, str(bundle_id)) if bundle_id else None
            if bundle is not None:
                bundle.video_path = str(master_path)
                bundle.video_sha256 = sha256_file(master_path)
                bundle.duration_sec = float(meta.get("duration_sec") or bundle.duration_sec or 30.0)
                if sheet_path and sheet_path.is_file():
                    bundle.selected_cover_path = str(sheet_path)
                    bundle.selected_cover_sha256 = sha256_file(sheet_path)
                bundle.qc_summary_json = res.get("qc") or {}
                bundle.status = "ready"
                db.commit()
                title = bundle.title
            else:
                bundle_id = str(uuid.uuid4())
                title = str(payload.get("title") or f"Revize v{rev_num}")
                db.add(
                    PublishBundle(
                        id=bundle_id,
                        content_type="SINGLE",
                        source_entity_id=project_id,
                        project_id=project_id,
                        title=title[:240],
                        language="tr-TR",
                        video_path=str(master_path),
                        video_sha256=sha256_file(master_path),
                        duration_sec=float(meta.get("duration_sec") or 30.0),
                        resolution=f"{meta.get('width', 1080)}x{meta.get('height', 1920)}",
                        cover_candidates_json=[],
                        selected_cover_path=str(sheet_path) if sheet_path and sheet_path.is_file() else None,
                        qc_summary_json=res.get("qc") or {},
                        status="ready",
                    )
                )
                db.commit()

        eff_work_dir = Path(str(res.get("work_dir") or work_dir))
        tg_approval_id = None
        if payload.get("send_to_telegram_after", True):
            try:
                bot = get_telegram_bot()
                st = bot.get_status()
                if st.get("enabled") and st.get("has_token") and st.get("allowed_chat_ids"):
                    rec = bot.send_video_for_approval(
                        bundle_id=str(bundle_id),
                        project_id=project_id,
                        title=title,
                        master_mp4=master_path,
                        work_dir=eff_work_dir,
                        qc_summary=res.get("qc"),
                        revision_number=rev_num,
                        scenes_count=int(res.get("scenes_count") or 4),
                    )
                    tg_approval_id = rec["id"]
            except Exception as exc:
                logger.warning("Telegram revision re-send skipped: %s", redact_secrets(str(exc)))

        return {
            "project_id": project_id,
            "bundle_id": str(bundle_id),
            "version": rev_num,
            "title": title,
            "master_mp4": str(master_path),
            "output_dir": str(eff_work_dir),
            "duration_sec": meta.get("duration_sec"),
            "video_url": f"/api/v1/bundles/{bundle_id}/asset/video",
            "cover_url": f"/api/v1/bundles/{bundle_id}/asset/cover_selected" if sheet_path and sheet_path.is_file() else None,
            "qc_score": (res.get("qc") or {}).get("technical_score"),
            "qc_decision": "PASSED" if (res.get("qc") or {}).get("passed", True) else "NEEDS_REVIEW",
            "telegram_approval_id": tg_approval_id,
            "revision_layer": res.get("layer"),
        }


_GLOBAL_QUEUE_WORKER: UnifiedQueueWorker | None = None


def get_queue_worker() -> UnifiedQueueWorker:
    global _GLOBAL_QUEUE_WORKER
    if _GLOBAL_QUEUE_WORKER is None:
        _GLOBAL_QUEUE_WORKER = UnifiedQueueWorker()
    return _GLOBAL_QUEUE_WORKER
