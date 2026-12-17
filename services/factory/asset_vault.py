"""Personal Brand Asset Vault & Channel Style DNA Profiles (Viral Factory AI Studio 4.1).

Responsibilities:
- Zero-Trust storage of user-owned personal brand media assets across 5 categories:
  ``music``, ``broll``, ``logo``, ``font``, ``intro_outro``.
- Stores large binary media under ``E:\\ViralFactoryAI_Assets\\brand_vault`` (gracefully falling
  back to ``<app_root>/data/brand_vault`` when ``E:`` is unavailable) and lightweight JSON
  registries under ``<app_root>/data/factory/`` so existing PostgreSQL migrations never break.
- Validates extensions, per-category byte size caps, file magic bytes, SVG script safety,
  SHA-256 content hashes, and FFprobe/Pillow media metadata.
- Manages 3 built-in Channel Style DNA presets (``bilim_3d``, ``gizem_noir_2_5d``,
  ``ekonomi_vox_2d``) plus per-channel custom overrides.
"""

from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from vf_core.config import get_settings
from vf_core.security import SecurityError, safe_resolve_under

_VAULT_LOCK = threading.RLock()

_SAFE_KEY_RE = re.compile(r"^[a-zA-Z0-9_\-]{2,64}$")
_SAFE_ASSET_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{6,64}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_DANGEROUS_SVG_RE = re.compile(
    r"(?i)<\s*script\b|javascript\s*:|\bon[a-z]+\s*=|<\s*foreignObject\b|<\s*iframe\b"
)

PRIMARY_VAULT_ROOT = Path(r"E:\ViralFactoryAI_Assets\brand_vault")

ASSET_CATEGORIES: dict[str, dict[str, Any]] = {
    "music": {
        "label_tr": "Müzik",
        "extensions": frozenset({".mp3", ".wav", ".ogg", ".flac", ".m4a"}),
        "max_bytes": 50 * 1024 * 1024,  # 50 MB
        "default_mime": "audio/mpeg",
    },
    "broll": {
        "label_tr": "B-Roll Video",
        "extensions": frozenset({".mp4", ".mov", ".webm", ".mkv"}),
        "max_bytes": 250 * 1024 * 1024,  # 250 MB
        "default_mime": "video/mp4",
    },
    "logo": {
        "label_tr": "Logo / Filigran",
        "extensions": frozenset({".png", ".webp", ".svg", ".jpg", ".jpeg"}),
        "max_bytes": 20 * 1024 * 1024,  # 20 MB
        "default_mime": "image/png",
    },
    "font": {
        "label_tr": "Yazı Tipi (Font)",
        "extensions": frozenset({".ttf", ".otf"}),
        "max_bytes": 20 * 1024 * 1024,  # 20 MB
        "default_mime": "font/ttf",
    },
    "intro_outro": {
        "label_tr": "Intro / Outro",
        "extensions": frozenset({".mp4", ".mov"}),
        "max_bytes": 250 * 1024 * 1024,  # 250 MB
        "default_mime": "video/mp4",
    },
}

