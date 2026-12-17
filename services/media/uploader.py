"""Manual Video Upload Service (Creator Studio 3.0).

Allows users to drag-and-drop or import local MP4 / MOV / MKV / WebM videos directly into
Creator Studio 3.0, inspect real FFprobe video/audio metadata, detect SHA-256 duplicates,
optionally transcode to safe 1080x1920 30fps H.264/AAC faststart, auto-generate 3 covers,
banners, platform metadata & verified ZIP publish bundle, and optionally schedule publication.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from services.media.cover_studio import generate_cover_banner_and_bundle
from vf_core.config import Settings, get_settings
from vf_core.models import PublishBundle
from vf_core.security import sha256_file
from vf_core.state_machine import record_audit

ALLOWED_VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")
MAX_UPLOAD_BYTES = 500 * 1024 * 1024  # 500 MB


class ManualUploadError(RuntimeError):
    pass


def _probe_uploaded_video(video_path: Path, ffprobe_bin: Path, ffmpeg_bin: Path | None = None) -> dict[str, Any]:
    cmd = [
        str(ffprobe_bin),
        "-v", "error",
        "-show_entries", "format=duration,size,bit_rate,format_name:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels",
        "-of", "json",
        str(video_path),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise ManualUploadError(f"Video dosyası doğrulanamadı (bozuk veya desteklenmeyen biçim): {p.stderr[-250:]}")
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as exc:
        raise ManualUploadError("FFprobe geçerli konteyner meta verisi döndürmedi.") from exc
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v_stream is None:
        raise ManualUploadError("Yüklenen dosyada geçerli bir video akışı bulunamadı.")
    w = int(v_stream.get("width") or 0)
    h = int(v_stream.get("height") or 0)
    if w < 64 or h < 64:
        raise ManualUploadError(f"Geçersiz video çözünürlüğü ({w}x{h}).")
    dur = round(float(data.get("format", {}).get("duration") or 0.0), 2)
    if dur < 1.0:
        raise ManualUploadError(f"Video süresi çok kısa ({dur} sn). En az 1 saniye olmalıdır.")

    def _parse_fps(raw: str | None) -> float:
        try:
            num, den = str(raw or "30/1").split("/")
            return round(float(num) / max(1.0, float(den)), 2)
        except Exception:
            return 30.0

    r_fps = _parse_fps(v_stream.get("r_frame_rate"))
    avg_fps = _parse_fps(v_stream.get("avg_frame_rate"))
    is_vfr = abs(r_fps - avg_fps) > 1.5 and avg_fps > 0.0

    # Detect silent audio track when audio stream exists
    audio_silent = False
    if a_stream is not None and ffmpeg_bin and ffmpeg_bin.is_file():
        vd = subprocess.run(
            [str(ffmpeg_bin), "-hide_banner", "-i", str(video_path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        m_mean = re.search(r"mean_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB", vd.stderr)
        if m_mean and float(m_mean.group(1)) <= -60.0:
            audio_silent = True

    return {
        "duration_sec": dur,
        "size_bytes": int(data.get("format", {}).get("size") or video_path.stat().st_size),
        "width": w,
        "height": h,
        "fps": avg_fps or r_fps,
        "r_frame_rate": r_fps,
        "avg_frame_rate": avg_fps,
        "is_vfr": is_vfr,
        "video_codec": str(v_stream.get("codec_name") or "unknown"),
        "has_audio": a_stream is not None,
        "audio_silent": audio_silent,
        "audio_codec": str(a_stream.get("codec_name") or "none") if a_stream else None,
        "is_vertical_9_16": h > w,
    }


def _safe_transcode_vertical_mp4(src: Path, dst: Path, ffmpeg_bin: Path) -> Path:
    cmd = [
        str(ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src),
        "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=#0A0B0F,fps=30,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        str(dst),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode != 0 or not dst.is_file():
        raise ManualUploadError(f"Video dönüştürme başarısız: {p.stderr[-300:]}")
    return dst


def import_manual_video(
    db: Session,
    *,
    source_file_path: Path,
    original_filename: str,
    title: str,
    subtitle: str = "Manuel yüklenen video içeriği",
    content_type: str = "MANUAL_UPLOAD",
    transcode_vertical: bool = False,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Validate, ingest, preserve original untouched, optionally CFR-transcode, and build cover/banner/ZIP bundle."""
    cfg = settings or get_settings()
    ext = Path(original_filename).suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTS:
        raise ManualUploadError(f"Desteklenmeyen video uzantısı '{ext}'. İzin verilenler: {', '.join(ALLOWED_VIDEO_EXTS)}")
    if not source_file_path.is_file():
        raise ManualUploadError("Kaynak video dosyası bulunamadı.")
    size_bytes = source_file_path.stat().st_size
    if size_bytes <= 0 or size_bytes > max_upload_bytes:
        raise ManualUploadError(f"Video boyutu izin verilen sınırı ({max_upload_bytes} bayt) aşıyor veya boş.")

    probe = _probe_uploaded_video(source_file_path, cfg.resolved_ffprobe_bin, cfg.resolved_ffmpeg_bin)
    raw_sha = sha256_file(source_file_path)

    existing_dup = db.execute(
        select(PublishBundle).where(PublishBundle.video_sha256 == raw_sha)
    ).scalars().first()
    warnings: list[str] = []
    if existing_dup is not None:
        warnings.append(f"Aynı SHA-256 imzasına sahip video kütüphanede zaten var ('{existing_dup.title}').")
    if not probe["is_vertical_9_16"] and not transcode_vertical:
        warnings.append(f"Video dikey değil ({probe['width']}x{probe['height']}). Shorts/Reels için dikey dönüştürme önerilir.")
    if not probe["has_audio"]:
        warnings.append("Yüklenen videoda ses akışı algılanmadı (sessiz video).")
    elif probe.get("audio_silent"):
        warnings.append("Yüklenen videonun ses kanalı tamamen sessiz (mean_volume <= -60 dB).")
    if probe.get("is_vfr"):
        warnings.append(f"Değişken kare hızı (VFR) algılandı (r={probe['r_frame_rate']}, avg={probe['avg_frame_rate']}); sabit 30fps CFR önerilir.")

    upload_id = f"upl_{uuid.uuid4().hex[:10]}"
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", title.strip())[:48] or upload_id
    dest_dir = cfg.app_root / "media" / "uploads" / f"{upload_id}_{slug}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stored_raw = dest_dir / f"source{ext}"
    shutil.copy2(source_file_path, stored_raw)

    final_video = stored_raw
    if transcode_vertical or ext != ".mp4":
        final_video = _safe_transcode_vertical_mp4(stored_raw, dest_dir / "master_1080x1920.mp4", cfg.resolved_ffmpeg_bin)
        probe = _probe_uploaded_video(final_video, cfg.resolved_ffprobe_bin, cfg.resolved_ffmpeg_bin)

    bundle = generate_cover_banner_and_bundle(
        db,
        video_path=final_video,
        out_dir=dest_dir / "bundle",
        title=title.strip() or Path(original_filename).stem,
        subtitle=subtitle.strip() or "Manuel yüklenen içerik",
        content_type=content_type,
        source_entity_id=upload_id,
        badge_text="MANUEL YÜKLEME",
        qc_summary={"manual_upload_probe": probe, "warnings": warnings, "uploaded_at_utc": datetime.now(timezone.utc).isoformat()},
        sources_list=[{"type": "manual_user_upload", "filename": original_filename, "sha256": raw_sha}],
        voice_engine="user_original_audio",
        actor=actor,
        settings=cfg,
    )

    record_audit(
        db,
        action="media.manual_upload",
        entity_type="publish_bundle",
        entity_id=bundle["id"],
        actor=actor,
        detail={"filename": original_filename, "sha256": raw_sha[:16], "duration_sec": probe["duration_sec"]},
    )
    db.commit()
    return {
        "upload_id": upload_id,
        "preserved_source_path": str(stored_raw),
        "preserved_source_sha256": raw_sha,
        "probe": probe,
        "duplicate_detected": existing_dup is not None,
        "warnings": warnings,
        "bundle": bundle,
    }
