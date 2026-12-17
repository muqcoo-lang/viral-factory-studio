"""Next-Generation Wan 2.2 AI Video Engine v6.0 Control Plane Router."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from auth import APIException, require_auth
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from engines.wan22.wangp_adapter import probe_wangp_installation
from services.models.model_manager import (
    analyze_system_and_recommend,
    download_model,
    get_catalog_status,
    scan_storage_drives,
    set_storage_root,
)
from services.orchestrator.ai_resource_orchestrator import LIFECYCLE_STATES, get_orchestrator
from services.video_engine.character_bible import delete_character, get_character, list_characters, save_character
from services.video_engine.pipeline_v6 import estimate_job_footprint
from services.video_engine.profiles import PERFORMANCE_PROFILES, resolve_performance_profile
from services.video_engine.studios import get_studio_catalog
from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.enums import JobStatus
from vf_core.hardware import (
    check_resource_guardrails,
    get_guardrail_config,
    get_system_resources,
    set_guardrail_config,
)
from vf_core.models import Job, LocalSetting
from vf_core.security import safe_resolve_under
from vf_core.state_machine import emit_job_event, record_audit

router = APIRouter(prefix="/api/v1/v6", tags=["nextgen-v6"])

_DOWNLOAD_LOCK = threading.Lock()
_DOWNLOAD_TASKS: dict[str, dict[str, Any]] = {}


class StorageSelectRequest(BaseModel):
    path_or_drive: str = Field(..., min_length=1, max_length=260)


class ModelDownloadRequest(BaseModel):
    model_ids: list[str] = Field(..., min_length=1, max_length=10)
    verify_sha256: bool = True


class GuardrailsPatchRequest(BaseModel):
    ram_reserve_gb: float | None = Field(default=None, ge=1.0, le=32.0)
    vram_reserve_mb: int | None = Field(default=None, ge=256, le=8192)
    gpu_temp_warn_c: int | None = Field(default=None, ge=55, le=95)
    gpu_temp_protect_c: int | None = Field(default=None, ge=60, le=98)
    ram_warn_pct: float | None = Field(default=None, ge=50.0, le=98.0)
    ram_critical_pct: float | None = Field(default=None, ge=60.0, le=99.0)
    min_free_disk_gb: float | None = Field(default=None, ge=2.0, le=200.0)


class CharacterUpsertRequest(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=120)
    age_appearance: str = Field(default="young adult", max_length=120)
    face_features: str = Field(default="", max_length=300)
    hair: str = Field(default="", max_length=200)
    clothing: str = Field(default="", max_length=250)
    body_features: str = Field(default="", max_length=200)
    color_palette: str = Field(default="", max_length=200)
    visual_style: str = Field(default="cinematic", max_length=120)
    voice_profile: str = Field(default="voxcpm2", max_length=120)
    seed: int | None = None
    reference_images: list[str] = Field(default_factory=list)


class NextGenProductionRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=500)
    studio_id: str = Field(default="realistic_video", pattern="^(2d_animation|3d_animation|realistic_video)$")
    style_id: str = Field(default="photorealistic", min_length=1, max_length=80)
    profile: str = Field(default="balanced", pattern="^(eco|balanced|max_quality|smart_auto)$")
    duration_sec: int = Field(default=30, ge=10, le=900)
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    output_format: str = Field(default="1080x1920", max_length=32)
    container: str = Field(default="mp4", pattern="^(mp4|webm|mov)$")
    language: str = Field(default="tr", pattern="^(tr|en)$")
    character_id: str | None = None
    voice_id: str | None = None
    voice_profile_id: str | None = None
    emotion: str = Field(default="dogal_anlatici", max_length=64)
    offline_mode: bool = False
    use_reference_image: bool = False
    use_blender_editable_3d: bool = False
    channel_id: str | None = None


@router.get("/studios")
def get_studios_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {
        "studios": get_studio_catalog(),
        "wangp": probe_wangp_installation(),
    }


@router.get("/profiles")
def get_profiles_v6(
    aspect_ratio: str = "9:16",
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    items = [resolve_performance_profile(k, aspect_ratio=aspect_ratio) for k in ("eco", "balanced", "max_quality", "smart_auto")]
    return {"profiles": items, "keys": [*PERFORMANCE_PROFILES.keys(), "smart_auto"]}


@router.get("/estimate")
def estimate_production_v6(
    duration_sec: int = 30,
    profile: str = "balanced",
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    return estimate_job_footprint(duration_sec, profile)


@router.get("/orchestrator/status")
def orchestrator_status_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    snap = get_orchestrator().snapshot()
    snap["lifecycle_states"] = list(LIFECYCLE_STATES)
    return snap


@router.post("/orchestrator/pause")
def orchestrator_pause_v6(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    get_orchestrator().request_pause()
    record_audit(db, actor=actor, action="v6.orchestrator.pause", entity_type="orchestrator", entity_id="singleton")
    db.commit()
    return {"ok": True, "status": get_orchestrator().snapshot()}


@router.post("/orchestrator/resume")
def orchestrator_resume_v6(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    get_orchestrator().request_resume()
    record_audit(db, actor=actor, action="v6.orchestrator.resume", entity_type="orchestrator", entity_id="singleton")
    db.commit()
    return {"ok": True, "status": get_orchestrator().snapshot()}


@router.post("/orchestrator/cancel")
def orchestrator_cancel_v6(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    orch = get_orchestrator()
    orch.request_cancel()
    proof = orch.release_all_heavy_consumers(include_lemonade=True, include_tts=True)
    record_audit(db, actor=actor, action="v6.orchestrator.cancel", entity_type="orchestrator", entity_id="singleton")
    db.commit()
    return {"ok": True, "release_proof": proof, "status": orch.snapshot()}


@router.post("/orchestrator/release")
def orchestrator_release_v6(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    orch = get_orchestrator()
    proof = orch.release_all_heavy_consumers(include_lemonade=True, include_tts=True)
    record_audit(db, actor=actor, action="v6.orchestrator.release", entity_type="orchestrator", entity_id="singleton")
    db.commit()
    return {"ok": True, "release_proof": proof}


@router.get("/hardware")
def hardware_status_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    ok, violations, snap = check_resource_guardrails(require_gpu=False)
    return {
        "healthy": ok,
        "violations": violations,
        "resources": get_system_resources().to_dict(),
        "guardrails": get_guardrail_config(),
        "snapshot": snap,
    }


@router.put("/hardware/guardrails")
def update_guardrails_v6(
    body: GuardrailsPatchRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    updated = set_guardrail_config(body.model_dump(exclude_none=True))
    row = db.get(LocalSetting, "hardware.guardrails")
    if row is None:
        db.add(LocalSetting(key="hardware.guardrails", value_json=updated))
    else:
        row.value_json = updated
    record_audit(db, actor=actor, action="v6.hardware.guardrails.update", entity_type="setting", entity_id="hardware.guardrails", detail=updated)
    db.commit()
    return {"ok": True, "guardrails": updated}


@router.get("/models/analyze")
def models_analyze_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return analyze_system_and_recommend()


@router.get("/models/drives")
def models_drives_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"drives": scan_storage_drives()}


@router.post("/models/storage")
def models_set_storage_v6(
    body: StorageSelectRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = set_storage_root(body.path_or_drive)
    except ValueError as exc:
        raise APIException(400, "INVALID_DRIVE", str(exc)) from exc
    row = db.get(LocalSetting, "models.storage_root")
    if row is None:
        db.add(LocalSetting(key="models.storage_root", value_json=res))
    else:
        row.value_json = res
    record_audit(db, actor=actor, action="v6.models.storage.set", entity_type="setting", entity_id="models.storage_root", detail=res)
    db.commit()
    return {"ok": True, **res, "catalog": get_catalog_status()}


@router.get("/models/downloads")
def models_download_status_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    with _DOWNLOAD_LOCK:
        return {"tasks": list(_DOWNLOAD_TASKS.values())}


@router.post("/models/download")
def models_download_v6(
    body: ModelDownloadRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    task_id = f"dl_{uuid.uuid4().hex[:10]}"
    entry: dict[str, Any] = {
        "task_id": task_id,
        "model_ids": list(body.model_ids),
        "status": "running",
        "progress": {},
        "results": {},
        "error": None,
    }
    with _DOWNLOAD_LOCK:
        _DOWNLOAD_TASKS[task_id] = entry

    def _worker() -> None:
        try:
            for mid in body.model_ids:
                res = download_model(
                    mid,
                    verify_sha256=body.verify_sha256,
                    progress_cb=lambda p, _m=mid: _DOWNLOAD_TASKS[task_id]["progress"].update({_m: p}),
                )
                _DOWNLOAD_TASKS[task_id]["results"][mid] = res
            _DOWNLOAD_TASKS[task_id]["status"] = "completed"
        except Exception as exc:
            _DOWNLOAD_TASKS[task_id]["status"] = "failed"
            _DOWNLOAD_TASKS[task_id]["error"] = str(exc)

    t = threading.Thread(target=_worker, daemon=True, name=f"vf-dl-{task_id}")
    t.start()
    record_audit(db, actor=actor, action="v6.models.download.start", entity_type="model_download", entity_id=task_id, detail={"models": body.model_ids})
    db.commit()
    return {"ok": True, "task_id": task_id, "status": "running"}


@router.get("/characters")
def characters_list_v6(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"characters": list_characters()}


@router.post("/characters")
def characters_upsert_v6(
    body: CharacterUpsertRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    saved = save_character(body.model_dump())
    record_audit(db, actor=actor, action="v6.character.upsert", entity_type="character", entity_id=saved["id"])
    db.commit()
    return {"ok": True, "character": saved}


@router.delete("/characters/{char_id}")
def characters_delete_v6(
    char_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not delete_character(char_id):
        raise APIException(404, "CHARACTER_NOT_FOUND", f"Karakter bulunamadı: {char_id}")
    record_audit(db, actor=actor, action="v6.character.delete", entity_type="character", entity_id=char_id)
    db.commit()
    return {"ok": True, "deleted": char_id}


@router.post("/productions/create")
def production_create_v6(
    body: NextGenProductionRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Enqueue a real Wan 2.2 Next-Gen Video job (or Blender editable 3D job when explicitly chosen)."""
    project_id = f"wan22_{uuid.uuid4().hex[:10]}"
    job_id = str(uuid.uuid4())
    payload = body.model_dump()
    payload["project_id"] = project_id
    payload["enqueued_by"] = actor

    if body.use_blender_editable_3d and body.studio_id == "3d_animation":
        job_type = "single_video"
        payload["topic_title"] = body.topic
        payload["director_style"] = body.style_id
        payload["target_duration_sec"] = body.duration_sec
    else:
        job_type = "wan22_video"

    job = Job(
        id=job_id,
        job_type=job_type,
        status=JobStatus.QUEUED.value,
        priority=60,
        queue_order=int(uuid.uuid4().int % 1_000_000),
        max_attempts=3,
        payload_json=payload,
        current_stage="Sırada",
        progress_pct=0.0,
    )
    db.add(job)
    emit_job_event(
        db,
        job_id=job_id,
        event_type="job.queued",
        stage="Sırada",
        message=f"v6 Wan 2.2 ({body.studio_id}/{body.style_id}, {body.duration_sec}s) kuyruğa eklendi.",
    )
    record_audit(db, actor=actor, action="v6.production.enqueue", entity_type="job", entity_id=job_id, detail={"studio": body.studio_id, "style": body.style_id})
    db.commit()

    return {
        "ok": True,
        "job_id": job_id,
        "project_id": project_id,
        "job_type": job_type,
        "status": JobStatus.QUEUED.value,
        "estimate": estimate_job_footprint(body.duration_sec, body.profile),
    }


@router.get("/productions/{project_id}/checkpoint")
def production_checkpoint_v6(
    project_id: str,
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    cfg = get_settings()
    proj_dir = safe_resolve_under(cfg.resolved_media_root / "wan22_projects", project_id)
    ckpt = proj_dir / "checkpoint.json"
    if not ckpt.is_file():
        raise APIException(404, "CHECKPOINT_NOT_FOUND", "Proje checkpoint dosyası bulunamadı.")
    return {"ok": True, "checkpoint": json.loads(ckpt.read_text(encoding="utf-8"))}