DEFAULT_CHANNEL_DNA_PRESETS: dict[str, dict[str, Any]] = {
    "bilim_3d": {
        "channel_key": "bilim_3d",
        "name": "Bilim 3B Belgesel",
        "description": "70% 3B Blender + 30% 2B veri grafiği, soğuk camgöbeği/altın vurgu ve Kaan Belgesel sesi.",
        "visual_mix": {
            "pct_2d": 30,
            "pct_2_5d": 0,
            "pct_3d": 70,
            "pct_ai_video": 0,
        },
        "accent_hex": "#38BDF8",
        "secondary_hex": "#F5B041",
        "voice_engine": "voxcpm2",
        "voice_id": "kaan_belgesel",
        "voice_label": "VoxCPM2 · Kaan Belgesel",
        "subtitle_style": "viral_pop_amber",
        "format_default": "myth_vs_fact",
        "logo_asset_id": None,
        "music_asset_id": None,
        "intro_asset_id": None,
        "outro_asset_id": None,
        "mascot_enabled": False,
        "source_badge_enabled": True,
        "is_preset": True,
    },
    "gizem_noir_2_5d": {
        "channel_key": "gizem_noir_2_5d",
        "name": "Gizem Noir 2.5B",
        "description": "60% 2.5B Paralaks + 40% 3B sinematik, derin kehribar/kızıl palet ve VoxCPM2 48 kHz anlatıcı.",
        "visual_mix": {
            "pct_2d": 0,
            "pct_2_5d": 60,
            "pct_3d": 40,
            "pct_ai_video": 0,
        },
        "accent_hex": "#D97706",
        "secondary_hex": "#BE123C",
        "voice_engine": "voxcpm2",
        "voice_id": "tr_voxcpm2_sinema_gerilim",
        "voice_label": "VoxCPM2 48 kHz · Noir",
        "subtitle_style": "cinema_warm_highlight",
        "format_default": "belgesel_sinema",
        "logo_asset_id": None,
        "music_asset_id": None,
        "intro_asset_id": None,
        "outro_asset_id": None,
        "mascot_enabled": False,
        "source_badge_enabled": True,
        "is_preset": True,
    },
    "ekonomi_vox_2d": {
        "channel_key": "ekonomi_vox_2d",
        "name": "Ekonomi Vox 2B",
        "description": "85% 2B harita/belge/grafik + 15% 2.5B, temiz editöryal fildişi/zümrüt palet ve Ahmet Neural.",
        "visual_mix": {
            "pct_2d": 85,
            "pct_2_5d": 15,
            "pct_3d": 0,
            "pct_ai_video": 0,
        },
        "accent_hex": "#10B981",
        "secondary_hex": "#F5F0E6",
        "voice_engine": "edge_tts",
        "voice_id": "tr-TR-AhmetNeural",
        "voice_label": "Edge-TTS · Ahmet Neural",
        "subtitle_style": "modern_bold",
        "format_default": "news_brief",
        "logo_asset_id": None,
        "music_asset_id": None,
        "intro_asset_id": None,
        "outro_asset_id": None,
        "mascot_enabled": False,
        "source_badge_enabled": True,
        "is_preset": True,
    },
}


class AssetVaultError(ValueError):
    """Raised when an asset upload or Channel Style DNA validation fails."""


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def get_factory_registry_dir(registry_dir: Path | None = None) -> Path:
    base = Path(registry_dir) if registry_dir is not None else (get_settings().data_root / "factory")
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_brand_vault_root(vault_root: Path | None = None) -> Path:
    """Resolve large media vault directory: E:\\ViralFactoryAI_Assets\\brand_vault -> app_root/data/brand_vault."""
    if vault_root is not None:
        root = Path(vault_root)
        root.mkdir(parents=True, exist_ok=True)
        return root

    env_override = (os.environ.get("VF_BRAND_VAULT_DIR") or "").strip()
    if env_override:
        root = Path(env_override)
        root.mkdir(parents=True, exist_ok=True)
        return root

    e_drive = Path("E:\\")
    if e_drive.exists():
        try:
            PRIMARY_VAULT_ROOT.mkdir(parents=True, exist_ok=True)
            return PRIMARY_VAULT_ROOT
        except OSError:
            pass

    fallback = get_settings().data_root / "brand_vault"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _sanitize_filename(filename: str) -> str:
    base = Path(filename or "asset").name.strip()
    base = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]+", "_", base)
    return base[:160] or "asset"


