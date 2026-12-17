"""Stock (Pexels / Pixabay) and Local Folder B-Roll Provider for Viral Factory 5.0.

Adds optional real cinema B-Roll discovery & caching WITHOUT disturbing the existing
2D Broadcast and 3D Blender PBR production pipeline. Optional stock API keys are
stored exclusively inside the Windows DPAPI encrypted ``SecretVault``.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from vf_core.config import get_settings
from vf_core.models import LocalSetting
from vf_core.security import SecretVault

_SETTING_KEY = "v5.media.broll_config"
_VAULT_PEXELS_KEY = "broll:pexels_api_key"
_VAULT_PIXABAY_KEY = "broll:pixabay_api_key"
_ALLOWED_MEDIA_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".png", ".jpg", ".jpeg", ".webp"}


def _get_vault() -> SecretVault:
    return SecretVault(get_settings().app_root / "data" / "secrets")


def get_broll_config(db: Session) -> dict[str, Any]:
    row = db.get(LocalSetting, _SETTING_KEY)
    val = dict(row.value_json or {}) if row else {}
    local_dir = str(val.get("local_broll_dir") or (get_settings().resolved_media_root / "broll"))
    vault = _get_vault()
    pexels_ok = bool(vault.get_secret(_VAULT_PEXELS_KEY) or os.environ.get("PEXELS_API_KEY"))
    pixabay_ok = bool(vault.get_secret(_VAULT_PIXABAY_KEY) or os.environ.get("PIXABAY_API_KEY"))

    dir_path = Path(local_dir)
    local_count = 0
    if dir_path.is_dir():
        local_count = sum(1 for p in dir_path.rglob("*") if p.is_file() and p.suffix.lower() in _ALLOWED_MEDIA_EXTS)

    return {
        "local_broll_dir": local_dir,
        "local_dir_exists": dir_path.is_dir(),
        "local_media_count": local_count,
        "pexels_configured": pexels_ok,
        "pixabay_configured": pixabay_ok,
        "prefer_stock_when_available": bool(val.get("prefer_stock_when_available", True)),
    }


def save_broll_config(
    db: Session,
    *,
    local_broll_dir: str | None = None,
    pexels_api_key: str | None = None,
    pixabay_api_key: str | None = None,
    prefer_stock_when_available: bool | None = None,
) -> dict[str, Any]:
    row = db.get(LocalSetting, _SETTING_KEY)
    cur = dict(row.value_json or {}) if row else {}
    if local_broll_dir is not None and local_broll_dir.strip():
        p = Path(local_broll_dir.strip())
        p.mkdir(parents=True, exist_ok=True)
        cur["local_broll_dir"] = str(p)
    if prefer_stock_when_available is not None:
        cur["prefer_stock_when_available"] = bool(prefer_stock_when_available)

    vault = _get_vault()
    if pexels_api_key is not None and pexels_api_key.strip():
        vault.set_secret(_VAULT_PEXELS_KEY, pexels_api_key.strip())
    if pixabay_api_key is not None and pixabay_api_key.strip():
        vault.set_secret(_VAULT_PIXABAY_KEY, pixabay_api_key.strip())

    if row is None:
        db.add(LocalSetting(key=_SETTING_KEY, value_json=cur, description="Stok ve yerel B-Roll havuzu ayarları"))
    else:
        row.value_json = cur
    db.commit()
    return get_broll_config(db)


def search_broll_sources(
    db: Session,
    *,
    query: str,
    orientation: str = "portrait",
    limit: int = 8,
) -> dict[str, Any]:
    """Search local B-Roll folder first, plus optional Pexels/Pixabay when API keys exist."""
    q = (query or "").strip()
    ql = q.lower()
    cfg = get_broll_config(db)
    local_dir = Path(cfg["local_broll_dir"])
    items: list[dict[str, Any]] = []

    if local_dir.is_dir():
        tokens = [t for t in ql.replace(",", " ").split() if len(t) >= 2]
        for p in sorted(local_dir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in _ALLOWED_MEDIA_EXTS:
                continue
            name_low = p.stem.lower()
            score = 80 if not tokens else sum(20 for t in tokens if t in name_low)
            if tokens and score == 0:
                score = 10
            items.append(
                {
                    "id": hashlib.sha256(str(p).encode("utf-8")).hexdigest()[:12],
                    "source": "local",
                    "kind": "image" if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else "video",
                    "title": p.stem.replace("_", " ").replace("-", " "),
                    "path": str(p),
                    "preview_url": None,
                    "score": score,
                }
            )
        items.sort(key=lambda x: int(x["score"]), reverse=True)
        items = items[:limit]

    vault = _get_vault()
    pexels_key = vault.get_secret(_VAULT_PEXELS_KEY) or os.environ.get("PEXELS_API_KEY") or ""
    if pexels_key and q and len(items) < limit:
        try:
            with httpx.Client(timeout=6.0) as client:
                r = client.get(
                    "https://api.pexels.com/videos/search",
                    params={"query": q, "orientation": orientation, "per_page": min(6, limit)},
                    headers={"Authorization": pexels_key},
                )
                if r.status_code == 200:
                    for v in (r.json().get("videos") or []):
                        files = v.get("video_files") or []
                        best_f = sorted(files, key=lambda f: int(f.get("width") or 0), reverse=True)[:1]
                        items.append(
                            {
                                "id": f"pexels_{v.get('id')}",
                                "source": "pexels",
                                "kind": "video",
                                "title": f"Pexels · {q} ({v.get('duration', 0)}s)",
                                "path": best_f[0]["link"] if best_f else v.get("url"),
                                "preview_url": v.get("image"),
                                "duration_sec": v.get("duration"),
                                "score": 90,
                            }
                        )
        except Exception:
            pass

    pixabay_key = vault.get_secret(_VAULT_PIXABAY_KEY) or os.environ.get("PIXABAY_API_KEY") or ""
    if pixabay_key and q and len(items) < limit:
        try:
            with httpx.Client(timeout=6.0) as client:
                r = client.get(
                    "https://pixabay.com/api/videos/",
                    params={"key": pixabay_key, "q": q, "per_page": min(6, limit)},
                )
                if r.status_code == 200:
                    for h in (r.json().get("hits") or []):
                        vid = (h.get("videos") or {}).get("medium") or (h.get("videos") or {}).get("small") or {}
                        items.append(
                            {
                                "id": f"pixabay_{h.get('id')}",
                                "source": "pixabay",
                                "kind": "video",
                                "title": f"Pixabay · {h.get('tags') or q}",
                                "path": vid.get("url") or h.get("pageURL"),
                                "preview_url": h.get("userImageURL") or None,
                                "duration_sec": h.get("duration"),
                                "score": 85,
                            }
                        )
        except Exception:
            pass

    return {
        "query": q,
        "count": len(items),
        "items": items[:limit],
        "config": cfg,
    }
