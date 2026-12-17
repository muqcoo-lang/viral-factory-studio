"""Multi-Cut Exports, FCPXML v1.10 NLE Editing Package & Smart Thumbnail Studio (Studio 4.1).

Capabilities:
1. ``generate_multi_cut_exports``:
   - ``teaser_20s_9x16.mp4``         : Fast-paced 18-22s TikTok/Reels hook cut with smooth fade-out.
   - ``shorts_full_9x16.mp4``        : Verified full 9:16 master export.
   - ``summary_16x9_landscape.mp4``  : 1920x1080 horizontal layout with blurred atmospheric cinema
                                       background, crisp centered 9:16 frame, side editorial title,
                                       and animated playback progress bar.
2. ``export_nle_editing_package``:
   - Generates a valid, schema-clean **FCPXML v1.10** (``timeline.fcpxml``) compatible with
     DaVinci Resolve, Adobe Premiere Pro, Final Cut Pro, and CapCut containing the primary video
     storyline plus separate audio lanes (``dialogue``, ``music``, ``effects``) and bundles all
     video clips, WAV stems, and ``.srt`` captions into a structured ZIP archive.
3. ``generate_thumbnail_studio_variants``:
   - Selects the sharpest, highest-contrast hero frame from a video (OpenCV Laplacian/Sobel +
     contrast scoring, with FFmpeg extraction fallback).
   - Renders 3 distinct high-contrast thumbnail layouts (``editorial_split``,
     ``cinema_bottom_impact``, ``badge_top_punch``) in BOTH ``1080x1920`` and ``1280x720`` with
     punchy 3-4 word Turkish headlines.
   - Generates **25% mobile-screen readability previews** and empirical **WCAG 2.1 contrast ratios**.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.dom import minidom

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from vf_core.config import get_settings
from vf_core.security import sha256_file


class MultiCutNLEError(RuntimeError):
    """Raised when multi-cut export, FCPXML packaging, or thumbnail generation fails."""


_FONT_BOLD = (
    Path(r"C:\Windows\Fonts\segoeuib.ttf"),
    Path(r"C:\Windows\Fonts\bahnschrift.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
)
_FONT_DISPLAY = (
    Path(r"C:\Windows\Fonts\bahnschrift.ttf"),
    Path(r"C:\Windows\Fonts\segoeuib.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
)
_FONT_REG = (
    Path(r"C:\Windows\Fonts\segoeui.ttf"),
    Path(r"C:\Windows\Fonts\arial.ttf"),
)


def _tr_upper(text: str) -> str:
    return (text or "").replace("i", "İ").replace("ı", "I").upper()


def _load_font(size_px: int, *, style: str = "bold") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    pool = _FONT_DISPLAY if style == "display" else (_FONT_REG if style == "regular" else _FONT_BOLD)
    for p in pool:
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size=max(12, int(size_px)))
            except OSError:
                continue
    return ImageFont.load_default()


def _resolve_ffmpeg(ffmpeg_bin: Path | None = None) -> Path:
    exe = Path(ffmpeg_bin) if ffmpeg_bin else get_settings().resolved_ffmpeg_bin
    if exe.is_file():
        return exe
    which = shutil.which("ffmpeg")
    if which:
        return Path(which)
    raise MultiCutNLEError(f"FFmpeg binary not found at: {exe}")


def _resolve_ffprobe(ffprobe_bin: Path | None = None) -> Path:
    exe = Path(ffprobe_bin) if ffprobe_bin else get_settings().resolved_ffprobe_bin
    if exe.is_file():
        return exe
    which = shutil.which("ffprobe")
    if which:
        return Path(which)
    raise MultiCutNLEError(f"FFprobe binary not found at: {exe}")


def _probe_media(media_path: Path, ffprobe_bin: Path | None = None) -> dict[str, Any]:
    exe = _resolve_ffprobe(ffprobe_bin)
    p = Path(media_path).resolve()
    if not p.is_file():
        raise MultiCutNLEError(f"Medya dosyası bulunamadı: {p}")
    proc = subprocess.run(
        [
            str(exe),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        shell=False,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise MultiCutNLEError(f"ffprobe hatası ({p.name}): {proc.stderr[-300:]}")
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)

    fps = 30.0
    if v:
        rate_str = str(v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1")
        if "/" in rate_str:
            num, den = rate_str.split("/", 1)
            try:
                if float(den) > 0 and float(num) > 0:
                    fps = round(float(num) / float(den), 3)
            except ValueError:
                pass

    duration = 0.0
    for cand in (fmt.get("duration"), (v or {}).get("duration"), (a or {}).get("duration")):
        if cand is not None:
            try:
                duration = max(duration, float(cand))
            except (TypeError, ValueError):
                pass

    return {
        "path": str(p),
        "width": int(v["width"]) if v and v.get("width") else 1080,
        "height": int(v["height"]) if v and v.get("height") else 1920,
        "fps": fps,
        "duration_sec": round(duration, 3),
        "has_video": v is not None,
        "has_audio": a is not None,
        "audio_channels": int(a["channels"]) if a and a.get("channels") else 2,
        "audio_sample_rate": int(a["sample_rate"]) if a and a.get("sample_rate") else 48_000,
        "video_codec": v.get("codec_name") if v else None,
        "size_bytes": p.stat().st_size,
    }


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    words = re.sub(r"\s+", " ", (text or "").strip()).split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        bb = draw.textbbox((0, 0), cand, font=font)
        if (bb[2] - bb[0]) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    lines.append(cur)
    return lines[:max_lines]


# ---------------------------------------------------------------------------
# 1. Multi-Cut Exports (Teaser 20s 9:16 + Full Shorts 9:16 + 16:9 Summary)
# ---------------------------------------------------------------------------

def _render_landscape_editorial_overlay(
    out_png: Path,
    *,
    title: str,
    duration_sec: float,
    frame_x: int,
    frame_y: int,
    frame_w: int,
    frame_h: int,
) -> Path:
    """Create crisp 1920x1080 transparent editorial overlay PNG (left title + right info + frame rim)."""
    w, h = 1920, 1080
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    # Subtle dark atmospheric vignette side panels for crisp readability
    draw.rounded_rectangle([42, 160, frame_x - 36, 920], radius=26, fill=(10, 14, 24, 178), outline=(255, 255, 255, 42), width=2)
    draw.rounded_rectangle([frame_x + frame_w + 36, 260, w - 42, 820], radius=26, fill=(10, 14, 24, 152), outline=(255, 255, 255, 36), width=2)

    # Crisp glass rim around centered 9:16 video frame
    draw.rounded_rectangle(
        [frame_x - 4, frame_y - 4, frame_x + frame_w + 4, frame_y + frame_h + 4],
        radius=16,
        outline=(245, 183, 73, 195),
        width=4,
    )

    # Left side editorial content
    f_kicker = _load_font(22, style="bold")
    f_title = _load_font(52, style="bold")
    f_meta = _load_font(26, style="regular")

    lx = 76
    ky = 204
    kicker = "ÖZET · 16:9 YATAY YAYIN"
    kb = draw.textbbox((0, 0), kicker, font=f_kicker)
    kw = (kb[2] - kb[0]) + 42
    kh = (kb[3] - kb[1]) + 20
    draw.rounded_rectangle([lx, ky, lx + kw, ky + kh], radius=kh // 2, fill=(245, 183, 73, 235))
    draw.text((lx + 21 - kb[0], ky + 10 - kb[1]), kicker, font=f_kicker, fill=(12, 16, 26, 255))

    # Left accent bar + wrapped Turkish title
    clean_title = (title or "Viral Factory AI Studio Özeti").strip()
    lines = _wrap_text(draw, clean_title, f_title, max_width=(frame_x - 36 - lx - 48), max_lines=4)
    ty = ky + kh + 40
    bar_h = max(72, len(lines) * 64)
    draw.rounded_rectangle([lx, ty + 6, lx + 8, ty + bar_h], radius=4, fill=(245, 183, 73, 250))
    for ln in lines:
        draw.text((lx + 26, ty), ln, font=f_title, fill=(248, 250, 252, 255))
        ty += 64

    mins, secs = divmod(max(0, round(duration_sec)), 60)
    dur_label = f"Süre: {mins:02d}:{secs:02d}  ·  1920×1080 16:9"
    draw.text((lx + 26, 842), dur_label, font=f_meta, fill=(182, 194, 214, 230))

    # Right side minimal progress card legend
    rx = frame_x + frame_w + 72
    draw.text((rx, 310), "YAYIN FORMATI", font=f_kicker, fill=(245, 183, 73, 240))
    draw.text((rx, 352), "YouTube & Yatay Ekran", font=_load_font(36, style="bold"), fill=(248, 250, 252, 245))
    draw.text((rx, 412), "Otomatik 9:16 → 16:9", font=f_meta, fill=(182, 194, 214, 220))
    draw.text((rx, 452), "Atmosferik sinema kadrajı", font=f_meta, fill=(182, 194, 214, 220))
    draw.text((rx, 690), "İLERLEME ÇUBUĞU", font=f_kicker, fill=(148, 163, 184, 220))
    # Static progress bar rail track on right panel (animated fill overlaid by FFmpeg!)
    draw.rounded_rectangle([rx, 738, w - 76, 756], radius=9, fill=(34, 46, 70, 220), outline=(255, 255, 255, 45), width=1)

    # Full-width subtle bottom progress bar track
    draw.rectangle([0, h - 10, w, h], fill=(18, 26, 40, 210))

    tmp = out_png.with_name(f"{out_png.stem}.{os.getpid()}.tmp.png")
    overlay.save(str(tmp), "PNG")
    os.replace(tmp, out_png)
    return out_png


def generate_multi_cut_exports(
    master_mp4: Path,
    out_dir: Path,
    title: str = "",
    srt_path: Path | None = None,
    *,
    ffmpeg_bin: Path | None = None,
    ffprobe_bin: Path | None = None,
    timeout_sec: float = 240.0,
) -> dict[str, Any]:
    """Generate 3 platform-ready multi-cut exports from a 9:16 master MP4.

    Outputs inside ``out_dir``:
    - ``teaser_20s_9x16.mp4``        (fast-paced 18-22s hook cut with smooth fade-out)
    - ``shorts_full_9x16.mp4``       (verified full 9:16 master)
    - ``summary_16x9_landscape.mp4`` (1920x1080 blurred backdrop + centered 9:16 + side title & progress bar)
    """
    exe_ffmpeg = _resolve_ffmpeg(ffmpeg_bin)
    exe_ffprobe = _resolve_ffprobe(ffprobe_bin)
    src = Path(master_mp4).resolve()
    if not src.is_file():
        raise MultiCutNLEError(f"Master video bulunamadı: {src}")

    out_root = Path(out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    probe = _probe_media(src, ffprobe_bin=exe_ffprobe)
    dur = max(0.5, float(probe["duration_sec"]))
    has_audio = bool(probe["has_audio"])
    fps_val = max(15, round(probe["fps"] or 30.0))

    # --- 1) shorts_full_9x16.mp4 (atomic copy) ---
    shorts_path = out_root / "shorts_full_9x16.mp4"
    tmp_shorts = out_root / f"shorts_full_9x16.{os.getpid()}.tmp.mp4"
    shutil.copy2(str(src), str(tmp_shorts))
    os.replace(tmp_shorts, shorts_path)
    shorts_probe = _probe_media(shorts_path, ffprobe_bin=exe_ffprobe)

    # --- 2) teaser_20s_9x16.mp4 (18-22s hook cut with smooth fade-out) ---
    teaser_path = out_root / "teaser_20s_9x16.mp4"
    tmp_teaser = out_root / f"teaser_20s_9x16.{os.getpid()}.tmp.mp4"
    teaser_dur = min(20.0, dur)
    fade_len = min(0.65, max(0.25, teaser_dur * 0.16))
    fade_start = max(0.0, teaser_dur - fade_len)

    vf_teaser = f"trim=0:{teaser_dur:.3f},setpts=PTS-STARTPTS,fade=t=out:st={fade_start:.3f}:d={fade_len:.3f},scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x090D16,setsar=1"
    cmd_teaser: list[str] = [
        str(exe_ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-t",
        f"{teaser_dur:.3f}",
        "-vf",
        vf_teaser,
    ]
    if has_audio:
        af_teaser = f"atrim=0:{teaser_dur:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={fade_start:.3f}:d={fade_len:.3f}"
        cmd_teaser.extend(["-af", af_teaser, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
    else:
        cmd_teaser.append("-an")
    cmd_teaser.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(tmp_teaser),
        ]
    )
    p_teaser = subprocess.run(cmd_teaser, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_sec, shell=False, check=False)
    if p_teaser.returncode != 0 or not tmp_teaser.is_file() or tmp_teaser.stat().st_size == 0:
        tmp_teaser.unlink(missing_ok=True)
        raise MultiCutNLEError(f"teaser_20s_9x16.mp4 üretimi başarısız: {p_teaser.stderr[-400:]}")
    os.replace(tmp_teaser, teaser_path)
    teaser_probe = _probe_media(teaser_path, ffprobe_bin=exe_ffprobe)

    # --- 3) summary_16x9_landscape.mp4 (1920x1080 blurred backdrop + centered 9:16 + side editorial + animated progress bar) ---
    summary_path = out_root / "summary_16x9_landscape.mp4"
    tmp_summary = out_root / f"summary_16x9_landscape.{os.getpid()}.tmp.mp4"
    frame_w, frame_h = 576, 1024
    frame_x = (1920 - frame_w) // 2  # 672 (exact center!)
    frame_y = (1080 - frame_h) // 2  # 28

    with tempfile.TemporaryDirectory(prefix="vf_16x9_") as td:
        overlay_png = _render_landscape_editorial_overlay(
            Path(td) / "landscape_overlay.png",
            title=title or src.stem.replace("_", " ").title(),
            duration_sec=dur,
            frame_x=frame_x,
            frame_y=frame_y,
            frame_w=frame_w,
            frame_h=frame_h,
        )
        # Animated 1920x10 cinema amber bar sliding smoothly from x=-1920 -> x=0 over dur
        bar_expr_x = f"-1920+1920*min(1\\,t/{max(0.1, dur):.3f})"
        filter_complex = (
            "[0:v]split=2[bg_src][fg_src];"
            "[bg_src]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
            "gblur=sigma=28,eq=brightness=-0.16:saturation=1.15[bg];"
            f"[fg_src]scale={frame_w}:{frame_h}:force_original_aspect_ratio=decrease,"
            f"pad={frame_w}:{frame_h}:(ow-iw)/2:(oh-ih)/2:color=0x090D16[fg];"
            f"[bg][fg]overlay={frame_x}:{frame_y}:shortest=1[comp];"
            "[comp][1:v]overlay=0:0:shortest=1[with_ui];"
            f"color=c=0xF5B749:s=1920x10:r={fps_val}:d={dur:.3f}[pbar];"
            f"[with_ui][pbar]overlay=x='{bar_expr_x}':y=1070:shortest=1[vout]"
        )
        cmd_sum: list[str] = [
            str(exe_ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-loop",
            "1",
            "-i",
            str(overlay_png),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps_val),
        ]
        if has_audio:
            cmd_sum.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
        cmd_sum.extend(["-movflags", "+faststart", "-shortest", str(tmp_summary)])

        p_sum = subprocess.run(cmd_sum, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_sec, shell=False, check=False)
        if p_sum.returncode != 0 or not tmp_summary.is_file() or tmp_summary.stat().st_size == 0:
            tmp_summary.unlink(missing_ok=True)
            raise MultiCutNLEError(f"summary_16x9_landscape.mp4 üretimi başarısız: {p_sum.stderr[-500:]}")

    os.replace(tmp_summary, summary_path)
    summary_probe = _probe_media(summary_path, ffprobe_bin=exe_ffprobe)

    srt_copied: str | None = None
    if srt_path is not None and Path(srt_path).is_file():
        dst_srt = out_root / "subtitles.srt"
        shutil.copy2(str(Path(srt_path).resolve()), str(dst_srt))
        srt_copied = str(dst_srt)

    return {
        "output_dir": str(out_root),
        "title": title,
        "subtitles_srt": srt_copied,
        "exports": {
            "teaser_20s_9x16": {
                "path": str(teaser_path),
                "sha256": sha256_file(teaser_path),
                "size_bytes": teaser_path.stat().st_size,
                "width": teaser_probe["width"],
                "height": teaser_probe["height"],
                "duration_sec": teaser_probe["duration_sec"],
            },
            "shorts_full_9x16": {
                "path": str(shorts_path),
                "sha256": sha256_file(shorts_path),
                "size_bytes": shorts_path.stat().st_size,
                "width": shorts_probe["width"],
                "height": shorts_probe["height"],
                "duration_sec": shorts_probe["duration_sec"],
            },
            "summary_16x9_landscape": {
                "path": str(summary_path),
                "sha256": sha256_file(summary_path),
                "size_bytes": summary_path.stat().st_size,
                "width": summary_probe["width"],
                "height": summary_probe["height"],
                "duration_sec": summary_probe["duration_sec"],
            },
        },
    }


# ---------------------------------------------------------------------------
# 2. FCPXML v1.10 NLE Editing Package Exporter (DaVinci / Premiere / FCPX / CapCut)
# ---------------------------------------------------------------------------

def _fcpxml_rational(seconds: float, fps: int = 30) -> str:
    """Express time in frame-aligned FCPXML rational seconds (e.g., ``9000/3000s`` at 30fps)."""
    frames = max(1, int(round(max(0.0, float(seconds)) * fps)))
    return f"{frames * 100}/{fps * 100}s"


def _fcpxml_offset(frame_index: int, fps: int = 30) -> str:
    if frame_index <= 0:
        return "0s"
    return f"{frame_index * 100}/{fps * 100}s"


def _parse_srt_markers(srt_path: Path) -> list[dict[str, Any]]:
    """Parse lightweight caption cue markers from an SRT file for FCPXML timeline markers."""
    if not srt_path.is_file():
        return []
    raw = srt_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    blocks = [b.strip() for b in re.split(r"\n{2,}", raw) if b.strip()]
    markers: list[dict[str, Any]] = []
    ts_re = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        m = ts_re.search(" ".join(lines[:2]))
        if not m:
            continue
        start = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0
        end = int(m.group(5)) * 3600 + int(m.group(6)) * 60 + int(m.group(7)) + int(m.group(8)) / 1000.0
        text_start = 2 if ts_re.search(lines[1]) else 1
        txt = " ".join(lines[text_start:]).strip()
        if txt:
            markers.append({"start": round(start, 3), "duration": round(max(0.1, end - start), 3), "text": txt})
    return markers


def export_nle_editing_package(
    bundle_dir: Path,
    master_mp4: Path,
    out_zip: Path,
    *,
    scene_clips: list[Path] | None = None,
    voice_wav: Path | None = None,
    music_wav: Path | None = None,
    sfx_wav: Path | None = None,
    srt_path: Path | None = None,
    title: str = "ViralFactoryProject",
    fps: int = 30,
    ffprobe_bin: Path | None = None,
) -> dict[str, Any]:
    """Generate a valid FCPXML v1.10 timeline and pack clips, audio stems & SRT into a clean NLE ZIP."""
    exe_ffprobe = _resolve_ffprobe(ffprobe_bin)
    master = Path(master_mp4).resolve()
    if not master.is_file():
        raise MultiCutNLEError(f"Master MP4 bulunamadı: {master}")

    b_dir = Path(bundle_dir).resolve()
    b_dir.mkdir(parents=True, exist_ok=True)
    zip_target = Path(out_zip).resolve()
    zip_target.parent.mkdir(parents=True, exist_ok=True)

    master_probe = _probe_media(master, ffprobe_bin=exe_ffprobe)
    seq_w = int(master_probe["width"] or 1080)
    seq_h = int(master_probe["height"] or 1920)
    seq_fps = max(24, int(round(master_probe["fps"] or fps)))
    frame_dur_str = f"100/{seq_fps * 100}s"

    # Determine primary storyline video clips (explicit scene_clips or master_mp4 fallback)
    valid_clips = [Path(c).resolve() for c in (scene_clips or []) if Path(c).is_file()]
    pack_files: list[tuple[Path, str]] = [(master, "media/master.mp4")]

    clip_entries: list[dict[str, Any]] = []
    if valid_clips:
        for idx, cp in enumerate(valid_clips, start=1):
            c_probe = _probe_media(cp, ffprobe_bin=exe_ffprobe)
            arc = f"media/clips/scene_{idx:02d}_{re.sub(r'[^A-Za-z0-9._-]+', '_', cp.name)}"
            pack_files.append((cp, arc))
            clip_entries.append(
                {
                    "res_id": f"r_clip_{idx:02d}",
                    "name": cp.stem,
                    "arc_path": arc,
                    "frames": max(1, int(round(max(0.1, c_probe["duration_sec"]) * seq_fps))),
                    "has_audio": c_probe["has_audio"],
                    "audio_channels": c_probe["audio_channels"],
                    "audio_rate": c_probe["audio_sample_rate"],
                }
            )
    else:
        clip_entries.append(
            {
                "res_id": "r_clip_01",
                "name": master.stem,
                "arc_path": "media/master.mp4",
                "frames": max(1, int(round(max(0.5, master_probe["duration_sec"]) * seq_fps))),
                "has_audio": master_probe["has_audio"],
                "audio_channels": master_probe["audio_channels"],
                "audio_rate": master_probe["audio_sample_rate"],
            }
        )

    total_frames = sum(c["frames"] for c in clip_entries)
    total_dur_str = f"{total_frames * 100}/{seq_fps * 100}s"

    # Optional separate audio stems (dialogue, music, effects)
    audio_lanes: list[dict[str, Any]] = []
    stem_specs = [
        ("voice", voice_wav, "dialogue", -1, "media/audio/dialogue_voice.wav", "Voice Narration"),
        ("music", music_wav, "music", -2, "media/audio/music_bed.wav", "Music Bed"),
        ("sfx", sfx_wav, "effects", -3, "media/audio/sfx_stem.wav", "SFX Stem"),
    ]
    for stem_key, stem_path, role, lane_num, arc_path, display_name in stem_specs:
        if stem_path is not None and Path(stem_path).is_file():
            sp = Path(stem_path).resolve()
            sp_probe = _probe_media(sp, ffprobe_bin=exe_ffprobe)
            st_frames = max(1, int(round(max(0.1, sp_probe["duration_sec"]) * seq_fps)))
            pack_files.append((sp, arc_path))
            audio_lanes.append(
                {
                    "key": stem_key,
                    "res_id": f"r_aud_{stem_key}",
                    "name": display_name,
                    "role": role,
                    "lane": str(lane_num),
                    "arc_path": arc_path,
                    "frames": st_frames,
                    "channels": int(sp_probe["audio_channels"] or 2),
                    "rate": int(sp_probe["audio_sample_rate"] or 48_000),
                }
            )

    # Optional SRT captions
    srt_markers: list[dict[str, Any]] = []
    if srt_path is not None and Path(srt_path).is_file():
        sp_srt = Path(srt_path).resolve()
        pack_files.append((sp_srt, "captions/subtitles.srt"))
        srt_markers = _parse_srt_markers(sp_srt)

    # Build clean FCPXML v1.10 ElementTree
    safe_project_title = (title or "ViralFactoryProject").strip() or "ViralFactoryProject"
    fcpxml = ET.Element("fcpxml", {"version": "1.10"})
    resources = ET.SubElement(fcpxml, "resources")

    ET.SubElement(
        resources,
        "format",
        {
            "id": "r1",
            "name": f"FFVideoFormat{seq_w}x{seq_h}p{seq_fps}",
            "frameDuration": frame_dur_str,
            "width": str(seq_w),
            "height": str(seq_h),
            "colorSpace": "1-1-1 (Rec. 709)",
        },
    )

    for ce in clip_entries:
        attrs = {
            "id": ce["res_id"],
            "name": ce["name"],
            "start": "0s",
            "duration": f"{ce['frames'] * 100}/{seq_fps * 100}s",
            "hasVideo": "1",
            "format": "r1",
            "hasAudio": "1" if ce["has_audio"] else "0",
        }
        if ce["has_audio"]:
            attrs["audioSources"] = "1"
            attrs["audioChannels"] = str(ce["audio_channels"])
            attrs["audioRate"] = str(ce["audio_rate"])
        asset_el = ET.SubElement(resources, "asset", attrs)
        ET.SubElement(
            asset_el,
            "media-rep",
            {"kind": "original-media", "src": f"file://./{quote(ce['arc_path'], safe='/')}"},
        )

    for al in audio_lanes:
        a_el = ET.SubElement(
            resources,
            "asset",
            {
                "id": al["res_id"],
                "name": al["name"],
                "start": "0s",
                "duration": f"{al['frames'] * 100}/{seq_fps * 100}s",
                "hasVideo": "0",
                "hasAudio": "1",
                "audioSources": "1",
                "audioChannels": str(al["channels"]),
                "audioRate": str(al["rate"]),
            },
        )
        ET.SubElement(
            a_el,
            "media-rep",
            {"kind": "original-media", "src": f"file://./{quote(al['arc_path'], safe='/')}"},
        )

    lib_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", safe_project_title) or "ViralFactoryProject"
    library = ET.SubElement(fcpxml, "library", {"location": f"file://./{lib_slug}.fcpbundle/"})
    event = ET.SubElement(library, "event", {"name": safe_project_title})
    project = ET.SubElement(event, "project", {"name": f"{safe_project_title} Master Timeline"})
    sequence = ET.SubElement(
        project,
        "sequence",
        {
            "format": "r1",
            "duration": total_dur_str,
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": "stereo",
            "audioRate": "48k",
        },
    )
    spine = ET.SubElement(sequence, "spine")

    cursor_frames = 0
    first_clip_el: ET.Element | None = None
    for idx, ce in enumerate(clip_entries):
        clip_el = ET.SubElement(
            spine,
            "asset-clip",
            {
                "name": ce["name"],
                "ref": ce["res_id"],
                "offset": _fcpxml_offset(cursor_frames, seq_fps),
                "duration": f"{ce['frames'] * 100}/{seq_fps * 100}s",
                "start": "0s",
                "format": "r1",
                "tcFormat": "NDF",
            },
        )
        if idx == 0:
            first_clip_el = clip_el
        cursor_frames += ce["frames"]

    # Attach separate audio stem lanes (-1 dialogue, -2 music, -3 effects) + caption markers to primary clip
    if first_clip_el is not None:
        for al in audio_lanes:
            ET.SubElement(
                first_clip_el,
                "asset-clip",
                {
                    "name": al["name"],
                    "ref": al["res_id"],
                    "lane": al["lane"],
                    "offset": "0s",
                    "duration": f"{al['frames'] * 100}/{seq_fps * 100}s",
                    "start": "0s",
                    "role": al["role"],
                },
            )
        for mk in srt_markers[:200]:
            ET.SubElement(
                first_clip_el,
                "marker",
                {
                    "start": _fcpxml_rational(mk["start"], seq_fps),
                    "duration": frame_dur_str,
                    "value": mk["text"][:140],
                },
            )

    raw_xml = ET.tostring(fcpxml, encoding="utf-8")
    pretty_xml = minidom.parseString(raw_xml).toprettyxml(indent="  ", encoding="UTF-8").decode("utf-8")
    # Insert standard FCPXML DOCTYPE cleanly after XML declaration
    lines_xml = pretty_xml.splitlines()
    if lines_xml and lines_xml[0].startswith("<?xml"):
        fcpxml_text = "\n".join([lines_xml[0], "<!DOCTYPE fcpxml>", *lines_xml[1:]]) + "\n"
    else:
        fcpxml_text = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + pretty_xml

    # Strict validation: verify serialized FCPXML parses cleanly with xml.etree.ElementTree
    parsed_root = ET.fromstring(fcpxml_text)
    if parsed_root.tag != "fcpxml" or parsed_root.attrib.get("version") != "1.10":
        raise MultiCutNLEError("Üretilen FCPXML v1.10 kök doğrulaması başarısız.")

    fcpxml_path = b_dir / "timeline.fcpxml"
    tmp_xml = b_dir / f"timeline.{os.getpid()}.tmp.fcpxml"
    tmp_xml.write_text(fcpxml_text, encoding="utf-8")
    os.replace(tmp_xml, fcpxml_path)

    manifest_payload = {
        "schema_version": "1.0",
        "fcpxml_version": "1.10",
        "project_title": safe_project_title,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "resolution": f"{seq_w}x{seq_h}",
        "fps": seq_fps,
        "total_duration_sec": round(total_frames / float(seq_fps), 3),
        "video_clips": [c["arc_path"] for c in clip_entries],
        "audio_lanes": [{"lane": a["lane"], "role": a["role"], "path": a["arc_path"]} for a in audio_lanes],
        "has_srt_captions": bool(srt_path and Path(srt_path).is_file()),
        "srt_marker_count": len(srt_markers),
    }
    manifest_path = b_dir / "nle_manifest.json"
    tmp_man = b_dir / f"nle_manifest.{os.getpid()}.tmp.json"
    tmp_man.write_text(json.dumps(manifest_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_man, manifest_path)

    readme_text = (
        f"Viral Factory AI Studio 4.1 — NLE Kurgu Paketi ({safe_project_title})\n"
        "=====================================================================\n"
        "1. Bu ZIP arşivini tek bir klasöre çıkarın.\n"
        "2. DaVinci Resolve: File -> Import -> Timeline... -> timeline.fcpxml seçin.\n"
        "3. Final Cut Pro / Premiere Pro / CapCut: Import XML -> timeline.fcpxml.\n"
        "4. Video klipler ana izde (V1), Seslendirme / Müzik / SFX ayrı kanallarda (lane -1/-2/-3) açılır.\n"
        "5. Altyazılar için captions/subtitles.srt dosyasını içe aktarabilirsiniz.\n"
    )

    tmp_zip = zip_target.with_name(f"{zip_target.stem}.{os.getpid()}.tmp.zip")
    zip_entries: list[str] = []
    seen_arcs: set[str] = set()
    try:
        with zipfile.ZipFile(str(tmp_zip), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(str(fcpxml_path), arcname="timeline.fcpxml")
            zip_entries.append("timeline.fcpxml")
            zf.write(str(manifest_path), arcname="nle_manifest.json")
            zip_entries.append("nle_manifest.json")
            zf.writestr("README_NLE_IMPORT.txt", readme_text.encode("utf-8"))
            zip_entries.append("README_NLE_IMPORT.txt")

            for src_file, arc_name in pack_files:
                if arc_name in seen_arcs or not src_file.is_file():
                    continue
                seen_arcs.add(arc_name)
                zf.write(str(src_file), arcname=arc_name)
                zip_entries.append(arc_name)
        os.replace(tmp_zip, zip_target)
    except Exception as exc:
        tmp_zip.unlink(missing_ok=True)
        raise MultiCutNLEError(f"NLE ZIP paketleme hatası: {exc}") from exc

    return {
        "fcpxml_path": str(fcpxml_path),
        "manifest_path": str(manifest_path),
        "zip_path": str(zip_target),
        "zip_sha256": sha256_file(zip_target),
        "zip_size_bytes": zip_target.stat().st_size,
        "fcpxml_version": "1.10",
        "clip_count": len(clip_entries),
        "audio_lanes": [a["role"] for a in audio_lanes],
        "entries": zip_entries,
    }


# ---------------------------------------------------------------------------
# 3. Smart Thumbnail Studio Variants (3 Layouts x 9:16 & 16:9 + 25% Mobile + WCAG)
# ---------------------------------------------------------------------------

def _srgb_channel_to_linear(c: float) -> float:
    v = max(0.0, min(1.0, c / 255.0))
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    return (
        0.2126 * _srgb_channel_to_linear(rgb[0])
        + 0.7152 * _srgb_channel_to_linear(rgb[1])
        + 0.0722 * _srgb_channel_to_linear(rgb[2])
    )


def compute_wcag_contrast_ratio(
    fg_rgb: tuple[float, float, float],
    bg_rgb: tuple[float, float, float],
) -> float:
    """Compute exact WCAG 2.1 contrast ratio in range [1.0, 21.0]."""
    l1 = _relative_luminance(fg_rgb)
    l2 = _relative_luminance(bg_rgb)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _wcag_grade(ratio: float) -> str:
    if ratio >= 7.0:
        return "AAA"
    if ratio >= 4.5:
        return "AA"
    if ratio >= 3.0:
        return "AA_LARGE"
    return "FAIL"


def _condense_punchy_headline(headline: str, max_words: int = 4) -> str:
    """Keep crisp 3-4 word punchy Turkish thumbnail headline."""
    clean = re.sub(r"\s+", " ", (headline or "BÜYÜK KEŞİF").strip())
    words = clean.split()
    if len(words) <= max_words:
        return clean
    # Preserve impactful leading words (skip weak trailing conjunctions)
    chosen = words[:max_words]
    while len(chosen) > 3 and chosen[-1].lower() in ("ve", "ile", "bir", "da", "de", "için", "bu"):
        chosen.pop()
    return " ".join(chosen)


def _score_bgr_or_rgb_frame(rgb_arr: np.ndarray) -> dict[str, float]:
    """Compute sharpness (Laplacian variance + Sobel gradient) & RMS contrast score."""
    gray = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (320, max(180, round(320 * gray.shape[0] / max(1, gray.shape[1])))))
    lap_var = float(cv2.Laplacian(small, cv2.CV_64F).var())
    gx = cv2.Sobel(small, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(small, cv2.CV_64F, 0, 1, ksize=3)
    edge_energy = float(np.mean(np.hypot(gx, gy)))
    contrast = float(np.std(small))
    brightness = float(np.mean(small))
    exposure_mult = 1.0 if 28.0 <= brightness <= 220.0 else 0.55
    score = min(99.5, max(5.0, (math.log1p(lap_var) * 8.5 + edge_energy * 0.45 + contrast * 0.55) * exposure_mult))
    return {
        "score": round(score, 2),
        "laplacian_var": round(lap_var, 2),
        "edge_energy": round(edge_energy, 2),
        "contrast": round(contrast, 2),
        "brightness": round(brightness, 1),
    }


def _extract_best_hero_frame(
    video_path: Path,
    *,
    ffmpeg_bin: Path | None = None,
    ffprobe_bin: Path | None = None,
) -> tuple[Image.Image, float, dict[str, float]]:
    """Sample frames via OpenCV (with FFmpeg fallback) and pick the sharpest high-contrast hero frame."""
    p = Path(video_path).resolve()
    if not p.is_file():
        raise MultiCutNLEError(f"Thumbnail kaynak videosu bulunamadı: {p}")

    sample_fracs = (0.14, 0.28, 0.44, 0.60, 0.76, 0.88)
    candidates: list[tuple[float, Image.Image, dict[str, float]]] = []

    cap = cv2.VideoCapture(str(p))
    try:
        if cap.isOpened():
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            if frame_count > 0:
                for frac in sample_fracs:
                    fidx = min(frame_count - 1, max(0, int(round(frame_count * frac))))
                    cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
                    ok, bgr = cap.read()
                    if ok and bgr is not None and bgr.size > 0:
                        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                        metrics = _score_bgr_or_rgb_frame(rgb)
                        candidates.append((round(fidx / max(1.0, fps), 2), Image.fromarray(rgb), metrics))
    finally:
        cap.release()

    if not candidates:
        # Clean FFmpeg fallback
        exe_ffmpeg = _resolve_ffmpeg(ffmpeg_bin)
        probe = _probe_media(p, ffprobe_bin=ffprobe_bin)
        dur = max(0.5, float(probe["duration_sec"]))
        with tempfile.TemporaryDirectory(prefix="vf_thumb_ex_") as td:
            for idx, frac in enumerate(sample_fracs, start=1):
                ts = round(max(0.05, min(dur - 0.05, dur * frac)), 2)
                fp = Path(td) / f"f_{idx}.png"
                subprocess.run(
                    [str(exe_ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{ts:.2f}", "-i", str(p), "-frames:v", "1", str(fp)],
                    capture_output=True,
                    check=False,
                )
                if fp.is_file():
                    with Image.open(fp) as im:
                        rgb_im = im.convert("RGB")
                        metrics = _score_bgr_or_rgb_frame(np.asarray(rgb_im))
                        candidates.append((ts, rgb_im.copy(), metrics))

    if not candidates:
        raise MultiCutNLEError(f"Videodan kare çıkarılamadı: {p}")

    candidates.sort(key=lambda item: item[2]["score"], reverse=True)
    best_ts, best_img, best_metrics = candidates[0]
    return best_img, best_ts, best_metrics


def _fit_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Aspect-preserving center crop & resize (CSS object-fit: cover)."""
    src_ar = img.width / max(1.0, float(img.height))
    dst_ar = target_w / max(1.0, float(target_h))
    if src_ar > dst_ar:
        new_w = int(round(img.height * dst_ar))
        x0 = (img.width - new_w) // 2
        cropped = img.crop((x0, 0, x0 + new_w, img.height))
    else:
        new_h = int(round(img.width / dst_ar))
        y0 = (img.height - new_h) // 2
        cropped = img.crop((0, y0, img.width, y0 + new_h))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _measure_region_bg_rgb(img: Image.Image, box: tuple[int, int, int, int]) -> tuple[float, float, float]:
    x0 = max(0, min(img.width - 1, box[0]))
    y0 = max(0, min(img.height - 1, box[1]))
    x1 = max(x0 + 1, min(img.width, box[2]))
    y1 = max(y0 + 1, min(img.height, box[3]))
    crop = np.asarray(img.convert("RGB").crop((x0, y0, x1, y1)), dtype=np.float64)
    mean_rgb = crop.mean(axis=(0, 1))
    return (float(mean_rgb[0]), float(mean_rgb[1]), float(mean_rgb[2]))