def _validate_magic_bytes(ext: str, head: bytes, full_svg_sample: bytes | None = None) -> None:
    """Verify file magic headers match the declared extension (prevents disguised executables)."""
    if not head:
        raise AssetVaultError("Boş dosya yüklenemez.")

    if ext == ".png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AssetVaultError("PNG dosya imzası (magic header) geçersiz.")
    elif ext in (".jpg", ".jpeg"):
        if not head.startswith(b"\xff\xd8\xff"):
            raise AssetVaultError("JPEG dosya imzası geçersiz.")
    elif ext == ".webp":
        if not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            raise AssetVaultError("WEBP dosya imzası geçersiz.")
    elif ext == ".svg":
        sample_text = (full_svg_sample or head).decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n")
        if not (sample_text.startswith("<svg") or sample_text.startswith("<?xml")):
            raise AssetVaultError("Geçerli bir SVG dosyası bekleniyor.")
        if _DANGEROUS_SVG_RE.search(sample_text):
            raise AssetVaultError("SVG dosyasında güvenli olmayan script/olay etiketi engellendi.")
    elif ext == ".ttf":
        if not (len(head) >= 4 and head[:4] in (b"\x00\x01\x00\x00", b"true", b"typ1")):
            raise AssetVaultError("TrueType (.ttf) font imzası geçersiz.")
    elif ext == ".otf":
        if not (len(head) >= 4 and head[:4] in (b"OTTO", b"\x00\x01\x00\x00")):
            raise AssetVaultError("OpenType (.otf) font imzası geçersiz.")
    elif ext == ".wav":
        if not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"):
            raise AssetVaultError("WAV ses dosyası imzası geçersiz.")
    elif ext == ".ogg":
        if not head.startswith(b"OggS"):
            raise AssetVaultError("OGG ses dosyası imzası geçersiz.")
    elif ext == ".flac":
        if not head.startswith(b"fLaC"):
            raise AssetVaultError("FLAC ses dosyası imzası geçersiz.")
    elif ext == ".mp3":
        is_id3 = head.startswith(b"ID3")
        is_mpeg_sync = len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0
        if not (is_id3 or is_mpeg_sync):
            raise AssetVaultError("MP3 ses dosyası imzası geçersiz.")
    elif ext in (".mp4", ".mov", ".m4a"):
        box = head[4:8] if len(head) >= 8 else b""
        if box not in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"):
            raise AssetVaultError(f"{ext.upper()} konteyner imzası geçersiz.")
    elif ext in (".webm", ".mkv"):
        if not head.startswith(b"\x1a\x45\xdf\xa3"):
            raise AssetVaultError(f"{ext.upper()} EBML video imzası geçersiz.")


def _find_ffprobe() -> str | None:
    cfg = get_settings()
    cand = cfg.resolved_ffprobe_bin
    if cand.is_file():
        return str(cand)
    return shutil.which("ffprobe")


def _extract_media_metadata(file_path: Path, category: str) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "duration_sec": None,
        "width": None,
        "height": None,
        "resolution": None,
        "fps": None,
        "video_codec": None,
        "audio_codec": None,
        "sample_rate": None,
    }

    if category == "logo" and file_path.suffix.lower() != ".svg":
        try:
            from PIL import Image

            with Image.open(file_path) as im:
                w, h = im.size
                meta["width"] = int(w)
                meta["height"] = int(h)
                meta["resolution"] = f"{w}x{h}"
        except Exception:
            pass
        return meta

    if category not in ("music", "broll", "intro_outro"):
        return meta

    ffprobe = _find_ffprobe()
    if not ffprobe:
        return meta

    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return meta
        info = json.loads(proc.stdout)
        fmt = info.get("format") or {}
        if fmt.get("duration") is not None:
            try:
                meta["duration_sec"] = round(float(fmt["duration"]), 2)
            except (TypeError, ValueError):
                pass
        for st in info.get("streams") or []:
            ctype = st.get("codec_type")
            if ctype == "video" and meta["width"] is None:
                w = st.get("width")
                h = st.get("height")
                if w and h:
                    meta["width"] = int(w)
                    meta["height"] = int(h)
                    meta["resolution"] = f"{int(w)}x{int(h)}"
                meta["video_codec"] = st.get("codec_name")
                rfr = str(st.get("avg_frame_rate") or st.get("r_frame_rate") or "")
                if "/" in rfr:
                    num, den = rfr.split("/", 1)
                    try:
                        if float(den) > 0:
                            meta["fps"] = round(float(num) / float(den), 2)
                    except ValueError:
                        pass
            elif ctype == "audio" and meta["audio_codec"] is None:
                meta["audio_codec"] = st.get("codec_name")
                if st.get("sample_rate"):
                    try:
                        meta["sample_rate"] = int(st["sample_rate"])
                    except (TypeError, ValueError):
                        pass
                if meta["duration_sec"] is None and st.get("duration") is not None:
                    try:
                        meta["duration_sec"] = round(float(st["duration"]), 2)
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass
    return meta


def _assets_index_path(registry_dir: Path | None = None) -> Path:
    return get_factory_registry_dir(registry_dir) / "assets_index.json"


def _dna_registry_path(registry_dir: Path | None = None) -> Path:
    return get_factory_registry_dir(registry_dir) / "channel_dna.json"


