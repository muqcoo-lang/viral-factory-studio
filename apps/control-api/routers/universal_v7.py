"""Viral Video Factory v7.0 — Universal Multi-Provider, 4 Rooms, Voice Catalog, AI Editor, Surgical QC & Telegram Bot API."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from auth import APIException, require_auth
from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from services.ai_providers.hardware_advisor import analyze_pc_and_recommend_v7
from services.ai_providers.router_v7 import (
    CostGuardError,
    ProviderConfigError,
    get_router_config,
    reset_cloud_spend_ledger,
    save_provider_key,
    select_slot_provider,
    set_onboarding_completed,
    test_provider_connection,
    update_cost_guard,
    update_custom_scan_dirs,
)
from services.ai_providers.setup_wizard import get_setup_task, start_guided_auto_setup
from services.audio.sfx_engine import list_sfx_catalog
from services.production.queue_worker import enqueue_unified_job
from services.research_rooms.draft_vault import (
    delete_script_draft,
    delete_series_bible,
    get_script_draft,
    list_script_drafts,
    list_series_bibles,
    mark_draft_sent_to_production,
    record_interactive_votes,
    save_script_draft,
    update_script_draft,
)
from services.research_rooms.room_engine import (
    CARTOON_STYLE_PRESETS,
    OTHER_GENRES_CATALOG,
    continue_interactive_branch,
    fetch_genre_fact_sheet,
    generate_cartoon_script,
    generate_interactive_episode,
    generate_other_genre_script,
    generate_series_bible_ai,
    generate_series_episode_script,
    generate_trend_script,
)
from services.telegram_bot.bot_service import get_telegram_bot
from services.video_engine.ai_editor_v7 import COLOR_GRADE_FILTERS, PACING_PROFILES
from services.video_engine.pipeline_v6 import estimate_job_footprint
from services.video_engine.pipeline_v7 import assert_no_slideshow_mode
from services.voice.catalog_v7 import (
    ensure_voice_preview_wav,
    list_unified_voice_catalog,
    set_selected_default_voice,
)
from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.models import PublishBundle
from vf_core.security import safe_resolve_under
from vf_core.state_machine import record_audit

router = APIRouter(prefix="/api/v1/v7", tags=["universal-v7"])


# ── Pydantic Request Models ──


class SlotSelectRequest(BaseModel):
    slot: str = Field(..., pattern="^(director|video|voice)$")
    provider_id: str = Field(..., min_length=2, max_length=64)
    model: str | None = Field(default=None, max_length=160)
    endpoint_override: str | None = Field(default=None, max_length=260)


class ProviderKeyRequest(BaseModel):
    provider_id: str = Field(..., min_length=2, max_length=64)
    api_key: str | None = Field(default=None, max_length=512)
    secret_key: str | None = Field(default=None, max_length=512)
    clear: bool = False


class CostGuardUpdateRequest(BaseModel):
    allow_paid_cloud: bool | None = None
    max_cloud_auto_revisions: int | None = Field(default=None, ge=0, le=2)
    job_budget_usd_cap: float | None = Field(default=None, ge=0.0, le=500.0)
    session_budget_usd_cap: float | None = Field(default=None, ge=0.0, le=2000.0)


class ScanDirsUpdateRequest(BaseModel):
    dirs: list[str] = Field(default_factory=list)


class GuidedSetupRequest(BaseModel):
    drive_or_path: str | None = Field(default=None, max_length=260)
    director_provider: str = Field(default="ollama", max_length=64)
    director_model: str | None = Field(default=None, max_length=120)
    video_provider: str = Field(default="wan22_local", max_length=64)
    video_model: str | None = Field(default=None, max_length=120)
    voice_provider: str = Field(default="voxcpm2_local", max_length=64)
    voice_model: str | None = Field(default=None, max_length=120)
    install_local_llm: bool = True
    pull_local_llm_model: bool = True
    download_missing_wan22: bool = False


class ScriptDraftUpsertRequest(BaseModel):
    id: str | None = None
    room_type: str = Field(..., pattern="^(trend_research|series_studio|cartoon_studio|interactive_story|other_genres)$")
    sub_genre: str = Field(default="", max_length=64)
    title: str = Field(..., min_length=2, max_length=220)
    hook_3s: str = Field(default="", max_length=400)
    language: str = Field(default="tr", pattern="^(tr|en)$")
    target_duration_sec: int = Field(default=35, ge=10, le=900)
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    recommended_studio: str = Field(default="realistic_video", pattern="^(2d_animation|3d_animation|realistic_video)$")
    recommended_style: str = Field(default="photorealistic", max_length=80)
    narration_full: str = Field(default="")
    scenes: list[dict[str, Any]] = Field(default_factory=list)
    characters: list[dict[str, Any]] = Field(default_factory=list)
    fact_sheet: dict[str, Any] | None = None
    interactive_tree: dict[str, Any] | None = None
    series_meta: dict[str, Any] | None = None
    cartoon_meta: dict[str, Any] | None = None


class CartoonScriptRequest(BaseModel):
    premise: str = Field(..., min_length=2, max_length=700)
    cartoon_style: str = Field(default="cartoon", max_length=64)
    age_tone: str = Field(default="macera_komedi", max_length=64)
    duration_sec: int = Field(default=45, ge=15, le=600)
    language: str = Field(default="tr", pattern="^(tr|en)$")
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    characters_override: list[dict[str, Any]] | None = None
    use_ai: bool = True


class TrendScriptRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=260)
    source_summary: str = Field(default="", max_length=1500)
    source_url: str = Field(default="", max_length=400)
    selected_hook: str = Field(default="", max_length=320)
    category: str = Field(default="gundem", max_length=64)
    duration_sec: int = Field(default=35, ge=10, le=600)
    language: str = Field(default="tr", pattern="^(tr|en)$")
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    use_ai: bool = True


class SeriesBibleRequest(BaseModel):
    premise: str = Field(..., min_length=3, max_length=600)
    genre: str = Field(default="gerilim_gizem", max_length=64)
    visual_studio: str = Field(default="realistic_video", pattern="^(2d_animation|3d_animation|realistic_video)$")
    visual_style: str = Field(default="cinematic_short", max_length=80)
    language: str = Field(default="tr", pattern="^(tr|en)$")
    use_ai: bool = True


class SeriesEpisodeRequest(BaseModel):
    series_id: str = Field(..., min_length=3, max_length=80)
    episode_number: int = Field(default=1, ge=1, le=200)
    episode_focus: str = Field(default="", max_length=400)
    recap_from_prev: str = Field(default="", max_length=600)
    duration_sec: int = Field(default=45, ge=15, le=600)
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    use_ai: bool = True


class InteractiveEpisodeRequest(BaseModel):
    premise: str = Field(..., min_length=3, max_length=600)
    genre: str = Field(default="gizem_macera", max_length=64)
    choice_count: int = Field(default=2, ge=2, le=3)
    duration_sec: int = Field(default=40, ge=15, le=300)
    language: str = Field(default="tr", pattern="^(tr|en)$")
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    visual_studio: str = Field(default="3d_animation", pattern="^(2d_animation|3d_animation|realistic_video)$")
    visual_style: str = Field(default="cinematic_cgi", max_length=80)
    use_ai: bool = True


class InteractiveVotesRequest(BaseModel):
    votes: dict[str, int]


class InteractiveContinueRequest(BaseModel):
    winning_choice_key: str = Field(..., pattern="^[A-Ca-c]$")
    duration_sec: int = Field(default=40, ge=15, le=300)
    use_ai: bool = True


class FactSheetRequest(BaseModel):
    genre: str = Field(..., pattern="^(spor|magazin|haber|belgesel)$")
    topic: str = Field(..., min_length=2, max_length=260)
    user_notes: str = Field(default="", max_length=2000)
    allow_live_network: bool = True


class OtherGenreScriptRequest(BaseModel):
    genre: str = Field(..., pattern="^(spor|magazin|haber|belgesel)$")
    topic: str = Field(..., min_length=2, max_length=260)
    user_notes: str = Field(default="", max_length=2000)
    fact_sheet: dict[str, Any] | None = None
    duration_sec: int = Field(default=45, ge=15, le=600)
    language: str = Field(default="tr", pattern="^(tr|en)$")
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    use_ai: bool = True
    allow_live_network: bool = True


class ProductionCreateV7Request(BaseModel):
    topic: str = Field(..., min_length=2, max_length=500)
    draft_id: str | None = None
    room_type: str = Field(default="trend_research", max_length=48)
    sub_genre: str = Field(default="", max_length=64)
    studio_id: str = Field(default="realistic_video", pattern="^(2d_animation|3d_animation|realistic_video)$")
    style_id: str = Field(default="photorealistic", min_length=1, max_length=80)
    video_mode: str = Field(default="real_ai_video", max_length=48)
    video_provider: str | None = Field(default=None, max_length=64)
    voice_provider: str | None = Field(default=None, max_length=64)
    voice_key: str | None = Field(default=None, max_length=120)
    voice_id: str | None = Field(default=None, max_length=120)
    voice_profile_id: str | None = None
    emotion: str = Field(default="dogal_anlatici", max_length=64)
    profile: str = Field(default="balanced", pattern="^(eco|balanced|max_quality|smart_auto)$")
    duration_sec: int = Field(default=30, ge=10, le=900)
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    output_format: str = Field(default="1080x1920", max_length=32)
    container: str = Field(default="mp4", pattern="^(mp4|webm|mov)$")
    language: str = Field(default="tr", pattern="^(tr|en)$")
    character_id: str | None = None
    use_blender_editable_3d: bool = False
    enable_sfx: bool = True
    color_grade: str | None = None
    pacing_profile: str | None = None
    run_vlm_qc: bool = True
    send_to_telegram_after: bool = True
    offline_mode: bool = False
    scenes_override: list[dict[str, Any]] | None = None
    channel_id: str | None = None


class DefaultVoiceRequest(BaseModel):
    voice_key: str = Field(..., min_length=2, max_length=120)
    provider: str = Field(default="voxcpm2_local", max_length=64)
    voice_id: str = Field(default="tr_voxcpm2_belgesel_erkek", max_length=120)
    voice_profile_id: str | None = None
    name: str = Field(default="Seçili Ses", max_length=140)


class SurgicalReviseRequest(BaseModel):
    layer: str = Field(..., pattern="^(EDIT_ONLY|VOICE_AND_EDIT|SINGLE_SCENE_REGEN|FULL_SCRIPT_REWRITE)$")
    feedback_note: str = Field(default="", max_length=500)
    target_scene_indices: list[int] = Field(default_factory=list)
    edit_adjustments: dict[str, Any] = Field(default_factory=dict)
    emotion_override: str | None = None
    voice_id_override: str | None = None
    bundle_id: str | None = None
    send_to_telegram_after: bool = True


class TelegramConfigRequest(BaseModel):
    bot_token: str | None = Field(default=None, max_length=256)
    clear_token: bool = False
    allowed_chat_ids: list[str] | None = None
    enabled: bool | None = None
    auto_send_on_complete: bool | None = None


class TelegramRejectRequest(BaseModel):
    feedback_text: str = Field(..., min_length=2, max_length=500)
    category_hint: str | None = Field(default=None, pattern="^(EDIT_ONLY|VOICE_AND_EDIT|SINGLE_SCENE_REGEN|FULL_SCRIPT_REWRITE)$")


# ── PHASE 1 ENDPOINTS: HARDWARE ADVISOR, 3-SLOT ROUTER, COST GUARD & SETUP WIZARD ──


@router.get("/hardware/analyze")
def hardware_analyze_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return analyze_pc_and_recommend_v7()


@router.get("/providers")
def providers_get_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_router_config()


@router.post("/providers/rescan")
def providers_rescan_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    cfg = get_router_config(force_rescan=True)
    return {"ok": True, "config": cfg, "installed_local_models": cfg.get("installed_local_models")}


@router.put("/providers/scan-dirs")
def providers_scan_dirs_v7(
    body: ScanDirsUpdateRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = update_custom_scan_dirs(body.dirs)
    record_audit(db, actor=actor, action="v7.provider.scan_dirs.update", entity_type="setting", entity_id="custom_model_scan_dirs", detail={"count": len(body.dirs)})
    db.commit()
    return {"ok": True, "config": cfg, "installed_local_models": cfg.get("installed_local_models")}


@router.put("/providers/slot")
def providers_select_slot_v7(
    body: SlotSelectRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = select_slot_provider(
            body.slot,
            body.provider_id,
            model=body.model,
            endpoint_override=body.endpoint_override,
        )
    except (ProviderConfigError, ValueError) as exc:
        raise APIException(400, "INVALID_PROVIDER_SLOT", str(exc)) from exc
    record_audit(db, actor=actor, action="v7.provider.slot.set", entity_type="ai_slot", entity_id=body.slot, detail={"provider": body.provider_id, "model": body.model})
    db.commit()
    return {"ok": True, "config": res}


@router.put("/providers/key")
def providers_save_key_v7(
    body: ProviderKeyRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = save_provider_key(body.provider_id, api_key=body.api_key, secret_key=body.secret_key, clear=body.clear)
    except ProviderConfigError as exc:
        raise APIException(400, "INVALID_PROVIDER", str(exc)) from exc
    record_audit(db, actor=actor, action="v7.provider.key.update", entity_type="secret_ref", entity_id=body.provider_id, detail={"cleared": body.clear, "has_key": res["has_key"]})
    db.commit()
    return res


@router.post("/providers/{provider_id}/test")
def providers_test_v7(
    provider_id: str,
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    try:
        return test_provider_connection(provider_id)
    except ProviderConfigError as exc:
        raise APIException(400, "INVALID_PROVIDER", str(exc)) from exc


@router.put("/cost-guard")
def cost_guard_update_v7(
    body: CostGuardUpdateRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = update_cost_guard(body.model_dump(exclude_none=True))
    record_audit(db, actor=actor, action="v7.cost_guard.update", entity_type="setting", entity_id="cost_guard", detail=cfg["cost_guard"])
    db.commit()
    return {"ok": True, "config": cfg}


@router.post("/cost-guard/reset-ledger")
def cost_guard_reset_v7(actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    led = reset_cloud_spend_ledger()
    record_audit(db, actor=actor, action="v7.cost_guard.reset", entity_type="setting", entity_id="cloud_spend_ledger")
    db.commit()
    return {"ok": True, "spend_ledger": led}


@router.post("/setup-wizard/run")
def setup_wizard_run_v7(
    body: GuidedSetupRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    task = start_guided_auto_setup(**body.model_dump())
    record_audit(db, actor=actor, action="v7.setup_wizard.start", entity_type="setup_task", entity_id=task["task_id"], detail={"director": body.director_provider, "video": body.video_provider, "voice": body.voice_provider})
    db.commit()
    return {"ok": True, "task": task}


@router.get("/setup-wizard/tasks")
def setup_wizard_tasks_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_setup_task(None)


@router.get("/setup-wizard/tasks/{task_id}")
def setup_wizard_task_detail_v7(task_id: str, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_setup_task(task_id)


@router.post("/setup-wizard/complete")
def setup_wizard_complete_v7(
    completed: bool = True,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = set_onboarding_completed(completed)
    record_audit(db, actor=actor, action="v7.setup_wizard.complete", entity_type="setting", entity_id="onboarding", detail={"completed": completed})
    db.commit()
    return {"ok": True, "config": cfg}


# ── PHASE 2 ENDPOINTS: 4 RESEARCH & SCRIPT ROOMS + SHARED SCRIPTDRAFT VAULT ──


@router.get("/drafts")
def drafts_list_v7(
    room_type: str | None = Query(default=None),
    sub_genre: str | None = Query(default=None),
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    return {"drafts": list_script_drafts(room_type=room_type, sub_genre=sub_genre)}


@router.get("/drafts/{draft_id}")
def drafts_get_v7(draft_id: str, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    d = get_script_draft(draft_id)
    if d is None:
        raise APIException(404, "DRAFT_NOT_FOUND", f"Senaryo taslağı bulunamadı: {draft_id}")
    return {"draft": d}


@router.post("/drafts")
def drafts_create_v7(
    body: ScriptDraftUpsertRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    saved = save_script_draft(body.model_dump())
    record_audit(db, actor=actor, action="v7.draft.save", entity_type="script_draft", entity_id=saved["id"], detail={"room_type": saved["room_type"]})
    db.commit()
    return {"ok": True, "draft": saved}


@router.put("/drafts/{draft_id}")
def drafts_update_v7(
    draft_id: str,
    body: dict[str, Any],
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    updated = update_script_draft(draft_id, body)
    if updated is None:
        raise APIException(404, "DRAFT_NOT_FOUND", f"Senaryo taslağı bulunamadı: {draft_id}")
    record_audit(db, actor=actor, action="v7.draft.update", entity_type="script_draft", entity_id=draft_id)
    db.commit()
    return {"ok": True, "draft": updated}


@router.delete("/drafts/{draft_id}")
def drafts_delete_v7(
    draft_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not delete_script_draft(draft_id):
        raise APIException(404, "DRAFT_NOT_FOUND", f"Senaryo taslağı bulunamadı: {draft_id}")
    record_audit(db, actor=actor, action="v7.draft.delete", entity_type="script_draft", entity_id=draft_id)
    db.commit()
    return {"ok": True, "deleted": draft_id}


@router.post("/rooms/trend/generate-script")
def room_trend_generate_v7(body: TrendScriptRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return generate_trend_script(**body.model_dump())
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


@router.get("/rooms/series/bibles")
def room_series_list_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"series": list_series_bibles()}


@router.post("/rooms/series/bibles/generate")
def room_series_create_v7(body: SeriesBibleRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return generate_series_bible_ai(**body.model_dump())
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


@router.delete("/rooms/series/bibles/{series_id}")
def room_series_delete_v7(series_id: str, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    if not delete_series_bible(series_id):
        raise APIException(404, "SERIES_NOT_FOUND", f"Dizi bulunamadı: {series_id}")
    return {"ok": True, "deleted": series_id}


@router.post("/rooms/series/episodes/generate")
def room_series_episode_v7(body: SeriesEpisodeRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return generate_series_episode_script(**body.model_dump())
    except ValueError as exc:
        raise APIException(404, "SERIES_NOT_FOUND", str(exc)) from exc
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


@router.get("/rooms/cartoon/presets")
def room_cartoon_presets_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"presets": list(CARTOON_STYLE_PRESETS.values())}


@router.post("/rooms/cartoon/generate")
def room_cartoon_generate_v7(body: CartoonScriptRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return generate_cartoon_script(**body.model_dump())
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


@router.post("/rooms/interactive/generate")
def room_interactive_generate_v7(body: InteractiveEpisodeRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return generate_interactive_episode(**body.model_dump())
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


@router.post("/rooms/interactive/{draft_id}/votes")
def room_interactive_votes_v7(draft_id: str, body: InteractiveVotesRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    updated = record_interactive_votes(draft_id, body.votes)
    if updated is None:
        raise APIException(404, "DRAFT_NOT_FOUND", f"İnteraktif bölüm bulunamadı: {draft_id}")
    return {"ok": True, "draft": updated}


@router.post("/rooms/interactive/{draft_id}/continue")
def room_interactive_continue_v7(draft_id: str, body: InteractiveContinueRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return continue_interactive_branch(parent_draft_id=draft_id, **body.model_dump())
    except ValueError as exc:
        raise APIException(400, "INVALID_BRANCH", str(exc)) from exc
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


@router.get("/rooms/other-genres/catalog")
def room_other_genres_catalog_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"genres": list(OTHER_GENRES_CATALOG.values())}


@router.post("/rooms/other-genres/fact-sheet")
def room_other_genres_fact_sheet_v7(body: FactSheetRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"fact_sheet": fetch_genre_fact_sheet(**body.model_dump())}


@router.post("/rooms/other-genres/generate-script")
def room_other_genres_script_v7(body: OtherGenreScriptRequest, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    try:
        return generate_other_genre_script(**body.model_dump())
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "DIRECTOR_AI_UNAVAILABLE", str(exc)) from exc


# ── PHASE 3 ENDPOINTS: SLAYTSIZ PRODUCTION STUDIO + PREVIEWABLE VOICE CATALOG ──


@router.post("/productions/create")
def production_create_v7(
    body: ProductionCreateV7Request,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    payload = body.model_dump()
    try:
        assert_no_slideshow_mode(payload)
    except ValueError as exc:
        raise APIException(400, "SLIDESHOW_FORBIDDEN", str(exc)) from exc

    project_id = f"vf7_{uuid.uuid4().hex[:10]}"
    payload["project_id"] = project_id
    payload["enqueued_by"] = actor

    if body.use_blender_editable_3d and body.studio_id == "3d_animation":
        if not get_settings().resolved_blender_bin.is_file():
            raise APIException(
                400,
                "BLENDER_NOT_INSTALLED",
                "Düzenlenebilir Blender 4.5 LTS 3D seçeneği için Blender kurulu değil. "
                "Bu seçeneği kapatıp Wan 2.2 veya Bulut Video (Higgsfield/Kling/fal.ai) ile 3D video üretebilirsiniz.",
            )
        job_type = "single_video"
        payload["topic_title"] = body.topic
        payload["director_style"] = body.style_id
        payload["target_duration_sec"] = body.duration_sec
        # Strictly force genuine Blender 3D rendering on EVERY shot — NEVER drop into 2.5D photo slideshow!
        draft_obj = get_script_draft(body.draft_id) if body.draft_id else None
        raw_shots = list(body.scenes_override or (draft_obj or {}).get("scenes") or [])
        if not raw_shots:
            n_shots = max(3, min(10, round(body.duration_sec / 6.0)))
            raw_shots = [
                {"scene_index": idx, "narration_segment": f"{body.topic} — 3D sahne {idx + 1}.", "emotion": body.emotion}
                for idx in range(n_shots)
            ]
        payload["scenes_override"] = [
            {
                "shot_index": idx + 1,
                "render_mode": "blender_3d",
                "visual_engine": "blender_3d",
                "visual_prompt": "",
                "dialogue_text": str(sc.get("narration_segment") or sc.get("dialogue_text") or body.topic).strip(),
                "emotion": str(sc.get("emotion") or body.emotion),
                "camera_motion": str(sc.get("camera_motion") or "dolly_push"),
                "diegetic_label": body.topic[:24],
            }
            for idx, sc in enumerate(raw_shots)
        ]
    else:
        job_type = "v7_production"

    job, _created = enqueue_unified_job(
        db,
        job_type=job_type,
        title=body.topic[:180],
        payload=payload,
        priority=70,
        requires_gpu=True,
        source_trigger="v7_studio",
        actor=actor,
    )
    if body.draft_id:
        mark_draft_sent_to_production(body.draft_id, job.id)
    return {
        "ok": True,
        "job_id": job.id,
        "project_id": project_id,
        "job_type": job_type,
        "status": job.status,
        "estimate": estimate_job_footprint(body.duration_sec, body.profile),
    }


@router.get("/voices/catalog")
def voices_catalog_v7(
    include_cloud_live: bool = Query(default=True),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return list_unified_voice_catalog(db, include_cloud_live=include_cloud_live)


@router.put("/voices/default")
def voices_set_default_v7(
    body: DefaultVoiceRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    saved = set_selected_default_voice(body.model_dump())
    record_audit(db, actor=actor, action="v7.voice.default.set", entity_type="voice", entity_id=body.voice_key)
    db.commit()
    return {"ok": True, "selected_default": saved}


@router.get("/voices/preview/{voice_key:path}")
def voices_preview_get_v7(
    voice_key: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    try:
        wav_path = ensure_voice_preview_wav(voice_key, db=db)
    except ValueError as exc:
        raise APIException(404, "VOICE_NOT_FOUND", str(exc)) from exc
    except CostGuardError as exc:
        raise APIException(402, "COST_GUARD_BLOCKED", str(exc)) from exc
    except Exception as exc:
        raise APIException(503, "VOICE_PREVIEW_UNAVAILABLE", f"Ses önizlemesi üretilemedi: {str(exc)[:220]}") from exc
    media_type = "audio/mpeg" if wav_path.suffix.lower() == ".mp3" else "audio/wav"
    return FileResponse(str(wav_path), media_type=media_type, filename=wav_path.name)


# ── PHASE 4 ENDPOINTS: AI EDITOR, SURGICAL QC & TELEGRAM BOT ──


@router.get("/editor/presets")
def editor_presets_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {
        "color_grades": [{"id": k, "filter": v} for k, v in COLOR_GRADE_FILTERS.items()],
        "pacing_profiles": [{"id": k, **v} for k, v in PACING_PROFILES.items()],
        "sfx_catalog": list_sfx_catalog(ensure_files=False),
        "surgical_layers": [
            {"id": "EDIT_ONLY", "label_tr": "Sadece Kurgu / SFX / Renk / Altyazı"},
            {"id": "VOICE_AND_EDIT", "label_tr": "Seslendirme + Kurgu"},
            {"id": "SINGLE_SCENE_REGEN", "label_tr": "Tekil Sahne Yeniden Üretim"},
            {"id": "FULL_SCRIPT_REWRITE", "label_tr": "Senaryo & Video Baştan Üretim"},
        ],
    }


@router.post("/productions/{project_id}/surgical-revise")
def surgical_revise_v7(
    project_id: str,
    body: SurgicalReviseRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = get_settings()
    proj_dir = safe_resolve_under(cfg.resolved_media_root / "v7_projects", project_id)
    if not proj_dir.is_dir():
        proj_dir = safe_resolve_under(cfg.resolved_media_root / "wan22_projects", project_id)
    if not (proj_dir / "checkpoint.json").is_file():
        raise APIException(404, "PROJECT_NOT_FOUND", f"Proje checkpoint bulunamadı: {project_id}")

    job, _ = enqueue_unified_job(
        db,
        job_type="v7_surgical_revision",
        title=f"Cerrahi Revizyon ({body.layer}): {project_id}",
        payload={
            "project_id": project_id,
            "work_dir": str(proj_dir),
            **body.model_dump(),
        },
        priority=85,
        requires_gpu=(body.layer != "EDIT_ONLY"),
        source_trigger="ui_surgical_revision",
        actor=actor,
    )
    return {"ok": True, "job_id": job.id, "layer": body.layer}


@router.get("/telegram/status")
def telegram_status_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_telegram_bot().get_status()


@router.put("/telegram/config")
def telegram_config_v7(
    body: TelegramConfigRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    st = get_telegram_bot().configure(**body.model_dump())
    record_audit(db, actor=actor, action="v7.telegram.config.update", entity_type="telegram", entity_id="bot", detail={"enabled": st["enabled"], "chat_count": len(st["allowed_chat_ids"])})
    db.commit()
    return {"ok": True, "status": st}


@router.post("/telegram/test")
def telegram_test_v7(send_ping: bool = True, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_telegram_bot().test_connection(send_ping=send_ping)


@router.post("/telegram/polling/start")
def telegram_poll_start_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    bot = get_telegram_bot()
    bot.start_polling()
    return {"ok": True, "status": bot.get_status()}


@router.post("/telegram/polling/stop")
def telegram_poll_stop_v7(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    bot = get_telegram_bot()
    bot.stop_polling()
    return {"ok": True, "status": bot.get_status()}


@router.post("/telegram/send-approval/{bundle_id}")
def telegram_send_bundle_v7(
    bundle_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    b = db.get(PublishBundle, bundle_id)
    if b is None or not b.video_path or not Path(b.video_path).is_file():
        raise APIException(404, "BUNDLE_VIDEO_NOT_FOUND", "Onaya gönderilecek doğrulanmış video bulunamadı.")
    try:
        rec = get_telegram_bot().send_video_for_approval(
            bundle_id=b.id,
            project_id=b.project_id or b.id,
            title=b.title,
            master_mp4=Path(b.video_path),
            work_dir=Path(b.video_path).parent,
            qc_summary=b.qc_summary_json or {},
        )
    except Exception as exc:
        raise APIException(400, "TELEGRAM_SEND_FAILED", str(exc)) from exc
    record_audit(db, actor=actor, action="v7.telegram.approval.send", entity_type="publish_bundle", entity_id=bundle_id, detail={"approval_id": rec["id"]})
    db.commit()
    return {"ok": True, "approval": rec}


@router.post("/telegram/approvals/{approval_id}/approve")
def telegram_approve_ui_v7(
    approval_id: str,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = get_telegram_bot().approve_by_id(approval_id)
    except ValueError as exc:
        raise APIException(404, "APPROVAL_NOT_FOUND", str(exc)) from exc
    record_audit(db, actor=actor, action="v7.telegram.approval.approve", entity_type="telegram_approval", entity_id=approval_id)
    db.commit()
    return res


@router.post("/telegram/approvals/{approval_id}/reject")
def telegram_reject_ui_v7(
    approval_id: str,
    body: TelegramRejectRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = get_telegram_bot().submit_rejection_feedback(
            approval_id,
            feedback_text=body.feedback_text,
            category_hint=body.category_hint,
        )
    except ValueError as exc:
        raise APIException(404, "APPROVAL_NOT_FOUND", str(exc)) from exc
    record_audit(db, actor=actor, action="v7.telegram.approval.reject", entity_type="telegram_approval", entity_id=approval_id, detail={"layer": res["revision"]["layer"]})
    db.commit()
    return res

from auth import require_local_user
from services.system_center import installer as components

class ComponentPlan(BaseModel):
    confirm: bool = False
    ids: list[str] = Field(default_factory=list,max_length=10)
    targets: dict[str,str] = Field(default_factory=dict)

@router.get("/components")
def component_scan(_actor: str = Depends(require_local_user)):
    return components.scan()

@router.get("/components/job")
def component_job(_actor: str = Depends(require_local_user)):
    return components.job()

@router.post("/components/cancel/{job_id}")
def component_cancel(job_id: str, _actor: str = Depends(require_local_user)):
    return components.cancel(job_id)

@router.post("/components/install",status_code=202)
def component_install(body: ComponentPlan, _actor: str = Depends(require_local_user)):
    if not body.confirm:
        raise APIException(400,"CONSENT_REQUIRED","Onay gerekli.")
    try:
        return components.start(body.ids,body.targets)
    except components.Failure as e:
        raise APIException(409,"SETUP_ERROR",str(e)) from e

@router.post("/components/lemonade/{key}")
def component_register(key: str,body: ComponentPlan, _actor: str = Depends(require_local_user)):
    if not body.confirm:
        raise APIException(400,"CONSENT_REQUIRED","Onay gerekli.")
    try:
        return components.register(key)
    except components.Failure as e:
        raise APIException(409,"SETUP_ERROR",str(e)) from e
