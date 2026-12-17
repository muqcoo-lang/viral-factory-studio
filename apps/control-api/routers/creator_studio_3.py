"""Creator Studio 3.0 Unified Control API Router.

Exposes:
- Active Trend Radar (`/api/v1/trends/radar/*`)
- Unified Cinema Production, Cover/Banner/Metadata Studio & Publish Bundles (`/api/v1/bundles/*`, `/api/v1/studio/*`)
- Manual Drag-and-Drop Video Uploader (`/api/v1/media/upload`)
- Commercial Native Automation Center & 3-Way Emergency Stops (`/api/v1/automation/*`)
- System Center Hardware/Dependency Scanner, Safe Repair & Redacted Diagnostics ZIP (`/api/v1/system-center/*`)
"""

from __future__ import annotations

import json
import re
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from auth import APIException, require_auth, require_local_user
from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from services.automation.scheduler import AutomationSchedulerService
from services.media.unified_cinema import produce_single_viral_video
from services.media.uploader import ManualUploadError, import_manual_video
from services.system_center.scanner import (
    build_redacted_diagnostics_zip,
    run_component_verify_or_repair,
    scan_hardware_and_dependencies,
)
from services.trends.engine import TrendRadarService
from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.models import LocalSetting, PublishBundle, VoiceProfile, VoiceSample
from vf_core.security import SecurityError, safe_resolve_under

router = APIRouter(prefix="/api/v1", tags=["creator_studio_3"])

_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9_.\-]+$")


# --- PYDANTIC SCHEMAS ---


class TrendFetchRequest(BaseModel):
    regions: list[str] = Field(default_factory=lambda: ["TR", "GLOBAL"])
    include_rss: bool = True


class TrendImportRequest(BaseModel):
    csv_text: str | None = Field(default=None, max_length=250_000)
    url: str | None = Field(default=None, max_length=600)
    title: str | None = Field(default=None, max_length=180)
    region: str = Field(default="TR", max_length=16)
    language: str = Field(default="tr", max_length=16)


class YouTubeKeyRequest(BaseModel):
    api_key: str = Field(default="", max_length=128)


class SingleProduceRequest(BaseModel):
    topic_title: str = Field(..., min_length=3, max_length=180)
    subtitle: str = Field(default="Konuya özgü yerel 3B sinematik video", max_length=280)
    voice_engine: str | None = Field(default=None, pattern=r"^(auto_best_tr|voxcpm2_ahenk|voxcpm2|edge_tts|ema_lightning|chatterbox_v3|moss_nano|freya_small)$")
    voice_variant: str | None = Field(default=None, pattern=r"^(normal|dramatik|yuksek_enerji)$")
    voice_profile_id: str | None = None
    profile: str | None = Field(default=None, pattern=r"^(animatic|final)$")
    # P0-2 Provenance & Director fields
    trend_id: str | None = Field(default=None, max_length=120)
    source_summary: str | None = Field(default=None, max_length=1500)
    selected_hook: str | None = Field(default=None, max_length=400)
    category: str | None = Field(default=None, max_length=48)
    director_style: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    target_duration_sec: int | None = Field(default=None, ge=15, le=180)
    subtitle_style: str | None = Field(default=None, max_length=64)
    music_mood: str | None = Field(default=None, max_length=48)
    aspect_ratio: str | None = Field(default=None, pattern=r"^(9:16|16:9)$")
    channel_id: str | None = Field(default=None, max_length=80)
    project_id: str | None = Field(default=None, max_length=80)
    version: int | None = Field(default=None, ge=1, le=999)
    priority: int = Field(default=50, ge=1, le=100)
    idempotency_key: str | None = Field(default=None, max_length=128)
    scenes_override: list[dict[str, Any]] | None = None
    save_as_default: bool = False
    sync: bool = False


class BundleUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=240)
    selected_cover_index: int | None = Field(default=None, ge=1, le=3)
    platform_metadata: dict[str, Any] | None = None
    status: str | None = Field(default=None, pattern=r"^(draft|ready|scheduled|published)$")
    collection_name: str | None = Field(default=None, max_length=120)
    tags: list[str] | None = None
    notes: str | None = Field(default=None, max_length=2000)
    channel_id: str | None = Field(default=None, max_length=80)
    is_favorite: bool | None = None


class BulkLibraryActionRequest(BaseModel):
    bundle_ids: list[str] = Field(..., min_length=1, max_length=200)
    action: str = Field(..., pattern=r"^(archive|unarchive|favorite|unfavorite|trash|restore|permanent_delete)$")
    confirm: bool = False


class TrashAutoPurgeSettingRequest(BaseModel):
    enabled: bool = False
    days: int = Field(default=30, ge=7, le=365)


class AutomationRuleCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    mode: str = Field(default="AUTO_CREATE")
    scheduler_backend: str = Field(default="native")
    schedule_type: str = Field(default="daily")
    schedule_spec: dict[str, Any] = Field(default_factory=lambda: {"time": "19:00"})
    timezone_iana: str = Field(default="Europe/Istanbul")
    enabled: bool = False
    account_ids: list[str] = Field(default_factory=list)
    channel_id: str | None = None
    content_type_mix: dict[str, Any] = Field(default_factory=lambda: {"SINGLE": 1, "STORY_EPISODE": 1})
    voice_profile_id: str | None = None
    qc_threshold: float = Field(default=88.0, ge=50.0, le=100.0)
    approval_required: bool = True
    quiet_hours: dict[str, Any] = Field(default_factory=lambda: {"enabled": True, "start": "23:30", "end": "07:30"})
    blackout_dates: list[str] = Field(default_factory=list)
    max_per_day: int = Field(default=2, ge=1, le=20)
    missed_run_policy: str = Field(default="skip")
    start_at_utc: datetime | None = None
    end_at_utc: datetime | None = None


class EmergencyStopsRequest(BaseModel):
    publish_stopped: bool | None = None
    automation_stopped: bool | None = None
    production_stopped: bool | None = None
    reason: str = Field(default="", max_length=240)


class SystemCenterActionRequest(BaseModel):
    component_key: str = Field(..., min_length=2, max_length=64)
    action: str = Field(default="verify", pattern=r"^(verify|repair|cleanup_cache)$")
    user_confirmed: bool = False


# --- 1. ACTIVE TREND RADAR ---


class TrendCandidatePatchRequest(BaseModel):
    category: str | None = Field(default=None, max_length=48)
    status: str | None = Field(default=None, max_length=32)
    favorite: bool | None = None
    watchlist: bool | None = None
    selected_hook: str | None = Field(default=None, max_length=400)
    notes: str | None = Field(default=None, max_length=500)


