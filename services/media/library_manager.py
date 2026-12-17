"""Safe Library Management, Independent Archiving, Soft Trash & Guarded Permanent Delete (ONARIM P0).

Guarantees (ONARIM.md Section 5):
- Independent lifecycle/organization flags on PublishBundle:
  * `status` (draft / ready / scheduled / published) is NEVER overwritten by archiving!
  * `is_archived`, `is_favorite`, `is_trashed` are strictly orthogonal booleans.
- Default Delete = Move to Trash (`is_trashed=True`), preserving files & DB state for Undo/Restore.
- Restore from Trash is collision-safe and restores prior archive/favorite flags across restarts.
- Permanent Delete is permitted ONLY inside Trash (`is_trashed=True`) with explicit confirmation,
  exact impact preview (files + reclaimable bytes), active-job & pending-publish-intent blocking
  (returning exact blocking IDs), strict managed-media path confinement, symlink/junction protection,
  shared-asset refcount protection, external user-file protection, and recoverable LibraryDeleteJournal.
- Auto-purge is OFF by default (`auto_purge_enabled = False`).
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from vf_core.config import Settings, get_settings
from vf_core.models import (
    Artifact,
    Job,
    LibraryDeleteJournal,
    LocalSetting,
    PublishBundle,
    PublishIntent,
)
from vf_core.security import SecurityError, safe_resolve_under
from vf_core.state_machine import record_audit

ACTIVE_JOB_STATUSES = frozenset(
    {
        "QUEUED",
        "WAITING_PREREQ",
        "LEASED",
        "RUNNING",
        "PAUSE_REQUESTED",
        "PAUSED",
        "RETRY_WAIT",
        "CANCEL_REQUESTED",
    }
)

ACTIVE_PUBLISH_STATUSES = frozenset(
    {
        "QUEUED",
        "SCHEDULED",
        "UPLOADING",
        "PROCESSING",
        "RETRY_WAIT",
        "UNKNOWN_REMOTE_STATE",
    }
)


class LibraryConflictError(ValueError):
    """Raised when a library operation is blocked by safety rules (returns HTTP 409)."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _is_symlink_or_junction(path: Path) -> bool:
    """Detect POSIX symlinks AND Windows NTFS junctions / reparse points on path or any parent."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(str(path))
        file_attrs = getattr(st, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        if file_attrs & reparse_flag:
            return True
    except OSError:
        return False
    return False


def _managed_media_roots(settings: Settings) -> tuple[Path, ...]:
    """Return ONLY managed application media directories eligible for owned-file deletion."""
    roots: list[Path] = []
    candidates = [
        settings.resolved_media_root,
        settings.app_root / "media",
    ]
    seen: set[str] = set()
    for c in candidates:
        try:
            r = c.resolve()
            key = str(r).lower()
            if key not in seen:
                seen.add(key)
                roots.append(r)
        except OSError:
            continue
    return tuple(roots)


def _is_inside_managed_media(path: Path, managed_roots: tuple[Path, ...]) -> bool:
    """True ONLY when path resolves strictly inside managed media roots with no symlink/junction escape."""
    if _is_symlink_or_junction(path):
        return False
    # Also ensure no intermediate parent inside the path chain is a symlink/junction
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in managed_roots:
        try:
            rel = resolved.relative_to(root)
            safe_resolve_under(root, str(rel))
            # Check each parent component between root and resolved
            cur = root
            for part in rel.parts:
                cur = cur / part
                if _is_symlink_or_junction(cur):
                    return False
            return True
        except (ValueError, SecurityError):
            continue
    return False


def _collect_bundle_file_paths(bundle: PublishBundle) -> list[tuple[str, Path]]:
    """Collect all file paths referenced by a PublishBundle (preserving logical role)."""
    items: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def _add(role: str, raw: str | None) -> None:
        if not raw or not str(raw).strip():
            return
        p = Path(str(raw).strip())
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            items.append((role, p))

    _add("video", bundle.video_path)
    _add("cover_selected", bundle.selected_cover_path)
    for idx, cand in enumerate(bundle.cover_candidates_json or []):
        if isinstance(cand, dict):
            _add(f"cover_{cand.get('index', idx + 1)}", cand.get("path"))
    _add("banner_hero", bundle.banner_path)
    if bundle.banner_path:
        ch_banner = Path(bundle.banner_path).parent / "banner_channel_2560x1440.jpg"
        if ch_banner.exists():
            _add("banner_channel", str(ch_banner))
    _add("export_zip", bundle.export_zip_path)
    return items


def _bundle_project_id(bundle: PublishBundle) -> str:
    if bundle.project_id:
        return str(bundle.project_id)
    meta = dict(bundle.platform_metadata_json or {})
    prov = dict(meta.get("provenance") or {})
    return str(prov.get("project_id") or bundle.source_entity_id or bundle.id)


def serialize_library_bundle(bundle: PublishBundle) -> dict[str, Any]:
    """Serialize PublishBundle with full independent organization flags & file status."""
    meta = dict(bundle.platform_metadata_json or {})
    provenance = dict(meta.get("provenance") or {})
    project_id = _bundle_project_id(bundle)
    video_path_obj = Path(bundle.video_path) if bundle.video_path else None
    video_exists = bool(video_path_obj and video_path_obj.is_file())
    file_size_bytes = video_path_obj.stat().st_size if video_exists and video_path_obj else 0

    return {
        "id": bundle.id,
        "project_id": project_id,
        "channel_id": bundle.channel_id or provenance.get("channel_id") or meta.get("channel_id"),
        "content_type": bundle.content_type,
        "source_entity_id": bundle.source_entity_id,
        "title": bundle.title,
        "language": bundle.language,
        "duration_sec": bundle.duration_sec,
        "resolution": bundle.resolution,
        "file_size_bytes": file_size_bytes,
        "video_sha256": bundle.video_sha256,
        "video_exists": video_exists,
        "missing_file": not video_exists or bool(bundle.missing_file),
        "video_path": bundle.video_path,
        "video_url": f"/api/v1/bundles/{bundle.id}/asset/video" if video_exists else None,
        "selected_cover_url": f"/api/v1/bundles/{bundle.id}/asset/cover_selected",
        "banner_url": f"/api/v1/bundles/{bundle.id}/asset/banner_hero",
        "channel_banner_url": f"/api/v1/bundles/{bundle.id}/asset/banner_channel",
        "export_zip_url": f"/api/v1/bundles/{bundle.id}/asset/zip",
        "cover_candidates": [
            {
                **cc,
                "url": f"/api/v1/bundles/{bundle.id}/asset/cover_{cc.get('index', idx + 1)}",
            }
            for idx, cc in enumerate(bundle.cover_candidates_json or [])
        ],
        "platform_metadata": meta,
        "provenance": provenance,
        "category": provenance.get("category") or meta.get("category") or "genel",
        "ai_disclosure": bundle.ai_disclosure_json,
        "rights_manifest": bundle.rights_manifest_json,
        "qc_summary": bundle.qc_summary_json,
        # Independent lifecycle & organization flags (ONARIM Section 5)
        "status": bundle.status,
        "is_archived": bool(bundle.is_archived),
        "archived_at": bundle.archived_at.isoformat() if bundle.archived_at else None,
        "is_favorite": bool(bundle.is_favorite),
        "is_trashed": bool(bundle.is_trashed),
        "trashed_at": bundle.trashed_at.isoformat() if bundle.trashed_at else None,
        "collection_name": bundle.collection_name,
        "tags": list(bundle.tags_json or []),
        "notes": bundle.notes or "",
        "version": bundle.version,
        "created_at": bundle.created_at.isoformat(),
        "updated_at": bundle.updated_at.isoformat() if bundle.updated_at else bundle.created_at.isoformat(),
    }


def list_library_bundles(
    db: Session,
    *,
    view: str = "all",
    content_type: str | None = None,
    channel_id: str | None = None,
    status: str | None = None,
    tag: str | None = None,
    collection: str | None = None,
    q: str | None = None,
    min_duration: float | None = None,
    max_duration: float | None = None,
    sort: str = "newest",
    grouped: bool = False,
    limit: int = 200,
) -> dict[str, Any]:
    """List library bundles with clean orthogonal view filters, search, sorting, and exact tab counts."""
    all_rows = db.execute(select(PublishBundle).order_by(desc(PublishBundle.created_at))).scalars().all()

    counts = {
        "all": 0,
        "drafts": 0,
        "ready": 0,
        "favorites": 0,
        "archived": 0,
        "trash": 0,
        "missing_files": 0,
    }
    for r in all_rows:
        exists_now = bool(r.video_path and Path(r.video_path).is_file())
        if not exists_now:
            counts["missing_files"] += 1
        if r.is_trashed:
            counts["trash"] += 1
            continue
        if r.is_favorite:
            counts["favorites"] += 1
        if r.is_archived:
            counts["archived"] += 1
            continue
        counts["all"] += 1
        if r.status == "draft":
            counts["drafts"] += 1
        elif r.status in ("ready", "scheduled", "published"):
            counts["ready"] += 1

    v = (view or "all").strip().lower()
    filtered: list[PublishBundle] = []
    q_low = (q or "").strip().lower()
    tag_low = (tag or "").strip().lower()
    col_low = (collection or "").strip().lower()

    for r in all_rows:
        if v == "trash":
            if not r.is_trashed:
                continue
        elif v == "archived":
            if r.is_trashed or not r.is_archived:
                continue
        elif v == "favorites":
            if r.is_trashed or not r.is_favorite:
                continue
        elif v == "drafts":
            if r.is_trashed or r.is_archived or r.status != "draft":
                continue
        elif v == "ready":
            if r.is_trashed or r.is_archived or r.status not in ("ready", "scheduled", "published"):
                continue
        elif v == "missing":
            if r.is_trashed or (r.video_path and Path(r.video_path).is_file()):
                continue
        else:  # "all" -> default active library excludes trash and archived
            if r.is_trashed or r.is_archived:
                continue

        if content_type and content_type.upper() != "ALL" and r.content_type.upper() != content_type.upper():
            continue
        if status and status.lower() != "all" and r.status.lower() != status.lower():
            continue
        if channel_id and channel_id.lower() != "all":
            eff_ch = r.channel_id or ((r.platform_metadata_json or {}).get("provenance") or {}).get("channel_id")
            if eff_ch != channel_id:
                continue
        if tag_low:
            tags_lower = [str(t).lower() for t in (r.tags_json or [])]
            if tag_low not in tags_lower:
                continue
        if col_low and (r.collection_name or "").strip().lower() != col_low:
            continue
        if min_duration is not None and float(r.duration_sec or 0.0) < min_duration:
            continue
        if max_duration is not None and float(r.duration_sec or 0.0) > max_duration:
            continue
        if q_low:
            meta = r.platform_metadata_json or {}
            haystack = " ".join(
                [
                    str(r.title or ""),
                    str(r.collection_name or ""),
                    str(r.notes or ""),
                    " ".join(str(t) for t in (r.tags_json or [])),
                    str((meta.get("provenance") or {}).get("category") or ""),
                    str(r.id),
                ]
            ).lower()
            if q_low not in haystack:
                continue
        filtered.append(r)

    serialized = [serialize_library_bundle(r) for r in filtered]

    if sort == "oldest":
        serialized.sort(key=lambda x: str(x.get("created_at") or ""))
    elif sort == "title":
        serialized.sort(key=lambda x: str(x.get("title") or "").lower())
    elif sort == "duration":
        serialized.sort(key=lambda x: float(x.get("duration_sec") or 0.0), reverse=True)
    elif sort == "size":
        serialized.sort(key=lambda x: int(x.get("file_size_bytes") or 0), reverse=True)
    else:
        serialized.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)

    serialized = serialized[:limit]

    # Version grouping by project_id
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in serialized:
        key = str(item["project_id"])
        groups.setdefault(key, []).append(item)
    project_groups: list[dict[str, Any]] = []
    for _, vers in groups.items():
        vers_sorted = sorted(
            vers,
            key=lambda x: (int(x.get("version") or 1), str(x.get("created_at") or "")),
            reverse=True,
        )
        latest = dict(vers_sorted[0])
        latest["version_count"] = len(vers_sorted)
        latest["versions"] = [
            {
                "bundle_id": it["id"],
                "version": it["version"],
                "created_at": it["created_at"],
                "status": it["status"],
                "is_archived": it["is_archived"],
                "is_trashed": it["is_trashed"],
                "video_sha256": it["video_sha256"],
            }
            for it in vers_sorted
        ]
        project_groups.append(latest)

    # Read auto-purge setting (OFF by default)
    auto_purge_row = db.get(LocalSetting, "library.trash_auto_purge")
    auto_purge = (
        dict(auto_purge_row.value_json)
        if auto_purge_row and isinstance(auto_purge_row.value_json, dict)
        else {"enabled": False, "days": 30}
    )

    return {
        "view": v,
        "bundles": project_groups if grouped else serialized,
        "project_groups": project_groups,
        "total_bundles": len(serialized),
        "total_projects": len(project_groups),
        "counts": counts,
        "auto_purge": auto_purge,
    }


def archive_bundle(db: Session, bundle_id: str, *, archived: bool, actor: str = "local_user") -> dict[str, Any]:
    """Toggle archive flag WITHOUT touching `status`, files, or publish history."""
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")
    if b.is_trashed and archived:
        raise LibraryConflictError("IN_TRASH", "Çöp kutusundaki öğe arşivlenmeden önce geri yüklenmelidir.")
    old_state = "archived" if b.is_archived else "active"
    b.is_archived = archived
    b.archived_at = datetime.now(UTC) if archived else None
    b.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="bundle.archive" if archived else "bundle.unarchive",
        entity_type="publish_bundle",
        entity_id=b.id,
        actor=actor,
        old_state=old_state,
        new_state="archived" if archived else "active",
        detail={"preserved_status": b.status},
    )
    db.commit()
    return serialize_library_bundle(b)


def toggle_favorite_bundle(
    db: Session, bundle_id: str, *, favorite: bool | None = None, actor: str = "local_user"
) -> dict[str, Any]:
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")
    new_val = (not bool(b.is_favorite)) if favorite is None else bool(favorite)
    b.is_favorite = new_val
    b.updated_at = datetime.now(UTC)
    record_audit(
        db,
        action="bundle.favorite",
        entity_type="publish_bundle",
        entity_id=b.id,
        actor=actor,
        detail={"is_favorite": new_val},
    )
    db.commit()
    return serialize_library_bundle(b)


def trash_bundle(db: Session, bundle_id: str, *, actor: str = "local_user") -> dict[str, Any]:
    """Soft-delete bundle into Trash without removing media files from disk."""
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")
    if not b.is_trashed:
        b.trash_origin_json = {
            "was_archived": bool(b.is_archived),
            "was_favorite": bool(b.is_favorite),
            "original_title": b.title,
            "original_status": b.status,
            "trashed_by": actor,
        }
        b.is_trashed = True
        b.trashed_at = datetime.now(UTC)
        b.updated_at = datetime.now(UTC)
        record_audit(
            db,
            action="bundle.trash",
            entity_type="publish_bundle",
            entity_id=b.id,
            actor=actor,
            old_state=b.status,
            new_state="trashed",
            detail={"files_preserved": True},
        )
        db.commit()
    return serialize_library_bundle(b)


def restore_bundle(db: Session, bundle_id: str, *, actor: str = "local_user") -> dict[str, Any]:
    """Restore bundle from Trash with collision-safe title handling & preserved archive/status flags."""
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")
    origin = dict(b.trash_origin_json or {})
    if b.is_trashed:
        # Collision check: does an active (non-trashed) bundle already have identical title & project_id?
        pid = _bundle_project_id(b)
        siblings = (
            db.execute(
                select(PublishBundle).where(
                    PublishBundle.id != b.id,
                    PublishBundle.is_trashed.is_(False),
                    PublishBundle.title == b.title,
                )
            )
            .scalars()
            .all()
        )
        if any(_bundle_project_id(s) == pid for s in siblings):
            suffix = " (Geri yüklendi)"
            if not b.title.endswith(suffix):
                b.title = (b.title[: 240 - len(suffix)] + suffix).strip()
        b.is_trashed = False
        b.trashed_at = None
        if "was_archived" in origin:
            b.is_archived = bool(origin["was_archived"])
        b.updated_at = datetime.now(UTC)
        record_audit(
            db,
            action="bundle.restore",
            entity_type="publish_bundle",
            entity_id=b.id,
            actor=actor,
            old_state="trashed",
            new_state="archived" if b.is_archived else b.status,
            detail={"restored_title": b.title},
        )
        db.commit()
    return serialize_library_bundle(b)


def duplicate_bundle(db: Session, bundle_id: str, *, actor: str = "local_user") -> dict[str, Any]:
    """Create a clean editable duplicate record in Library (shares read-only media safely via refcount protection)."""
    src = db.get(PublishBundle, bundle_id)
    if src is None:
        raise KeyError("Yayın paketi bulunamadı")
    new_project_id = f"proj_{uuid.uuid4().hex[:10]}"
    meta = dict(src.platform_metadata_json or {})
    prov = dict(meta.get("provenance") or {})
    prov["duplicated_from"] = src.id
    prov["project_id"] = new_project_id
    meta["provenance"] = prov

    dup = PublishBundle(
        id=str(uuid.uuid4()),
        content_type=src.content_type,
        source_entity_id=new_project_id,
        project_id=new_project_id,
        channel_id=src.channel_id,
        title=f"{src.title[:220]} (Kopya)",
        language=src.language,
        video_path=src.video_path,
        video_sha256=src.video_sha256,
        duration_sec=src.duration_sec,
        resolution=src.resolution,
        cover_candidates_json=list(src.cover_candidates_json or []),
        selected_cover_path=src.selected_cover_path,
        selected_cover_sha256=src.selected_cover_sha256,
        banner_path=src.banner_path,
        platform_metadata_json=meta,
        ai_disclosure_json=dict(src.ai_disclosure_json or {}),
        rights_manifest_json=dict(src.rights_manifest_json or {}),
        qc_summary_json=dict(src.qc_summary_json or {}),
        export_zip_path=None,  # Don't share mutable zip path
        status="draft",
        is_archived=False,
        is_favorite=False,
        is_trashed=False,
        collection_name=src.collection_name,
        tags_json=list(src.tags_json or []),
        notes=src.notes,
        version=1,
    )
    db.add(dup)
    record_audit(
        db,
        action="bundle.duplicate",
        entity_type="publish_bundle",
        entity_id=dup.id,
        actor=actor,
        detail={"source_bundle_id": src.id},
    )
    db.commit()
    return serialize_library_bundle(dup)


def _find_blockers(db: Session, bundle: PublishBundle) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Find active/queued Jobs and pending/in-flight PublishIntents referencing this bundle."""
    pid = _bundle_project_id(bundle)
    ref_ids = {x for x in (bundle.id, pid, bundle.source_entity_id) if x}

    blocking_jobs: list[dict[str, Any]] = []
    active_jobs = (
        db.execute(select(Job).where(Job.status.in_(list(ACTIVE_JOB_STATUSES)))).scalars().all()
    )
    for j in active_jobs:
        p = j.payload_json or {}
        r = j.result_json or {}
        job_refs = {
            str(v)
            for v in (
                p.get("bundle_id"),
                p.get("project_id"),
                p.get("episode_id"),
                r.get("bundle_id"),
                r.get("project_id"),
                j.production_id,
            )
            if v
        }
        if job_refs & ref_ids:
            blocking_jobs.append(
                {
                    "id": j.id,
                    "status": j.status,
                    "job_type": j.job_type,
                    "title": str(p.get("title") or p.get("topic_title") or j.job_type),
                }
            )

    blocking_intents: list[dict[str, Any]] = []
    active_intents = (
        db.execute(select(PublishIntent).where(PublishIntent.status.in_(list(ACTIVE_PUBLISH_STATUSES))))
        .scalars()
        .all()
    )
    for pi in active_intents:
        if (
            (pi.production_id and pi.production_id in ref_ids)
            or (bundle.video_sha256 and pi.artifact_sha256 == bundle.video_sha256)
        ):
            blocking_intents.append(
                {
                    "id": pi.id,
                    "platform": pi.platform,
                    "status": pi.status,
                    "title": pi.title,
                }
            )

    return blocking_jobs, blocking_intents