def _load_assets_index(registry_dir: Path | None = None) -> list[dict[str, Any]]:
    raw = _read_json(_assets_index_path(registry_dir), [])
    return raw if isinstance(raw, list) else []


def _save_assets_index(items: list[dict[str, Any]], registry_dir: Path | None = None) -> None:
    _write_json_atomic(_assets_index_path(registry_dir), items)


def save_brand_asset(
    source: bytes | BinaryIO | Path,
    *,
    filename: str,
    category: str,
    channel_id: str | None = None,
    display_name: str | None = None,
    tags: list[str] | None = None,
    vault_root: Path | None = None,
    registry_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate, hash, probe, and persist a personal brand asset cleanly."""
    cat = (category or "").strip().lower()
    if cat not in ASSET_CATEGORIES:
        raise AssetVaultError(
            f"Geçersiz varlık kategorisi '{category}'. Desteklenenler: {', '.join(sorted(ASSET_CATEGORIES))}"
        )

    spec = ASSET_CATEGORIES[cat]
    clean_name = _sanitize_filename(filename)
    ext = Path(clean_name).suffix.lower()
    if ext not in spec["extensions"]:
        allowed = ", ".join(sorted(spec["extensions"]))
        raise AssetVaultError(f"'{cat}' kategorisi için '{ext or '(uzantısız)'}' desteklenmiyor. İzin verilenler: {allowed}")

    clean_channel_id = (channel_id or "").strip() or None
    if clean_channel_id and not _SAFE_KEY_RE.fullmatch(clean_channel_id):
        raise AssetVaultError("Geçersiz channel_id biçimi (yalnızca harf, rakam, '_' ve '-').")

    max_bytes = int(spec["max_bytes"])
    root = get_brand_vault_root(vault_root)
    cat_dir = safe_resolve_under(root, cat)
    cat_dir.mkdir(parents=True, exist_ok=True)

    asset_id = f"ast_{uuid.uuid4().hex[:14]}"
    dest_path = safe_resolve_under(cat_dir, f"{asset_id}{ext}")
    tmp_path = safe_resolve_under(cat_dir, f".{asset_id}.tmp")

    hasher = hashlib.sha256()
    size_bytes = 0
    head_buf = bytearray()
    svg_buf = bytearray() if ext == ".svg" else None

    try:
        if isinstance(source, Path):
            stream_ctx: Any = source.open("rb")
            close_stream = True
        elif isinstance(source, (bytes, bytearray)):
            stream_ctx = io.BytesIO(source)
            close_stream = True
        else:
            stream_ctx = source
            close_stream = False

        try:
            with tmp_path.open("wb") as out_f:
                while True:
                    chunk = stream_ctx.read(1024 * 1024)
                    if not chunk:
                        break
                    size_bytes += len(chunk)
                    if size_bytes > max_bytes:
                        raise AssetVaultError(
                            f"Dosya boyutu {max_bytes // (1024 * 1024)} MB sınırını aşıyor ({cat})."
                        )
                    if len(head_buf) < 64:
                        head_buf.extend(chunk[: 64 - len(head_buf)])
                    if svg_buf is not None and len(svg_buf) < 512 * 1024:
                        svg_buf.extend(chunk[: 512 * 1024 - len(svg_buf)])
                    hasher.update(chunk)
                    out_f.write(chunk)
        finally:
            if close_stream:
                stream_ctx.close()

        _validate_magic_bytes(ext, bytes(head_buf), bytes(svg_buf) if svg_buf is not None else None)
        tmp_path.replace(dest_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    sha256_hex = hasher.hexdigest()
    media_meta = _extract_media_metadata(dest_path, cat)
    mime_type = mimetypes.guess_type(clean_name)[0] or spec["default_mime"]

    clean_tags = [str(t).strip()[:40] for t in (tags or []) if str(t).strip()][:12]
    record: dict[str, Any] = {
        "id": asset_id,
        "category": cat,
        "category_label_tr": spec["label_tr"],
        "display_name": (display_name or Path(clean_name).stem).strip()[:160],
        "original_filename": clean_name,
        "extension": ext,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "sha256": sha256_hex,
        "channel_id": clean_channel_id,
        "tags": clean_tags,
        "storage_root": str(root),
        "relative_path": f"{cat}/{asset_id}{ext}",
        "duration_sec": media_meta["duration_sec"],
        "width": media_meta["width"],
        "height": media_meta["height"],
        "resolution": media_meta["resolution"],
        "fps": media_meta["fps"],
        "video_codec": media_meta["video_codec"],
        "audio_codec": media_meta["audio_codec"],
        "sample_rate": media_meta["sample_rate"],
        "stream_url": f"/api/v1/factory/assets/{asset_id}/stream",
        "created_at": _utcnow_iso(),
    }

    with _VAULT_LOCK:
        items = _load_assets_index(registry_dir)
        duplicate_of = next((it["id"] for it in items if it.get("sha256") == sha256_hex), None)
        record["duplicate_of"] = duplicate_of
        items.insert(0, record)
        _save_assets_index(items, registry_dir)

    return record


def list_brand_assets(
    *,
    category: str | None = None,
    channel_id: str | None = None,
    registry_dir: Path | None = None,
) -> list[dict[str, Any]]:
    with _VAULT_LOCK:
        items = _load_assets_index(registry_dir)

    out: list[dict[str, Any]] = []
    cat_filter = (category or "").strip().lower() or None
    ch_filter = (channel_id or "").strip() or None
    for it in items:
        if cat_filter and it.get("category") != cat_filter:
            continue
        if ch_filter and it.get("channel_id") not in (ch_filter, None, ""):
            continue
        entry = dict(it)
        root = Path(entry.get("storage_root") or get_brand_vault_root())
        rel = str(entry.get("relative_path") or "")
        try:
            resolved = safe_resolve_under(root, rel) if rel else None
            entry["exists_on_disk"] = bool(resolved and resolved.is_file())
        except SecurityError:
            entry["exists_on_disk"] = False
        out.append(entry)
    return out


def get_brand_asset(asset_id: str, *, registry_dir: Path | None = None) -> dict[str, Any] | None:
    if not _SAFE_ASSET_ID_RE.fullmatch(asset_id or ""):
        return None
    with _VAULT_LOCK:
        items = _load_assets_index(registry_dir)
    for it in items:
        if it.get("id") == asset_id:
            return dict(it)
    return None


def resolve_brand_asset_path(
    asset_id: str,
    *,
    registry_dir: Path | None = None,
) -> tuple[dict[str, Any], Path]:
    """Safely resolve an asset's on-disk path for verified streaming."""
    record = get_brand_asset(asset_id, registry_dir=registry_dir)
    if record is None:
        raise FileNotFoundError(f"Varlık bulunamadı: {asset_id}")
    root = Path(record.get("storage_root") or get_brand_vault_root())
    rel = str(record.get("relative_path") or "")
    resolved = safe_resolve_under(root, rel)
    if not resolved.is_file():
        raise FileNotFoundError(f"Varlık dosyası diskte bulunamadı: {asset_id}")
    return record, resolved


def delete_brand_asset(asset_id: str, *, registry_dir: Path | None = None) -> dict[str, Any]:
    if not _SAFE_ASSET_ID_RE.fullmatch(asset_id or ""):
        raise AssetVaultError("Geçersiz varlık kimliği.")

    with _VAULT_LOCK:
        items = _load_assets_index(registry_dir)
        target: dict[str, Any] | None = None
        remaining: list[dict[str, Any]] = []
        for it in items:
            if it.get("id") == asset_id:
                target = it
            else:
                remaining.append(it)
        if target is None:
            raise FileNotFoundError(f"Varlık bulunamadı: {asset_id}")

        file_deleted = False
        root = Path(target.get("storage_root") or get_brand_vault_root())
        rel = str(target.get("relative_path") or "")
        if rel:
            resolved = safe_resolve_under(root, rel)
            if resolved.is_file():
                resolved.unlink()
                file_deleted = True

        _save_assets_index(remaining, registry_dir)

    return {
        "deleted": True,
        "id": asset_id,
        "file_deleted": file_deleted,
        "original_filename": target.get("original_filename"),
    }


def get_vault_storage_summary(
    *,
    vault_root: Path | None = None,
    registry_dir: Path | None = None,
) -> dict[str, Any]:
    root = get_brand_vault_root(vault_root)
    assets = list_brand_assets(registry_dir=registry_dir)
    by_category: dict[str, int] = {k: 0 for k in ASSET_CATEGORIES}
    total_bytes = 0
    for a in assets:
        cat = str(a.get("category") or "")
        if cat in by_category:
            by_category[cat] += 1
        total_bytes += int(a.get("size_bytes") or 0)
    return {
        "vault_root": str(root),
        "using_e_drive": str(root).upper().startswith("E:\\"),
        "total_assets": len(assets),
        "total_size_mb": round(total_bytes / (1024 * 1024), 2),
        "counts_by_category": by_category,
        "categories": {
            k: {
                "label_tr": v["label_tr"],
                "extensions": sorted(v["extensions"]),
                "max_mb": v["max_bytes"] // (1024 * 1024),
            }
            for k, v in ASSET_CATEGORIES.items()
        },
    }


# ---------------------------------------------------------------------------
# CHANNEL STYLE DNA PROFILES
# ---------------------------------------------------------------------------


def _normalize_visual_mix(raw_mix: dict[str, Any] | None, fallback: dict[str, int]) -> dict[str, int]:
    if not isinstance(raw_mix, dict):
        return dict(fallback)
    keys = ("pct_2d", "pct_2_5d", "pct_3d", "pct_ai_video")
    vals: dict[str, int] = {}
    for k in keys:
        try:
            vals[k] = max(0, min(100, int(round(float(raw_mix.get(k, fallback.get(k, 0)))))))
        except (TypeError, ValueError):
            vals[k] = int(fallback.get(k, 0))
    total = sum(vals.values())
    if total == 0:
        return dict(fallback)
    if total != 100:
        scaled = {k: int(round(v * 100.0 / total)) for k, v in vals.items()}
        diff = 100 - sum(scaled.values())
        dominant = max(scaled, key=lambda k: scaled[k])
        scaled[dominant] = max(0, scaled[dominant] + diff)
        return scaled
    return vals


def _load_custom_dnas(registry_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    raw = _read_json(_dna_registry_path(registry_dir), {})
    return raw if isinstance(raw, dict) else {}


def list_channel_dnas(*, registry_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return the 3 ready-to-use Channel Style DNA presets merged with any per-channel custom profiles."""
    with _VAULT_LOCK:
        custom = _load_custom_dnas(registry_dir)

    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    for key, preset in DEFAULT_CHANNEL_DNA_PRESETS.items():
        merged = dict(preset)
        merged["visual_mix"] = dict(preset["visual_mix"])
        if key in custom and isinstance(custom[key], dict):
            ov = custom[key]
            merged.update(ov)
            merged["visual_mix"] = _normalize_visual_mix(ov.get("visual_mix"), preset["visual_mix"])
            merged["has_custom_override"] = True
        else:
            merged["has_custom_override"] = False
        merged["channel_key"] = key
        merged["is_preset"] = True
        result.append(merged)
        seen.add(key)

    for key, entry in sorted(custom.items()):
        if key in seen or not isinstance(entry, dict):
            continue
        item = dict(entry)
        item["channel_key"] = key
        item["is_preset"] = False
        item["has_custom_override"] = True
        item["visual_mix"] = _normalize_visual_mix(
            item.get("visual_mix"),
            DEFAULT_CHANNEL_DNA_PRESETS["bilim_3d"]["visual_mix"],
        )
        result.append(item)

    return result


def get_channel_dna(channel_key: str, *, registry_dir: Path | None = None) -> dict[str, Any]:
    """Return a single Channel Style DNA profile by key (preset, custom override, or custom channel)."""
    key = (channel_key or "").strip()
    if not key:
        key = "bilim_3d"
    for item in list_channel_dnas(registry_dir=registry_dir):
        if item["channel_key"] == key:
            return item

    # Return a safe default template bound to the requested channel_key without failing callers
    base = dict(DEFAULT_CHANNEL_DNA_PRESETS["bilim_3d"])
    base["visual_mix"] = dict(base["visual_mix"])
    base["channel_key"] = key
    base["name"] = f"Kanal Profili ({key})"
    base["is_preset"] = False
    base["has_custom_override"] = False
    base["fallback_from_preset"] = "bilim_3d"
    return base


def save_channel_dna(
    channel_key: str,
    payload: dict[str, Any],
    *,
    registry_dir: Path | None = None,
) -> dict[str, Any]:
    """Create or update a Channel Style DNA profile or preset override."""
    key = (channel_key or "").strip()
    if not _SAFE_KEY_RE.fullmatch(key):
        raise AssetVaultError("Geçersiz channel_key (2-64 karakter; yalnızca harf, rakam, '_' ve '-').")

    base = DEFAULT_CHANNEL_DNA_PRESETS.get(key) or DEFAULT_CHANNEL_DNA_PRESETS["bilim_3d"]
    existing = _load_custom_dnas(registry_dir).get(key) or {}
    merged = {**base, **existing}

    accent = str(payload.get("accent_hex") or merged.get("accent_hex") or "#38BDF8").strip()
    if not _HEX_COLOR_RE.fullmatch(accent):
        raise AssetVaultError("accent_hex geçerli bir 6 haneli HEX rengi olmalıdır (ör. #38BDF8).")

    secondary = str(payload.get("secondary_hex") or merged.get("secondary_hex") or "#F5B041").strip()
    if not _HEX_COLOR_RE.fullmatch(secondary):
        secondary = str(base.get("secondary_hex") or "#F5B041")

    visual_mix = _normalize_visual_mix(
        payload.get("visual_mix") if "visual_mix" in payload else merged.get("visual_mix"),
        base["visual_mix"],
    )

    def _opt_asset_id(field: str) -> str | None:
        raw = payload[field] if field in payload else merged.get(field)
        if raw is None or str(raw).strip() == "":
            return None
        val = str(raw).strip()
        if not _SAFE_ASSET_ID_RE.fullmatch(val):
            raise AssetVaultError(f"Geçersiz {field} biçimi.")
        return val

    saved: dict[str, Any] = {
        "channel_key": key,
        "name": str(payload.get("name") or merged.get("name") or key).strip()[:120],
        "description": str(payload.get("description") or merged.get("description") or "").strip()[:360],
        "visual_mix": visual_mix,
        "accent_hex": accent.upper(),
        "secondary_hex": secondary.upper(),
        "voice_engine": str(payload.get("voice_engine") or merged.get("voice_engine") or "voxcpm2").strip()[:48],
        "voice_id": str(payload.get("voice_id") or merged.get("voice_id") or "kaan_belgesel").strip()[:120],
        "voice_label": str(payload.get("voice_label") or merged.get("voice_label") or "").strip()[:120],
        "subtitle_style": str(payload.get("subtitle_style") or merged.get("subtitle_style") or "cinema_warm_highlight").strip()[:64],
        "format_default": str(payload.get("format_default") or merged.get("format_default") or "mit_vs_gercek").strip()[:64],
        "logo_asset_id": _opt_asset_id("logo_asset_id"),
        "music_asset_id": _opt_asset_id("music_asset_id"),
        "intro_asset_id": _opt_asset_id("intro_asset_id"),
        "outro_asset_id": _opt_asset_id("outro_asset_id"),
        "mascot_enabled": bool(payload.get("mascot_enabled", merged.get("mascot_enabled", False))),
        "source_badge_enabled": bool(payload.get("source_badge_enabled", merged.get("source_badge_enabled", True))),
        "is_preset": key in DEFAULT_CHANNEL_DNA_PRESETS,
        "has_custom_override": True,
        "updated_at": _utcnow_iso(),
    }

    with _VAULT_LOCK:
        custom = _load_custom_dnas(registry_dir)
        custom[key] = saved
        _write_json_atomic(_dna_registry_path(registry_dir), custom)

    return saved


def delete_channel_dna(channel_key: str, *, registry_dir: Path | None = None) -> dict[str, Any]:
    """Remove a custom Channel Style DNA profile (or reset a preset override back to factory defaults)."""
    key = (channel_key or "").strip()
    if not _SAFE_KEY_RE.fullmatch(key):
        raise AssetVaultError("Geçersiz channel_key.")
    with _VAULT_LOCK:
        custom = _load_custom_dnas(registry_dir)
        existed = key in custom
        if existed:
            del custom[key]
            _write_json_atomic(_dna_registry_path(registry_dir), custom)
    return {
        "deleted": existed,
        "channel_key": key,
        "reset_to_preset": key in DEFAULT_CHANNEL_DNA_PRESETS,
    }
