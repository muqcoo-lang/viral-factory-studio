"""Cover, Banner, Platform Metadata & One-Click Publish Bundle Studio (Creator Studio 3.0).

Produces:
- 3 scored 9:16 vertical cover candidates (1080x1920) extracted from key video frames with
  sharpness/contrast scoring and clean Turkish safe-zone typography compositing.
- 16:9 widescreen Hero / Series Banner (1920x1080) & Channel Banner (2560x1440) template.
- Platform-tailored editable metadata (YouTube Shorts, Instagram Reels, TikTok) + AI disclosure + rights manifest.
- One-click verified ZIP `publish_bundle` containing master MP4, selected cover, hero banner,
  Turkish SRT subtitles, platform metadata JSON, and SHA-256 manifest.
"""

from __future__ import annotations

import json
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from sqlalchemy.orm import Session

from vf_core.config import Settings, get_settings
from vf_core.models import PublishBundle
from vf_core.security import sha256_file
from vf_core.state_machine import record_audit

_FONT_CANDIDATES_BOLD = (
    Path("C:/Windows/Fonts/segoeuib.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/calibrib.ttf"),
)
_FONT_CANDIDATES_REG = (
    Path("C:/Windows/Fonts/segoeui.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("C:/Windows/Fonts/calibri.ttf"),
)


def _load_font(size: int, *, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (_FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REG):
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, max_lines: int = 3) -> list[str]:
    words = text.strip().split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), cand, font=font)
        if (bbox[2] - bbox[0]) <= max_width or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _score_frame_image(img: Image.Image) -> dict[str, float]:
    """Compute objective sharpness (edge variance), contrast, and brightness score (0–100)."""
    small = img.convert("L").resize((270, 480))
    arr = np.asarray(small, dtype=np.float32)
    # Sobel-like gradient energy for sharpness
    gx = np.abs(arr[:, 1:] - arr[:, :-1]).mean()
    gy = np.abs(arr[1:, :] - arr[:-1, :]).mean()
    sharpness = float(gx + gy)
    contrast = float(arr.std())
    brightness = float(arr.mean())
    # Penalize overly dark (<22) or blown-out (>235) frames
    exposure_ok = 1.0 if 25 <= brightness <= 220 else 0.55
    score = min(99.0, max(10.0, (sharpness * 2.1 + contrast * 0.65) * exposure_ok))
    return {
        "score": round(score, 1),
        "sharpness": round(sharpness, 2),
        "contrast": round(contrast, 2),
        "brightness": round(brightness, 1),
    }