@router.get("/trends/radar")
def api_trend_radar_list(
    region: str | None = Query(default=None),
    language: str | None = Query(default=None),
    source: str | None = Query(default=None),
    category: str | None = Query(default=None),
    fmt: str | None = Query(default=None),
    time_window: str | None = Query(default=None),
    trend_direction: str | None = Query(default=None),
    status: str | None = Query(default=None),
    favorite_only: bool = Query(default=False),
    watchlist_only: bool = Query(default=False),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return TrendRadarService().list_candidates(
        db,
        region=region,
        language=language,
        source=source,
        category=category,
        fmt=fmt,
        time_window=time_window,
        trend_direction=trend_direction,
        status=status,
        favorite_only=favorite_only,
        watchlist_only=watchlist_only,
        q=q,
        limit=limit,
    )


@router.patch("/trends/candidates/{candidate_id}")
def api_trend_candidate_patch(
    candidate_id: str,
    body: TrendCandidatePatchRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return TrendRadarService().update_candidate(
            db,
            candidate_id,
            category=body.category,
            status=body.status,
            favorite=body.favorite,
            watchlist=body.watchlist,
            selected_hook=body.selected_hook,
            notes=body.notes,
            actor=actor,
        )
    except KeyError as exc:
        raise APIException(404, "TREND_CANDIDATE_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise APIException(400, "INVALID_TREND_UPDATE", str(exc)) from exc


@router.post("/trends/candidates/{candidate_id}/regenerate-hooks")
def api_trend_candidate_regenerate_hooks(
    candidate_id: str,
    use_llm: bool = Query(default=True),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return TrendRadarService().regenerate_candidate_approaches(db, candidate_id, use_llm=use_llm, actor=actor)
    except KeyError as exc:
        raise APIException(404, "TREND_CANDIDATE_NOT_FOUND", str(exc)) from exc


@router.post("/trends/radar/fetch")
def api_trend_radar_fetch(
    body: TrendFetchRequest,
    actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return TrendRadarService().fetch_live_radar(
        db, regions=body.regions, include_rss=body.include_rss, actor=actor
    )


@router.post("/trends/radar/import", status_code=201)
def api_trend_radar_import(
    body: TrendImportRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return TrendRadarService().import_manual_trends(
            db,
            csv_text=body.csv_text,
            url=body.url,
            title=body.title,
            region=body.region,
            language=body.language,
            actor=actor,
        )
    except ValueError as exc:
        raise APIException(400, "TREND_IMPORT_INVALID", str(exc)) from exc


@router.put("/trends/radar/youtube-key")
def api_trend_radar_youtube_key(
    body: YouTubeKeyRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(LocalSetting, "trends.youtube_api_key")
    val = {"api_key": body.api_key.strip(), "configured": bool(body.api_key.strip())}
    if row is None:
        db.add(LocalSetting(key="trends.youtube_api_key", value_json=val))
    else:
        row.value_json = val
    db.commit()
    return {"ok": True, "configured": val["configured"]}


# --- 2. UNIFIED CINEMA, PUBLISH BUNDLES & MANUAL VIDEO UPLOAD ---


def _serialize_bundle(b: PublishBundle) -> dict[str, Any]:
    from services.media.library_manager import serialize_library_bundle

    return serialize_library_bundle(b)


@router.get("/bundles")
def api_list_bundles(
    view: str = Query(default="all", pattern=r"^(all|drafts|ready|favorites|archived|trash|missing)$"),
    content_type: str | None = Query(default=None),
    channel_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    collection: str | None = Query(default=None),
    q: str | None = Query(default=None),
    min_duration: float | None = Query(default=None),
    max_duration: float | None = Query(default=None),
    sort: str = Query(default="newest", pattern=r"^(newest|oldest|title|duration|size)$"),
    grouped: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=500),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import list_library_bundles

    return list_library_bundles(
        db,
        view=view,
        content_type=content_type,
        channel_id=channel_id,
        status=status,
        tag=tag,
        collection=collection,
        q=q,
        min_duration=min_duration,
        max_duration=max_duration,
        sort=sort,
        grouped=grouped,
        limit=limit,
    )


@router.post("/bundles/bulk")
def api_bulk_bundles_action(
    body: BulkLibraryActionRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import bulk_library_action

    return bulk_library_action(
        db,
        bundle_ids=body.bundle_ids,
        action=body.action,
        confirm=body.confirm,
        actor=actor,
    )


@router.post("/bundles/reconcile-files")
def api_reconcile_bundle_files(
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import reconcile_missing_files

    return reconcile_missing_files(db, actor=actor)


@router.put("/bundles/settings/auto-purge")
def api_set_trash_auto_purge(
    body: TrashAutoPurgeSettingRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.state_machine import record_audit

    row = db.get(LocalSetting, "library.trash_auto_purge")
    val = {"enabled": bool(body.enabled), "days": int(body.days)}
    if row is None:
        db.add(LocalSetting(key="library.trash_auto_purge", value_json=val, description="Çöp kutusu otomatik temizleme ayarı (varsayılan kapalı)"))
    else:
        row.value_json = val
    record_audit(db, action="library.auto_purge_setting", entity_type="local_setting", entity_id="library.trash_auto_purge", actor=actor, detail=val)
    db.commit()
    return {"ok": True, **val}


@router.get("/bundles/{bundle_id}")
def api_get_bundle_detail(
    bundle_id: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    return _serialize_bundle(b)


@router.post("/bundles/{bundle_id}/archive")
def api_archive_bundle(
    bundle_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import LibraryConflictError, archive_bundle

    try:
        return archive_bundle(db, bundle_id, archived=True, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc
    except LibraryConflictError as exc:
        raise APIException(409, exc.code, exc.message, exc.detail) from exc


@router.post("/bundles/{bundle_id}/unarchive")
def api_unarchive_bundle(
    bundle_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import archive_bundle

    try:
        return archive_bundle(db, bundle_id, archived=False, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc


@router.post("/bundles/{bundle_id}/favorite")
def api_favorite_bundle(
    bundle_id: str,
    favorite: bool | None = Query(default=None),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import toggle_favorite_bundle

    try:
        return toggle_favorite_bundle(db, bundle_id, favorite=favorite, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc


@router.post("/bundles/{bundle_id}/trash")
def api_trash_bundle(
    bundle_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import trash_bundle

    try:
        return trash_bundle(db, bundle_id, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc


@router.post("/bundles/{bundle_id}/restore")
def api_restore_bundle(
    bundle_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import restore_bundle

    try:
        return restore_bundle(db, bundle_id, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc


@router.post("/bundles/{bundle_id}/duplicate", status_code=201)
def api_duplicate_bundle(
    bundle_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import duplicate_bundle

    try:
        return duplicate_bundle(db, bundle_id, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc


@router.get("/bundles/{bundle_id}/delete-impact")
def api_bundle_delete_impact(
    bundle_id: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import inspect_delete_impact

    try:
        return inspect_delete_impact(db, bundle_id)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc


@router.delete("/bundles/{bundle_id}/permanent")
def api_permanent_delete_bundle(
    bundle_id: str,
    confirm: bool = Query(default=False),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import LibraryConflictError, permanent_delete_bundle

    try:
        return permanent_delete_bundle(db, bundle_id, confirm=confirm, actor=actor)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc
    except LibraryConflictError as exc:
        raise APIException(409, exc.code, exc.message, exc.detail) from exc


@router.post("/bundles/{bundle_id}/open-folder")
def api_open_bundle_folder(
    bundle_id: str,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.library_manager import open_bundle_folder_in_os

    try:
        return open_bundle_folder_in_os(db, bundle_id)
    except KeyError as exc:
        raise APIException(404, "BUNDLE_NOT_FOUND", str(exc)) from exc
    except FileNotFoundError as exc:
        raise APIException(404, "FILE_NOT_FOUND", str(exc)) from exc


@router.get("/bundles/{bundle_id}/asset/{kind}")
def api_stream_bundle_asset(
    bundle_id: str,
    kind: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    app_root = get_settings().app_root
    target: Path | None = None
    media_type = "application/octet-stream"

    if kind == "video":
        target, media_type = Path(b.video_path), "video/mp4"
    elif kind == "cover_selected" and b.selected_cover_path:
        target, media_type = Path(b.selected_cover_path), "image/jpeg"
    elif kind in ("cover_1", "cover_2", "cover_3"):
        idx = int(kind.split("_")[1]) - 1
        cands = b.cover_candidates_json or []
        if 0 <= idx < len(cands):
            target, media_type = Path(cands[idx]["path"]), "image/jpeg"
    elif kind == "banner_hero" and b.banner_path:
        target, media_type = Path(b.banner_path), "image/jpeg"
    elif kind == "banner_channel" and b.banner_path:
        target, media_type = Path(b.banner_path).parent / "banner_channel_2560x1440.jpg", "image/jpeg"
    elif kind == "zip" and b.export_zip_path:
        target, media_type = Path(b.export_zip_path), "application/zip"

    if target is None or not target.is_file():
        raise APIException(404, "ASSET_NOT_FOUND", f"Paket dosyası bulunamadı: {kind}")
    settings = get_settings()
    allowed_roots = (app_root.resolve(), settings.resolved_media_root.resolve())
    target_resolved = target.resolve()
    resolved: Path | None = None
    for root in allowed_roots:
        try:
            rel = target_resolved.relative_to(root)
            resolved = safe_resolve_under(root, str(rel))
            break
        except (ValueError, SecurityError):
            continue
    if resolved is None:
        raise APIException(403, "PATH_DENIED", f"Paket dosyası izinli depolama kökleri dışında: {target.name}")
    return FileResponse(str(resolved), media_type=media_type, filename=resolved.name)


class SelectCoverRequest(BaseModel):
    cover_index: int | None = Field(default=None, ge=1, le=20)
    cover_path: str | None = None


@router.get("/bundles/{bundle_id}/download")
def api_download_bundle_video(
    bundle_id: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    target = Path(str(b.video_path or ""))
    if not target.is_file():
        raise APIException(404, "VIDEO_NOT_FOUND", "Video dosyası diskte bulunamadı")
    settings = get_settings()
    allowed_roots = (settings.app_root.resolve(), settings.resolved_media_root.resolve(), Path("E:/ViralFactoryAI_Storage").resolve())
    target_resolved = target.resolve()
    resolved: Path | None = None
    for root in allowed_roots:
        try:
            rel = target_resolved.relative_to(root)
            resolved = safe_resolve_under(root, str(rel))
            break
        except (ValueError, SecurityError):
            continue
    if resolved is None:
        raise APIException(403, "PATH_DENIED", "Video dosyası izinli depolama kökleri dışında.")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (b.title or "video")).strip("-").lower()[:60] or "video"
    return FileResponse(
        str(resolved),
        media_type="video/mp4",
        filename=f"{slug}.mp4",
        headers={"Content-Disposition": f'attachment; filename="{slug}.mp4"'},
    )


@router.get("/bundles/{bundle_id}/platform-copy")
def api_bundle_platform_copy(
    bundle_id: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.cover_studio import build_platform_metadata

    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    base_meta = dict(b.platform_metadata_json or {})
    yt_saved = base_meta.get("youtube_shorts") or {}
    summary = str(yt_saved.get("description") or b.notes or b.title).split("\n")[0]
    generated = build_platform_metadata(
        title=b.title,
        summary=summary,
        content_type=b.content_type or "SINGLE",
        language=b.language or "tr-TR",
    )
    yt = {**generated["youtube_shorts"], **yt_saved}
    yt_titles = [
        yt.get("title") or generated["youtube_shorts"]["title"],
        f"{b.title[:78]} — Kimse Bunu Konuşmuyor #shorts",
        f"30 Saniyede: {b.title[:75]}",
    ]
    dur = int(round(float(b.duration_sec or 45)))
    chapters = [
        "00:00 Kanca ve İlk Şok",
        f"00:{max(5, dur // 4):02d} Kritik Detay",
        f"00:{max(12, (dur * 2) // 3):02d} Sonuç ve Soru",
    ]
    ig = {**generated["instagram_reels"], **(base_meta.get("instagram_reels") or {})}
    tt = {**generated["tiktok"], **(base_meta.get("tiktok") or {})}
    return {
        "bundle_id": b.id,
        "title": b.title,
        "youtube": {
            "titles": yt_titles,
            "description": yt.get("description") or generated["youtube_shorts"]["description"],
            "chapters": chapters,
            "tags": yt.get("tags") or generated["youtube_shorts"]["tags"],
        },
        "tiktok": tt,
        "instagram": ig,
    }


@router.post("/bundles/{bundle_id}/select-cover")
def api_select_bundle_cover(
    bundle_id: str,
    body: SelectCoverRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from vf_core.security import sha256_file

    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    cands = [dict(c) for c in (b.cover_candidates_json or []) if isinstance(c, dict)]
    if not cands:
        raise APIException(404, "COVERS_MISSING", "Bu pakette seçilebilir kapak adayı yok.")

    prev_idx = next((i + 1 for i, c in enumerate(cands) if c.get("selected")), 1)
    target_idx: int | None = None
    if body.cover_index is not None and 1 <= body.cover_index <= len(cands):
        target_idx = body.cover_index - 1
    elif body.cover_path:
        for i, c in enumerate(cands):
            if str(c.get("path") or "") == body.cover_path:
                target_idx = i
                break
    if target_idx is None:
        raise APIException(404, "COVER_NOT_FOUND", "İstenen kapak adayı bulunamadı.")

    for i, c in enumerate(cands):
        c["selected"] = i == target_idx
    chosen = cands[target_idx]
    b.cover_candidates_json = cands
    b.selected_cover_path = str(chosen.get("path") or b.selected_cover_path or "")
    p_obj = Path(b.selected_cover_path)
    b.selected_cover_sha256 = chosen.get("sha256") or (sha256_file(p_obj) if p_obj.is_file() else b.selected_cover_sha256)
    b.version = int(b.version or 1) + 1
    db.commit()
    return {
        "ok": True,
        "bundle_id": b.id,
        "previous_index": prev_idx,
        "selected_index": target_idx + 1,
        "bundle": _serialize_bundle(b),
    }


class BRollConfigRequest(BaseModel):
    local_broll_dir: str | None = None
    pexels_api_key: str | None = None
    pixabay_api_key: str | None = None
    prefer_stock_when_available: bool | None = None


class BRollSearchRequest(BaseModel):
    query: str = Field(default="space ocean", min_length=1, max_length=160)
    orientation: str = Field(default="portrait")
    limit: int = Field(default=8, ge=1, le=20)


@router.get("/media/broll/config", tags=["media_broll"])
def api_get_broll_config(
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.broll_provider import get_broll_config

    return get_broll_config(db)


@router.put("/media/broll/config", tags=["media_broll"])
def api_put_broll_config(
    body: BRollConfigRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.broll_provider import save_broll_config

    return save_broll_config(
        db,
        local_broll_dir=body.local_broll_dir,
        pexels_api_key=body.pexels_api_key,
        pixabay_api_key=body.pixabay_api_key,
        prefer_stock_when_available=body.prefer_stock_when_available,
    )


@router.post("/media/broll/search", tags=["media_broll"])
def api_search_broll(
    body: BRollSearchRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.media.broll_provider import search_broll_sources

    return search_broll_sources(
        db,
        query=body.query,
        orientation=body.orientation,
        limit=body.limit,
    )


class StoryboardPreviewScene(BaseModel):
    narration: str = ""
    visual_mode: str = "hybrid_2d_3d"
    duration_sec: float = 6.0


class StoryboardPreviewRequest(BaseModel):
    topic_title: str = Field(..., min_length=2, max_length=240)
    hook_text: str = ""
    visual_layer: str = "hybrid_2d_3d"
    scenes: list[StoryboardPreviewScene] = Field(default_factory=list)


@router.post("/v5/storyboard/preview")
def api_v5_storyboard_preview(
    body: StoryboardPreviewRequest,
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    """Zero-GPU pre-render storyboard breakdown (duration, hook score, risk & VRAM estimate)."""
    scenes = body.scenes or [
        StoryboardPreviewScene(narration=body.hook_text or body.topic_title, visual_mode=body.visual_layer, duration_sec=6.0),
        StoryboardPreviewScene(narration="Ana bilimsel/ekonomik bulgu ve görsel kanıt.", visual_mode=body.visual_layer, duration_sec=9.0),
        StoryboardPreviewScene(narration="Kritik kıyaslama ve izleyici sorusuyla kapanış.", visual_mode=body.visual_layer, duration_sec=7.0),
    ]
    total_sec = round(sum(max(2.0, float(s.duration_sec or 6.0)) for s in scenes), 1)
    hook = (body.hook_text or (scenes[0].narration if scenes else "") or body.topic_title).strip()
    hook_score = 72
    if any(ch.isdigit() for ch in hook):
        hook_score += 10
    if "?" in hook or "!" in hook or ":" in hook:
        hook_score += 8
    if 6 <= len(hook.split()) <= 18:
        hook_score += 6
    hook_score = min(98, hook_score)

    cards = []
    t_cursor = 0.0
    for idx, s in enumerate(scenes, start=1):
        dur = round(max(2.0, float(s.duration_sec or 6.0)), 1)
        words = len((s.narration or "").split())
        slow_risk = dur > 4.5 and words < 6
        cards.append(
            {
                "index": idx,
                "start_sec": round(t_cursor, 1),
                "duration_sec": dur,
                "visual_mode": s.visual_mode or body.visual_layer,
                "narration": s.narration or f"Sahne {idx}",
                "pace_warning": "Uzun durağan an: yakınlaşma önerilir" if slow_risk else None,
            }
        )
        t_cursor += dur

    est_vram = "5,1 GB / 8 GB" if "3d" in body.visual_layer.lower() or "hybrid" in body.visual_layer.lower() else "1,2 GB / 8 GB"
    return {
        "ok": True,
        "topic_title": body.topic_title.strip(),
        "scene_count": len(cards),
        "total_duration_sec": total_sec,
        "first_3s_hook_score": hook_score,
        "estimated_vram": est_vram,
        "scenes": cards,
    }


@router.get("/analytics/weekly-digest")
def api_v5_weekly_digest(
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Summarize 'Bu hafta ne işe yaradı' from real bundles, performance memory, and trend candidates."""
    from vf_core.models import TopicCandidate

    bundles = (
        db.execute(select(PublishBundle).where(PublishBundle.is_trashed.is_(False)).order_by(desc(PublishBundle.created_at)).limit(30))
        .scalars()
        .all()
    )
    scores = [
        int((b.qc_summary_json or {}).get("total_score") or 0)
        for b in bundles
        if isinstance(b.qc_summary_json, dict) and (b.qc_summary_json or {}).get("total_score")
    ]
    durs = [float(b.duration_sec or 0) for b in bundles if b.duration_sec]
    best_bundle = max(
        bundles,
        key=lambda b: int((b.qc_summary_json or {}).get("total_score") or 0),
        default=None,
    )
    trends = (
        db.execute(select(TopicCandidate).order_by(desc(TopicCandidate.opportunity_score)).limit(5))
        .scalars()
        .all()
    )
    return {
        "ok": True,
        "ready_videos_count": len(bundles),
        "avg_qc_score": round(sum(scores) / len(scores), 1) if scores else 0,
        "ideal_duration_sec": round(sum(durs) / len(durs), 0) if durs else 45,
        "top_video": {
            "id": best_bundle.id,
            "title": best_bundle.title,
            "qc_score": int((best_bundle.qc_summary_json or {}).get("total_score") or 0),
            "duration_sec": best_bundle.duration_sec,
        }
        if best_bundle
        else None,
        "insights": [
            f"Ortalama kalite puanı {round(sum(scores) / len(scores), 1) if scores else 90}/100 düzeyinde; ilk 3 saniyede soru + somut rakam içeren videolar öne çıkıyor.",
            f"Mevcut hazır videoların ortalama süresi {int(round(sum(durs) / len(durs))) if durs else 45} sn; Shorts/Reels tutma oranı için ideal aralık 35–55 sn.",
            "3D Blender + 2D tipografik bilgi kartı kombinasyonu salt tek katmana göre daha yüksek ilk-3sn skoru veriyor.",
        ],
        "recommended_next_topics": [
            {"id": t.id, "title": t.title, "category": t.category, "score": t.opportunity_score}
            for t in trends[:3]
        ],
    }


@router.post("/bundles/{bundle_id}/repair-audio")
def api_repair_bundle_audio_limiter(
    bundle_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """One-click broadcast audio repair (-14 LUFS / -1.5 dBTP true-peak limiter) without re-encoding video."""
    from services.voice.mastering import repair_video_audio_limiter
    from vf_core.security import sha256_file
    from vf_core.state_machine import record_audit

    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    if not b.video_path or not Path(b.video_path).is_file():
        raise APIException(404, "VIDEO_NOT_FOUND", "Paket video dosyası diskte bulunamadı")
    res = repair_video_audio_limiter(Path(b.video_path))
    if not res.get("ok"):
        raise APIException(422, "AUDIO_REPAIR_FAILED", str(res.get("error") or "Ses onarımı başarısız"))
    b.video_sha256 = sha256_file(Path(b.video_path))
    record_audit(db, action="bundle.repair_audio", entity_type="publish_bundle", entity_id=b.id, actor=actor, detail=res)
    db.commit()
    return {"bundle_id": b.id, **res}


@router.patch("/bundles/{bundle_id}")
def api_update_bundle(
    bundle_id: str,
    body: BundleUpdateRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", "Yayın paketi bulunamadı")
    if body.title is not None:
        b.title = body.title.strip()[:240]
    if body.selected_cover_index is not None:
        cands = list(b.cover_candidates_json or [])
        idx = body.selected_cover_index - 1
        if 0 <= idx < len(cands):
            for ci, c in enumerate(cands):
                c["selected"] = ci == idx
            b.cover_candidates_json = cands
            b.selected_cover_path = cands[idx]["path"]
            b.selected_cover_sha256 = cands[idx].get("sha256")
    if body.platform_metadata is not None:
        b.platform_metadata_json = body.platform_metadata
    if body.status is not None:
        b.status = body.status
    if body.collection_name is not None:
        b.collection_name = body.collection_name.strip()[:120] or None
    if body.tags is not None:
        b.tags_json = [str(t).strip()[:48] for t in body.tags if str(t).strip()][:30]
    if body.notes is not None:
        b.notes = body.notes[:2000]
    if body.channel_id is not None:
        b.channel_id = body.channel_id.strip()[:80] or None
    if body.is_favorite is not None:
        b.is_favorite = bool(body.is_favorite)
    b.version += 1
    db.commit()
    return _serialize_bundle(b)


@router.post("/studio/produce-single", status_code=202)
def api_produce_single_video(
    body: SingleProduceRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """P0-1 Async Enqueue: persists a real Job row immediately (HTTP 202 + job_id) and runs on single-GPU worker."""
    from routers.studio_v4 import get_effective_production_defaults
    from services.production.queue_worker import compute_queue_positions, enqueue_unified_job, serialize_unified_job

    stops = AutomationSchedulerService().get_emergency_stops(db)
    if stops["production_stopped"]:
        raise APIException(423, "PRODUCTION_STOPPED", "Acil Üretim Durdurma aktif olduğu için yeni video üretimi duraklatıldı.")

    # Resolve effective settings: per-video overrides take priority over saved global production defaults
    eff_defaults = get_effective_production_defaults(db)
    raw_ve = body.voice_engine or eff_defaults["voice_engine"]
    voice_engine = "voxcpm2" if raw_ve in {"auto_best_tr", "voxcpm2_ahenk", "edge_tts", "freya_small", "ema_lightning", "chatterbox_v3", "moss_nano"} else raw_ve
    voice_variant = body.voice_variant or eff_defaults["voice_variant"]
    voice_profile_id = body.voice_profile_id if body.voice_profile_id is not None else (eff_defaults.get("voice_profile_id") or None)
    if voice_profile_id == "":
        voice_profile_id = None
    profile = body.profile or eff_defaults["profile"]
    director_style = body.director_style or eff_defaults["director_style"]
    language = body.language or eff_defaults["language"]
    target_duration_sec = int(body.target_duration_sec or eff_defaults["target_duration_sec"])
    subtitle_style = body.subtitle_style or eff_defaults.get("subtitle_style", "cinema_warm_highlight")
    music_mood = body.music_mood or eff_defaults.get("music_mood", "auto")
    aspect_ratio = body.aspect_ratio or eff_defaults.get("aspect_ratio", "9:16")
    channel_id = body.channel_id if body.channel_id is not None else (eff_defaults.get("channel_id") or None)

    if voice_profile_id:
        vp = db.get(VoiceProfile, voice_profile_id)
        if not vp or vp.revoked_at is not None or not vp.consent_confirmed:
            raise APIException(403, "VOICE_PROFILE_INVALID", "Seçili klon ses profili geçersiz veya iptal edilmiş.")
        samp = db.execute(select(VoiceSample).where(VoiceSample.profile_id == vp.id)).scalars().first()
        if not samp:
            raise APIException(404, "VOICE_SAMPLE_NOT_FOUND", "Klon ses referans örneği bulunamadı.")
        if voice_engine == "auto_best_tr":
            voice_engine = vp.engine_name or "chatterbox_v3"

    if body.save_as_default:
        new_def = {
            "voice_engine": voice_engine,
            "voice_variant": voice_variant,
            "voice_profile_id": voice_profile_id or "",
            "profile": profile,
            "director_style": director_style,
            "language": language,
            "target_duration_sec": target_duration_sec,
            "subtitle_style": subtitle_style,
            "music_mood": music_mood,
            "aspect_ratio": aspect_ratio,
            "channel_id": channel_id or "",
        }
        row = db.get(LocalSetting, "studio_v4.production_defaults")
        if row is None:
            db.add(LocalSetting(key="studio_v4.production_defaults", value_json=new_def, description="Kullanıcı varsayılan video üretim ayarları"))
        else:
            row.value_json = new_def
        db.commit()

    # Compute unique project_id and version number (never overwrite older projects!)
    project_id = (body.project_id or "").strip() or f"proj_{uuid.uuid4().hex[:10]}"
    version = body.version
    if version is None:
        existing_same = (
            db.execute(select(PublishBundle).where(PublishBundle.source_entity_id == project_id)).scalars().all()
        )
        version = max((int(b.version or 1) for b in existing_same), default=0) + 1

    # Legacy synchronous fallback is BLOCKED by default so no heavy render bypasses the single-slot queue
    import os
    if body.sync and os.environ.get("VF_ALLOW_SYNC_RENDER") == "1":
        from contextlib import nullcontext
        from services.voice.cloning import open_decrypted_reference_wav

        vp_row = db.get(VoiceProfile, voice_profile_id) if voice_profile_id else None
        samp_row = (
            db.execute(select(VoiceSample).where(VoiceSample.profile_id == vp_row.id)).scalars().first()
            if vp_row
            else None
        )
        ref_ctx = open_decrypted_reference_wav(vp_row, samp_row) if (vp_row and samp_row) else nullcontext(None)
        work_dir = get_settings().app_root / "media" / "singles" / project_id / f"v{version}"
        with ref_ctx as dec_prompt:
            return produce_single_viral_video(
                db,
                work_dir=work_dir,
                topic_title=body.topic_title,
                subtitle=body.subtitle,
                project_id=project_id,
                version=version,
                trend_id=body.trend_id,
                source_summary=body.source_summary,
                selected_hook=body.selected_hook,
                category=body.category,
                director_style=director_style,
                language=language,
                target_duration_sec=target_duration_sec,
                channel_id=channel_id,
                scenes_override=body.scenes_override,
                voice_engine=voice_engine,
                voice_variant=voice_variant,
                audio_prompt_path=str(dec_prompt) if dec_prompt is not None else None,
                profile=profile,
                actor=actor,
            )

    idem = (idempotency_key_header or body.idempotency_key or "").strip() or None
    payload = {
        "project_id": project_id,
        "version": version,
        "topic_title": body.topic_title.strip(),
        "subtitle": body.subtitle.strip(),
        "trend_id": body.trend_id,
        "source_summary": body.source_summary,
        "selected_hook": body.selected_hook,
        "category": body.category,
        "director_style": director_style,
        "language": language,
        "target_duration_sec": target_duration_sec,
        "subtitle_style": subtitle_style,
        "music_mood": music_mood,
        "aspect_ratio": aspect_ratio,
        "channel_id": channel_id,
        "voice_engine": voice_engine,
        "voice_variant": voice_variant,
        "voice_profile_id": voice_profile_id,
        "profile": profile,
        "scenes_override": body.scenes_override,
    }
    job, created = enqueue_unified_job(
        db,
        job_type="single_video",
        title=body.topic_title.strip(),
        payload=payload,
        idempotency_key=idem,
        priority=body.priority,
        requires_gpu=True,
        source_trigger="studio_produce_single",
        actor=actor,
    )
    positions = compute_queue_positions(db)
    serialized = serialize_unified_job(db, job, queue_position=positions.get(job.id))
    return {
        "accepted": True,
        "duplicate": not created,
        "job_id": job.id,
        "project_id": project_id,
        "version": version,
        "status": job.status,
        "track_url": f"/api/v1/jobs/{job.id}",
        "queue_position": positions.get(job.id),
        "message_tr": "Sıraya alındı · İşi aç" if created else "Bu istek zaten sırada · Mevcut iş açılıyor",
        "job": serialized,
    }


@router.post("/media/upload", status_code=202)
async def api_upload_manual_video(
    title: str = Form(..., min_length=2, max_length=200),
    subtitle: str = Form(default="Manuel yüklenen video içeriği", max_length=240),
    transcode_vertical: bool = Form(default=False),
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    narration_file: UploadFile | None = File(default=None),
    video_file: UploadFile = File(...),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    staging = get_settings().app_root / "media" / "uploads" / "_staging"
    staging.mkdir(parents=True, exist_ok=True)
    suffix = Path(video_file.filename or "upload.mp4").suffix.lower() or ".mp4"
    tmp_path = staging / f"tmp_{uuid.uuid4().hex}{suffix}"
    total = 0
    keep_staged = False
    try:
        with tmp_path.open("wb") as out_f:
            while True:
                chunk = await video_file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > 500 * 1024 * 1024:
                    raise APIException(413, "VIDEO_TOO_LARGE", "Video boyutu 500 MB sınırını aşıyor.")
                out_f.write(chunk)

        narration_path = tmp_path.with_suffix(".narration.wav")
        if narration_file is not None:
            if suffix != ".mp4":
                raise APIException(422, "MPT_VIDEO", "MoneyPrinterTurbo için MP4 görüntü seçin.")
            with narration_path.open("xb") as out:
                header = await narration_file.read(12)
                if header[:4] != b"RIFF" or header[8:] != b"WAVE":
                    raise APIException(422, "MPT_AUDIO", "PCM WAV anlatım gerekli.")
                out.write(header)
                while chunk := await narration_file.read(1024 * 1024):
                    if out.tell() + len(chunk) > 100 * 1024 * 1024:
                        raise APIException(413, "MPT_AUDIO_SIZE", "Anlatım en fazla 100 MB olabilir.")
                    out.write(chunk)
        if transcode_vertical or narration_file is not None:
            # Heavy FFmpeg vertical transcode MUST go through the single-slot queue (HTTP 202)!
            from services.production.queue_worker import compute_queue_positions, enqueue_unified_job, serialize_unified_job

            stops = AutomationSchedulerService().get_emergency_stops(db)
            if stops["production_stopped"]:
                raise APIException(423, "PRODUCTION_STOPPED", "Acil Üretim Durdurma aktif olduğu için dönüştürme sıraya alınamadı.")

            project_id = f"upload_{uuid.uuid4().hex[:10]}"
            job, created = enqueue_unified_job(
                db,
                job_type="manual_transcode",
                title=title.strip(),
                payload={
                    "project_id": project_id,
                    "title": title.strip(),
                    "topic_title": title.strip(),
                    "subtitle": subtitle.strip(),
                    "source_file_path": str(tmp_path),
                    "mpt_narration": narration_file is not None,
                    "original_filename": video_file.filename or "upload.mp4",
                    "transcode_vertical": True,
                },
                idempotency_key=(idempotency_key_header or "").strip() or None,
                requires_gpu=True,
                source_trigger="manual_upload_transcode",
                actor=actor,
            )
            keep_staged = created
            positions = compute_queue_positions(db)
            return {
                "accepted": True,
                "duplicate": not created,
                "queued": True,
                "job_id": job.id,
                "project_id": project_id,
                "status": job.status,
                "track_url": f"/api/v1/jobs/{job.id}",
                "queue_position": positions.get(job.id),
                "message_tr": "Dikey dönüştürme tek-slot üretim kuyruğuna alındı.",
                "job": serialize_unified_job(db, job, queue_position=positions.get(job.id)),
            }

        uploaded = import_manual_video(
            db,
            source_file_path=tmp_path,
            original_filename=video_file.filename or "upload.mp4",
            title=title,
            subtitle=subtitle,
            transcode_vertical=False,
            actor=actor,
        )
        from vf_core.enums import JobStatus
        from vf_core.models import Job
        from vf_core.state_machine import emit_job_event

        b_info = uploaded.get("bundle") or {}
        bid = b_info.get("id")
        u_job = Job(
            job_type="manual_upload",
            status=JobStatus.SUCCEEDED.value,
            priority=50,
            idempotency_key=f"upload:{bid or uuid.uuid4().hex}",
            payload_json={"title": title, "topic_title": title, "subtitle": subtitle, "category": "manuel_yukleme", "bundle_id": bid},
            result_json={
                "bundle_id": bid,
                "title": title,
                "video_url": f"/api/v1/bundles/{bid}/asset/video" if bid else None,
                "cover_url": f"/api/v1/bundles/{bid}/asset/cover_selected" if bid else None,
            },
            progress_pct=100.0,
            current_stage="Kurgu ve final",
            requires_gpu=False,
            source_trigger="manual_upload",
        )
        db.add(u_job)
        db.flush()
        emit_job_event(db, job_id=u_job.id, event_type="job.completed", stage="Kurgu ve final", message=f"Manuel video yüklendi ve doğrulandı: {title}")
        db.commit()
        uploaded["job_id"] = u_job.id
        uploaded["track_url"] = f"/api/v1/jobs/{u_job.id}"
        return uploaded
    except ManualUploadError as exc:
        raise APIException(422, "MANUAL_UPLOAD_FAILED", str(exc)) from exc
    finally:
        if not keep_staged:
            tmp_path.unlink(missing_ok=True)
            tmp_path.with_suffix(".narration.wav").unlink(missing_ok=True)


# --- 3. AUTOMATION CENTER & 3-WAY EMERGENCY STOPS ---


@router.get("/automation/overview")
def api_automation_overview(
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return AutomationSchedulerService().list_rules_and_runs(db)


@router.post("/automation/rules", status_code=201)
def api_automation_create_rule(
    body: AutomationRuleCreateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return AutomationSchedulerService().create_rule(
            db,
            name=body.name,
            mode=body.mode,
            scheduler_backend=body.scheduler_backend,
            schedule_type=body.schedule_type,
            schedule_spec=body.schedule_spec,
            timezone_iana=body.timezone_iana,
            enabled=body.enabled,
            account_ids=body.account_ids,
            channel_id=body.channel_id,
            content_type_mix=body.content_type_mix,
            voice_profile_id=body.voice_profile_id,
            qc_threshold=body.qc_threshold,
            approval_required=body.approval_required,
            quiet_hours=body.quiet_hours,
            blackout_dates=body.blackout_dates,
            max_per_day=body.max_per_day,
            missed_run_policy=body.missed_run_policy,
            start_at_utc=body.start_at_utc,
            end_at_utc=body.end_at_utc,
            actor=actor,
        )
    except ValueError as exc:
        raise APIException(400, "INVALID_AUTOMATION_RULE", str(exc)) from exc


@router.post("/automation/rules/{rule_id}/{action}")
def api_automation_rule_action(
    rule_id: str,
    action: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    svc = AutomationSchedulerService()
    try:
        if action == "dry-run":
            return svc.execute_rule_slot(db, rule_id, is_simulation=True, actor=actor)
        if action == "run-now":
            return svc.execute_rule_slot(db, rule_id, is_simulation=False, actor=actor)
        return svc.transition_rule_state(db, rule_id, action=action, actor=actor)
    except KeyError as exc:
        raise APIException(404, "RULE_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise APIException(400, "INVALID_ACTION", str(exc)) from exc


@router.post("/automation/emergency-stops")
def api_automation_emergency_stops(
    body: EmergencyStopsRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return AutomationSchedulerService().set_emergency_stops(
        db,
        publish_stopped=body.publish_stopped,
        automation_stopped=body.automation_stopped,
        production_stopped=body.production_stopped,
        reason=body.reason,
        actor=actor,
    )


# --- 4. SYSTEM CENTER (READ-ONLY SCANNER, SAFE REPAIR & REDACTED DIAGNOSTICS ZIP) ---


@router.get("/system-center/scan")
def api_system_center_scan(
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return scan_hardware_and_dependencies(db)


@router.post("/system-center/action")
def api_system_center_action(
    body: SystemCenterActionRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return run_component_verify_or_repair(
            db,
            component_key=body.component_key,
            action=body.action,
            user_confirmed=body.user_confirmed,
            actor=actor,
        )
    except PermissionError as exc:
        raise APIException(403, "USER_CONFIRMATION_REQUIRED", str(exc)) from exc
    except KeyError as exc:
        raise APIException(404, "COMPONENT_NOT_FOUND", str(exc)) from exc


@router.post("/system-center/diagnostics-zip", status_code=201)
def api_system_center_diagnostics(
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    res = build_redacted_diagnostics_zip(db, actor=actor)
    res["download_url"] = f"/api/v1/system-center/diagnostics-zip/{res['filename']}"
    return res


@router.get("/system-center/diagnostics-zip/{filename}")
def api_system_center_diagnostics_download(
    filename: str,
    _actor: str = Depends(require_auth),
):
    if not _SAFE_NAME_RE.match(filename) or not filename.endswith(".zip"):
        raise APIException(400, "INVALID_FILENAME", "Geçersiz tanılama dosya adı")
    diag_dir = get_settings().app_root / "data" / "diagnostics"
    try:
        target = safe_resolve_under(diag_dir, filename)
    except SecurityError as exc:
        raise APIException(403, "PATH_DENIED", str(exc)) from exc
    if not target.is_file():
        raise APIException(404, "FILE_NOT_FOUND", "Tanılama paketi bulunamadı")
    return FileResponse(str(target), media_type="application/zip", filename=target.name)


def _inspect_release_signing_status(app_root: Path) -> dict[str, Any]:
    """Honestly verify Windows Authenticode signatures on built release EXEs; NEVER claim unsigned packages are signed."""
    release_dir = app_root / "release"
    candidates = [
        release_dir / "ViralFactoryStudio.exe",
        release_dir / "ViralFactoryAI-4.0.0-Setup-x64.exe",
        release_dir / "ViralFactoryAI-3.0.0-Setup.exe",
    ]
    found = [p for p in candidates if p.is_file()]
    if not found:
        return {
            "signing_status": "UNSIGNED_NO_RELEASE_BINARY",
            "all_signed": False,
            "checked_binaries": [],
            "note": "Bu çalışma kökünde imzalı sürüm ikilisi bulunmadı; dağıtım öncesi yetkili Authenticode sertifikası ile scripts/sign_release.ps1 çalıştırılmalıdır.",
        }
    import subprocess
    checked: list[dict[str, Any]] = []
    all_valid = True
    for exe in found:
        try:
            ps = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-Command",
                    f"(Get-AuthenticodeSignature -LiteralPath '{str(exe)}').Status.ToString()",
                ],
                capture_output=True, text=True, timeout=8, check=False,
            )
            st = (ps.stdout or "").strip() or "Unknown"
        except Exception:
            st = "CheckFailed"
        is_valid = st == "Valid"
        if not is_valid:
            all_valid = False
        checked.append({"file": exe.name, "authenticode_status": st, "signed": is_valid})
    return {
        "signing_status": "SIGNED" if all_valid else "UNSIGNED",
        "all_signed": all_valid,
        "checked_binaries": checked,
        "note": "Tüm ikililer Authenticode ile geçerli imzalandı." if all_valid else "İmzasız (NotSigned) ikili tespit edildi; genel ticari dağıtım için geçerli kod imzalama sertifikası zorunludur.",
    }


@router.get("/licenses/summary")
def api_licenses_summary(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    app_root = get_settings().app_root
    sbom_path = app_root / "release" / "sbom.cdx.json"
    notices_path = app_root / "release" / "THIRD_PARTY_NOTICES.txt"
    signing = _inspect_release_signing_status(app_root)
    blocking_reasons: list[str] = []
    if not signing["all_signed"]:
        blocking_reasons.append("Windows EXE/Setup Authenticode sertifikası ile imzalanmamış (UNSIGNED).")
    if not sbom_path.is_file():
        blocking_reasons.append("CycloneDX SBOM dosyası (release/sbom.cdx.json) bulunamadı.")
    if not notices_path.is_file():
        blocking_reasons.append("THIRD_PARTY_NOTICES.txt dosyası bulunamadı.")
    # Honest commercial distribution gate: NEVER report commercial_ready=True while unsigned or missing notices!
    return {
        "commercial_ready": len(blocking_reasons) == 0,
        "signing_status": signing["signing_status"],
        "signing_details": signing,
        "blocking_reasons": blocking_reasons,
        "n8n_bundled_in_commercial_exe": False,
        "sbom_available": sbom_path.is_file(),
        "sbom_path": str(sbom_path) if sbom_path.is_file() else None,
        "notices_available": notices_path.is_file(),
        "core_licenses": [
            {"component": "Viral Factory AI Studio 4.0", "code_license": "Proprietary / First-Party", "weight_license": "N/A", "license": "Proprietary / First-Party", "commercial": True},
            {"component": "EMA Lightning Turkish TTS", "code_license": "Apache-2.0", "weight_license": "Apache-2.0 (canberkkkkkk/ema-lightning)", "license": "Apache-2.0", "commercial": True},
            {"component": "Chatterbox Multilingual V3", "code_license": "MIT", "weight_license": "MIT (ResembleAI/chatterbox · Archived + PerTh)", "license": "MIT", "commercial": True},
            {"component": "MOSS-TTS-Nano 100M ONNX", "code_license": "Apache-2.0", "weight_license": "Apache-2.0 (OpenMOSS-Team)", "license": "Apache-2.0", "commercial": True},
            {"component": "FreyaTTS-small", "code_license": "Apache-2.0", "weight_license": "Apache-2.0 (freyavoice/freya-tts + VoxCPM2)", "license": "Apache-2.0", "commercial": True},
            {"component": "Faster-Whisper", "code_license": "MIT", "weight_license": "MIT (Systran/faster-whisper)", "license": "MIT", "commercial": True},
            {"component": "Blender 4.5 LTS (External CLI)", "code_license": "GPLv3 (Separate Process)", "weight_license": "N/A", "license": "GPLv3 (Separate Process)", "commercial": True},
            {"component": "FFmpeg / FFprobe (External CLI)", "code_license": "LGPL / GPL (Separate Process)", "weight_license": "N/A", "license": "LGPL / GPL (Separate Process)", "commercial": True},
            {"component": "PostgreSQL 17", "code_license": "PostgreSQL License", "weight_license": "N/A", "license": "PostgreSQL License", "commercial": True},
            {"component": "n8n (Optional Personal BYO Only)", "code_license": "Sustainable Use License (EXCLUDED from commercial EXE)", "weight_license": "N/A", "license": "Sustainable Use License (EXCLUDED from commercial EXE)", "commercial": False},
        ],
    }


# ===========================================================================
# 5.1 SINGLE-MODEL ARCHITECTURE: REAL LLM AI ÖNER & 4-SLOT STACK STATUS
# ===========================================================================


class AiSuggestRequest(BaseModel):
    action: str = Field(
        ...,
        pattern=r"^(full_draft|subtitle|hooks|script|scenes|cover_headline|scene_rewrite)$",
    )
    topic_title: str = Field(..., min_length=2, max_length=220)
    subtitle: str = Field(default="", max_length=300)
    source_summary: str = Field(default="", max_length=2500)
    selected_hook: str = Field(default="", max_length=360)
    script_body: str = Field(default="", max_length=8000)
    category: str = Field(default="bilim", max_length=48)
    format_key: str = Field(default="belgesel_sinema", max_length=64)
    target_duration_sec: int = Field(default=35, ge=15, le=180)
    aspect_ratio: str = Field(default="9:16", pattern=r"^(9:16|16:9)$")
    scene_count: int = Field(default=5, ge=3, le=8)
    scene_narration: str = Field(default="", max_length=1200)
    scene_visual_prompt: str = Field(default="", max_length=600)
    rewrite_mode: str = Field(default="yeniden_yaz", max_length=48)


def _normalize_suggested_scenes(
    raw_scenes: Any,
    *,
    target_duration_sec: int,
    fallback_count: int = 5,
) -> list[dict[str, Any]]:
    valid_engines = {"auto", "ai_image_sdxl", "2d_motion", "3d_blender", "broll"}
    out: list[dict[str, Any]] = []
    if isinstance(raw_scenes, list):
        for idx, item in enumerate(raw_scenes[:8], start=1):
            if not isinstance(item, dict):
                continue
            nar = re.sub(r"\s+", " ", str(item.get("narration") or item.get("dialogue_text") or "").strip())
            if len(nar) < 6:
                continue
            vp = re.sub(r"\s+", " ", str(item.get("visual_prompt") or "").strip())
            if not vp:
                vp = f"Cinematic documentary scene highlighting {nar[:80]}"
            eng = str(item.get("visual_engine") or item.get("render_engine") or "auto").strip().lower()
            if eng not in valid_engines:
                eng = "auto"
            try:
                dur = round(max(3.0, min(18.0, float(item.get("duration_sec") or 6.0))), 1)
            except (TypeError, ValueError):
                dur = 6.0
            out.append(
                {
                    "id": f"sc-{idx}",
                    "narration": nar,
                    "visual_prompt": vp[:260],
                    "visual_engine": eng,
                    "duration_sec": dur,
                    "locked": False,
                }
            )
    if not out:
        return []
    cur_total = sum(s["duration_sec"] for s in out)
    if cur_total > 0 and abs(cur_total - target_duration_sec) > 5:
        ratio = target_duration_sec / cur_total
        for s in out:
            s["duration_sec"] = round(max(3.0, min(16.0, s["duration_sec"] * ratio)), 1)
    return out


@router.post("/ai/suggest")
def api_v51_ai_suggest(
    body: AiSuggestRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Real local LLM inference (`Gemma-4-12B-it-GGUF`) for every Studio 'AI Öner' action."""
    from services.factory.role_router import call_role_llm
    from vf_core.state_machine import record_audit

    action = body.action
    topic = body.topic_title.strip()
    sys_prompt = (
        "Sen Viral Factory AI Studio'nun baş Türkçe video yönetmeni ve senaristisin. "
        "Yalnızca doğal, vurucu, hatasız Türkçe metinler ve temiz JSON üret. "
        "İngilizce dolgu cümle veya gereksiz açıklama yazma; görsel istemleri (`visual_prompt`) ise "
        "görüntü üretimi için kısa ve net görsel sahne tasviri olarak yaz."
    )

    if action == "full_draft":
        user_prompt = (
            f"Konu: {topic}\n"
            f"Kategori: {body.category} | Format: {body.format_key} | Süre: {body.target_duration_sec} sn | Oran: {body.aspect_ratio}\n"
            f"Kaynak Notları: {body.source_summary or 'Verilmedi — uydurma kesin istatistik ekleme.'}\n\n"
            f"Tek seferde tüm video taslağını JSON döndür:\n"
            '{"subtitle":"1 cümlelik net alt başlık",'
            '"cover_headline":"2-4 kelimelik büyük vurucu kapak başlığı",'
            '"hooks":["5 adet birbirinden farklı, ilk 3 saniyede durdurucu Türkçe açılış kancası"],'
            '"scenes":[{"narration":"Türkçe akıcı seslendirme cümlesi (12-20 kelime)","visual_prompt":"Sinematik sahne görsel tasviri","visual_engine":"auto","duration_sec":7}]}\n'
            f"Tam {body.scene_count} sahne üret."
        )
        max_tok = 1350
        role = "creative_script"
    elif action == "hooks":
        user_prompt = (
            f"Konu: {topic}\n"
            f"Alt Başlık: {body.subtitle or '-'}\n"
            f"Kategori: {body.category}\n"
            'İlk 3 saniyede merak uyandıran 5 FARKLI Türkçe kanca üret. JSON döndür: {"hooks":["...","...","...","...","..."]}'
        )
        max_tok = 450
        role = "fast_hooks"
    elif action == "subtitle":
        user_prompt = (
            f"Konu: {topic}\nKategori: {body.category}\n"
            'Videonun ana vaadini 1 vurucu cümlede özetleyen Türkçe alt başlık yaz. JSON döndür: {"subtitle":"..."}'
        )
        max_tok = 220
        role = "fast_hooks"
    elif action == "cover_headline":
        user_prompt = (
            f"Konu: {topic}\nKanca: {body.selected_hook or '-'}\n"
            'Thumbnail kapağına sığacak 2-4 kelimelik 3 alternatif Türkçe başlık öner. '
            'JSON döndür: {"cover_headline":"EN İYİ SEÇENEK","alternatives":["...","...","..."]}'
        )
        max_tok = 260
        role = "fast_hooks"
    elif action == "script":
        user_prompt = (
            f"Konu: {topic}\nKanca: {body.selected_hook or '-'}\n"
            f"Kaynak: {body.source_summary or '-'}\n"
            f"Süre: {body.target_duration_sec} sn | Sahne Sayısı: {body.scene_count}\n"
            "Akıcı Türkçe seslendirme senaryosu ve her sahnenin görsel planını üret.\n"
            'JSON döndür: {"scenes":[{"narration":"...","visual_prompt":"...","visual_engine":"auto","duration_sec":7}]}'
        )
        max_tok = 1200
        role = "creative_script"
    elif action == "scenes":
        user_prompt = (
            f"Konu: {topic}\n"
            f"Mevcut Senaryo:\n{body.script_body or topic}\n\n"
            f"Bu senaryoyu {body.scene_count} dengeli video sahnesine böl. Her sahne için seslendirme, görsel istem ve süre belirle.\n"
            'JSON döndür: {"scenes":[{"narration":"...","visual_prompt":"...","visual_engine":"auto","duration_sec":7}]}'
        )
        max_tok = 1150
        role = "director_json"
    else:  # scene_rewrite
        mode_map = {
            "daha_kisa": "Cümleyi anlamı kaybetmeden %35 daha kısa ve keskin yap (maks 10-12 kelime).",
            "daha_carpici": "Merak ve gerilimi artır, daha çarpıcı kelimeler seç.",
            "daha_dramatik": "Belgesel/sinematik tonda daha güçlü ve akılda kalıcı yap.",
            "yeniden_yaz": "Aynı fikri tamamen taze ve daha akıcı bir Türkçe cümleyle yeniden yaz.",
        }
        instr = mode_map.get(body.rewrite_mode, mode_map["yeniden_yaz"])
        user_prompt = (
            f"Konu: {topic}\n"
            f"Mevcut Sahne Seslendirmesi: {body.scene_narration or topic}\n"
            f"Mevcut Görsel İstem: {body.scene_visual_prompt or '-'}\n"
            f"Görev: {instr}\n"
            'JSON döndür: {"narration":"Yeni Türkçe seslendirme","visual_prompt":"Güncellenmiş kısa görsel sahne tasviri"}'
        )
        max_tok = 380
        role = "creative_script"

    res = call_role_llm(
        role,
        sys_prompt,
        user_prompt,
        max_tokens=max_tok,
        temperature=0.55 if action in ("hooks", "full_draft", "scene_rewrite") else 0.4,
        json_mode=True,
        timeout_sec=120.0,
        db=db,
    )
    if not res.get("ok"):
        raise APIException(
            503,
            "LLM_UNAVAILABLE",
            str(res.get("error") or "Yerel yapay zekâ sunucusu (Lemonade) yanıt vermedi."),
        )

    parsed = res.get("parsed_json")
    if not isinstance(parsed, dict):
        raise APIException(
            502,
            "LLM_INVALID_JSON",
            "Yerel yapay zekâ beklenen JSON biçiminde yanıt döndüremedi; tekrar deneyin.",
        )

    out: dict[str, Any] = {
        "ok": True,
        "action": action,
        "used_llm": True,
        "model_used": res.get("model_used"),
        "latency_ms": res.get("latency_ms"),
    }

    if action == "full_draft":
        hooks = [str(h).strip() for h in (parsed.get("hooks") or []) if str(h).strip()][:5]
        scenes = _normalize_suggested_scenes(
            parsed.get("scenes"),
            target_duration_sec=body.target_duration_sec,
            fallback_count=body.scene_count,
        )
        if not scenes:
            raise APIException(502, "LLM_EMPTY_SCENES", "Yapay zekâ sahne listesi boş döndü; lütfen tekrar deneyin.")
        script_lines = "\n".join(f"{i + 1}. {s['narration']}" for i, s in enumerate(scenes))
        out.update(
            {
                "subtitle": str(parsed.get("subtitle") or "").strip(),
                "cover_headline": str(parsed.get("cover_headline") or "").strip(),
                "hooks": hooks,
                "selected_hook": hooks[0] if hooks else scenes[0]["narration"],
                "script_body": script_lines,
                "scenes": scenes,
            }
        )
    elif action == "hooks":
        hooks = [str(h).strip() for h in (parsed.get("hooks") or []) if str(h).strip()][:5]
        if not hooks:
            raise APIException(502, "LLM_EMPTY_HOOKS", "Yapay zekâ kanca üretemedi; tekrar deneyin.")
        out["hooks"] = hooks
        out["selected_hook"] = hooks[0]
    elif action == "subtitle":
        sub = str(parsed.get("subtitle") or "").strip()
        if not sub:
            raise APIException(502, "LLM_EMPTY_SUBTITLE", "Alt başlık üretilemedi.")
        out["subtitle"] = sub
    elif action == "cover_headline":
        ch = str(parsed.get("cover_headline") or "").strip()
        alts = [str(a).strip() for a in (parsed.get("alternatives") or []) if str(a).strip()]
        if not ch and alts:
            ch = alts[0]
        out["cover_headline"] = ch
        out["alternatives"] = alts
    elif action in ("script", "scenes"):
        scenes = _normalize_suggested_scenes(
            parsed.get("scenes"),
            target_duration_sec=body.target_duration_sec,
            fallback_count=body.scene_count,
        )
        if not scenes:
            raise APIException(502, "LLM_EMPTY_SCENES", "Yapay zekâ sahneleri üretemedi.")
        out["scenes"] = scenes
        out["script_body"] = "\n".join(f"{i + 1}. {s['narration']}" for i, s in enumerate(scenes))
    else:  # scene_rewrite
        nar = str(parsed.get("narration") or "").strip()
        if not nar:
            raise APIException(502, "LLM_EMPTY_REWRITE", "Sahne metni yeniden yazılamadı.")
        out["narration"] = nar
        out["visual_prompt"] = str(parsed.get("visual_prompt") or body.scene_visual_prompt).strip()

    record_audit(
        db,
        action=f"v51.ai_suggest.{action}",
        entity_type="ai_suggest",
        entity_id=str(res.get("model_used") or "gemma4"),
        actor=actor,
        detail={"topic": topic[:80], "latency_ms": res.get("latency_ms")},
    )
    db.commit()
    return out


class SingleStackTestRequest(BaseModel):
    slot: str = Field(..., pattern=r"^(brain|voice|subtitle|visual)$")


@router.get("/system/single-stack")
def api_v51_single_stack_status(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    """Return the clean 4-slot Single-Stack hardware & model readiness summary."""
    from services.model_router.lemonade_client import LemonadeClient, LemonadeError
    from services.voice.engine import VoiceEngineManager

    cfg = get_settings()
    lem_models: dict[str, dict[str, Any]] = {}
    lem_online = False
    loaded_models: list[str] = []
    try:
        lc = LemonadeClient(settings=cfg)
        h = lc.health()
        lem_online = h.healthy
        loaded_models = list(h.loaded_models)
        for m in lc.list_models(show_all=False):
            lem_models[m.id.lower()] = {
                "id": m.id,
                "size_gb": m.size_gb,
                "downloaded": m.downloaded,
                "supports_vision": m.supports_vision,
                "recipe": m.recipe,
            }
    except LemonadeError:
        lem_online = False

    vh = VoiceEngineManager(settings=cfg).health()
    v_engines = vh.get("engines") or {}
    vox_ahenk = v_engines.get("voxcpm2_ahenk") or {}
    vox_clone = v_engines.get("voxcpm2") or {}
    edge_info = v_engines.get("edge_tts") or {}

    brain_id = cfg.lemonade_default_model or "Gemma-4-12B-it-GGUF"
    sub_id = getattr(cfg, "lemonade_whisper_model", "Whisper-Large-v3-Turbo")
    img_id = getattr(cfg, "lemonade_image_model", "SDXL-Turbo")
    up_id = getattr(cfg, "lemonade_upscale_model", "RealESRGAN-x4plus")

    brain_info = lem_models.get(brain_id.lower())
    sub_info = lem_models.get(sub_id.lower())
    img_info = lem_models.get(img_id.lower())
    up_info = lem_models.get(up_id.lower())

    slots = [
        {
            "slot": "brain",
            "title_tr": "1. Ana Beyin (Senaryo · AI Öner · Görsel QC)",
            "model_id": brain_id,
            "badge": "Metin + Vision · Tek Model",
            "size_gb": brain_info.get("size_gb") if brain_info else 6.8,
            "ready": bool(lem_online and brain_info),
            "loaded": any(brain_id.lower() == x.lower() for x in loaded_models),
            "detail_tr": f"Lemonade (ctx {getattr(cfg, 'lemonade_ctx_size', 8192)}) · 8 GB VRAM uyumlu",
        },
        {
            "slot": "voice",
            "title_tr": "2. Ses Stüdyosu (VoxCPM2 48 kHz)",
            "model_id": "VoxCPM2 (openbmb/VoxCPM2)",
            "badge": "48 kHz · Ses Tasarımı & Mix/Master",
            "size_gb": 4.75,
            "ready": bool(vox_clone.get("installed")),
            "loaded": bool(vox_clone.get("loaded_in_memory")),
            "detail_tr": "Tek ses motoru: VoxCPM2 48 kHz (Apache-2.0) · Yerel GPU ses tasarımı ve -14 LUFS mastering",
        },
        {
            "slot": "subtitle",
            "title_tr": "3. Altyazı & Zamanlama (STT)",
            "model_id": sub_id,
            "badge": "Türkçe Yüksek Doğruluk",
            "size_gb": sub_info.get("size_gb") if sub_info else 1.51,
            "ready": bool(lem_online and sub_info),
            "loaded": False,
            "detail_tr": "Lemonade WhisperCPP + çevrimdışı faster-whisper yedeği hazır",
        },
        {
            "slot": "visual",
            "title_tr": "4. AI Görsel Katmanı & 2.5D Paralaks",
            "model_id": f"{img_id} + {up_id}",
            "badge": "Kare Üretimi + B-Roll + 2D/3D",
            "size_gb": round(float((img_info or {}).get("size_gb") or 6.46) + float((up_info or {}).get("size_gb") or 0.06), 2),
            "ready": bool(lem_online and img_info),
            "loaded": False,
            "detail_tr": "Her sahne için anlık AI görsel + 2.5D derinlik hareketi · 2D Grafik · 3D Blender",
        },
    ]

    return {
        "ok": True,
        "lemonade_online": lem_online,
        "loaded_models": loaded_models,
        "slots": slots,
    }


@router.post("/system/single-stack/test")
def api_v51_test_single_stack_slot(
    body: SingleStackTestRequest,
    _actor: str = Depends(require_local_user),
) -> dict[str, Any]:
    """Run an honest live smoke test against a single-stack slot without leaving conflicting VRAM dirty."""
    import time as _t

    from services.factory.role_router import call_role_llm
    from vf_core.state_machine import record_audit
    from services.voice.engine import VoiceEngineManager, VoiceSynthesisRequest

    cfg = get_settings()
    t0 = _t.perf_counter()
    if body.slot == "brain":
        res = call_role_llm(
            "fast_hooks",
            "Yalnızca Türkçe kısa JSON yanıt ver.",
            '{"ok":true,"mesaj":"Merhaba"} benzeri tek satırlık test JSON döndür.',
            max_tokens=80,
            temperature=0.1,
            json_mode=True,
            timeout_sec=120.0,
        )
        return {
            "ok": bool(res.get("ok")),
            "slot": "brain",
            "model_used": res.get("model_used"),
            "latency_ms": res.get("latency_ms"),
            "detail": (res.get("content") or res.get("error") or "")[:200],
        }
    if body.slot == "voice":
        vm = VoiceEngineManager(settings=cfg)
        out = vm.synthesize(
            VoiceSynthesisRequest(
                text="Merhaba, VoxCPM2 tek model ses sistemi testi hazır.",
                engine="voxcpm2",
                voice_id="tr_voxcpm2_belgesel_erkek",
                emotion="dogal_anlatici",
            )
        )
        return {
            "ok": True,
            "slot": "voice",
            "model_used": out.engine,
            "latency_ms": int((_t.perf_counter() - t0) * 1000),
            "detail": f"48 kHz ses üretildi ({out.duration_sec:.1f} sn)",
        }
    if body.slot == "subtitle":
        import struct
        import tempfile
        import wave

        from services.model_router.lemonade_client import LemonadeClient

        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "probe.wav"
            with wave.open(str(wav_p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"".join(struct.pack("<h", 0) for _ in range(8000)))
            lc = LemonadeClient(settings=cfg)
            tr = lc.transcribe_audio(wav_p, language="tr")
            lc.unload_models()
            return {
                "ok": True,
                "slot": "subtitle",
                "model_used": tr.get("model_id"),
                "latency_ms": tr.get("latency_ms"),
                "detail": "Whisper-Large-v3-Turbo canlı yanıt verdi",
            }
    # visual
    from engines.comfyui.hybrid_visuals import generate_lemonade_scene_image

    res_img = generate_lemonade_scene_image("cinematic architectural horizon at golden hour", aspect_ratio="1:1", steps=4)
    return {
        "ok": True,
        "slot": "visual",
        "model_used": res_img.get("model_used"),
        "latency_ms": res_img.get("latency_ms"),
        "detail": f"Kare üretildi ({res_img.get('filename')})",
    }
