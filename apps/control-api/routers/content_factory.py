"""Viral Factory AI Studio 4.1 — Unified Content Factory Control API Router.

Exposes all Studio 4.1 capabilities under ``/api/v1/factory``:
- Multi-AI Specialist Role Router (GET/PUT ``/ai-roles``)
- Hybrid 2D/2.5D/3D Script Generator, Fact-Check Shield & First-3s Retention Coach
- Visual Engine Status, Real 2D Broadcast Preview Renderer, Safe Preview Stream & DPAPI BYO Cloud Video Keys
- Broadcast Procedural SFX Library Catalog & Preview Stream
- Personal Brand Asset Vault (upload/list/stream/delete) & Channel Style DNA Profiles
- Autonomous Growth Engine: Smart Trend Curator, Closed-Loop Performance Memory & Comment Miner Auto-Sequel
- Night Factory: 4-Stage Batch-by-Stage Planner, Thermal/VRAM Guard, Enqueue & Run
- Post-Production Studio: Multi-Cut (20s Teaser + 9:16 + 16:9), NLE FCPXML + Stems ZIP, Smart Thumbnail Studio & Safe Zones
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

try:
    from auth import APIException, require_auth, require_local_user
except ImportError:  # Support direct import when apps/control-api is not yet on sys.path
    _api_dir = str(Path(__file__).resolve().parent.parent)
    if _api_dir not in sys.path:
        sys.path.insert(0, _api_dir)
    from auth import APIException, require_auth, require_local_user

from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.models import PublishBundle
from vf_core.security import SecretVault, SecurityError, safe_resolve_under, sha256_file
from vf_core.state_machine import record_audit

router = APIRouter(prefix="/api/v1/factory", tags=["content_factory"])

_SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9_\-\.]{3,160}$")
_SAFE_KEY_RE = re.compile(r"^[a-zA-Z0-9_\-]{2,64}$")
_CLOUD_VIDEO_PROVIDERS: dict[str, dict[str, str]] = {
    "veo": {"label": "Google Veo (BYO-Key)", "env_hint": "Veo API Key"},
    "kling": {"label": "Kling AI Video (BYO-Key)", "env_hint": "Kling API Key"},
    "runway": {"label": "Runway Gen-3/Gen-4 (BYO-Key)", "env_hint": "Runway API Key"},
    "sora": {"label": "OpenAI Sora (BYO-Key)", "env_hint": "Sora API Key"},
}


# ---------------------------------------------------------------------------
# PYDANTIC REQUEST SCHEMAS
# ---------------------------------------------------------------------------


class AIRolesUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    overrides: dict[str, str] = Field(default_factory=dict)


class HybridScriptGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    topic_title: str = Field(..., min_length=3, max_length=180)
    source_summary: str = Field(default="", max_length=2500)
    selected_hook: str = Field(default="", max_length=320)
    category: str = Field(default="genel", max_length=48)
    format_key: str = Field(default="belgesel_sinema", max_length=64)
    target_duration_sec: int = Field(default=45, ge=15, le=120)
    channel_key: str | None = Field(default=None, max_length=64)
    use_llm: bool = True
    run_fact_check: bool = True
    run_retention_check: bool = True


class FactCheckRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    topic_title: str = Field(..., min_length=2, max_length=180)
    source_summary: str = Field(default="", max_length=4000)
    scenes: list[dict[str, Any]] = Field(default_factory=list)
    use_llm: bool = True


class RetentionAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scenes: list[dict[str, Any]] = Field(default_factory=list)
    bundle_id: str | None = Field(default=None, max_length=64)


class Render2DPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    template_key: str = Field(default="myth_vs_fact_card", max_length=64)
    title: str = Field(default="Viral Factory 4.1 · 2B Yayın Şablonu", max_length=180)
    subtitle: str = Field(default="Veriye dayalı görsel hikâye önizlemesi", max_length=240)
    visual_data: dict[str, Any] = Field(default_factory=dict)
    accent_hex: str = Field(default="#38BDF8", pattern=r"^#[0-9A-Fa-f]{6}$")
    duration_sec: float = Field(default=3.5, ge=1.5, le=10.0)
    aspect_ratio: str = Field(default="9:16", pattern=r"^(9:16|16:9)$")


class GenerateAiSceneImageRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    prompt: str = Field(..., min_length=3, max_length=500)
    aspect_ratio: str = Field(default="9:16", pattern=r"^(9:16|16:9|1:1)$")
    steps: int = Field(default=4, ge=1, le=8)


class CloudVideoKeyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: str = Field(..., pattern=r"^(veo|veo3|kling|runway|sora)$")
    api_key: str = Field(default="", max_length=512)
    opt_in: bool = False


class ChannelDNARequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=360)
    visual_mix: dict[str, int] | None = None
    accent_hex: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    secondary_hex: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    voice_engine: str | None = Field(default=None, max_length=48)
    voice_id: str | None = Field(default=None, max_length=120)
    voice_label: str | None = Field(default=None, max_length=120)
    subtitle_style: str | None = Field(default=None, max_length=64)
    format_default: str | None = Field(default=None, max_length=64)
    logo_asset_id: str | None = Field(default=None, max_length=64)
    music_asset_id: str | None = Field(default=None, max_length=64)
    intro_asset_id: str | None = Field(default=None, max_length=64)
    outro_asset_id: str | None = Field(default=None, max_length=64)
    mascot_enabled: bool | None = None
    source_badge_enabled: bool | None = None


class CuratorConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=15, le=1440)
    idle_only: bool | None = None
    pregenerate_top_n: int | None = Field(default=None, ge=0, le=5)
    min_story_score: float | None = Field(default=None, ge=0.0, le=95.0)
    prefer_regions: list[str] | None = None


class PerformanceMemoryImportRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    csv_text: str | None = Field(default=None, max_length=500_000)
    sample: dict[str, Any] | None = None
    channel_id: str = Field(default="default", max_length=64)
    platform: str = Field(default="youtube_shorts", max_length=48)


class CommentMineRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    comments_text: str = Field(..., min_length=2, max_length=200_000)
    parent_title: str = Field(default="", max_length=200)
    series_id: str | None = Field(default=None, max_length=64)
    use_llm: bool = True


class NightFactoryConfigRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool | None = None
    start_hour: int | None = Field(default=None, ge=0, le=23)
    end_hour: int | None = Field(default=None, ge=0, le=23)
    max_gpu_temp_c: int | None = Field(default=None, ge=65, le=88)
    max_videos_per_night: int | None = Field(default=None, ge=1, le=25)
    default_channel_id: str | None = Field(default=None, max_length=64)
    auto_unload_vram_between_stages: bool | None = None
    pause_on_heavy_game_vram: bool | None = None
    clear_completed: bool | None = None


class NightFactoryEnqueueRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    topics: list[str | dict[str, Any]] = Field(..., min_length=1, max_length=25)
    channel_id: str | None = Field(default=None, max_length=64)
    format_key: str | None = Field(default=None, max_length=64)
    visual_mode: str | None = Field(default=None, max_length=32)
    voice_engine: str | None = Field(default=None, max_length=48)
    duration_sec: int = Field(default=40, ge=15, le=180)
    priority: int = Field(default=40, ge=1, le=100)


class NightFactoryRunRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    dry_run: bool = False
    max_items: int = Field(default=3, ge=1, le=25)


class MultiCutRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    teaser_duration_sec: float = Field(default=20.0, ge=8.0, le=35.0)
    include_teaser: bool = True
    include_shorts_9x16: bool = True
    include_landscape_16x9: bool = True


class ExportNLERequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    target_nle: str = Field(default="davinci_premiere_capcut", max_length=64)
    fps: int = Field(default=30, ge=24, le=60)
    include_sfx_stem: bool = True


class ThumbnailStudioRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    headline: str | None = Field(default=None, max_length=120)
    kicker: str = Field(default="YENİ DOSYA", max_length=48)
    accent_hex: str = Field(default="#F5B041", pattern=r"^#[0-9A-Fa-f]{6}$")
    versus_left: str = Field(default="MİT", max_length=40)
    versus_right: str = Field(default="GERÇEK", max_length=40)
    metric_callout: str = Field(default="%100 KANIT", max_length=40)


# ---------------------------------------------------------------------------
# SHARED HELPERS
# ---------------------------------------------------------------------------


def _previews_dir() -> Path:
    d = get_settings().data_root / "factory" / "previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_ffmpeg_bin() -> str | None:
    cand = get_settings().resolved_ffmpeg_bin
    if cand.is_file():
        return str(cand)
    return shutil.which("ffmpeg")


def _try_import_attr(candidates: list[tuple[str, str]]) -> Any | None:
    for mod_name, attr_name in candidates:
        try:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, attr_name, None)
            if fn is not None:
                return fn
        except Exception:
            continue
    return None


def _get_bundle_or_404(db: Session, bundle_id: str) -> tuple[PublishBundle, Path]:
    bundle = db.get(PublishBundle, bundle_id)
    if bundle is None:
        raise APIException(404, "BUNDLE_NOT_FOUND", f"Yayın paketi bulunamadı: {bundle_id}")
    vpath = Path(bundle.video_path or "")
    if not bundle.video_path or not vpath.is_file():
        raise APIException(404, "BUNDLE_VIDEO_MISSING", "Yayın paketinin kaynak video dosyası diskte bulunamadı.")
    return bundle, vpath


def _mask_secret_hint(raw: str | None) -> str | None:
    if not raw:
        return None
    clean = raw.strip()
    if len(clean) <= 4:
        return "••••"
    return f"••••{clean[-4:]}"


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (56, 189, 248)) -> tuple[int, int, int]:
    raw = (hex_color or "").strip().lstrip("#")
    if len(raw) != 6:
        return fallback
    try:
        return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    except ValueError:
        return fallback


def _load_pil_font(size: int, *, bold: bool = True) -> Any:
    from PIL import ImageFont

    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf", "calibrib.ttf", "segoeui.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "calibri.ttf"]
    )
    for fname in candidates:
        fp = win_fonts / fname
        if fp.is_file():
            try:
                return ImageFont.truetype(str(fp), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text(text: str, max_chars: int = 24, max_lines: int = 3) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if len(trial) <= max_chars or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def _render_builtin_2d_preview_mp4(
    *,
    template_key: str,
    title: str,
    subtitle: str,
    visual_data: dict[str, Any],
    accent_hex: str,
    duration_sec: float,
    aspect_ratio: str,
    out_mp4: Path,
) -> dict[str, Any]:
    """Render a real broadcast-quality animated 2D motion preview MP4 using Pillow + FFmpeg."""
    from PIL import Image, ImageDraw

    ffmpeg = _resolve_ffmpeg_bin()
    if not ffmpeg:
        raise APIException(503, "FFMPEG_UNAVAILABLE", "2B önizleme oluşturmak için FFmpeg kurulu olmalıdır.")

    width, height = (720, 1280) if aspect_ratio == "9:16" else (1280, 720)
    accent_rgb = _hex_to_rgb(accent_hex)
    bg_rgb = (11, 14, 22)
    panel_rgb = (20, 26, 40)

    img = Image.new("RGB", (width, height), bg_rgb)
    draw = ImageDraw.Draw(img)

    # Subtle architectural grid
    grid_step = 48
    for x in range(0, width, grid_step):
        draw.line([(x, 0), (x, height)], fill=(22, 28, 42), width=1)
    for y in range(0, height, grid_step):
        draw.line([(0, y), (width, y)], fill=(22, 28, 42), width=1)

    # Top accent bar & badge
    draw.rectangle([0, 0, width, 10], fill=accent_rgb)
    badge_font = _load_pil_font(22, bold=True)
    title_font = _load_pil_font(44 if aspect_ratio == "9:16" else 48, bold=True)
    sub_font = _load_pil_font(26, bold=False)
    meta_font = _load_pil_font(22, bold=True)

    pad_x = 56
    card_top = 170 if aspect_ratio == "9:16" else 95
    card_bottom = height - (240 if aspect_ratio == "9:16" else 110)

    # Main editorial card
    draw.rounded_rectangle(
        [pad_x, card_top, width - pad_x, card_bottom],
        radius=26,
        fill=panel_rgb,
        outline=accent_rgb,
        width=3,
    )

    # Template badge pill
    tpl_label = template_key.replace("_", " ").upper()
    draw.rounded_rectangle([pad_x + 28, card_top + 28, pad_x + 390, card_top + 74], radius=16, fill=accent_rgb)
    draw.text((pad_x + 46, card_top + 38), f"2B ŞABLON · {tpl_label[:20]}", fill=(10, 14, 22), font=badge_font)

    # Title lines
    y_cursor = card_top + 108
    for ln in _wrap_text(title, max_chars=22 if aspect_ratio == "9:16" else 34, max_lines=3):
        draw.text((pad_x + 32, y_cursor), ln, fill=(246, 248, 252), font=title_font)
        y_cursor += 58

    # Subtitle
    y_cursor += 14
    for ln in _wrap_text(subtitle, max_chars=34 if aspect_ratio == "9:16" else 56, max_lines=2):
        draw.text((pad_x + 32, y_cursor), ln, fill=(176, 188, 210), font=sub_font)
        y_cursor += 36

    # Visual data key-value callout bars
    y_cursor += 28
    kv_items = list((visual_data or {}).items())[:4]
    if not kv_items:
        kv_items = [
            ("DURUM", "Yayın Kalitesi 2B Motor"),
            ("FORMAT", f"{aspect_ratio} · 30fps H.264"),
            ("GÜVENLİ ALAN", "TikTok / Reels / Shorts Uyumlu"),
        ]
    for k, v in kv_items:
        if y_cursor + 74 > card_bottom - 36:
            break
        draw.rounded_rectangle(
            [pad_x + 32, y_cursor, width - pad_x - 32, y_cursor + 64],
            radius=14,
            fill=(28, 36, 54),
            outline=(52, 66, 94),
            width=1,
        )
        draw.rectangle([pad_x + 32, y_cursor, pad_x + 42, y_cursor + 64], fill=accent_rgb)
        label_k = str(k).replace("_", " ").upper()[:22]
        val_s = str(v)[:44]
        draw.text((pad_x + 60, y_cursor + 18), f"{label_k}: {val_s}", fill=(235, 242, 255), font=meta_font)
        y_cursor += 78

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        still_path = Path(tf.name)
    try:
        img.save(still_path, format="PNG")
        fps = 30
        frames = max(45, int(round(duration_sec * fps)))
        # Subtle broadcast Ken-Burns zoom + fade-in/out into clean H.264 MP4
        vf = (
            f"zoompan=z='min(zoom+0.0012,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps},"
            f"fade=t=in:st=0:d=0.35,fade=t=out:st={max(0.5, duration_sec - 0.35):.2f}:d=0.35,format=yuv420p"
        )
        tmp_mp4 = out_mp4.with_suffix(".tmp.mp4")
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loop",
                "1",
                "-i",
                str(still_path),
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r=48000:cl=stereo:d={duration_sec:.2f}",
                "-vf",
                vf,
                "-t",
                f"{duration_sec:.2f}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(tmp_mp4),
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if proc.returncode != 0 or not tmp_mp4.is_file():
            tmp_mp4.unlink(missing_ok=True)
            raise APIException(500, "RENDER_2D_FAILED", f"2B önizleme render hatası: {proc.stderr[-280:]}")
        tmp_mp4.replace(out_mp4)
    finally:
        still_path.unlink(missing_ok=True)

    return {
        "width": width,
        "height": height,
        "duration_sec": round(duration_sec, 2),
        "fps": 30,
        "size_bytes": out_mp4.stat().st_size,
        "sha256": sha256_file(out_mp4),
        "renderer": "builtin_pillow_ffmpeg_2d",
    }


def _extract_bundle_frame(video_path: Path, out_png: Path, seek_sec: float = 1.5) -> bool:
    ffmpeg = _resolve_ffmpeg_bin()
    if not ffmpeg:
        return False
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-ss",
            f"{max(0.0, seek_sec):.2f}",
            "-i",
            str(video_path),
            "-vframes",
            "1",
            "-q:v",
            "2",
            str(out_png),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return proc.returncode == 0 and out_png.is_file()


def _build_builtin_thumbnail_studio(
    *,
    bundle: PublishBundle,
    video_path: Path,
    headline: str,
    kicker: str,
    accent_hex: str,
    versus_left: str,
    versus_right: str,
    metric_callout: str,
    previews_dir: Path,
) -> dict[str, Any]:
    """Generate 3 distinct 1280x720 thumbnail studio layouts + 25% mobile readability previews."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

    base_frame_tmp = previews_dir / f".tmp_frame_{uuid.uuid4().hex[:8]}.png"
    extracted = _extract_bundle_frame(video_path, base_frame_tmp, seek_sec=min(2.0, max(0.2, float(bundle.duration_sec or 3.0) * 0.2)))

    try:
        if extracted and base_frame_tmp.is_file():
            raw_im = Image.open(base_frame_tmp).convert("RGB")
        elif bundle.selected_cover_path and Path(bundle.selected_cover_path).is_file():
            raw_im = Image.open(bundle.selected_cover_path).convert("RGB")
        else:
            raw_im = Image.new("RGB", (1280, 720), (16, 22, 34))
    finally:
        base_frame_tmp.unlink(missing_ok=True)

    # Fit/crop base frame cleanly to 1280x720
    tw, th = 1280, 720
    rw, rh = raw_im.size
    scale = max(tw / max(1, rw), th / max(1, rh))
    resized = raw_im.resize((int(rw * scale), int(rh * scale)), Image.Resampling.LANCZOS)
    left_c = max(0, (resized.width - tw) // 2)
    top_c = max(0, (resized.height - th) // 2)
    bg_16x9 = resized.crop((left_c, top_c, left_c + tw, top_c + th))
    accent_rgb = _hex_to_rgb(accent_hex, (245, 176, 65))

    short_title = (headline or bundle.title or "YENİ BÖLÜM").strip().upper()
    f_big = _load_pil_font(78, bold=True)
    f_med = _load_pil_font(54, bold=True)
    f_pill = _load_pil_font(28, bold=True)
    f_sub = _load_pil_font(34, bold=True)

    stamp = uuid.uuid4().hex[:8]
    layouts_spec = [
        ("subject_bold_hero", "Odak & Büyük Başlık"),
        ("split_versus_card", "Bölünmüş Karşılaştırma (A vs B)"),
        ("editorial_metric_hero", "Editöryal Veri & Rozet"),
    ]
    outputs: list[dict[str, Any]] = []

    for layout_key, label_tr in layouts_spec:
        canvas = bg_16x9.copy()
        if layout_key == "subject_bold_hero":
            canvas = ImageEnhance.Contrast(canvas).enhance(1.18)
            overlay = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            # Strong left gradient scrim for high contrast text
            for x in range(0, 760):
                alpha = int(220 * (1.0 - x / 760.0))
                od.line([(x, 0), (x, th)], fill=(8, 10, 16, alpha))
            canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
            d = ImageDraw.Draw(canvas)
            d.rounded_rectangle([54, 62, 370, 118], radius=14, fill=accent_rgb)
            d.text((76, 74), kicker[:22].upper(), fill=(10, 12, 18), font=f_pill)
            y = 156
            for ln in _wrap_text(short_title, max_chars=14, max_lines=3):
                d.text((58, y + 4), ln, fill=(0, 0, 0), font=f_big)
                d.text((54, y), ln, fill=(255, 255, 255), font=f_big)
                y += 96
            d.rectangle([54, th - 48, 420, th - 36], fill=accent_rgb)

        elif layout_key == "split_versus_card":
            blur_bg = canvas.filter(ImageFilter.GaussianBlur(radius=6))
            canvas = ImageEnhance.Brightness(blur_bg).enhance(0.55)
            d = ImageDraw.Draw(canvas)
            d.rectangle([0, 0, tw // 2 - 4, th], fill=(32, 16, 22))
            d.rectangle([tw // 2 + 4, 0, tw, th], fill=(14, 34, 28))
            d.rectangle([tw // 2 - 4, 0, tw // 2 + 4, th], fill=accent_rgb)
            # Blend subtle central crop of original frame
            mini = bg_16x9.resize((460, 260), Image.Resampling.LANCZOS)
            canvas.paste(mini, ((tw - 460) // 2, 220))
            d.rectangle([(tw - 460) // 2, 220, (tw + 460) // 2, 480], outline=accent_rgb, width=5)
            d.text((70, 110), versus_left[:16].upper(), fill=(255, 112, 112), font=f_big)
            d.text((tw // 2 + 70, 110), versus_right[:16].upper(), fill=(74, 222, 128), font=f_big)
            # Bottom headline banner
            d.rectangle([0, th - 148, tw, th], fill=(10, 13, 20))
            d.text((56, th - 116), short_title[:32], fill=(255, 255, 255), font=f_med)

        else:  # editorial_metric_hero
            canvas = ImageEnhance.Brightness(canvas).enhance(0.62)
            d = ImageDraw.Draw(canvas)
            d.rounded_rectangle([54, 54, tw - 54, th - 54], radius=24, outline=accent_rgb, width=4)
            d.rounded_rectangle([92, 96, 560, 204], radius=18, fill=accent_rgb)
            d.text((120, 118), metric_callout[:18].upper(), fill=(10, 12, 18), font=f_med)
            y = 248
            for ln in _wrap_text(short_title, max_chars=22, max_lines=3):
                d.text((96, y + 4), ln, fill=(0, 0, 0), font=f_big)
                d.text((92, y), ln, fill=(248, 250, 252), font=f_big)
                y += 94
            d.text((92, th - 116), f"{kicker.upper()} · VİRAL FACTORY STÜDYO", fill=accent_rgb, font=f_sub)

        full_name = f"thumb_{bundle.id[:8]}_{layout_key}_{stamp}.png"
        mobile_name = f"thumb_{bundle.id[:8]}_{layout_key}_{stamp}_mobile25.png"
        full_path = safe_resolve_under(previews_dir, full_name)
        mobile_path = safe_resolve_under(previews_dir, mobile_name)

        canvas.save(full_path, format="PNG", optimize=True)
        mobile_im = canvas.resize((tw // 4, th // 4), Image.Resampling.LANCZOS)
        mobile_im.save(mobile_path, format="PNG", optimize=True)

        outputs.append(
            {
                "layout_key": layout_key,
                "label_tr": label_tr,
                "resolution": f"{tw}x{th}",
                "mobile_preview_resolution": f"{tw // 4}x{th // 4}",
                "filename": full_name,
                "preview_url": f"/api/v1/factory/visuals/preview/{full_name}",
                "mobile_25pct_filename": mobile_name,
                "mobile_25pct_url": f"/api/v1/factory/visuals/preview/{mobile_name}",
                "sha256": sha256_file(full_path),
            }
        )

    return {
        "bundle_id": bundle.id,
        "headline": short_title,
        "layouts": outputs,
        "mobile_readability_scale_pct": 25,
        "generated_at": datetime.now(UTC).isoformat(),
    }


def _build_builtin_multicut(
    *,
    bundle: PublishBundle,
    video_path: Path,
    teaser_duration_sec: float,
    include_teaser: bool,
    include_shorts_9x16: bool,
    include_landscape_16x9: bool,
    previews_dir: Path,
) -> dict[str, Any]:
    """Generate 20s Teaser + 9:16 Shorts + 16:9 Landscape cuts via FFmpeg."""
    ffmpeg = _resolve_ffmpeg_bin()
    if not ffmpeg:
        raise APIException(503, "FFMPEG_UNAVAILABLE", "Çoklu kesim (Multi-Cut) için FFmpeg gereklidir.")

    stamp = uuid.uuid4().hex[:8]
    cuts: list[dict[str, Any]] = []

    def _run_cut(cut_key: str, label_tr: str, fname: str, extra_args: list[str], res_label: str) -> None:
        out_p = safe_resolve_under(previews_dir, fname)
        tmp_p = out_p.with_suffix(".tmp.mp4")
        cmd = [ffmpeg, "-y", "-i", str(video_path), *extra_args, "-movflags", "+faststart", str(tmp_p)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0 or not tmp_p.is_file():
            tmp_p.unlink(missing_ok=True)
            raise APIException(500, "MULTICUT_FAILED", f"{cut_key} FFmpeg hatası: {proc.stderr[-260:]}")
        tmp_p.replace(out_p)
        cuts.append(
            {
                "cut_key": cut_key,
                "label_tr": label_tr,
                "resolution": res_label,
                "filename": fname,
                "preview_url": f"/api/v1/factory/visuals/preview/{fname}",
                "size_bytes": out_p.stat().st_size,
                "sha256": sha256_file(out_p),
            }
        )

    if include_teaser:
        _run_cut(
            "teaser_20s",
            f"{int(round(teaser_duration_sec))} sn Kanca Teaser (9:16)",
            f"cut_{bundle.id[:8]}_teaser_{stamp}.mp4",
            [
                "-t",
                f"{teaser_duration_sec:.2f}",
                "-vf",
                "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=#0B0E16,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "21",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
            ],
            "1080x1920",
        )

    if include_shorts_9x16:
        _run_cut(
            "shorts_9x16",
            "9:16 Dikey Master (Shorts / Reels / TikTok)",
            f"cut_{bundle.id[:8]}_shorts9x16_{stamp}.mp4",
            [
                "-vf",
                "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=#0B0E16,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
            ],
            "1080x1920",
        )

    if include_landscape_16x9:
        # Blurred pillarbox fill + crisp centered foreground for genuine 16:9 YouTube landscape
        fc = (
            "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,boxblur=24:6,eq=brightness=-0.16[bg];"
            "[0:v]scale=1920:1080:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vout]"
        )
        _run_cut(
            "landscape_16x9",
            "16:9 Yatay YouTube (Sinematik Blur Pillarbox)",
            f"cut_{bundle.id[:8]}_landscape16x9_{stamp}.mp4",
            [
                "-filter_complex",
                fc,
                "-map",
                "[vout]",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
            ],
            "1920x1080",
        )

    return {
        "bundle_id": bundle.id,
        "source_video": video_path.name,
        "cuts": cuts,
        "engine": "builtin_ffmpeg_multicut",
        "generated_at": datetime.now(UTC).isoformat(),
    }


def _build_builtin_nle_zip(
    *,
    bundle: PublishBundle,
    video_path: Path,
    fps: int,
    include_sfx_stem: bool,
    previews_dir: Path,
) -> dict[str, Any]:
    """Generate DaVinci Resolve / Premiere Pro / CapCut FCPXML 1.9 + stems ZIP bundle."""
    stamp = uuid.uuid4().hex[:8]
    zip_name = f"nle_{bundle.id[:8]}_{stamp}.zip"
    zip_path = safe_resolve_under(previews_dir, zip_name)

    dur_sec = max(5.0, float(bundle.duration_sec or 30.0))
    frames = max(1, int(round(dur_sec * fps)))
    dur_rational = f"{frames}/{fps}s"
    safe_title = xml_escape((bundle.title or "ViralFactory_Project")[:120])
    video_rel = f"media/{video_path.name}"
    audio_stem_name = "stems/master_audio.wav"

    ffmpeg = _resolve_ffmpeg_bin()
    tmp_dir = Path(tempfile.mkdtemp(prefix="vf_nle_"))
    try:
        audio_stem_path = tmp_dir / "master_audio.wav"
        has_audio_stem = False
        if ffmpeg:
            proc = subprocess.run(
                [ffmpeg, "-y", "-i", str(video_path), "-vn", "-acodec", "pcm_s16le", "-ar", "48000", "-ac", "2", str(audio_stem_path)],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            has_audio_stem = proc.returncode == 0 and audio_stem_path.is_file()

        res_w, res_h = 1080, 1920
        if bundle.resolution and "x" in bundle.resolution.lower():
            try:
                rw, rh = bundle.resolution.lower().split("x", 1)
                res_w, res_h = int(rw), int(rh)
            except ValueError:
                pass

        fcpxml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.9">
  <resources>
    <format id="r1" name="VF_{res_w}x{res_h}_{fps}p" frameDuration="1/{fps}s" width="{res_w}" height="{res_h}" colorSpace="1-1-1 (Rec. 709)"/>
    <asset id="r2" name="{safe_title}_Video" src="./{xml_escape(video_rel)}" start="0s" duration="{dur_rational}" hasVideo="1" hasAudio="1" format="r1"/>
    {"<asset id='r3' name='Master_Audio_Stem' src='./" + audio_stem_name + "' start='0s' duration='" + dur_rational + "' hasVideo='0' hasAudio='1' audioSources='1' audioChannels='2' audioRate='48000'/>" if has_audio_stem else ""}
  </resources>
  <library>
    <event name="ViralFactory_4_1">
      <project name="{safe_title}">
        <sequence format="r1" duration="{dur_rational}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip name="{safe_title}" ref="r2" offset="0s" duration="{dur_rational}" start="0s" format="r1">
              {"<asset-clip name='Master_Audio_Stem' lane='-1' ref='r3' offset='0s' duration='" + dur_rational + "' start='0s'/>" if has_audio_stem else ""}
            </asset-clip>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""

        manifest = {
            "schema": "viralfactory.nle_export.v1",
            "bundle_id": bundle.id,
            "title": bundle.title,
            "compatible_editors": ["DaVinci Resolve 18/19+", "Adobe Premiere Pro", "CapCut Desktop", "Final Cut Pro"],
            "fps": fps,
            "resolution": f"{res_w}x{res_h}",
            "duration_sec": dur_sec,
            "files": ["timeline.fcpxml", video_rel] + ([audio_stem_name] if has_audio_stem else []),
            "exported_at": datetime.now(UTC).isoformat(),
        }

        tmp_zip = zip_path.with_suffix(".tmp.zip")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("timeline.fcpxml", fcpxml.encode("utf-8"))
            zf.writestr("README_NLE_TR.txt", (
                "Viral Factory AI Studio 4.1 — NLE Kurgu Paketi\n"
                "1. Bu ZIP dosyasını bir klasöre çıkarın.\n"
                "2. DaVinci Resolve / Premiere Pro / CapCut içinde 'Import Timeline -> FCPXML' seçerek timeline.fcpxml dosyasını açın.\n"
                "3. Video ve 48 kHz ses stem dosyaları göreli yolla otomatik bağlanacaktır.\n"
            ).encode("utf-8"))
            zf.write(video_path, arcname=video_rel)
            if has_audio_stem:
                zf.write(audio_stem_path, arcname=audio_stem_name)
            if include_sfx_stem:
                try:
                    from services.audio.sfx_engine import ensure_sfx_library

                    sfx_map = ensure_sfx_library()
                    for sfx_name, sfx_path in sfx_map.items():
                        if sfx_path.is_file():
                            zf.write(sfx_path, arcname=f"stems/sfx/{sfx_name}.wav")
                            manifest["files"].append(f"stems/sfx/{sfx_name}.wav")
                except Exception:
                    pass
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        tmp_zip.replace(zip_path)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "bundle_id": bundle.id,
        "zip_filename": zip_name,
        "download_url": f"/api/v1/factory/visuals/preview/{zip_name}",
        "size_bytes": zip_path.stat().st_size,
        "sha256": sha256_file(zip_path),
        "included_files": manifest["files"],
        "compatible_editors": manifest["compatible_editors"],
    }


# ===========================================================================
# 1. MULTI-AI SPECIALIST ROLE ROUTER
# ===========================================================================


@router.get("/ai-roles")
def api_factory_get_ai_roles(
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.role_router import get_role_routing_status

    return get_role_routing_status(db=db)


@router.put("/ai-roles")
def api_factory_put_ai_roles(
    body: AIRolesUpdateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.role_router import update_role_routing

    try:
        res = update_role_routing(body.overrides, db=db)
    except ValueError as exc:
        raise APIException(422, "INVALID_AI_ROLES", str(exc)) from exc
    record_audit(
        db,
        action="factory.ai_roles.update",
        entity_type="local_setting",
        entity_id="factory.ai_role_routing",
        actor=actor,
        detail={"override_roles": sorted(body.overrides.keys())},
    )
    db.commit()
    return res


# ===========================================================================
# 2. HYBRID SCRIPT GENERATOR, FACT-CHECK SHIELD & RETENTION COACH
# ===========================================================================


@router.post("/script/generate")
def api_factory_generate_script(
    body: HybridScriptGenerateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.asset_vault import get_channel_dna
    from services.factory.growth_engine import build_memory_prompt_hint
    from services.factory.hybrid_director import (
        VIRAL_FORMAT_BLUEPRINTS,
        analyze_first_3s_retention,
        generate_hybrid_script,
        run_fact_check_shield,
    )

    dna: dict[str, Any] | None = None
    memory_hint = ""
    if body.channel_key:
        dna = get_channel_dna(body.channel_key)
        memory_hint = build_memory_prompt_hint(body.channel_key)
        if memory_hint:
            dna = {**dna, "performance_memory_hint": memory_hint}

    script_res = generate_hybrid_script(
        body.topic_title,
        source_summary=body.source_summary,
        selected_hook=body.selected_hook,
        category=body.category,
        format_key=body.format_key,
        target_duration_sec=body.target_duration_sec,
        channel_dna=dna,
        use_llm=body.use_llm,
        db=db,
    )

    scenes = script_res.get("scenes") or []
    # Keep secondary fact-check deterministic inside /script/generate to avoid a double 20+ GB LLM swap on 8 GB VRAM.
    # Full LLM fact-check remains directly callable via POST /api/v1/factory/script/fact-check.
    fact_check = (
        run_fact_check_shield(
            scenes,
            topic_title=body.topic_title,
            source_summary=body.source_summary,
            use_llm=False,
            db=db,
        )
        if body.run_fact_check
        else None
    )
    retention = analyze_first_3s_retention(scenes) if body.run_retention_check else None

    record_audit(
        db,
        action="factory.script.generate",
        entity_type="factory_script",
        entity_id=body.format_key,
        actor=actor,
        detail={"topic": body.topic_title[:100], "scene_count": len(scenes), "used_llm": script_res.get("used_llm")},
    )
    db.commit()
    return {
        "ok": True,
        "scenes": scenes,
        "model_used": script_res.get("model_used"),
        "script": script_res,
        "fact_check": fact_check,
        "retention": retention,
        "channel_dna": dna,
        "memory_hint_applied": bool(memory_hint),
        "available_formats": [
            {"key": k, "label_tr": v["label_tr"], "recommended_duration_sec": v["recommended_duration_sec"]}
            for k, v in VIRAL_FORMAT_BLUEPRINTS.items()
        ],
    }


@router.post("/script/fact-check")
def api_factory_fact_check(
    body: FactCheckRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.hybrid_director import run_fact_check_shield

    return run_fact_check_shield(
        body.scenes,
        topic_title=body.topic_title,
        source_summary=body.source_summary,
        use_llm=body.use_llm,
        db=db,
    )


@router.post("/retention/analyze")
def api_factory_analyze_retention(
    body: RetentionAnalyzeRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.hybrid_director import analyze_first_3s_retention

    vpath: Path | None = None
    if body.bundle_id:
        bundle = db.get(PublishBundle, body.bundle_id)
        if bundle and bundle.video_path and Path(bundle.video_path).is_file():
            vpath = Path(bundle.video_path)
    return analyze_first_3s_retention(body.scenes, video_path=vpath)


# ===========================================================================
# 3. VISUAL ENGINES STATUS, 2D PREVIEW, SAFE FILE STREAM & BYO CLOUD KEYS
# ===========================================================================


@router.get("/visuals/status")
def api_factory_visuals_status(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    templates_2d: list[dict[str, Any]] = []
    try:
        from engines.animation2d.broadcast_2d import is_headless_chrome_available, list_broadcast_templates

        templates_2d = list_broadcast_templates()
        chrome_card_available = bool(is_headless_chrome_available())
    except Exception:
        from services.factory.hybrid_director import BROADCAST_2D_TEMPLATES

        templates_2d = [
            {"key": k, "label_tr": v["label_tr"], "description_tr": v["description_tr"]}
            for k, v in BROADCAST_2D_TEMPLATES.items()
        ]
        chrome_card_available = False

    assets_3d: dict[str, Any] = {}
    try:
        from engines.blender.asset_library import list_3d_asset_library

        assets_3d = list_3d_asset_library()
    except Exception:
        from services.factory.hybrid_director import ASSET_3D_KEYS

        cfg = get_settings()
        assets_3d = {
            "blender_available": cfg.resolved_blender_bin.is_file() or bool(shutil.which("blender")),
            "asset_keys": list(ASSET_3D_KEYS),
            "count": len(ASSET_3D_KEYS),
        }

    hybrid_status: dict[str, Any] = {}
    try:
        from engines.comfyui.hybrid_visuals import get_visual_engines_status

        hybrid_status = get_visual_engines_status()
    except Exception as exc:
        hybrid_status = {"error": str(exc)}

    return {
        "ok": True,
        "templates_2d": templates_2d,
        "chrome_card_available": chrome_card_available,
        "assets_3d": assets_3d,
        "hybrid_2_5d_and_cloud": hybrid_status,
        "ffmpeg_available": bool(_resolve_ffmpeg_bin()),
    }


_BROADCAST_2D_TEMPLATE_ALIASES: dict[str, str] = {
    "map_route_callout": "map_zoom",
    "document_quote_highlight": "doc_highlight",
    "split_screen_ab": "comparison_ab",
    "myth_vs_fact_card": "myth_vs_fact",
    "timeline_milestone": "biography_card",
    "countdown_rank_card": "countdown_top5",
    "news_source_stat_bar": "news_brief",
}


@router.post("/visuals/render-2d-preview")
def api_factory_render_2d_preview(
    body: Render2DPreviewRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    previews_dir = _previews_dir()
    canonical_tpl = _BROADCAST_2D_TEMPLATE_ALIASES.get(body.template_key.strip().lower(), body.template_key.strip().lower())
    safe_tpl = re.sub(r"[^a-zA-Z0-9_\-]", "", canonical_tpl)[:40] or "news_brief"
    filename = f"preview2d_{safe_tpl}_{uuid.uuid4().hex[:8]}.mp4"
    out_mp4 = safe_resolve_under(previews_dir, filename)

    meta: dict[str, Any] | None = None
    try:
        from engines.animation2d.broadcast_2d import BROADCAST_TEMPLATES, render_broadcast_2d_scene

        b2d_tpl = canonical_tpl if canonical_tpl in BROADCAST_TEMPLATES else "news_brief"
        spec = {
            "template": b2d_tpl,
            "title": body.title,
            "headline": body.title,
            "subtitle": body.subtitle,
            **(body.visual_data or {}),
        }
        res = render_broadcast_2d_scene(
            spec=spec,
            out_mp4=out_mp4,
            duration_sec=body.duration_sec,
            fps=30,
            aspect_ratio=body.aspect_ratio,
            brand_kit={"accent_hex": body.accent_hex},
            preset="veryfast",
        )
        if out_mp4.is_file() and out_mp4.stat().st_size > 0:
            meta = res if isinstance(res, dict) else {"renderer": "engines.animation2d.broadcast_2d"}
    except Exception:
        meta = None

    if meta is None:
        meta = _render_builtin_2d_preview_mp4(
            template_key=body.template_key,
            title=body.title,
            subtitle=body.subtitle,
            visual_data=body.visual_data,
            accent_hex=body.accent_hex,
            duration_sec=body.duration_sec,
            aspect_ratio=body.aspect_ratio,
            out_mp4=out_mp4,
        )

    record_audit(
        db,
        action="factory.visuals.render_2d_preview",
        entity_type="preview_2d",
        entity_id=filename,
        actor=actor,
        detail={"template_key": body.template_key, "canonical_template": canonical_tpl, "aspect_ratio": body.aspect_ratio},
    )
    db.commit()

    return {
        "ok": True,
        "template_key": canonical_tpl,
        "filename": filename,
        "preview_url": f"/api/v1/factory/visuals/preview/{filename}",
        "meta": meta,
    }


@router.post("/visuals/generate-ai-image")
def api_factory_generate_ai_scene_image(
    body: GenerateAiSceneImageRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Generate a real local scene frame using Lemonade `SDXL-Turbo` for instant storyboard preview."""
    from engines.comfyui.hybrid_visuals import generate_lemonade_scene_image

    previews_dir = _previews_dir()
    filename = f"ai_scene_{uuid.uuid4().hex[:10]}.png"
    out_png = safe_resolve_under(previews_dir, filename)
    try:
        res = generate_lemonade_scene_image(
            body.prompt,
            aspect_ratio=body.aspect_ratio,
            out_path=out_png,
            steps=body.steps,
            unload_llm_first=True,
        )
    except Exception as exc:
        raise APIException(503, "AI_IMAGE_GENERATION_FAILED", f"Yerel SDXL-Turbo görsel üretimi başarısız: {exc}") from exc

    record_audit(
        db,
        action="factory.visuals.generate_ai_image",
        entity_type="ai_scene_image",
        entity_id=filename,
        actor=actor,
        detail={"model": res.get("model_used"), "aspect_ratio": body.aspect_ratio, "latency_ms": res.get("latency_ms")},
    )
    db.commit()
    return {
        "ok": True,
        "filename": filename,
        "preview_url": f"/api/v1/factory/visuals/preview/{filename}",
        "image_url": f"/api/v1/factory/visuals/preview/{filename}",
        **res,
    }


@router.get("/visuals/preview/{filename}")
def api_factory_get_preview_file(
    filename: str,
    _actor: str = Depends(require_auth),
) -> FileResponse:
    if not _SAFE_FILENAME_RE.fullmatch(filename or "") or ".." in filename:
        raise APIException(400, "INVALID_FILENAME", "Geçersiz önizleme dosya adı.")
    previews_dir = _previews_dir()
    try:
        resolved = safe_resolve_under(previews_dir, filename)
    except SecurityError as exc:
        raise APIException(403, "PATH_TRAVERSAL_BLOCKED", str(exc)) from exc
    if not resolved.is_file():
        raise APIException(404, "PREVIEW_NOT_FOUND", "Önizleme dosyası bulunamadı.")

    ext = resolved.suffix.lower()
    media_type = {
        ".mp4": "video/mp4",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".webp": "image/webp",
        ".zip": "application/zip",
        ".wav": "audio/wav",
    }.get(ext, "application/octet-stream")
    return FileResponse(path=str(resolved), media_type=media_type, filename=resolved.name)


@router.post("/visuals/cloud-key")
def api_factory_set_cloud_video_key(
    body: CloudVideoKeyRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    provider_norm = "veo3" if body.provider == "veo" else body.provider
    cleaned_key = (body.api_key or "").strip()

    try:
        from engines.comfyui.hybrid_visuals import configure_cloud_video_provider, remove_cloud_video_provider

        if not cleaned_key:
            status_map = remove_cloud_video_provider(provider_norm)
            action_state = "cleared"
            configured = False
            masked = None
        else:
            status_map = configure_cloud_video_provider(provider_norm, cleaned_key, opt_in=body.opt_in)
            action_state = "stored_dpapi"
            configured = True
            masked = _mask_secret_hint(cleaned_key)
    except ValueError as exc:
        raise APIException(422, "INVALID_API_KEY", str(exc)) from exc
    except ImportError:
        vault = SecretVault(get_settings().secrets_dir)
        ref_id = f"cloud_video.{provider_norm}.api_key"
        if not cleaned_key:
            vault.delete_secret(ref_id)
            action_state = "cleared"
            configured = False
            masked = None
        else:
            if len(cleaned_key) < 8:
                raise APIException(422, "INVALID_API_KEY", "API anahtarı en az 8 karakter olmalıdır.")
            vault.set_secret(ref_id, cleaned_key)
            action_state = "stored_dpapi"
            configured = True
            masked = _mask_secret_hint(cleaned_key)
        status_map = {}

    record_audit(
        db,
        action="factory.cloud_key.update",
        entity_type="secret_ref",
        entity_id=f"cloud_video.{provider_norm}.api_key",
        actor=actor,
        new_state=action_state,
        detail={"provider": provider_norm, "configured": configured, "opt_in": body.opt_in},
    )
    db.commit()

    # Zero-Trust: NEVER return the raw key in API response!
    return {
        "ok": True,
        "provider": provider_norm,
        "configured": configured,
        "opt_in": bool(body.opt_in and configured),
        "key_masked": masked,
        "storage": "windows_dpapi_vault",
        "providers_status": status_map,
    }


# ===========================================================================
# 4. BROADCAST SFX LIBRARY
# ===========================================================================


@router.get("/sfx")
def api_factory_list_sfx(
    ensure_files: bool = Query(default=True),
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    from services.audio.sfx_engine import list_sfx_catalog

    items = list_sfx_catalog(ensure_files=ensure_files)
    for it in items:
        it["stream_url"] = f"/api/v1/factory/sfx/{it['name']}/stream"
    return {
        "ok": True,
        "count": len(items),
        "items": items,
    }


@router.get("/sfx/{sfx_name}/stream")
def api_factory_stream_sfx(
    sfx_name: str,
    _actor: str = Depends(require_auth),
) -> FileResponse:
    from services.audio.sfx_engine import get_sfx_path, resolve_sfx_dir

    if not _SAFE_KEY_RE.fullmatch(sfx_name or ""):
        raise APIException(400, "INVALID_SFX_NAME", "Geçersiz SFX adı.")
    try:
        sfx_path = get_sfx_path(sfx_name)
        resolved = safe_resolve_under(resolve_sfx_dir(), sfx_path)
    except Exception as exc:
        raise APIException(404, "SFX_NOT_FOUND", f"SFX bulunamadı: {sfx_name}") from exc
    return FileResponse(path=str(resolved), media_type="audio/wav", filename=resolved.name)


# ===========================================================================
# 5. PERSONAL BRAND ASSET VAULT & CHANNEL STYLE DNA
# ===========================================================================


@router.get("/assets")
def api_factory_list_assets(
    category: str | None = Query(default=None),
    channel_id: str | None = Query(default=None),
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    from services.factory.asset_vault import get_vault_storage_summary, list_brand_assets

    items = list_brand_assets(category=category, channel_id=channel_id)
    summary = get_vault_storage_summary()
    return {
        "ok": True,
        "items": items,
        "count": len(items),
        "storage": summary,
    }


@router.post("/assets")
async def api_factory_upload_asset(
    file: UploadFile = File(...),
    category: str = Form(...),
    channel_id: str | None = Form(default=None),
    display_name: str | None = Form(default=None),
    tags: str | None = Form(default=None),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.asset_vault import AssetVaultError, save_brand_asset

    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    try:
        record = save_brand_asset(
            file.file,
            filename=file.filename or "upload.bin",
            category=category,
            channel_id=channel_id,
            display_name=display_name,
            tags=tag_list,
        )
    except AssetVaultError as exc:
        raise APIException(422, "INVALID_BRAND_ASSET", str(exc)) from exc
    finally:
        await file.close()

    record_audit(
        db,
        action="factory.asset.upload",
        entity_type="brand_asset",
        entity_id=record["id"],
        actor=actor,
        detail={"category": record["category"], "size_bytes": record["size_bytes"], "sha256": record["sha256"][:16]},
    )
    db.commit()
    return {"ok": True, "asset": record}


@router.get("/assets/{asset_id}/stream")
def api_factory_stream_asset(
    asset_id: str,
    _actor: str = Depends(require_auth),
) -> FileResponse:
    from services.factory.asset_vault import resolve_brand_asset_path

    try:
        record, resolved = resolve_brand_asset_path(asset_id)
    except FileNotFoundError as exc:
        raise APIException(404, "ASSET_NOT_FOUND", str(exc)) from exc
    except SecurityError as exc:
        raise APIException(403, "PATH_TRAVERSAL_BLOCKED", str(exc)) from exc
    return FileResponse(
        path=str(resolved),
        media_type=str(record.get("mime_type") or "application/octet-stream"),
        filename=str(record.get("original_filename") or resolved.name),
    )


@router.delete("/assets/{asset_id}")
def api_factory_delete_asset(
    asset_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.asset_vault import AssetVaultError, delete_brand_asset

    try:
        res = delete_brand_asset(asset_id)
    except AssetVaultError as exc:
        raise APIException(400, "INVALID_ASSET_ID", str(exc)) from exc
    except FileNotFoundError as exc:
        raise APIException(404, "ASSET_NOT_FOUND", str(exc)) from exc

    record_audit(
        db,
        action="factory.asset.delete",
        entity_type="brand_asset",
        entity_id=asset_id,
        actor=actor,
        detail={"file_deleted": res.get("file_deleted")},
    )
    db.commit()
    return {"ok": True, **res}


@router.get("/channel-dna")
def api_factory_list_channel_dna(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    from services.factory.asset_vault import list_channel_dnas

    profiles = list_channel_dnas()
    return {
        "ok": True,
        "count": len(profiles),
        "profiles": profiles,
    }


@router.put("/channel-dna/{channel_key}")
def api_factory_save_channel_dna(
    channel_key: str,
    body: ChannelDNARequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.asset_vault import AssetVaultError, save_channel_dna

    payload = body.model_dump(exclude_none=True)
    try:
        saved = save_channel_dna(channel_key, payload)
    except AssetVaultError as exc:
        raise APIException(422, "INVALID_CHANNEL_DNA", str(exc)) from exc

    record_audit(
        db,
        action="factory.channel_dna.save",
        entity_type="channel_dna",
        entity_id=channel_key,
        actor=actor,
        detail={"voice_engine": saved.get("voice_engine"), "visual_mix": saved.get("visual_mix")},
    )
    db.commit()
    return {"ok": True, "profile": saved}


# ===========================================================================
# 6. AUTONOMOUS GROWTH ENGINE (CURATOR, PERFORMANCE MEMORY, COMMENT MINER)
# ===========================================================================


@router.get("/curator/smart-trends")
def api_factory_smart_trends(
    limit: int = Query(default=10, ge=1, le=50),
    pregenerate_top_n: int = Query(default=0, ge=0, le=5),
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.growth_engine import curate_smart_trends

    return {"ok": True, **curate_smart_trends(db, limit=limit, pregenerate_top_n=pregenerate_top_n)}


@router.put("/curator/config")
def api_factory_update_curator_config(
    body: CuratorConfigUpdateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.growth_engine import save_curator_config

    cfg = save_curator_config(body.model_dump(exclude_none=True))
    record_audit(
        db,
        action="factory.curator_config.update",
        entity_type="curator_config",
        entity_id="default",
        actor=actor,
        detail={"enabled": cfg["enabled"], "interval_minutes": cfg["interval_minutes"]},
    )
    db.commit()
    return {"ok": True, "config": cfg}


@router.get("/memory")
def api_factory_get_memory(
    channel_id: str | None = Query(default=None),
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    from services.factory.growth_engine import get_performance_memory

    return {"ok": True, **get_performance_memory(channel_id=channel_id)}


@router.post("/memory/import-csv")
def api_factory_import_memory_csv(
    body: PerformanceMemoryImportRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.growth_engine import get_performance_memory, import_analytics_csv, record_performance_sample

    if body.csv_text and body.csv_text.strip():
        try:
            res = import_analytics_csv(
                body.csv_text,
                channel_id=body.channel_id,
                platform=body.platform,
            )
        except ValueError as exc:
            raise APIException(422, "INVALID_CSV", str(exc)) from exc
    elif body.sample:
        try:
            rec = record_performance_sample(body.sample, channel_id=body.channel_id)
        except ValueError as exc:
            raise APIException(422, "INVALID_SAMPLE", str(exc)) from exc
        mem = get_performance_memory(channel_id=body.channel_id)
        res = {
            "imported_count": 1,
            "skipped_count": 0,
            "recorded_sample": rec,
            "total_samples": mem["sample_count"],
            "channel_id": body.channel_id,
            "winning_rules": mem["winning_rules"],
            "prompt_hint": mem["prompt_hint"],
        }
    else:
        raise APIException(422, "MISSING_IMPORT_DATA", "csv_text veya sample alanı gönderilmelidir.")

    record_audit(
        db,
        action="factory.memory.import",
        entity_type="performance_memory",
        entity_id=body.channel_id,
        actor=actor,
        detail={"imported_count": res.get("imported_count", 0)},
    )
    db.commit()
    return {"ok": True, **res}


@router.post("/comments/mine")
def api_factory_mine_comments(
    body: CommentMineRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.growth_engine import mine_comments_for_sequels

    res = mine_comments_for_sequels(
        body.comments_text,
        parent_title=body.parent_title,
        series_id=body.series_id,
        use_llm=body.use_llm,
    )
    record_audit(
        db,
        action="factory.comments.mine",
        entity_type="comment_mining",
        entity_id=body.series_id or "ad_hoc",
        actor=actor,
        detail={"comments_parsed": res["comments_parsed"], "ab_winner": res["ab_votes"]["winner"]},
    )
    db.commit()
    return {"ok": True, **res}


# ===========================================================================
# 7. NIGHT FACTORY & BATCH-BY-STAGE GPU QUEUE
# ===========================================================================


@router.get("/night-factory")
def api_factory_get_night_factory(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    from services.factory.night_factory import get_night_factory_state

    return {"ok": True, **get_night_factory_state(include_live_guard=True)}


@router.put("/night-factory")
def api_factory_update_night_factory(
    body: NightFactoryConfigRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.night_factory import update_night_factory_config

    state = update_night_factory_config(body.model_dump(exclude_none=True))
    record_audit(
        db,
        action="factory.night_factory.update",
        entity_type="night_factory",
        entity_id="default",
        actor=actor,
        detail={"enabled": state["enabled"], "max_gpu_temp_c": state["max_gpu_temp_c"]},
    )
    db.commit()
    return {"ok": True, **state}


@router.post("/night-factory/enqueue")
def api_factory_enqueue_night_factory(
    body: NightFactoryEnqueueRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.night_factory import enqueue_night_batch

    try:
        res = enqueue_night_batch(
            body.topics,
            channel_id=body.channel_id,
            format_key=body.format_key,
            visual_mode=body.visual_mode,
            voice_engine=body.voice_engine,
            duration_sec=body.duration_sec,
            priority=body.priority,
        )
    except ValueError as exc:
        raise APIException(422, "INVALID_NIGHT_BATCH", str(exc)) from exc

    record_audit(
        db,
        action="factory.night_factory.enqueue",
        entity_type="night_factory",
        entity_id="queue",
        actor=actor,
        detail={"added_count": res["added_count"], "pending_count": res["pending_count"]},
    )
    db.commit()
    return {"ok": True, **res}


@router.post("/night-factory/run")
def api_factory_run_night_factory(
    body: NightFactoryRunRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.night_factory import run_night_batch_now

    res = run_night_batch_now(
        db,
        dry_run=body.dry_run,
        max_items=body.max_items,
        actor=actor,
    )
    record_audit(
        db,
        action="factory.night_factory.run",
        entity_type="night_factory",
        entity_id=str(res.get("batch_id") or "run"),
        actor=actor,
        detail={"status": res.get("status"), "dry_run": body.dry_run, "dispatched": len(res.get("dispatched_jobs") or [])},
    )
    db.commit()
    return {"ok": True, **res}


# ===========================================================================
# 8. POST-PRODUCTION STUDIO (MULTI-CUT, NLE FCPXML EXPORT, THUMBNAILS, SAFE ZONES)
# ===========================================================================


@router.post("/bundles/{bundle_id}/multi-cut")
def api_factory_bundle_multicut(
    bundle_id: str,
    body: MultiCutRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    bundle, vpath = _get_bundle_or_404(db, bundle_id)
    previews_dir = _previews_dir()

    ext_fn = _try_import_attr(
        [
            ("engines.editing.multicut", "generate_multi_cut_package"),
            ("engines.editing.multi_cut", "generate_multi_cut_package"),
            ("services.media.multicut", "generate_multi_cut_package"),
        ]
    )
    res: dict[str, Any] | None = None
    if callable(ext_fn):
        try:
            cand = ext_fn(
                video_path=vpath,
                out_dir=previews_dir,
                bundle_id=bundle.id,
                teaser_duration_sec=body.teaser_duration_sec,
            )
            if isinstance(cand, dict) and cand.get("cuts"):
                res = cand
        except Exception:
            res = None

    if res is None:
        res = _build_builtin_multicut(
            bundle=bundle,
            video_path=vpath,
            teaser_duration_sec=body.teaser_duration_sec,
            include_teaser=body.include_teaser,
            include_shorts_9x16=body.include_shorts_9x16,
            include_landscape_16x9=body.include_landscape_16x9,
            previews_dir=previews_dir,
        )

    record_audit(
        db,
        action="factory.bundle.multi_cut",
        entity_type="publish_bundle",
        entity_id=bundle.id,
        actor=actor,
        detail={"cut_count": len(res.get("cuts") or [])},
    )
    db.commit()
    return {"ok": True, **res}


@router.post("/bundles/{bundle_id}/export-nle")
def api_factory_bundle_export_nle(
    bundle_id: str,
    body: ExportNLERequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    bundle, vpath = _get_bundle_or_404(db, bundle_id)
    previews_dir = _previews_dir()

    ext_fn = _try_import_attr(
        [
            ("engines.editing.nle_export", "export_fcpxml_nle_zip"),
            ("engines.editing.fcpxml_exporter", "export_fcpxml_nle_zip"),
            ("services.media.nle_export", "export_fcpxml_nle_zip"),
        ]
    )
    res: dict[str, Any] | None = None
    if callable(ext_fn):
        try:
            cand = ext_fn(
                video_path=vpath,
                out_dir=previews_dir,
                title=bundle.title,
                fps=body.fps,
            )
            if isinstance(cand, dict) and cand.get("zip_filename"):
                res = cand
        except Exception:
            res = None

    if res is None:
        res = _build_builtin_nle_zip(
            bundle=bundle,
            video_path=vpath,
            fps=body.fps,
            include_sfx_stem=body.include_sfx_stem,
            previews_dir=previews_dir,
        )

    record_audit(
        db,
        action="factory.bundle.export_nle",
        entity_type="publish_bundle",
        entity_id=bundle.id,
        actor=actor,
        detail={"zip_filename": res.get("zip_filename"), "target_nle": body.target_nle},
    )
    db.commit()
    return {"ok": True, **res}


@router.post("/bundles/{bundle_id}/thumbnails/studio")
def api_factory_bundle_thumbnail_studio(
    bundle_id: str,
    body: ThumbnailStudioRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    bundle, vpath = _get_bundle_or_404(db, bundle_id)
    previews_dir = _previews_dir()

    ext_fn = _try_import_attr(
        [
            ("services.media.thumbnail_studio", "generate_smart_thumbnails"),
            ("services.media.smart_thumbnails", "generate_smart_thumbnails"),
        ]
    )
    res: dict[str, Any] | None = None
    if callable(ext_fn):
        try:
            cand = ext_fn(
                video_path=vpath,
                out_dir=previews_dir,
                headline=body.headline or bundle.title,
                accent_hex=body.accent_hex,
            )
            if isinstance(cand, dict) and cand.get("layouts"):
                res = cand
        except Exception:
            res = None

    if res is None:
        res = _build_builtin_thumbnail_studio(
            bundle=bundle,
            video_path=vpath,
            headline=body.headline or bundle.title,
            kicker=body.kicker,
            accent_hex=body.accent_hex,
            versus_left=body.versus_left,
            versus_right=body.versus_right,
            metric_callout=body.metric_callout,
            previews_dir=previews_dir,
        )

    record_audit(
        db,
        action="factory.bundle.thumbnail_studio",
        entity_type="publish_bundle",
        entity_id=bundle.id,
        actor=actor,
        detail={"layout_count": len(res.get("layouts") or [])},
    )
    db.commit()
    return {"ok": True, **res}


@router.get("/safe-zones")
def api_factory_safe_zones(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    from engines.editing.viral_captions import get_safe_zone_specs, list_caption_styles

    return {
        "ok": True,
        "safe_zones": get_safe_zone_specs(),
        "caption_styles": list_caption_styles(),
    }


# ===========================================================================
# 9. CREATOR STATION PRO (MONETIZATION, 5-VIDEO PACK, A/B BATTLE, HYBRID RENDER)
# ===========================================================================


class ProMonetizationRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    topic_title: str = Field(..., min_length=2, max_length=200)
    category: str = Field(default="bilim", max_length=64)
    format_key: str = Field(default="belgesel_sinema", max_length=64)
    hybrid_visuals: bool = True
    original_voice: bool = True
    fact_checked: bool = True


class ProWeeklyPackRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    niche: str = Field(default="Bilim ve Teknoloji", min_length=2, max_length=120)
    channel_id: str = Field(default="bilim_3d", max_length=64)
    focus_theme: str = Field(default="", max_length=180)
    use_llm: bool = True
    auto_enqueue_night: bool = False


class ProABBattleRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    topic_title: str = Field(default="", max_length=200)
    hooks: list[str] = Field(default_factory=list, max_length=12)
    bundle_id: str | None = Field(default=None, max_length=64)
    use_vlm: bool = False


from services.media.editorial import Brief, Approved, prepare

@router.post("/pro/editorial-plan")
def editorial_plan(body: Brief, actor: str = Depends(require_local_user)):
    try:
        return prepare(body)
    except Exception as exc:
        raise APIException(422, "EDITORIAL_PLAN_FAILED", str(exc)) from exc


class ProRenderHybridRequest(BaseModel):
    approved_plan: Approved | None = None
    model_config = ConfigDict(extra="ignore")
    topic_title: str = Field(..., min_length=3, max_length=180)
    studio_voice_profile_id: str | None = Field(default=None, min_length=1, max_length=100)
    format_key: str = Field(default="belgesel_sinema", max_length=64)
    category: str = Field(default="bilim", max_length=64)
    source_summary: str = Field(default="", max_length=2500)
    selected_hook: str = Field(default="", max_length=320)
    voice_engine: str = Field(default="edge_tts", max_length=48)
    voice_id: str = Field(default="tr_edge_ahmet", max_length=96)
    subtitle_style: str = Field(default="viral_pop_amber", max_length=64)
    channel_id: str = Field(default="bilim_3d", max_length=64)
    enable_mascot: bool = False
    enable_sfx: bool = True
    use_llm: bool = True
    target_duration_sec: int = Field(default=32, ge=12, le=90)


@router.post("/pro/monetization-score")
def api_factory_pro_monetization(
    body: ProMonetizationRequest,
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    from services.factory.creator_station_pro import score_niche_monetization_opportunity

    return {
        "ok": True,
        **score_niche_monetization_opportunity(
            body.topic_title,
            category=body.category,
            format_key=body.format_key,
            hybrid_visuals=body.hybrid_visuals,
            original_voice=body.original_voice,
            fact_checked=body.fact_checked,
        ),
    }


@router.post("/pro/weekly-pack")
def api_factory_pro_weekly_pack(
    body: ProWeeklyPackRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.creator_station_pro import generate_weekly_5_video_pack

    pack = generate_weekly_5_video_pack(
        body.niche,
        channel_id=body.channel_id,
        focus_theme=body.focus_theme,
        use_llm=body.use_llm,
    )
    enqueued_info: dict[str, Any] | None = None
    if body.auto_enqueue_night and pack.get("videos"):
        from services.factory.night_factory import enqueue_night_batch

        topics = [
            {
                "title": str(v.get("topic_title") or ""),
                "hook": str(v.get("selected_hook") or ""),
                "format_key": str(v.get("format_key") or "belgesel_sinema"),
                "visual_mode": str(v.get("primary_visual_engine") or "2d_motion"),
            }
            for v in pack["videos"]
            if v.get("topic_title")
        ]
        if topics:
            enqueued_info = enqueue_night_batch(
                topics,
                channel_id=body.channel_id,
                format_key="belgesel_sinema",
                visual_mode="hybrid",
            )

    record_audit(
        db,
        action="factory.pro.weekly_pack",
        entity_type="weekly_pack",
        entity_id=body.channel_id,
        actor=actor,
        detail={"niche": body.niche, "auto_enqueue_night": body.auto_enqueue_night, "videos": len(pack.get("videos") or [])},
    )
    db.commit()
    return {"ok": True, **pack, "night_enqueue": enqueued_info}


@router.post("/pro/ab-battle")
def api_factory_pro_ab_battle(
    body: ProABBattleRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from services.factory.creator_station_pro import run_hook_and_thumbnail_ab_battle

    thumb_paths: list[str] = []
    if body.bundle_id:
        bundle = db.get(PublishBundle, body.bundle_id)
        if bundle and isinstance(bundle.cover_candidates_json, list):
            for c in bundle.cover_candidates_json[:3]:
                p = c.get("path") if isinstance(c, dict) else None
                if p and Path(str(p)).is_file():
                    thumb_paths.append(str(p))

    res = run_hook_and_thumbnail_ab_battle(
        body.hooks,
        topic_title=body.topic_title,
        thumbnail_paths=thumb_paths or None,
        use_vlm=body.use_vlm,
    )
    return {"ok": True, **res}


@router.post("/pro/render-hybrid-video", status_code=202)
def api_factory_pro_render_hybrid_video(
    body: ProRenderHybridRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """ONARIM P0: Enqueue Hybrid 2D/2.5D/3D video into the single-slot persistent queue (HTTP 202)."""
    from services.automation.scheduler import AutomationSchedulerService
    from services.production.queue_worker import compute_queue_positions, enqueue_unified_job, serialize_unified_job

    stops = AutomationSchedulerService().get_emergency_stops(db)
    if stops.get("production_stopped"):
        raise APIException(423, "PRODUCTION_STOPPED", "Acil Üretim Durdurma aktif olduğu için yeni hibrit video üretimi duraklatıldı.")

    if body.studio_voice_profile_id and (
        body.approved_plan is None or body.approved_plan.topic.strip().lower() != body.topic_title.strip().lower()
    ):
        raise APIException(422, "PLAN_REQUIRED", "Konu, açılış, görsel biçim ve sahneler onaylanmadan üretim başlayamaz.")
    project_id = f"hybrid_{uuid.uuid4().hex[:8]}"
    payload = {
        "project_id": project_id,
        "approved_plan": body.approved_plan.model_dump() if body.approved_plan else None,
        "studio_voice_profile_id": body.studio_voice_profile_id,
        "topic_title": body.topic_title.strip(),
        "format_key": body.format_key,
        "category": body.category,
        "source_summary": body.source_summary,
        "selected_hook": body.selected_hook,
        "voice_engine": body.voice_engine,
        "voice_id": body.voice_id,
        "subtitle_style": body.subtitle_style,
        "channel_id": body.channel_id,
        "enable_mascot": body.enable_mascot,
        "enable_sfx": body.enable_sfx,
        "use_llm": body.use_llm,
        "target_duration_sec": body.target_duration_sec,
    }
    job, created = enqueue_unified_job(
        db,
        job_type="hybrid_video",
        title=body.topic_title.strip(),
        payload=payload,
        idempotency_key=(idempotency_key_header or "").strip() or None,
        priority=55,
        requires_gpu=True,
        source_trigger="content_factory",
        actor=actor,
    )
    positions = compute_queue_positions(db)
    serialized = serialize_unified_job(db, job, queue_position=positions.get(job.id))
    return {
        "ok": True,
        "accepted": True,
        "duplicate": not created,
        "job_id": job.id,
        "project_id": project_id,
        "status": job.status,
        "queue_position": positions.get(job.id),
        "track_url": f"/api/v1/jobs/{job.id}",
        "message_tr": "Hibrit video tekil üretim kuyruğuna alındı · İlerlemeyi Kuyruk ekranından izleyebilirsiniz.",
        "job": serialized,
    }