def _probe_video(video_path: Path, ffprobe_bin: Path) -> dict[str, Any]:
    cmd = [
        str(ffprobe_bin),
        "-v", "error",
        "-show_entries", "format=duration,size:stream=width,height,codec_type",
        "-of", "json",
        str(video_path),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(p.stdout)
    vstream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    return {
        "duration_sec": round(float(data.get("format", {}).get("duration") or 0.0), 2),
        "size_bytes": int(data.get("format", {}).get("size") or video_path.stat().st_size),
        "width": int(vstream.get("width") or 1080),
        "height": int(vstream.get("height") or 1920),
    }


def _compose_vertical_cover(
    raw_frame: Image.Image,
    *,
    headline: str,
    badge_text: str,
    sub_text: str,
    accent_rgb: tuple[int, int, int] = (232, 69, 69),
    style_variant: int = 0,
) -> Image.Image:
    """Create a polished 1080x1920 cinema cover with safe-zone typography (zero clutter)."""
    img = raw_frame.convert("RGBA").resize((1080, 1920), Image.Resampling.LANCZOS)
    img = ImageEnhance.Contrast(img).enhance(1.12)
    img = ImageEnhance.Color(img).enhance(1.10)

    overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # Top subtle cinema gradient + bottom rich vignette for crisp typography in Shorts/Reels safe zone
    for y in range(0, 420):
        alpha = int(175 * (1.0 - y / 420.0))
        odraw.line([(0, y), (1080, y)], fill=(10, 11, 15, alpha))
    for y in range(1060, 1920):
        t = (y - 1060) / 860.0
        alpha = int(244 * (t ** 1.05))
        odraw.line([(0, y), (1080, y)], fill=(8, 10, 16, alpha))

    # Controlled Liquid Glass pill badge in upper safe zone (y=190..260, clear of top notches)
    f_badge = _load_font(34, bold=True)
    f_title = _load_font(78 if style_variant != 1 else 70, bold=True)
    f_sub = _load_font(38, bold=False)

    bx, by = 76, 188
    bb = odraw.textbbox((0, 0), badge_text.upper(), font=f_badge)
    bw = (bb[2] - bb[0]) + 56
    bh = (bb[3] - bb[1]) + 28
    odraw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh // 2, fill=(*accent_rgb, 232))
    odraw.text((bx + 28, by + 11), badge_text.upper(), font=f_badge, fill=(255, 255, 255, 255))

    # Headline in safe middle-lower zone (y=1240..1580, clear of right-side Shorts icons & bottom caption bar!)
    max_w = 880
    lines = _wrap_text(odraw, headline, f_title, max_width=max_w, max_lines=3)
    ty = 1265 if style_variant == 0 else (1210 if style_variant == 1 else 1300)
    # Crisp accent bar left of headline
    line_h = 92
    total_h = len(lines) * line_h
    odraw.rounded_rectangle([76, ty + 8, 88, ty + total_h - 6], radius=6, fill=(*accent_rgb, 255))

    for ln in lines:
        # Soft drop shadow for legibility
        odraw.text((114, ty + 4), ln, font=f_title, fill=(0, 0, 0, 185))
        odraw.text((110, ty), ln, font=f_title, fill=(248, 249, 252, 255))
        ty += line_h

    if sub_text:
        odraw.text((112, ty + 14), sub_text[:54], font=f_sub, fill=(214, 219, 230, 235))

    return Image.alpha_composite(img, overlay).convert("RGB")


def _compose_widescreen_banner(
    raw_frame: Image.Image,
    *,
    width: int,
    height: int,
    title: str,
    subtitle: str,
    badge: str,
    accent_rgb: tuple[int, int, int] = (232, 69, 69),
) -> Image.Image:
    """Create a 16:9 Hero/Series Banner (1920x1080) or Channel Banner (2560x1440) with blurred cinema backdrop."""
    # Soft darkened ambient background from the video frame
    bg = raw_frame.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=28))
    bg = ImageEnhance.Brightness(bg).enhance(0.42).convert("RGBA")

    # Right-side crisp framed key visual card
    card_h = int(height * 0.82)
    card_w = int(card_h * (9.0 / 16.0))
    key_vis = raw_frame.convert("RGBA").resize((card_w, card_h), Image.Resampling.LANCZOS)
    # Rounded mask for hero visual
    mask = Image.new("L", (card_w, card_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, card_w, card_h], radius=36, fill=255)
    cx = width - card_w - int(width * 0.08)
    cy = (height - card_h) // 2

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    # Left cinema gradient for high-contrast editorial title
    for x in range(0, int(width * 0.68)):
        t = 1.0 - (x / (width * 0.68))
        odraw.line([(x, 0), (x, height)], fill=(10, 11, 15, int(215 * t)))

    bg = Image.alpha_composite(bg, overlay)
    bg.paste(key_vis, (cx, cy), mask)

    draw = ImageDraw.Draw(bg)
    # Subtle glass border around hero card
    draw.rounded_rectangle([cx, cy, cx + card_w, cy + card_h], radius=36, outline=(255, 255, 255, 68), width=3)

    scale = width / 1920.0
    lx = int(118 * scale)
    f_badge = _load_font(int(30 * scale), bold=True)
    f_title = _load_font(int(84 * scale), bold=True)
    f_sub = _load_font(int(36 * scale), bold=False)

    by = int(height * 0.25)
    bb = draw.textbbox((0, 0), badge.upper(), font=f_badge)
    bw = (bb[2] - bb[0]) + int(48 * scale)
    bh = (bb[3] - bb[1]) + int(24 * scale)
    draw.rounded_rectangle([lx, by, lx + bw, by + bh], radius=bh // 2, fill=(*accent_rgb, 235))
    draw.text((lx + int(24 * scale), by + int(9 * scale)), badge.upper(), font=f_badge, fill=(255, 255, 255, 255))

    ty = by + bh + int(34 * scale)
    lines = _wrap_text(draw, title, f_title, max_width=int(width * 0.50), max_lines=3)
    for ln in lines:
        draw.text((lx, ty), ln, font=f_title, fill=(248, 249, 252, 255))
        ty += int(98 * scale)

    sub_lines = _wrap_text(draw, subtitle, f_sub, max_width=int(width * 0.48), max_lines=2)
    ty += int(16 * scale)
    for sl in sub_lines:
        draw.text((lx, ty), sl, font=f_sub, fill=(198, 205, 218, 230))
        ty += int(48 * scale)

    return bg.convert("RGB")


def build_platform_metadata(
    *,
    title: str,
    summary: str,
    content_type: str,
    category: str = "Bilim & Gizem",
    language: str = "tr-TR",
) -> dict[str, Any]:
    """Generate clean, non-spammy Turkish platform-specific metadata for YouTube Shorts, Reels & TikTok."""
    clean_title = title.strip()[:92]
    is_story = content_type.upper() == "STORY_EPISODE"
    base_tags = (
        ["#kısafilm", "#etkileşimlihikaye", "#gizem", "#türkçe", "#seçiminisöyle"]
        if is_story
        else ["#bilim", "#keşif", "#kısabelgesel", "#türkçe", "#biliyormuydun"]
    )
    cta_line = (
        "Sence sonraki bölümde ne olmalı? Yorumlara A veya B yaz!"
        if is_story
        else "Bu konuda ne düşünüyorsun? Yorumlarda paylaş!"
    )
    return {
        "youtube_shorts": {
            "title": f"{clean_title} #shorts"[:98],
            "description": f"{summary.strip()}\n\n{cta_line}\n\n{' '.join(base_tags)} #shorts",
            "tags": [t.lstrip("#") for t in base_tags] + ["shorts", "viral factory"],
            "category_id": "28" if not is_story else "1",
            "made_for_kids": False,
            "ai_synthetic_disclosure": True,
        },
        "instagram_reels": {
            "caption": f"{clean_title}\n\n{summary.strip()}\n\n{cta_line}\n\n{' '.join(base_tags[:5])}",
            "cover_safe_zone": "1080x1920 (orta 1080x1080 profil ızgarası uyumlu)",
            "ai_label_recommended": True,
        },
        "tiktok": {
            "caption": f"{clean_title} — {cta_line} {' '.join(base_tags[:4])}"[:220],
            "allow_comments": True,
            "ai_generated_content_flag": True,
        },
        "language": language,
        "category": category,
    }


def generate_cover_banner_and_bundle(
    db: Session,
    *,
    video_path: Path,
    out_dir: Path,
    title: str,
    subtitle: str,
    content_type: str = "SINGLE",
    source_entity_id: str | None = None,
    badge_text: str | None = None,
    srt_path: Path | None = None,
    clean_frame_paths: list[Path] | None = None,
    qc_summary: dict[str, Any] | None = None,
    sources_list: list[dict[str, Any]] | None = None,
    voice_engine: str = "ema_lightning",
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Extract & score key video frames (preferring subtitle-free 3D shot posters!), render 3 covers + banners + ZIP."""
    cfg = settings or get_settings()
    if not video_path.is_file():
        raise FileNotFoundError(f"Video dosyası bulunamadı: {video_path}")
    out_dir.mkdir(parents=True, exist_ok=True)
    probe = _probe_video(video_path, cfg.resolved_ffprobe_bin)
    dur = max(1.0, float(probe["duration_sec"]))

    raw_frames: list[tuple[float, Path, dict[str, float], bool]] = []
    valid_clean = [Path(p) for p in (clean_frame_paths or []) if Path(p).is_file()]
    if len(valid_clean) >= 3:
        for idx, cp in enumerate(valid_clean):
            ts = round((idx + 0.5) * (dur / max(1, len(valid_clean))), 2)
            with Image.open(cp) as im:
                metrics = _score_frame_image(im)
            raw_frames.append((ts, cp, metrics, False))
    else:
        sample_fracs = (0.12, 0.28, 0.48, 0.68, 0.84)
        for idx, frac in enumerate(sample_fracs, start=1):
            ts = round(min(dur - 0.3, max(0.3, dur * frac)), 2)
            f_path = out_dir / f"_raw_frame_{idx}.png"
            subprocess.run(
                [
                    str(cfg.resolved_ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{ts:.2f}", "-i", str(video_path),
                    "-frames:v", "1", str(f_path),
                ],
                check=True,
            )
            if f_path.is_file():
                with Image.open(f_path) as im:
                    metrics = _score_frame_image(im)
                raw_frames.append((ts, f_path, metrics, True))

    raw_frames.sort(key=lambda r: r[2]["score"], reverse=True)
    top3 = raw_frames[:3]
    badge = badge_text or ("HİKÂYE BÖLÜMÜ" if content_type.upper() == "STORY_EPISODE" else "KEŞİF • TEKİL VİDEO")
    accents = [(232, 69, 69), (240, 138, 56), (62, 166, 255)]

    cover_candidates: list[dict[str, Any]] = []
    for i, (ts, f_path, metrics, _is_tmp) in enumerate(top3):
        cover_path = out_dir / f"cover_candidate_{i + 1}.jpg"
        with Image.open(f_path) as im:
            composed = _compose_vertical_cover(
                im,
                headline=title,
                badge_text=badge,
                sub_text=subtitle,
                accent_rgb=accents[i % len(accents)],
                style_variant=i,
            )
            composed.save(str(cover_path), "JPEG", quality=93, optimize=True)
        cover_candidates.append(
            {
                "index": i + 1,
                "label": f"Kapak Adayı {i + 1} ({ts:.1f}s)",
                "timestamp_sec": ts,
                "score": metrics["score"],
                "sharpness": metrics["sharpness"],
                "contrast": metrics["contrast"],
                "path": str(cover_path),
                "sha256": sha256_file(cover_path),
                "selected": i == 0,
            }
        )

    best_raw = top3[0][1]
    hero_banner_path = out_dir / "banner_hero_16x9.jpg"
    channel_banner_path = out_dir / "banner_channel_2560x1440.jpg"
    with Image.open(best_raw) as best_im:
        _compose_widescreen_banner(
            best_im, width=1920, height=1080, title=title, subtitle=subtitle, badge=badge
        ).save(str(hero_banner_path), "JPEG", quality=92, optimize=True)
        _compose_widescreen_banner(
            best_im, width=2560, height=1440, title=title, subtitle=subtitle, badge="CREATOR STUDIO 3.0"
        ).save(str(channel_banner_path), "JPEG", quality=90, optimize=True)

    # Clean up ONLY temporary extracted PNGs (never touch source shot posters!)
    for _, fp, _, is_tmp in raw_frames:
        if is_tmp:
            fp.unlink(missing_ok=True)

    platform_meta = build_platform_metadata(
        title=title, summary=subtitle, content_type=content_type, language="tr-TR"
    )
    ai_disclosure = {
        "contains_synthetic_voice": True,
        "contains_procedural_3d_animation": True,
        "voice_engine": voice_engine,
        "disclosure_label_tr": "Bu video yerel 3B animasyon ve yapay zekâ Türkçe seslendirme araçlarıyla üretilmiştir.",
    }
    rights_manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "video_origin": "local_procedural_blender_4_5",
        "audio_origin": f"local_tts_{voice_engine}_apache2_or_mit",
        "third_party_copyrighted_clips": False,
        "commercial_ready_assets": True,
    }

    metadata_json_path = out_dir / "publish_metadata.json"
    metadata_json_path.write_text(
        json.dumps(
            {
                "title": title,
                "subtitle": subtitle,
                "content_type": content_type,
                "probe": probe,
                "covers": cover_candidates,
                "hero_banner": str(hero_banner_path),
                "channel_banner": str(channel_banner_path),
                "platform_metadata": platform_meta,
                "ai_disclosure": ai_disclosure,
                "rights_manifest": rights_manifest,
                "qc_summary": qc_summary or {},
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    sources_payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "title": title,
        "content_type": content_type,
        "sources": sources_list or [
            {
                "type": "procedural_3d_engine",
                "name": "Blender 4.5 LTS Local Procedural Scene",
                "license": "First-party procedural scene; GPLv3 external render CLI",
            },
            {
                "type": "local_turkish_tts",
                "name": voice_engine,
                "license": "Open-source local weights (see THIRD_PARTY_NOTICES.txt)",
            },
        ],
    }
    sources_json_path = out_dir / "sources_list.json"
    sources_json_path.write_text(json.dumps(sources_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Build one-click verified ZIP publish_bundle
    zip_path = out_dir / "publish_bundle.zip"
    manifest_hashes: dict[str, str] = {}
    with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        files_to_pack: list[tuple[Path, str]] = [
            (video_path, "master.mp4"),
            (Path(cover_candidates[0]["path"]), "cover_selected_9x16.jpg"),
            (hero_banner_path, "banner_hero_16x9.jpg"),
            (channel_banner_path, "banner_channel_2560x1440.jpg"),
            (metadata_json_path, "publish_metadata.json"),
            (sources_json_path, "sources_list.json"),
        ]
        for cc in cover_candidates:
            files_to_pack.append((Path(cc["path"]), f"covers/{Path(cc['path']).name}"))
        if srt_path and srt_path.is_file():
            files_to_pack.append((srt_path, "subtitles_tr.srt"))

        for src, arcname in files_to_pack:
            if src.is_file():
                zf.write(str(src), arcname=arcname)
                manifest_hashes[arcname] = sha256_file(src)
        zf.writestr("SHA256_MANIFEST.json", json.dumps(manifest_hashes, indent=2, ensure_ascii=False))

    bundle = PublishBundle(
        content_type=content_type.upper(),
        source_entity_id=source_entity_id,
        title=title[:240],
        language="tr-TR",
        video_path=str(video_path),
        video_sha256=sha256_file(video_path),
        duration_sec=probe["duration_sec"],
        resolution=f"{probe['width']}x{probe['height']}",
        cover_candidates_json=cover_candidates,
        selected_cover_path=cover_candidates[0]["path"],
        selected_cover_sha256=cover_candidates[0]["sha256"],
        banner_path=str(hero_banner_path),
        platform_metadata_json=platform_meta,
        ai_disclosure_json=ai_disclosure,
        rights_manifest_json=rights_manifest,
        qc_summary_json=qc_summary or {},
        export_zip_path=str(zip_path),
        status="ready",
    )
    db.add(bundle)
    db.flush()
    record_audit(
        db,
        action="publish_bundle.create",
        entity_type="publish_bundle",
        entity_id=bundle.id,
        actor=actor,
        detail={"content_type": bundle.content_type, "duration_sec": bundle.duration_sec, "covers": len(cover_candidates)},
    )
    db.commit()

    return {
        "id": bundle.id,
        "content_type": bundle.content_type,
        "title": bundle.title,
        "duration_sec": bundle.duration_sec,
        "resolution": bundle.resolution,
        "video_path": bundle.video_path,
        "video_sha256": bundle.video_sha256,
        "cover_candidates": cover_candidates,
        "selected_cover_path": bundle.selected_cover_path,
        "banner_path": bundle.banner_path,
        "channel_banner_path": str(channel_banner_path),
        "platform_metadata": platform_meta,
        "ai_disclosure": ai_disclosure,
        "rights_manifest": rights_manifest,
        "export_zip_path": bundle.export_zip_path,
        "export_zip_sha256": sha256_file(zip_path),
        "status": bundle.status,
    }