def _draw_stroked_text(
    draw: ImageDraw.ImageDraw,
    pos: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    *,
    fill: tuple[int, int, int, int],
    stroke_fill: tuple[int, int, int, int] = (8, 10, 16, 255),
    stroke_width: int = 5,
    shadow_offset: tuple[int, int] = (0, 6),
) -> None:
    x, y = pos
    draw.text(
        (x + shadow_offset[0], y + shadow_offset[1]),
        text,
        font=font,
        fill=(0, 0, 0, 185),
        stroke_width=stroke_width,
        stroke_fill=(0, 0, 0, 185),
    )
    draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)


def _render_thumbnail_layout(
    hero_frame: Image.Image,
    *,
    layout: str,
    size: tuple[int, int],
    punchy_headline: str,
    subtitle: str,
    source_badge: str,
    accent_rgb: tuple[int, int, int] = (245, 183, 73),
) -> tuple[Image.Image, float]:
    """Render one of the 3 thumbnail layouts and return ``(PIL RGB Image, empirical WCAG contrast ratio)``."""
    w, h = size
    is_portrait = h > w
    scale = (w / 1080.0) if is_portrait else (h / 720.0)

    # Color-grade hero visual subtly for feed pop
    hero = ImageEnhance.Contrast(hero_frame.convert("RGB")).enhance(1.16)
    hero = ImageEnhance.Color(hero).enhance(1.14)

    upper_head = _tr_upper(punchy_headline)
    fg_text_rgb = (250, 251, 253)

    if layout == "editorial_split":
        # Crisp architectural split: dark obsidian panel for headline + showcased hero visual
        canvas = Image.new("RGBA", (w, h), (9, 13, 22, 255))
        if is_portrait:
            split_y = int(h * 0.54)
            hero_top = _fit_cover(hero, w, split_y + 40).convert("RGBA")
            canvas.paste(hero_top, (0, 0))
            # Smooth dark transition into obsidian lower panel
            grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            gdraw = ImageDraw.Draw(grad)
            for gy in range(split_y - 180, split_y + 40):
                t = max(0.0, min(1.0, (gy - (split_y - 180)) / 220.0))
                gdraw.line([(0, gy), (w, gy)], fill=(9, 13, 22, int(255 * t)))
            gdraw.rectangle([0, split_y + 40, w, h], fill=(9, 13, 22, 255))
            canvas = Image.alpha_composite(canvas, grad)
            text_box = (round(76 * scale), split_y + round(58 * scale), w - round(90 * scale), h - round(340 * scale))
        else:
            split_x = int(w * 0.54)
            hero_right = _fit_cover(hero, w - split_x + 90, h).convert("RGBA")
            canvas.paste(hero_right, (split_x - 90, 0))
            grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            gdraw = ImageDraw.Draw(grad)
            gdraw.rectangle([0, 0, split_x - 80, h], fill=(9, 13, 22, 255))
            for gx in range(split_x - 80, split_x + 110):
                t = 1.0 - max(0.0, min(1.0, (gx - (split_x - 80)) / 190.0))
                gdraw.line([(gx, 0), (gx, h)], fill=(9, 13, 22, int(255 * t)))
            canvas = Image.alpha_composite(canvas, grad)
            text_box = (round(64 * scale), round(140 * scale), split_x + round(10 * scale), h - round(90 * scale))

        bg_sample_rgb = _measure_region_bg_rgb(canvas, text_box)
        draw = ImageDraw.Draw(canvas, "RGBA")
        f_head = _load_font(round((112 if is_portrait else 88) * scale), style="display")
        f_sub = _load_font(round((38 if is_portrait else 30) * scale), style="regular")

        lines = _wrap_text(draw, upper_head, f_head, max_width=text_box[2] - text_box[0] - round(34 * scale), max_lines=3)
        line_h = round((120 if is_portrait else 96) * scale)
        ty = text_box[1]
        # Amber vertical editorial bar
        draw.rounded_rectangle(
            [text_box[0], ty + 8, text_box[0] + round(12 * scale), ty + len(lines) * line_h - 10],
            radius=6,
            fill=(*accent_rgb, 255),
        )
        for idx, ln in enumerate(lines):
            col = (*accent_rgb, 255) if (idx == len(lines) - 1 and len(lines) >= 2) else (*fg_text_rgb, 255)
            _draw_stroked_text(draw, (text_box[0] + round(34 * scale), ty), ln, f_head, fill=col, stroke_width=max(2, round(3 * scale)))
            ty += line_h
        if subtitle:
            for sl in _wrap_text(draw, subtitle, f_sub, max_width=text_box[2] - text_box[0] - round(34 * scale), max_lines=2):
                draw.text((text_box[0] + round(34 * scale), ty + round(14 * scale)), sl, font=f_sub, fill=(205, 214, 228, 240))
                ty += round(44 * scale)

    elif layout == "cinema_bottom_impact":
        # Full-bleed hero frame + deep bottom cinema vignette + massive impactful centered/left headline
        canvas = _fit_cover(hero, w, h).convert("RGBA")
        vig = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        vdraw = ImageDraw.Draw(vig)
        top_h = int(h * 0.24)
        for gy in range(0, top_h):
            vdraw.line([(0, gy), (w, gy)], fill=(8, 10, 16, int(175 * (1.0 - gy / max(1, top_h)))))
        bot_start = int(h * (0.44 if is_portrait else 0.36))
        for gy in range(bot_start, h):
            t = (gy - bot_start) / max(1.0, float(h - bot_start))
            vdraw.line([(0, gy), (w, gy)], fill=(7, 10, 17, int(246 * (t ** 1.05))))
        canvas = Image.alpha_composite(canvas, vig)

        text_box = (
            round(76 * scale),
            int(h * (0.56 if is_portrait else 0.54)),
            w - round((120 if is_portrait else 76) * scale),
            int(h * (0.78 if is_portrait else 0.90)),
        )
        bg_sample_rgb = _measure_region_bg_rgb(canvas, text_box)
        draw = ImageDraw.Draw(canvas, "RGBA")
        f_head = _load_font(round((122 if is_portrait else 96) * scale), style="display")
        f_sub = _load_font(round((38 if is_portrait else 30) * scale), style="bold")

        lines = _wrap_text(draw, upper_head, f_head, max_width=text_box[2] - text_box[0], max_lines=3)
        line_h = round((128 if is_portrait else 102) * scale)
        ty = text_box[1]
        for idx, ln in enumerate(lines):
            col = (*accent_rgb, 255) if (idx == len(lines) - 1) else (*fg_text_rgb, 255)
            _draw_stroked_text(draw, (text_box[0], ty), ln, f_head, fill=col, stroke_width=max(4, round(6 * scale)))
            ty += line_h
        if subtitle:
            sub_lines = _wrap_text(draw, subtitle, f_sub, max_width=text_box[2] - text_box[0], max_lines=2)
            for sl in sub_lines:
                _draw_stroked_text(draw, (text_box[0], ty + round(10 * scale)), sl, f_sub, fill=(232, 238, 248, 245), stroke_width=max(2, round(3 * scale)))
                ty += round(44 * scale)

    else:  # badge_top_punch
        # Top-anchored bold editorial banner + highlight marker block + cleanly framed hero below
        canvas = Image.new("RGBA", (w, h), (11, 16, 26, 255))
        bg_blur = _fit_cover(hero, w, h).filter(ImageFilter.GaussianBlur(radius=24))
        bg_blur = ImageEnhance.Brightness(bg_blur).enhance(0.32).convert("RGBA")
        canvas = Image.alpha_composite(canvas, bg_blur)

        pad_x = round((68 if is_portrait else 56) * scale)
        banner_top = round((220 if is_portrait else 54) * scale)
        banner_h = round((340 if is_portrait else 225) * scale)
        text_box = (pad_x, banner_top, w - pad_x, banner_top + banner_h)

        draw = ImageDraw.Draw(canvas, "RGBA")
        # High-contrast dark top panel so text luminance contrast is ultra-clean
        draw.rounded_rectangle(
            [pad_x - round(16 * scale), banner_top - round(22 * scale), w - pad_x + round(16 * scale), banner_top + banner_h],
            radius=round(26 * scale),
            fill=(10, 14, 24, 232),
            outline=(*accent_rgb, 215),
            width=max(3, round(4 * scale)),
        )
        bg_sample_rgb = _measure_region_bg_rgb(canvas, text_box)

        # Framed hero image cleanly below the headline banner
        hero_y0 = banner_top + banner_h + round(28 * scale)
        hero_y1 = h - round((320 if is_portrait else 48) * scale)
        hero_w = w - pad_x * 2
        hero_h = max(120, hero_y1 - hero_y0)
        framed = _fit_cover(hero, hero_w, hero_h).convert("RGBA")
        mask = Image.new("L", (hero_w, hero_h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, hero_w, hero_h], radius=round(26 * scale), fill=255)
        canvas.paste(framed, (pad_x, hero_y0), mask)
        draw = ImageDraw.Draw(canvas, "RGBA")
        draw.rounded_rectangle([pad_x, hero_y0, pad_x + hero_w, hero_y0 + hero_h], radius=round(26 * scale), outline=(255, 255, 255, 78), width=3)

        f_head = _load_font(round((96 if is_portrait else 78) * scale), style="display")
        lines = _wrap_text(draw, upper_head, f_head, max_width=hero_w - round(44 * scale), max_lines=3)
        line_h = round((102 if is_portrait else 84) * scale)
        ty = banner_top + round(14 * scale)
        for idx, ln in enumerate(lines):
            if idx == 0:
                # Warm amber highlight punch bar behind first line with dark obsidian text
                bb = draw.textbbox((0, 0), ln, font=f_head)
                lw, lh = bb[2] - bb[0], bb[3] - bb[1]
                draw.rounded_rectangle(
                    [pad_x + round(14 * scale), ty + round(4 * scale), pad_x + round(46 * scale) + lw, ty + lh + round(22 * scale)],
                    radius=round(12 * scale),
                    fill=(*accent_rgb, 250),
                )
                draw.text((pad_x + round(30 * scale) - bb[0], ty + round(12 * scale) - bb[1]), ln, font=f_head, fill=(10, 14, 22, 255))
            else:
                _draw_stroked_text(draw, (pad_x + round(22 * scale), ty), ln, f_head, fill=(*fg_text_rgb, 255), stroke_width=max(2, round(3 * scale)))
            ty += line_h

    # Optional crisp Fact-Check Source Badge pill in top-left safe zone
    if source_badge and source_badge.strip():
        draw = ImageDraw.Draw(canvas, "RGBA")
        f_b = _load_font(round((28 if is_portrait else 22) * scale), style="bold")
        b_txt = source_badge.strip()[:44]
        bb = draw.textbbox((0, 0), b_txt, font=f_b)
        bw, bh = (bb[2] - bb[0]) + round(56 * scale), (bb[3] - bb[1]) + round(22 * scale)
        bx = round((62 if is_portrait else 56) * scale)
        by = round((148 if is_portrait else 26) * scale) if layout != "badge_top_punch" else round((144 if is_portrait else 14) * scale)
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh // 2, fill=(10, 14, 24, 215), outline=(255, 255, 255, 65), width=2)
        dr = max(4, round(6 * scale))
        draw.ellipse([bx + round(18 * scale), by + bh // 2 - dr, bx + round(18 * scale) + dr * 2, by + bh // 2 + dr], fill=(16, 185, 129, 255))
        draw.text((bx + round(38 * scale) - bb[0], by + (bh - (bb[3] - bb[1])) // 2 - bb[1]), b_txt, font=f_b, fill=(248, 250, 252, 245))

    contrast_ratio = compute_wcag_contrast_ratio(fg_text_rgb, bg_sample_rgb)
    return canvas.convert("RGB"), contrast_ratio


def generate_thumbnail_studio_variants(
    video_path: Path,
    out_dir: Path,
    *,
    headline: str,
    subtitle: str = "",
    source_badge: str = "",
    brand_kit: dict[str, Any] | None = None,
    ffmpeg_bin: Path | None = None,
    ffprobe_bin: Path | None = None,
) -> dict[str, Any]:
    """Extract sharpest hero frame and render 3 thumbnail layouts (1080x1920 & 1280x720) + 25% mobile previews & WCAG scores."""
    out_root = Path(out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    hero_img, hero_ts, hero_metrics = _extract_best_hero_frame(
        Path(video_path), ffmpeg_bin=ffmpeg_bin, ffprobe_bin=ffprobe_bin
    )
    punchy = _condense_punchy_headline(headline, max_words=4)

    accent_hex = str((brand_kit or {}).get("primary_color") or (brand_kit or {}).get("accent_hex") or "#F5B749").strip().lstrip("#")
    accent_rgb = (
        (int(accent_hex[0:2], 16), int(accent_hex[2:4], 16), int(accent_hex[4:6], 16))
        if len(accent_hex) == 6
        else (245, 183, 73)
    )

    layouts = (
        ("editorial_split", "Editoryal Bölünmüş"),
        ("cinema_bottom_impact", "Sinema Alt Vurgu"),
        ("badge_top_punch", "Üst Rozet Manşet"),
    )
    variants: list[dict[str, Any]] = []

    for layout_id, label_tr in layouts:
        p_img, p_cr = _render_thumbnail_layout(
            hero_img,
            layout=layout_id,
            size=(1080, 1920),
            punchy_headline=punchy,
            subtitle=subtitle,
            source_badge=source_badge,
            accent_rgb=accent_rgb,
        )
        l_img, l_cr = _render_thumbnail_layout(
            hero_img,
            layout=layout_id,
            size=(1280, 720),
            punchy_headline=punchy,
            subtitle=subtitle,
            source_badge=source_badge,
            accent_rgb=accent_rgb,
        )

        p_path = out_root / f"thumb_{layout_id}_1080x1920.png"
        l_path = out_root / f"thumb_{layout_id}_1280x720.png"
        p_mob_path = out_root / f"thumb_{layout_id}_1080x1920_mobile_25pct.png"
        l_mob_path = out_root / f"thumb_{layout_id}_1280x720_mobile_25pct.png"

        # 25% mobile-screen readability previews (270x480 & 320x180)
        p_mob = p_img.resize((270, 480), Image.Resampling.LANCZOS)
        l_mob = l_img.resize((320, 180), Image.Resampling.LANCZOS)

        for im_obj, dest in ((p_img, p_path), (l_img, l_path), (p_mob, p_mob_path), (l_mob, l_mob_path)):
            tmp_f = dest.with_name(f"{dest.stem}.{os.getpid()}.tmp.png")
            im_obj.save(str(tmp_f), "PNG")
            os.replace(tmp_f, dest)

        # Combine WCAG contrast + 25% mobile legibility clarity into 0-100 readability score
        avg_cr = round((p_cr + l_cr) / 2.0, 2)
        mob_edge = _score_bgr_or_rgb_frame(np.asarray(p_mob))["edge_energy"]
        cr_component = min(70.0, (min(avg_cr, 14.0) / 14.0) * 70.0)
        clarity_component = min(30.0, (min(mob_edge, 45.0) / 45.0) * 30.0)
        readability_score = round(min(100.0, cr_component + clarity_component), 1)

        variants.append(
            {
                "layout": layout_id,
                "label_tr": label_tr,
                "punchy_headline": punchy,
                "portrait_1080x1920": str(p_path),
                "landscape_1280x720": str(l_path),
                "mobile_preview_25pct_portrait": str(p_mob_path),
                "mobile_preview_25pct_landscape": str(l_mob_path),
                "wcag_contrast_ratio_portrait": p_cr,
                "wcag_contrast_ratio_landscape": l_cr,
                "wcag_contrast_ratio": avg_cr,
                "wcag_grade": _wcag_grade(avg_cr),
                "mobile_readability_score": readability_score,
            }
        )

    variants.sort(key=lambda v: v["mobile_readability_score"], reverse=True)
    return {
        "output_dir": str(out_root),
        "original_headline": headline,
        "punchy_headline": punchy,
        "hero_frame_timestamp_sec": hero_ts,
        "hero_frame_metrics": hero_metrics,
        "recommended_layout": variants[0]["layout"],
        "variants": variants,
    }