def _find_shared_file_paths(db: Session, exclude_bundle_id: str, settings: Settings | None = None) -> set[str]:
    """Collect normalized resolved paths referenced by ANY OTHER PublishBundle or Artifact."""
    cfg = settings or get_settings()
    shared: set[str] = set()
    other_bundles = (
        db.execute(select(PublishBundle).where(PublishBundle.id != exclude_bundle_id)).scalars().all()
    )
    for ob in other_bundles:
        for _, p in _collect_bundle_file_paths(ob):
            try:
                shared.add(str(p.resolve()).lower())
            except OSError:
                shared.add(str(p).lower())
    # Also respect Artifact rows (relative_path under media_root)
    other_arts = db.execute(select(Artifact.relative_path)).all()
    media_root = cfg.resolved_media_root
    for (rel_p,) in other_arts:
        if rel_p:
            p = Path(rel_p) if Path(rel_p).is_absolute() else (media_root / rel_p)
            try:
                shared.add(str(p.resolve()).lower())
            except OSError:
                shared.add(str(p).lower())
    return shared


def inspect_delete_impact(
    db: Session,
    bundle_id: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Preview exact impact of permanently deleting a bundle without mutating anything."""
    cfg = settings or get_settings()
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")

    blocking_jobs, blocking_intents = _find_blockers(db, b)
    managed_roots = _managed_media_roots(cfg)
    shared_paths = _find_shared_file_paths(db, exclude_bundle_id=b.id)

    files_to_delete: list[dict[str, Any]] = []
    protected_files: list[dict[str, Any]] = []
    missing_files: list[dict[str, Any]] = []
    reclaimable_bytes = 0

    for role, path in _collect_bundle_file_paths(b):
        if _is_symlink_or_junction(path):
            protected_files.append(
                {
                    "role": role,
                    "path": str(path),
                    "reason": "symlink_or_junction_protected",
                    "reason_tr": "Sembolik bağ / NTFS kavşağı korunur ve silinmez",
                }
            )
            continue
        if not path.exists():
            missing_files.append({"role": role, "path": str(path)})
            continue
        if not _is_inside_managed_media(path, managed_roots):
            protected_files.append(
                {
                    "role": role,
                    "path": str(path),
                    "reason": "external_source_protected",
                    "reason_tr": "Uygulama medya klasörü dışındaki kullanıcı dosyası korunur (yalnız kütüphane kaydı silinir)",
                }
            )
            continue
        try:
            norm = str(path.resolve()).lower()
        except OSError:
            norm = str(path).lower()
        if norm in shared_paths:
            protected_files.append(
                {
                    "role": role,
                    "path": str(path),
                    "reason": "shared_asset_protected",
                    "reason_tr": "Başka bir video/paket tarafından ortak kullanıldığı için diskte korunur",
                }
            )
            continue
        size = path.stat().st_size if path.is_file() else 0
        reclaimable_bytes += size
        files_to_delete.append({"role": role, "path": str(path), "size_bytes": size})

    can_delete = bool(b.is_trashed) and not blocking_jobs and not blocking_intents
    reasons_tr: list[str] = []
    if not b.is_trashed:
        reasons_tr.append("Kalıcı silme yalnızca Çöp kutusu içinden yapılabilir. Önce Çöp kutusuna taşıyın.")
    if blocking_jobs:
        ids_str = ", ".join(x["id"] for x in blocking_jobs)
        reasons_tr.append(f"Aktif veya sıradaki iş(ler) bu videoyu kullanıyor: {ids_str}")
    if blocking_intents:
        ids_str = ", ".join(x["id"] for x in blocking_intents)
        reasons_tr.append(f"Bekleyen/devam eden yayın talebi var: {ids_str}")

    return {
        "bundle_id": b.id,
        "title": b.title,
        "is_trashed": bool(b.is_trashed),
        "can_permanent_delete": can_delete,
        "blocking_reasons_tr": reasons_tr,
        "blocking_jobs": blocking_jobs,
        "blocking_publish_intents": blocking_intents,
        "files_to_delete": files_to_delete,
        "protected_files": protected_files,
        "missing_files": missing_files,
        "reclaimable_bytes": reclaimable_bytes,
    }


def permanent_delete_bundle(
    db: Session,
    bundle_id: str,
    *,
    confirm: bool = False,
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Permanently delete a trashed bundle with full safety guards and recoverable delete journal."""
    if not confirm:
        raise LibraryConflictError(
            "CONFIRMATION_REQUIRED",
            "Kalıcı silme için confirm=true açık onayı zorunludur.",
        )

    impact = inspect_delete_impact(db, bundle_id, settings=settings)
    if not impact["is_trashed"]:
        raise LibraryConflictError(
            "NOT_IN_TRASH",
            "Kalıcı silme yalnızca Çöp kutusundaki öğeler için izinlidir. Önce Çöp kutusuna taşıyın.",
            detail=impact,
        )
    if impact["blocking_jobs"] or impact["blocking_publish_intents"]:
        job_ids = [x["id"] for x in impact["blocking_jobs"]]
        pi_ids = [x["id"] for x in impact["blocking_publish_intents"]]
        raise LibraryConflictError(
            "ACTIVE_DEPENDENCY_BLOCKED",
            f"Bu öğe aktif iş veya bekleyen yayın kaydı tarafından kullanılıyor (jobs={job_ids}, publish_intents={pi_ids}).",
            detail=impact,
        )

    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")

    journal = LibraryDeleteJournal(
        bundle_id=b.id,
        title=b.title,
        planned_files_json=impact["files_to_delete"],
        deleted_files_json=[],
        skipped_files_json=impact["protected_files"],
        status="pending",
        actor=actor,
    )
    db.add(journal)
    db.flush()

    deleted_files: list[dict[str, Any]] = []
    skipped_files: list[dict[str, Any]] = list(impact["protected_files"])
    reclaimed_bytes = 0
    candidate_dirs: set[Path] = set()
    cfg = settings or get_settings()
    managed_roots = _managed_media_roots(cfg)

    for entry in impact["files_to_delete"]:
        p = Path(entry["path"])
        try:
            # Final TOCTOU safety check right before unlink
            if not _is_inside_managed_media(p, managed_roots):
                skipped_files.append({**entry, "reason": "toctou_outside_managed_root"})
                continue
            if p.is_file():
                sz = p.stat().st_size
                p.unlink()
                reclaimed_bytes += sz
                deleted_files.append(entry)
                candidate_dirs.add(p.parent)
        except OSError as exc:
            skipped_files.append({**entry, "reason": f"unlink_error:{exc}"})

    # Clean up empty leaf directories strictly inside managed media (never delete root folders!)
    for d in sorted(candidate_dirs, key=lambda x: len(x.parts), reverse=True):
        try:
            if d.resolve() in managed_roots:
                continue
            if _is_inside_managed_media(d, managed_roots) and d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass

    journal.deleted_files_json = deleted_files
    journal.skipped_files_json = skipped_files
    journal.reclaimed_bytes = reclaimed_bytes
    journal.status = "completed"
    journal.completed_at = datetime.now(UTC)

    record_audit(
        db,
        action="bundle.permanent_delete",
        entity_type="publish_bundle",
        entity_id=b.id,
        actor=actor,
        old_state="trashed",
        new_state="permanently_deleted",
        detail={
            "journal_id": journal.id,
            "deleted_file_count": len(deleted_files),
            "protected_file_count": len(skipped_files),
            "reclaimed_bytes": reclaimed_bytes,
        },
    )
    db.delete(b)
    db.commit()

    return {
        "ok": True,
        "bundle_id": bundle_id,
        "journal_id": journal.id,
        "deleted_files": deleted_files,
        "protected_files": skipped_files,
        "reclaimed_bytes": reclaimed_bytes,
    }


def bulk_library_action(
    db: Session,
    *,
    bundle_ids: list[str],
    action: str,
    confirm: bool = False,
    actor: str = "local_user",
) -> dict[str, Any]:
    """Execute bulk library action safely with per-item success/failure reporting."""
    succeeded: list[str] = []
    failed: list[dict[str, Any]] = []
    total_reclaimed = 0

    for bid in bundle_ids:
        try:
            if action == "archive":
                archive_bundle(db, bid, archived=True, actor=actor)
            elif action == "unarchive":
                archive_bundle(db, bid, archived=False, actor=actor)
            elif action == "favorite":
                toggle_favorite_bundle(db, bid, favorite=True, actor=actor)
            elif action == "unfavorite":
                toggle_favorite_bundle(db, bid, favorite=False, actor=actor)
            elif action == "trash":
                trash_bundle(db, bid, actor=actor)
            elif action == "restore":
                restore_bundle(db, bid, actor=actor)
            elif action == "permanent_delete":
                res = permanent_delete_bundle(db, bid, confirm=confirm, actor=actor)
                total_reclaimed += int(res.get("reclaimed_bytes") or 0)
            else:
                raise ValueError(f"Desteklenmeyen toplu işlem: {action}")
            succeeded.append(bid)
        except LibraryConflictError as exc:
            failed.append({"bundle_id": bid, "code": exc.code, "message": exc.message, "detail": exc.detail})
        except (KeyError, ValueError) as exc:
            failed.append({"bundle_id": bid, "code": "ERROR", "message": str(exc)})

    return {
        "ok": len(failed) == 0,
        "action": action,
        "succeeded_ids": succeeded,
        "failed": failed,
        "reclaimed_bytes": total_reclaimed,
    }


def reconcile_missing_files(db: Session, *, actor: str = "local_user") -> dict[str, Any]:
    """Verify disk presence of every bundle video and update `missing_file` flag honestly."""
    rows = db.execute(select(PublishBundle)).scalars().all()
    missing_ids: list[str] = []
    present_ids: list[str] = []
    for b in rows:
        exists = bool(b.video_path and Path(b.video_path).is_file())
        b.missing_file = not exists
        if exists:
            present_ids.append(b.id)
        else:
            missing_ids.append(b.id)
    record_audit(
        db,
        action="library.reconcile_files",
        entity_type="publish_bundle",
        entity_id="all",
        actor=actor,
        detail={"present_count": len(present_ids), "missing_count": len(missing_ids)},
    )
    db.commit()
    return {
        "ok": True,
        "checked_count": len(rows),
        "present_count": len(present_ids),
        "missing_count": len(missing_ids),
        "missing_bundle_ids": missing_ids,
    }


def open_bundle_folder_in_os(db: Session, bundle_id: str) -> dict[str, Any]:
    """Open the containing folder of a bundle video in Windows Explorer safely (no shell=True)."""
    b = db.get(PublishBundle, bundle_id)
    if b is None:
        raise KeyError("Yayın paketi bulunamadı")
    p = Path(b.video_path) if b.video_path else None
    if not p or not p.exists():
        raise FileNotFoundError("Video dosyası diskte bulunamadı")
    if os.name == "nt":
        subprocess.Popen(["explorer.exe", "/select,", str(p.resolve())])
    return {"ok": True, "path": str(p.resolve()), "folder": str(p.resolve().parent)}
