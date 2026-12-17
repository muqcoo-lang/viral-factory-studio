"""Broadcast 2D Motion Graphics Renderer (0 MB VRAM) — Viral Factory AI Studio 4.1.

True 1080x1920 (9:16) and 1920x1080 (16:9) 30fps broadcast motion graphics engine
running 100% on CPU (0 MB GPU VRAM), encoding atomically via FFmpeg ``libx264``.

Backends:
1. ``pillow`` (default): High-craft Pillow + NumPy vector compositor with cubic/quintic/spring
   easing, subtle film grain, radial vignette, soft drop shadows, and native Windows UTF-8
   Turkish typography (``Segoe UI`` / ``Bahnschrift`` / ``Georgia`` / ``Arial``).
2. ``chrome_card`` (optional): Headless Chrome HTML/SVG/CSS high-res editorial card rasterizer
   (using local ``C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe`` when available)
   composited with smooth 30fps camera motion & clean fallback to the Pillow compositor.

All 7 Viral Broadcast Templates:
- ``map_zoom``       : Johnny Harris style stylized world/Turkey vector map, camera zoom, pulsing pin & route arc
- ``doc_highlight``  : Vox style tilted archival article card with animated amber highlighter sweep & zoom
- ``comparison_ab``  : Split-screen A vs B animated bar/stat duel with glowing winner callout
- ``myth_vs_fact``   : Two-phase red "YANILGI" strikethrough slam -> emerald "GERÇEK" reveal
- ``countdown_top5`` : Bold animated numeric rank badge + metric bar + editorial title
- ``biography_card`` : 60s Biography portrait timeline bar, birth/era milestones & quote callout
- ``news_brief``     : Dark-cinema breaking news ticker, stat counter roll-up & source badge

Plus optional **2D Talking Mascot overlay** synced frame-by-frame to narration WAV RMS envelope
with smooth mouth aperture animation and natural periodic blinking, strictly inside 9:16 safe zones
(top >= 14%, bottom >= 22%, right >= 14% clear).
"""

from __future__ import annotations

import html
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from vf_core.config import get_settings
from vf_core.security import sha256_file


class Broadcast2DError(RuntimeError):
    """Raised when broadcast 2D scene rendering or FFmpeg encoding fails."""


BROADCAST_TEMPLATES: tuple[str, ...] = (
    "map_zoom",
    "doc_highlight",
    "comparison_ab",
    "myth_vs_fact",
    "countdown_top5",
    "biography_card",
    "news_brief",
)

DEFAULT_CHROME_PATH = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")

_FONT_FAMILIES: dict[str, list[Path]] = {
    "bold": [
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\bahnschrift.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
    ],
    "display": [
        Path(r"C:\Windows\Fonts\bahnschrift.ttf"),
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
    ],
    "regular": [
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ],
    "serif": [
        Path(r"C:\Windows\Fonts\georgia.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
    ],
    "serif_bold": [
        Path(r"C:\Windows\Fonts\georgiab.ttf"),
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
    ],
    "serif_italic": [
        Path(r"C:\Windows\Fonts\georgiai.ttf"),
        Path(r"C:\Windows\Fonts\segoeuii.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
    ],
    "mono": [
        Path(r"C:\Windows\Fonts\consolab.ttf"),
        Path(r"C:\Windows\Fonts\consola.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
    ],
}

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def list_broadcast_templates() -> list[dict[str, str]]:
    """Return metadata for all 7 supported broadcast 2D motion templates."""
    return [
        {"id": "map_zoom", "label_tr": "Harita Yakınlaştırma (Johnny Harris)", "category": "geography"},
        {"id": "doc_highlight", "label_tr": "Arşiv Belge Vurgusu (Vox)", "category": "documentary"},
        {"id": "comparison_ab", "label_tr": "A vs B Karşılaştırma Düellosu", "category": "analytics"},
        {"id": "myth_vs_fact", "label_tr": "Yanılgı vs Gerçek (2 Fazlı)", "category": "fact_check"},
        {"id": "countdown_top5", "label_tr": "Top 5 Geri Sayım Kartı", "category": "listicle"},
        {"id": "biography_card", "label_tr": "60 sn Biyografi & Zaman Çizelgesi", "category": "biography"},
        {"id": "news_brief", "label_tr": "Son Dakika Haber Özeti", "category": "news"},
    ]


def _tr_upper(text: str) -> str:
    return (text or "").replace("i", "İ").replace("ı", "I").upper()


def _load_font(style: str, size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    sz = max(10, int(size_px))
    key = (style, sz)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    for candidate in _FONT_FAMILIES.get(style, _FONT_FAMILIES["regular"]):
        if candidate.is_file():
            try:
                fnt = ImageFont.truetype(str(candidate), size=sz)
                _FONT_CACHE[key] = fnt
                return fnt
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_to_rgb(color_hex: str, fallback: tuple[int, int, int] = (245, 183, 73)) -> tuple[int, int, int]:
    raw = (color_hex or "").strip().lstrip("#")
    if len(raw) == 6 and re.fullmatch(r"[0-9A-Fa-f]{6}", raw):
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    return fallback


def _clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else x)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _ease_out_cubic(t: float) -> float:
    u = _clamp01(t)
    return 1.0 - (1.0 - u) ** 3


def _ease_in_out_cubic(t: float) -> float:
    u = _clamp01(t)
    return 4.0 * u * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0


def _ease_out_quint(t: float) -> float:
    u = _clamp01(t)
    return 1.0 - (1.0 - u) ** 5


def _ease_out_back(t: float, overshoot: float = 1.6) -> float:
    u = _clamp01(t)
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((u - 1.0) ** 3) + overshoot * ((u - 1.0) ** 2)


def _spring_damped(t: float, *, stiffness: float = 18.0, damping: float = 6.2) -> float:
    """Critically/under-damped spring curve converging cleanly to 1.0."""
    u = _clamp01(t)
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    return 1.0 - math.exp(-damping * u) * math.cos(stiffness * u)


def _impact_shake_px(elapsed: float, amplitude: float = 14.0, decay: float = 18.0, freq: float = 52.0) -> tuple[int, int]:
    if elapsed < 0.0 or elapsed > 0.35:
        return (0, 0)
    env = math.exp(-decay * elapsed)
    dx = round(math.sin(freq * elapsed) * amplitude * env)
    dy = round(math.cos(freq * 1.17 * elapsed) * amplitude * 0.55 * env)
    return (dx, dy)


def _resolve_ffmpeg(ffmpeg_bin: Path | None = None) -> Path:
    exe = Path(ffmpeg_bin) if ffmpeg_bin else get_settings().resolved_ffmpeg_bin
    if exe.is_file():
        return exe
    which = shutil.which("ffmpeg")
    if which:
        return Path(which)
    raise Broadcast2DError(f"FFmpeg binary not found at: {exe}")


def _resolve_chrome(chrome_bin: Path | None = None) -> Path | None:
    if chrome_bin and Path(chrome_bin).is_file():
        return Path(chrome_bin)
    env_chrome = os.environ.get("CHROME_PATH")
    if env_chrome and Path(env_chrome).is_file():
        return Path(env_chrome)
    if DEFAULT_CHROME_PATH.is_file():
        return DEFAULT_CHROME_PATH
    which = shutil.which("chrome") or shutil.which("google-chrome")
    return Path(which) if which else None


def is_headless_chrome_available(chrome_bin: Path | None = None) -> bool:
    """Return True if local Headless Chrome is installed for optional HTML/SVG editorial cards."""
    return _resolve_chrome(chrome_bin) is not None


def render_chrome_editorial_card(
    html_content: str,
    out_png: Path,
    width: int = 920,
    height: int = 1120,
    *,
    chrome_bin: Path | None = None,
    timeout_sec: float = 18.0,
) -> Path:
    """Render an HTML/SVG/CSS editorial card to high-res PNG via local Headless Chrome."""
    chrome = _resolve_chrome(chrome_bin)
    if chrome is None:
        raise Broadcast2DError("Headless Chrome kurulu değil.")
    out_path = Path(out_png).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_png = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.png")

    with tempfile.TemporaryDirectory(prefix="vf_chrome_card_") as tmp_dir:
        html_file = Path(tmp_dir) / "card.html"
        html_file.write_text(html_content, encoding="utf-8")
        file_url = html_file.resolve().as_uri()
        cmd = [
            str(chrome),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-software-rasterizer",
            "--hide-scrollbars",
            "--default-background-color=00000000",
            f"--window-size={int(width)},{int(height)}",
            f"--screenshot={tmp_png}",
            file_url,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            shell=False,
            check=False,
        )
        if proc.returncode != 0 or not tmp_png.is_file() or tmp_png.stat().st_size < 256:
            tmp_png.unlink(missing_ok=True)
            raise Broadcast2DError(f"Headless Chrome kart render başarısız: {proc.stderr[-300:]}")
    os.replace(tmp_png, out_path)
    return out_path


def _parse_resolution(aspect_ratio: str) -> tuple[int, int]:
    ar = (aspect_ratio or "9:16").strip().lower()
    if ar in ("9:16", "portrait", "vertical", "shorts"):
        return (1080, 1920)
    if ar in ("16:9", "landscape", "horizontal", "widescreen"):
        return (1920, 1080)
    if ar in ("1:1", "square"):
        return (1080, 1080)
    m = re.fullmatch(r"(\d{3,4})x(\d{3,4})", ar)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        return (w - (w % 2), h - (h % 2))
    return (1080, 1920)


def _compute_safe_zone(width: int, height: int) -> dict[str, int]:
    """Compute pixel-exact safe zone respecting TikTok/Reels/Shorts HUDs (top 14%, bottom 22%, right 14%)."""
    if height > width:
        left = round(width * 0.065)
        right = round(width * 0.855)   # 14.5% right clear
        top = round(height * 0.145)    # 14.5% top clear
        bottom = round(height * 0.775) # 22.5% bottom clear
    else:
        left = round(width * 0.06)
        right = round(width * 0.94)
        top = round(height * 0.08)
        bottom = round(height * 0.91)
    return {
        "left": left,
        "right": right,
        "top": top,
        "bottom": bottom,
        "width": right - left,
        "height": bottom - top,
        "cx": (left + right) // 2,
        "cy": (top + bottom) // 2,
    }


def _resolve_brand_palette(brand_kit: dict[str, Any] | None) -> dict[str, Any]:
    bk = brand_kit or {}
    return {
        "brand_name": str(bk.get("brand_name") or bk.get("name") or "VIRAL FACTORY STUDIO").strip(),
        "bg_top": _hex_to_rgb(str(bk.get("bg_top_hex") or bk.get("bg_color") or "#090D16"), (9, 13, 22)),
        "bg_bottom": _hex_to_rgb(str(bk.get("bg_bottom_hex") or "#121B2E"), (18, 27, 46)),
        "surface": _hex_to_rgb(str(bk.get("surface_hex") or "#172236"), (23, 34, 54)),
        "accent": _hex_to_rgb(str(bk.get("primary_color") or bk.get("accent_hex") or "#F5B749"), (245, 183, 73)),
        "secondary": _hex_to_rgb(str(bk.get("secondary_color") or bk.get("secondary_accent_hex") or "#38BDF8"), (56, 189, 248)),
        "text_primary": _hex_to_rgb(str(bk.get("text_color") or bk.get("text_primary_hex") or "#F8FAFC"), (248, 250, 252)),
        "text_muted": _hex_to_rgb(str(bk.get("text_muted_hex") or "#94A3B8"), (148, 163, 184)),
        "emerald": (16, 185, 129),
        "crimson": (239, 68, 68),
    }


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 4,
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
    used = sum(len(ln.split()) for ln in lines)
    if used < len(words) and lines:
        lines[-1] = lines[-1].rstrip(".,;:") + "…"
    return lines[:max_lines]


def _make_studio_backdrop(
    width: int,
    height: int,
    bg_top: tuple[int, int, int],
    bg_bottom: tuple[int, int, int],
    glow_rgb: tuple[int, int, int],
    *,
    glow_pos: tuple[float, float] = (0.5, 0.38),
    glow_strength: float = 0.16,
    vignette_strength: float = 0.42,
) -> Image.Image:
    """Precompute studio vertical gradient + radial key light + cinematic vignette once per scene."""
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    top_arr = np.array(bg_top, dtype=np.float32)
    bot_arr = np.array(bg_bottom, dtype=np.float32)
    glw_arr = np.array(glow_rgb, dtype=np.float32)

    base = top_arr * (1.0 - y[:, :, None]) + bot_arr * y[:, :, None]
    dx = (x - glow_pos[0]) * (1.3 if height > width else 1.0)
    dy = (y - glow_pos[1]) * (1.0 if height > width else 1.4)
    glow = np.exp(-(dx * dx + dy * dy) * 3.4)[:, :, None] * glow_strength
    col = base * (1.0 - glow) + glw_arr * glow

    # Cinema vignette darkening corners cleanly
    vx = (x - 0.5) * 2.0
    vy = (y - 0.5) * 2.0
    vr2 = np.clip((vx * vx + vy * vy) * 0.5, 0.0, 1.4)
    vig = 1.0 - vignette_strength * (vr2 ** 1.35)
    col = np.clip(col * vig[:, :, None], 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(col, mode="RGB")


def _precompute_grain_bank(width: int, height: int, count: int = 6, strength: int = 7) -> list[np.ndarray]:
    """Build a small cyclic bank of organic monochrome film grain int16 deltas (fast per-frame blend)."""
    rng = np.random.default_rng(4109)
    # Tile a 360x360 organic grain patch so memory & init stay tiny (< 30 ms)
    patch_sz = 360
    reps_y = (height // patch_sz) + 2
    reps_x = (width // patch_sz) + 2
    bank: list[np.ndarray] = []
    for _ in range(count):
        p = rng.normal(0.0, strength * 0.45, size=(patch_sz, patch_sz)).astype(np.int16)
        tiled = np.tile(p, (reps_y, reps_x))[:height, :width]
        bank.append(tiled[:, :, None])
    return bank


def _apply_film_grain(img: Image.Image, grain_delta: np.ndarray) -> bytes:
    """Apply subtle film grain and return contiguous RGB24 bytes for FFmpeg stdin."""
    arr = np.asarray(img, dtype=np.int16)
    out = np.clip(arr + grain_delta, 0, 255).astype(np.uint8)
    return out.tobytes()


def _paste_soft_shadow_box(
    canvas: Image.Image,
    bbox: tuple[int, int, int, int],
    *,
    radius: int = 24,
    offset: tuple[int, int] = (0, 16),
    blur_radius: int = 22,
    alpha: int = 135,
) -> None:
    """Fast 1/4-resolution Gaussian soft drop shadow pasted onto an RGBA canvas."""
    x0, y0, x1, y1 = bbox
    pad = blur_radius * 2 + 8
    sx0, sy0 = max(0, x0 + offset[0] - pad), max(0, y0 + offset[1] - pad)
    sx1, sy1 = min(canvas.width, x1 + offset[0] + pad), min(canvas.height, y1 + offset[1] + pad)
    sw, sh = sx1 - sx0, sy1 - sy0
    if sw <= 8 or sh <= 8:
        return
    ds = 4
    dw, dh = max(4, sw // ds), max(4, sh // ds)
    sh_img = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sh_img)
    rx0 = (x0 + offset[0] - sx0) / ds
    ry0 = (y0 + offset[1] - sy0) / ds
    rx1 = (x1 + offset[0] - sx0) / ds
    ry1 = (y1 + offset[1] - sy0) / ds
    sdraw.rounded_rectangle([rx0, ry0, rx1, ry1], radius=max(2, radius // ds), fill=(4, 6, 12, alpha))
    sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=max(1.5, blur_radius / ds)))
    sh_up = sh_img.resize((sw, sh), Image.Resampling.BILINEAR)
    canvas.alpha_composite(sh_up, dest=(sx0, sy0))


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    *,
    bg_rgba: tuple[int, int, int, int],
    text_rgba: tuple[int, int, int, int] = (255, 255, 255, 255),
    border_rgba: tuple[int, int, int, int] | None = None,
    pad_x: int = 24,
    pad_y: int = 11,
    dot_rgba: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    bb = draw.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    dot_extra = (18 if dot_rgba is not None else 0)
    pw = tw + pad_x * 2 + dot_extra
    ph = th + pad_y * 2
    draw.rounded_rectangle(
        [x, y, x + pw, y + ph],
        radius=ph // 2,
        fill=bg_rgba,
        outline=border_rgba,
        width=2 if border_rgba else 0,
    )
    tx = x + pad_x
    if dot_rgba is not None:
        dr = max(4, ph // 5)
        dcx = x + pad_x + dr
        dcy = y + ph // 2
        draw.ellipse([dcx - dr, dcy - dr, dcx + dr, dcy + dr], fill=dot_rgba)
        tx = dcx + dr + 10
    draw.text((tx - bb[0], y + (ph - th) // 2 - bb[1]), text, font=font, fill=text_rgba)
    return (pw, ph)


# ---------------------------------------------------------------------------
# 2D Talking Mascot Overlay (RMS Audio Envelope Sync + Natural Eye Blink)
# ---------------------------------------------------------------------------

def _extract_audio_rms_envelope(wav_path: Path, total_frames: int, fps: int) -> np.ndarray:
    """Compute normalized per-frame [0.0..1.0] speech envelope from a WAV file."""
    p = Path(wav_path).resolve()
    if not p.is_file():
        return np.zeros(total_frames, dtype=np.float32)

    samples: np.ndarray
    sr: int
    try:
        import soundfile as sf

        data, sr = sf.read(str(p), dtype="float32")
        samples = data.mean(axis=1) if data.ndim > 1 else data
    except Exception:
        with wave.open(str(p), "rb") as wf:
            sr = wf.getframerate()
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())
            dtype = np.int16 if sw == 2 else np.uint8
            arr = np.frombuffer(raw, dtype=dtype).astype(np.float32)
            if sw == 2:
                arr /= 32768.0
            else:
                arr = (arr - 128.0) / 128.0
            if n_ch > 1:
                arr = arr.reshape(-1, n_ch).mean(axis=1)
            samples = arr

    if samples.size == 0 or sr <= 0:
        return np.zeros(total_frames, dtype=np.float32)

    spf = max(1, int(round(sr / float(fps))))
    raw_rms = np.zeros(total_frames, dtype=np.float32)
    for fi in range(total_frames):
        s0 = fi * spf
        if s0 >= samples.size:
            break
        seg = samples[s0 : min(samples.size, s0 + spf)]
        raw_rms[fi] = float(np.sqrt(np.mean(seg * seg)))

    # Robust 95th percentile normalization + noise floor gate
    ref = float(np.percentile(raw_rms, 95)) if np.any(raw_rms > 1e-6) else 0.1
    ref = max(ref, 0.025)
    norm = np.clip((raw_rms - ref * 0.08) / (ref * 0.92), 0.0, 1.0)

    # Smooth attack/release follower so mouth motion looks organic, never jittery
    smoothed = np.zeros_like(norm)
    cur = 0.0
    for i in range(total_frames):
        target = float(norm[i])
        alpha = 0.52 if target > cur else 0.28
        cur = cur + alpha * (target - cur)
        smoothed[i] = cur
    return smoothed


def _draw_talking_mascot(
    canvas: Image.Image,
    *,
    safe: dict[str, int],
    scale: float,
    t_sec: float,
    rms_level: float,
    accent_rgb: tuple[int, int, int],
) -> None:
    """Draw a minimal stylized vector studio avatar in bottom-left safe zone synced to narration."""
    r = max(44, round(62 * scale))
    cx = safe["left"] + r + round(10 * scale)
    cy = safe["bottom"] - r - round(16 * scale)
    bob_y = round(math.sin(t_sec * 4.2) * (2.5 + 3.0 * rms_level) * scale)
    cy_anim = cy + bob_y

    draw = ImageDraw.Draw(canvas, "RGBA")

    # Reactive glowing outer studio halo ring
    halo_r = int(r * (1.10 + 0.14 * rms_level))
    halo_alpha = int(55 + 125 * rms_level)
    draw.ellipse(
        [cx - halo_r, cy_anim - halo_r, cx + halo_r, cy_anim + halo_r],
        outline=(*accent_rgb, halo_alpha),
        width=max(3, round(4 * scale)),
    )

    # Dark glass circular studio badge backdrop
    draw.ellipse(
        [cx - r, cy_anim - r, cx + r, cy_anim + r],
        fill=(14, 20, 34, 232),
        outline=(255, 255, 255, 65),
        width=max(2, round(2.5 * scale)),
    )

    # Stylized studio shoulders silhouette
    sh_w = int(r * 0.72)
    sh_h = int(r * 0.42)
    draw.pieslice(
        [cx - sh_w, cy_anim + int(r * 0.26), cx + sh_w, cy_anim + int(r * 0.26) + sh_h * 2],
        start=195,
        end=345,
        fill=(*accent_rgb, 215),
    )

    # Minimal studio headphone arc
    hp_r = int(r * 0.56)
    draw.arc(
        [cx - hp_r, cy_anim - int(r * 0.62), cx + hp_r, cy_anim + int(r * 0.44)],
        start=188,
        end=352,
        fill=(226, 232, 240, 225),
        width=max(4, round(5 * scale)),
    )
    # Ear cups
    cup_w, cup_h = max(7, round(9 * scale)), max(14, round(18 * scale))
    for side in (-1, 1):
        ex = cx + side * int(r * 0.50)
        ey = cy_anim - int(r * 0.08)
        draw.rounded_rectangle(
            [ex - cup_w // 2, ey - cup_h // 2, ex + cup_w // 2, ey + cup_h // 2],
            radius=max(3, cup_w // 2),
            fill=(*accent_rgb, 255),
        )

    # Clean geometric head
    head_r = int(r * 0.42)
    head_cy = cy_anim - int(r * 0.12)
    draw.ellipse(
        [cx - head_r, head_cy - head_r, cx + head_r, head_cy + head_r],
        fill=(242, 224, 205, 255),
        outline=(255, 255, 255, 80),
        width=max(1, round(1.5 * scale)),
    )

    # Natural periodic blinking every ~3.2s (140ms closed blink)
    blink_cycle = t_sec % 3.25
    is_blinking = 2.95 <= blink_cycle <= 3.10
    eye_dx = int(head_r * 0.36)
    eye_y = head_cy - int(head_r * 0.10)
    eye_r = max(3, round(4.5 * scale))
    for side in (-1, 1):
        ex = cx + side * eye_dx
        if is_blinking:
            draw.line(
                [(ex - eye_r, eye_y), (ex + eye_r, eye_y)],
                fill=(18, 24, 38, 245),
                width=max(2, round(2.5 * scale)),
            )
        else:
            draw.ellipse([ex - eye_r, eye_y - eye_r, ex + eye_r, eye_y + eye_r], fill=(18, 24, 38, 255))
            # Subtle catchlight dot
            cr = max(1, eye_r // 3)
            draw.ellipse([ex - eye_r // 2, eye_y - eye_r // 2, ex - eye_r // 2 + cr, eye_y - eye_r // 2 + cr], fill=(255, 255, 255, 220))

    # Audio-synced mouth aperture (smooth transition from closed smile -> open talking shape)
    mouth_y = head_cy + int(head_r * 0.36)
    mouth_w = int(head_r * (0.36 + 0.16 * rms_level))
    mouth_h = int(head_r * (0.06 + 0.34 * rms_level))
    if rms_level < 0.08:
        draw.arc(
            [cx - mouth_w, mouth_y - int(head_r * 0.18), cx + mouth_w, mouth_y + int(head_r * 0.14)],
            start=15,
            end=165,
            fill=(42, 32, 36, 235),
            width=max(2, round(2.8 * scale)),
        )
    else:
        draw.rounded_rectangle(
            [cx - mouth_w, mouth_y - mouth_h // 2, cx + mouth_w, mouth_y + mouth_h // 2],
            radius=max(3, mouth_h // 2),
            fill=(32, 20, 28, 245),
            outline=(180, 95, 95, 190),
            width=max(1, round(1.5 * scale)),
        )
        # Subtle upper teeth bar when speaking clearly
        if rms_level > 0.35:
            tw = int(mouth_w * 0.65)
            th = max(2, int(mouth_h * 0.25))
            draw.rectangle(
                [cx - tw, mouth_y - mouth_h // 2 + 1, cx + tw, mouth_y - mouth_h // 2 + 1 + th],
                fill=(248, 250, 252, 235),
            )


# ---------------------------------------------------------------------------
# Stylized World & Turkey Vector Map Geometry (for `map_zoom`)
# ---------------------------------------------------------------------------

# Stylized simplified coastline polygons in (longitude, latitude) degrees
_MAP_LANDMASSES: dict[str, list[tuple[float, float]]] = {
    # Detailed recognizable Turkey (Anatolia + Thrace)
    "turkey_anatolia": [
        (26.2, 40.1), (27.3, 40.5), (28.9, 41.2), (31.2, 41.2), (33.5, 42.0),
        (35.2, 42.0), (36.8, 41.3), (39.7, 41.0), (41.6, 41.5), (43.5, 41.1),
        (44.8, 39.7), (44.2, 38.0), (44.5, 37.2), (42.4, 37.1), (40.2, 37.1),
        (37.8, 36.7), (36.6, 36.0), (36.0, 36.8), (34.6, 36.8), (33.0, 36.1),
        (31.8, 36.6), (30.4, 36.2), (28.8, 36.7), (27.2, 37.0), (26.4, 38.4),
        (26.1, 39.5),
    ],
    "turkey_thrace": [
        (26.0, 40.6), (26.6, 41.7), (28.0, 42.0), (29.0, 41.2), (27.4, 40.9), (26.2, 40.4),
    ],
    "cyprus": [
        (32.3, 35.1), (33.0, 35.3), (34.6, 35.7), (34.0, 35.0), (33.0, 34.7),
    ],
    "greece_balkans": [
        (19.5, 42.5), (22.0, 44.5), (26.5, 44.0), (28.5, 43.2), (27.8, 42.0),
        (26.0, 40.8), (24.0, 40.4), (22.8, 39.0), (24.0, 37.7), (22.5, 36.6),
        (21.2, 37.6), (20.2, 39.4), (19.3, 40.8),
    ],
    "italy": [
        (7.5, 44.0), (9.5, 46.2), (13.6, 45.8), (12.5, 44.1), (15.8, 41.8),
        (18.4, 40.2), (16.4, 38.1), (15.6, 38.1), (13.8, 40.9), (10.3, 43.8),
    ],
    "western_central_europe": [
        (-9.2, 37.0), (-9.0, 43.2), (-1.5, 43.5), (-4.5, 48.4), (2.2, 51.0),
        (8.5, 54.0), (10.5, 57.5), (14.5, 54.2), (21.0, 54.8), (28.0, 60.0),
        (40.0, 65.0), (50.0, 62.0), (48.0, 46.5), (39.5, 47.0), (36.5, 45.2),
        (33.5, 44.6), (30.5, 46.2), (28.6, 44.2), (22.0, 44.6), (13.7, 45.8),
        (7.5, 44.0), (3.2, 42.5), (-0.5, 38.3), (-5.5, 36.0),
    ],
    "uk_ireland": [
        (-5.5, 50.1), (-3.0, 54.5), (-5.0, 58.6), (-1.8, 57.6), (1.7, 52.6), (1.3, 51.1),
    ],
    "scandinavia": [
        (5.0, 59.0), (10.5, 64.0), (20.0, 70.0), (31.0, 70.0), (29.0, 60.5),
        (21.0, 60.5), (18.5, 59.2), (13.0, 55.5), (10.8, 59.5),
    ],
    "middle_east_caucasus": [
        (36.0, 36.8), (37.8, 36.7), (42.4, 37.1), (44.5, 37.2), (48.8, 38.5),
        (49.5, 40.5), (46.0, 43.5), (40.5, 43.8), (41.6, 41.5), (43.5, 41.1),
        (44.8, 39.7), (53.5, 37.0), (61.0, 35.5), (61.5, 25.2), (56.2, 26.2),
        (59.8, 22.4), (53.0, 16.5), (43.5, 12.6), (39.2, 21.5), (34.8, 29.5),
        (35.8, 33.8),
    ],
    "north_africa": [
        (-17.0, 14.8), (-13.0, 27.5), (-5.8, 35.8), (3.0, 36.8), (11.0, 37.0),
        (11.5, 33.0), (20.0, 32.5), (25.2, 31.6), (32.3, 31.3), (34.5, 28.0),
        (43.2, 11.6), (51.0, 11.8), (40.5, -5.0), (32.0, -26.0), (18.5, -34.2),
        (11.8, -16.0), (8.8, 4.0), (-8.0, 4.8),
    ],
    "asia_main": [
        (50.0, 62.0), (75.0, 72.0), (135.0, 70.0), (168.0, 65.0), (140.0, 52.0),
        (130.0, 35.0), (121.5, 31.0), (109.0, 19.5), (104.0, 1.5), (97.0, 16.5),
        (88.0, 22.0), (77.5, 8.0), (68.0, 23.5), (61.5, 25.2), (61.0, 35.5),
        (53.5, 37.0), (50.0, 46.0),
    ],
    "north_america": [
        (-165.0, 64.0), (-135.0, 69.0), (-85.0, 68.0), (-55.0, 52.0), (-70.0, 42.0),
        (-81.0, 25.0), (-97.0, 25.5), (-87.0, 14.0), (-79.0, 9.0), (-105.0, 20.0),
        (-124.5, 40.0), (-135.0, 58.0),
    ],
    "south_america": [
        (-79.0, 9.0), (-61.0, 10.5), (-35.0, -6.0), (-41.0, -23.0), (-57.0, -38.0),
        (-68.0, -55.0), (-75.0, -45.0), (-71.5, -18.0), (-81.0, -4.5),
    ],
    "australia": [
        (114.0, -22.0), (130.0, -12.0), (143.0, -11.0), (153.5, -28.0),
        (147.0, -38.5), (135.0, -34.0), (115.0, -34.0),
    ],
}


def _project_lonlat(
    lon: float,
    lat: float,
    *,
    center_lon: float,
    center_lat: float,
    zoom_deg_w: float,
    width: int,
    height: int,
) -> tuple[float, float]:
    """Local Mercator-aspect projection centered cleanly on ``(center_lon, center_lat)``."""
    cos_lat = max(0.35, math.cos(math.radians(center_lat)))
    px_per_deg_x = width / max(2.0, zoom_deg_w)
    px_per_deg_y = px_per_deg_x / cos_lat
    x = width * 0.5 + (lon - center_lon) * px_per_deg_x
    y = height * 0.46 - (lat - center_lat) * px_per_deg_y
    return (x, y)


# ---------------------------------------------------------------------------
# Template Renderers (7 Broadcast Engines)
# ---------------------------------------------------------------------------

def _render_map_zoom_frame(
    backdrop: Image.Image,
    *,
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    t_sec: float,
    scale: float,
) -> Image.Image:
    """Template 1: Johnny Harris style stylized vector map with zoom, pulsing pin & route arc."""
    w, h = backdrop.size
    img = backdrop.copy().convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")
    accent = palette["accent"]
    secondary = palette["secondary"]
    txt_pri = palette["text_primary"]
    txt_mut = palette["text_muted"]

    target_lat = float(spec.get("target_lat", 41.0082))
    target_lon = float(spec.get("target_lon", 28.9784))
    origin_lat = float(spec.get("origin_lat", 39.9334 if abs(target_lon - 28.9784) < 5 else 41.0082))
    origin_lon = float(spec.get("origin_lon", 32.8597 if abs(target_lon - 28.9784) < 5 else 28.9784))
    start_lat = float(spec.get("start_lat", (target_lat + origin_lat) * 0.5 + 2.5))
    start_lon = float(spec.get("start_lon", (target_lon + origin_lon) * 0.5))

    zoom_ease = _ease_in_out_cubic(min(1.0, u / 0.78))
    cur_lon = _lerp(start_lon, target_lon, zoom_ease) + math.sin(u * math.pi * 2.0) * 0.18
    cur_lat = _lerp(start_lat, target_lat, zoom_ease) + math.cos(u * math.pi * 1.5) * 0.10
    start_span = float(spec.get("start_span_deg", 62.0))
    end_span = float(spec.get("end_span_deg", 19.5))
    cur_span = _lerp(start_span, end_span, zoom_ease)

    # 1. Cartographic lat/lon graticule grid
    step = 10 if cur_span > 35 else 5
    min_lon = int(cur_lon - cur_span) // step * step - step
    max_lon = int(cur_lon + cur_span) // step * step + step
    min_lat = max(-70, int(cur_lat - cur_span) // step * step - step)
    max_lat = min(75, int(cur_lat + cur_span) // step * step + step)

    for glon in range(min_lon, max_lon + 1, step):
        p0 = _project_lonlat(glon, min_lat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
        p1 = _project_lonlat(glon, max_lat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
        draw.line([p0, p1], fill=(148, 178, 215, 30), width=max(1, round(1.2 * scale)))
    for glat in range(min_lat, max_lat + 1, step):
        p0 = _project_lonlat(min_lon, glat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
        p1 = _project_lonlat(max_lon, glat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
        draw.line([p0, p1], fill=(148, 178, 215, 30), width=max(1, round(1.2 * scale)))

    # 2. Vector landmasses with highlighted Turkey / focus region
    highlight_turkey = bool(spec.get("highlight_turkey", 25.0 <= target_lon <= 45.0 and 35.0 <= target_lat <= 43.0))
    for region_name, coords in _MAP_LANDMASSES.items():
        pts = [
            _project_lonlat(lon, lat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
            for lon, lat in coords
        ]
        is_focus = highlight_turkey and region_name.startswith("turkey_")
        fill_col = (34, 52, 76, 235) if is_focus else (22, 34, 52, 220)
        outline_col = (*accent, 215) if is_focus else (74, 102, 136, 165)
        draw.polygon(pts, fill=fill_col)
        draw.line(pts + [pts[0]], fill=outline_col, width=max(2, round((3.2 if is_focus else 1.8) * scale)))

    # 3. Animated glowing parabolic route arc (origin -> target)
    ox, oy = _project_lonlat(origin_lon, origin_lat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
    tx, ty = _project_lonlat(target_lon, target_lat, center_lon=cur_lon, center_lat=cur_lat, zoom_deg_w=cur_span, width=w, height=h)
    arc_prog = _ease_out_cubic(min(1.0, max(0.0, (u - 0.14) / 0.52)))
    if arc_prog > 0.01:
        mx = (ox + tx) * 0.5
        dist_px = math.hypot(tx - ox, ty - oy)
        my = (oy + ty) * 0.5 - max(55.0 * scale, dist_px * 0.28)
        n_seg = 42
        steps = max(2, int(n_seg * arc_prog))
        arc_pts: list[tuple[float, float]] = []
        for si in range(steps + 1):
            s = (si / float(n_seg))
            px = (1 - s) ** 2 * ox + 2 * (1 - s) * s * mx + (s ** 2) * tx
            py = (1 - s) ** 2 * oy + 2 * (1 - s) * s * my + (s ** 2) * ty
            arc_pts.append((px, py))
        # Outer soft glow + bright core line
        draw.line(arc_pts, fill=(*accent, 75), width=max(8, round(13 * scale)))
        draw.line(arc_pts, fill=(*accent, 245), width=max(3, round(4.5 * scale)))
        # Origin anchor node
        orad = max(5, round(7 * scale))
        draw.ellipse([ox - orad, oy - orad, ox + orad, oy + orad], fill=(*secondary, 235), outline=(255, 255, 255, 220), width=2)
        # Leading luminous spark
        hx, hy = arc_pts[-1]
        hrad = max(6, round(9 * scale))
        draw.ellipse([hx - hrad * 1.7, hy - hrad * 1.7, hx + hrad * 1.7, hy + hrad * 1.7], fill=(*accent, 85))
        draw.ellipse([hx - hrad, hy - hrad, hx + hrad, hy + hrad], fill=(255, 250, 235, 255))

    # 4. Pulsing multi-ring radar target pin + location label pill
    pin_enter = _ease_out_back(min(1.0, max(0.0, (u - 0.35) / 0.25)))
    if pin_enter > 0.02:
        for k in range(3):
            pulse = (t_sec * 1.25 + k * 0.33) % 1.0
            pr = int((14 + 78 * _ease_out_cubic(pulse)) * scale)
            pa = int((1.0 - pulse) * 195 * min(1.0, pin_enter))
            draw.ellipse([tx - pr, ty - pr, tx + pr, ty + pr], outline=(*accent, pa), width=max(2, round(3.2 * scale)))

        core_r = max(8, round(12 * scale * min(1.15, pin_enter)))
        draw.ellipse(
            [tx - core_r, ty - core_r, tx + core_r, ty + core_r],
            fill=(*accent, 255),
            outline=(255, 255, 255, 245),
            width=max(2, round(3 * scale)),
        )

        loc_label = _tr_upper(str(spec.get("location_label") or spec.get("location") or "İSTANBUL"))
        f_loc = _load_font("bold", round(28 * scale))
        lbl_x = int(min(safe["right"] - 220 * scale, max(safe["left"], tx + 22 * scale)))
        lbl_y = int(max(safe["top"] + 80 * scale, min(safe["bottom"] - 220 * scale, ty - 28 * scale)))
        _draw_pill(
            draw,
            lbl_x,
            lbl_y,
            loc_label,
            f_loc,
            bg_rgba=(10, 15, 26, 224),
            text_rgba=(255, 255, 255, 255),
            border_rgba=(*accent, 210),
            pad_x=round(20 * scale),
            pad_y=round(9 * scale),
            dot_rgba=(*accent, 255),
        )

    # 5. Editorial safe-zone top header & coordinate telemetry card
    f_kicker = _load_font("mono", round(24 * scale))
    f_title = _load_font("bold", round(54 * scale))
    f_sub = _load_font("regular", round(30 * scale))
    f_tele = _load_font("mono", round(25 * scale))

    kicker = _tr_upper(str(spec.get("kicker") or "HARİTA ANALİZİ · KONUM ODAĞI"))
    title = str(spec.get("title") or spec.get("headline") or "Stratejik Boğaz Hattı").strip()
    subtitle = str(spec.get("subtitle") or "Gerçek koordinat verisiyle bölgesel rota analizi").strip()

    enter_ui = _ease_out_cubic(min(1.0, u / 0.24))
    y_slide = round((1.0 - enter_ui) * 28 * scale)

    _draw_pill(
        draw,
        safe["left"],
        safe["top"] + y_slide,
        kicker,
        f_kicker,
        bg_rgba=(12, 18, 30, 210),
        text_rgba=(*accent, int(255 * enter_ui)),
        border_rgba=(*accent, int(115 * enter_ui)),
        pad_x=round(20 * scale),
        pad_y=round(9 * scale),
    )

    # Bottom safe-zone dark telemetry card
    card_h = round(230 * scale)
    card_y1 = safe["bottom"]
    card_y0 = card_y1 - card_h + y_slide
    card_bbox = (safe["left"], card_y0, safe["right"], card_y1 + y_slide)
    _paste_soft_shadow_box(img, card_bbox, radius=round(24 * scale), blur_radius=round(18 * scale))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rounded_rectangle(
        card_bbox,
        radius=round(24 * scale),
        fill=(10, 15, 25, int(224 * enter_ui)),
        outline=(255, 255, 255, int(44 * enter_ui)),
        width=2,
    )
    # Left amber accent bar
    draw.rounded_rectangle(
        [safe["left"] + round(20 * scale), card_y0 + round(24 * scale), safe["left"] + round(28 * scale), card_y1 + y_slide - round(24 * scale)],
        radius=4,
        fill=(*accent, int(245 * enter_ui)),
    )

    # Animated telemetry coordinates
    disp_lat = _lerp(start_lat, target_lat, zoom_ease)
    disp_lon = _lerp(start_lon, target_lon, zoom_ease)
    lat_hemi = "N" if disp_lat >= 0 else "S"
    lon_hemi = "E" if disp_lon >= 0 else "W"
    coord_txt = f"KOORDİNAT  {abs(disp_lat):07.4f}° {lat_hemi}  ·  {abs(disp_lon):07.4f}° {lon_hemi}"
    tx0 = safe["left"] + round(46 * scale)
    draw.text((tx0, card_y0 + round(24 * scale)), coord_txt, font=f_tele, fill=(*secondary, int(235 * enter_ui)))

    t_lines = _wrap_text(draw, title, f_title, max_width=safe["width"] - round(76 * scale), max_lines=2)
    ty_cur = card_y0 + round(64 * scale)
    for ln in t_lines:
        draw.text((tx0, ty_cur), ln, font=f_title, fill=(*txt_pri, int(255 * enter_ui)))
        ty_cur += round(62 * scale)
    if subtitle and len(t_lines) == 1:
        s_lines = _wrap_text(draw, subtitle, f_sub, max_width=safe["width"] - round(76 * scale), max_lines=2)
        for sl in s_lines:
            draw.text((tx0, ty_cur + round(6 * scale)), sl, font=f_sub, fill=(*txt_mut, int(225 * enter_ui)))
            ty_cur += round(38 * scale)

    return img.convert("RGB")


def _build_archival_doc_card(
    spec: dict[str, Any],
    *,
    card_w: int,
    card_h: int,
    scale: float,
    use_chrome: bool = False,
) -> tuple[Image.Image, list[tuple[int, int, int, int]]]:
    """Pre-render crisp archival newspaper/article card + exact pixel boxes of highlightable lines."""
    pub = _tr_upper(str(spec.get("publication") or spec.get("source") or "BİLİM VE TARİH ARŞİVİ"))
    date_str = str(spec.get("date") or "16 TEMMUZ 1969 · SAYI 418").strip()
    doc_headline = str(spec.get("headline") or spec.get("title") or "Arşiv Kayıtlarında Gizlenen Gerçek").strip()
    lead_para = str(
        spec.get("context_text")
        or "Resmî arşiv raporlarına göre, yıllar boyunca göz ardı edilen ölçüm verileri yeni analizlerle doğrulandı."
    ).strip()
    highlight_quote = str(
        spec.get("highlight_text")
        or "Veriler, beklenenden üç kat daha hızlı bir yapısal dönüşümün yaşandığını açıkça kanıtlıyor."
    ).strip()
    tail_para = str(
        spec.get("footer_text")
        or "Bağımsız doğrulama kurulu bulguları kayda geçirerek uluslararası referans dizinine ekledi."
    ).strip()

    # Optional Headless Chrome editorial card HTML/SVG rendering
    if use_chrome and is_headless_chrome_available():
        try:
            with tempfile.TemporaryDirectory(prefix="vf_doc_chrome_") as td:
                card_png = Path(td) / "doc_card.png"
                html_doc = f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: {card_w}px; height: {card_h}px; overflow: hidden;
    background: linear-gradient(160deg, #F6F1E6 0%, #EBE3D1 100%);
    color: #16181D; font-family: 'Georgia', 'Segoe UI', serif;
    padding: {round(54 * scale)}px {round(50 * scale)}px;
    border: 2px solid rgba(40,34,26,0.18); border-radius: {round(16 * scale)}px;
  }}
  .mast {{ display:flex; justify-content:space-between; border-bottom: 3px solid #1C1E24;
    padding-bottom: {round(14 * scale)}px; font-family: 'Segoe UI', sans-serif;
    font-size: {round(20 * scale)}px; font-weight: 700; letter-spacing: 0.08em; color: #3D382E; }}
  .rule2 {{ height: 2px; background: #1C1E24; margin-top: 4px; margin-bottom: {round(28 * scale)}px; }}
  h1 {{ font-size: {round(46 * scale)}px; line-height: 1.15; margin-bottom: {round(24 * scale)}px; color: #111317; }}
  p {{ font-size: {round(28 * scale)}px; line-height: 1.52; color: #363940; margin-bottom: {round(22 * scale)}px; }}
  .focus {{ font-weight: 700; color: #111317; padding: {round(8 * scale)}px 0; }}
</style></head><body>
  <div class="mast"><span>{html.escape(pub)}</span><span>{html.escape(date_str)}</span></div>
  <div class="rule2"></div>
  <h1>{html.escape(doc_headline)}</h1>
  <p>{html.escape(lead_para)}</p>
  <p class="focus">{html.escape(highlight_quote)}</p>
  <p>{html.escape(tail_para)}</p>
</body></html>"""
                render_chrome_editorial_card(html_doc, card_png, width=card_w, height=card_h)
                im = Image.open(card_png).convert("RGBA")
                # Approximate highlight line geometry cleanly for the marker sweep
                hl_top = round(card_h * 0.50)
                hl_h = round(42 * scale)
                boxes = [
                    (round(46 * scale), hl_top + i * round(48 * scale), card_w - round(52 * scale), hl_top + i * round(48 * scale) + hl_h)
                    for i in range(3)
                ]
                return im, boxes
        except Exception:
            pass  # Graceful fallback to Pillow compositor

    # High-craft Pillow archival paper card
    rng = np.random.default_rng(771)
    paper = np.full((card_h, card_w, 3), (244, 238, 226), dtype=np.float32)
    y_grad = np.linspace(0.0, 1.0, card_h, dtype=np.float32)[:, None, None]
    paper -= y_grad * np.array([10.0, 11.0, 14.0], dtype=np.float32)
    fiber = rng.normal(0.0, 3.2, size=(card_h, card_w, 1)).astype(np.float32)
    paper = np.clip(paper + fiber, 0, 255).astype(np.uint8)
    card = Image.fromarray(paper, mode="RGB").convert("RGBA")
    draw = ImageDraw.Draw(card, "RGBA")

    pad_x = round(50 * scale)
    pad_y = round(46 * scale)
    inner_w = card_w - pad_x * 2

    # Archival subtle corner border
    draw.rounded_rectangle([2, 2, card_w - 3, card_h - 3], radius=round(14 * scale), outline=(72, 62, 48, 85), width=2)

    f_mast = _load_font("bold", round(21 * scale))
    f_date = _load_font("mono", round(19 * scale))
    f_head = _load_font("serif_bold", round(46 * scale))
    f_body = _load_font("serif", round(29 * scale))
    f_focus = _load_font("serif_bold", round(31 * scale))

    # Masthead & double newspaper rule
    draw.text((pad_x, pad_y), pub[:38], font=f_mast, fill=(58, 50, 40, 235))
    db = draw.textbbox((0, 0), date_str, font=f_date)
    draw.text((card_w - pad_x - (db[2] - db[0]), pad_y + 2), date_str, font=f_date, fill=(92, 82, 68, 220))
    ry = pad_y + round(38 * scale)
    draw.line([(pad_x, ry), (card_w - pad_x, ry)], fill=(28, 30, 36, 235), width=max(3, round(4 * scale)))
    draw.line([(pad_x, ry + round(7 * scale)), (card_w - pad_x, ry + round(7 * scale))], fill=(28, 30, 36, 175), width=max(1, round(1.5 * scale)))

    y_cur = ry + round(28 * scale)
    for ln in _wrap_text(draw, doc_headline, f_head, max_width=inner_w, max_lines=3):
        draw.text((pad_x, y_cur), ln, font=f_head, fill=(18, 20, 26, 255))
        y_cur += round(54 * scale)

    y_cur += round(16 * scale)
    for ln in _wrap_text(draw, lead_para, f_body, max_width=inner_w, max_lines=3):
        draw.text((pad_x, y_cur), ln, font=f_body, fill=(68, 70, 76, 210))
        y_cur += round(40 * scale)

    y_cur += round(18 * scale)
    highlight_boxes: list[tuple[int, int, int, int]] = []
    for ln in _wrap_text(draw, highlight_quote, f_focus, max_width=inner_w, max_lines=4):
        bb = draw.textbbox((pad_x, y_cur), ln, font=f_focus)
        highlight_boxes.append((
            max(pad_x - round(8 * scale), bb[0] - round(8 * scale)),
            max(0, bb[1] - round(6 * scale)),
            min(card_w - pad_x + round(8 * scale), bb[2] + round(10 * scale)),
            min(card_h, bb[3] + round(8 * scale)),
        ))
        draw.text((pad_x, y_cur), ln, font=f_focus, fill=(14, 16, 22, 255))
        y_cur += round(46 * scale)

    y_cur += round(18 * scale)
    for ln in _wrap_text(draw, tail_para, f_body, max_width=inner_w, max_lines=3):
        if y_cur + round(36 * scale) > card_h - pad_y:
            break
        draw.text((pad_x, y_cur), ln, font=f_body, fill=(80, 82, 88, 185))
        y_cur += round(40 * scale)

    return card, highlight_boxes


def _render_doc_highlight_frame(
    backdrop: Image.Image,
    *,
    doc_card_base: Image.Image,
    highlight_boxes: list[tuple[int, int, int, int]],
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    scale: float,
) -> Image.Image:
    """Template 2: Vox style tilted archival article card with animated amber highlighter sweep & zoom."""
    w, h = backdrop.size
    img = backdrop.copy().convert("RGBA")
    accent = palette["accent"]

    # Draw animated translucent amber highlighter marker sweep directly on a copy of the doc card
    card = doc_card_base.copy()
    n_lines = max(1, len(highlight_boxes))
    # Highlighter sweeps across lines from u=0.14 to u=0.76
    hl_global = _clamp01((u - 0.14) / 0.62)
    if hl_global > 0.0:
        hl_layer = Image.new("RGBA", card.size, (255, 255, 255, 255))
        hdraw = ImageDraw.Draw(hl_layer, "RGBA")
        for idx, (lx0, ly0, lx1, ly1) in enumerate(highlight_boxes):
            seg_start = idx / float(n_lines)
            seg_end = (idx + 1) / float(n_lines)
            local_p = _ease_out_cubic(_clamp01((hl_global - seg_start) / max(0.01, seg_end - seg_start)))
            if local_p <= 0.0:
                continue
            cur_x1 = int(_lerp(lx0, lx1, local_p))
            # Realistic slightly slanted marker brush polygon
            slant = round(7 * scale)
            poly = [
                (lx0, ly0),
                (cur_x1, ly0),
                (max(lx0, cur_x1 - slant), ly1),
                (max(0, lx0 - slant), ly1),
            ]
            # Warm Vox amber-yellow highlighter multiplied cleanly so black ink stays crisp!
            hdraw.polygon(poly, fill=(252, 212, 68, 255))
        # Multiply highlight onto archival paper so dark ink remains razor-sharp underneath!
        card_rgb = ImageChops.multiply(card.convert("RGB"), hl_layer.convert("RGB"))
        card = card_rgb.convert("RGBA")
        card.putalpha(doc_card_base.getchannel("A"))

    # Smooth Ken Burns push-in zoom + subtle editorial tilt settle
    enter = _ease_out_cubic(min(1.0, u / 0.22))
    zoom_f = _lerp(0.95, 1.10, _ease_in_out_cubic(u)) * (0.90 + 0.10 * enter)
    angle_deg = _lerp(-3.2, -0.8, _ease_in_out_cubic(u))

    nw = max(64, int(card.width * zoom_f))
    nh = max(64, int(card.height * zoom_f))
    card_scaled = card.resize((nw, nh), Image.Resampling.BILINEAR)
    card_rot = card_scaled.rotate(angle_deg, resample=Image.Resampling.BILINEAR, expand=True)

    cx = safe["cx"]
    cy = safe["cy"] + round(24 * scale) + round((1.0 - enter) * 55 * scale)
    px = cx - card_rot.width // 2
    py = cy - card_rot.height // 2

    # Soft studio shadow under paper card
    _paste_soft_shadow_box(
        img,
        (px + 20, py + 24, px + card_rot.width - 20, py + card_rot.height - 20),
        radius=round(18 * scale),
        offset=(round(10 * scale), round(22 * scale)),
        blur_radius=round(26 * scale),
        alpha=165,
    )
    img.alpha_composite(card_rot, dest=(px, py))

    # Top safe-zone editorial label pill
    draw = ImageDraw.Draw(img, "RGBA")
    f_kicker = _load_font("bold", round(25 * scale))
    kicker = _tr_upper(str(spec.get("kicker") or "BELGE İNCELEMESİ · ARŞİV VURGUSU"))
    _draw_pill(
        draw,
        safe["left"],
        safe["top"],
        kicker,
        f_kicker,
        bg_rgba=(12, 16, 26, 224),
        text_rgba=(*accent, 255),
        border_rgba=(*accent, 150),
        pad_x=round(22 * scale),
        pad_y=round(10 * scale),
        dot_rgba=(*accent, 255),
    )
    return img.convert("RGB")


def _render_comparison_ab_frame(
    backdrop: Image.Image,
    *,
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    t_sec: float,
    scale: float,
) -> Image.Image:
    """Template 3: Split-screen A vs B animated bar/stat duel with glowing winner callout."""
    img = backdrop.copy().convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")
    txt_pri = palette["text_primary"]
    txt_mut = palette["text_muted"]
    col_a = _hex_to_rgb(str(spec.get("color_a") or "#38BDF8"), (56, 189, 248))
    col_b = _hex_to_rgb(str(spec.get("color_b") or "#F5B749"), (245, 183, 73))
    emerald = palette["emerald"]

    title = str(spec.get("title") or "KARŞILAŞTIRMA").strip()
    item_a = spec.get("item_a") if isinstance(spec.get("item_a"), dict) else {}
    item_b = spec.get("item_b") if isinstance(spec.get("item_b"), dict) else {}
    name_a = str(item_a.get("name") or spec.get("label_a") or "SEÇENEK A")
    name_b = str(item_b.get("name") or spec.get("label_b") or "SEÇENEK B")
    stats_a = item_a.get("stats") or spec.get("stats_a") or [
        {"label": "Hız", "value": 72, "display": "72"},
        {"label": "Verimlilik", "value": 64, "display": "%64"},
        {"label": "Maliyet Avantajı", "value": 58, "display": "5.8/10"},
    ]
    stats_b = item_b.get("stats") or spec.get("stats_b") or [
        {"label": "Hız", "value": 94, "display": "94"},
        {"label": "Verimlilik", "value": 91, "display": "%91"},
        {"label": "Maliyet Avantajı", "value": 86, "display": "8.6/10"},
    ]
    winner = str(spec.get("winner") or "B").strip().upper()
    winner_label = _tr_upper(str(spec.get("winner_label") or "KAZANAN"))

    enter = _ease_out_cubic(min(1.0, u / 0.22))
    bar_prog = _ease_out_quint(min(1.0, max(0.0, (u - 0.16) / 0.48)))
    win_prog = _ease_out_back(min(1.0, max(0.0, (u - 0.62) / 0.24)))

    f_kicker = _load_font("bold", round(24 * scale))
    f_title = _load_font("bold", round(50 * scale))
    f_name = _load_font("bold", round(38 * scale))
    f_stat = _load_font("regular", round(25 * scale))
    f_val = _load_font("mono", round(27 * scale))
    f_vs = _load_font("display", round(38 * scale))

    # Top title
    _draw_pill(
        draw,
        safe["left"],
        safe["top"],
        "A vs B · KARŞILAŞTIRMA",
        f_kicker,
        bg_rgba=(16, 24, 40, 220),
        text_rgba=(*col_b, 255),
        border_rgba=(255, 255, 255, 55),
        pad_x=round(20 * scale),
        pad_y=round(9 * scale),
    )
    ty = safe["top"] + round(64 * scale)
    for ln in _wrap_text(draw, title, f_title, max_width=safe["width"], max_lines=2):
        draw.text((safe["left"], ty), ln, font=f_title, fill=(*txt_pri, int(255 * enter)))
        ty += round(56 * scale)

    # Dual panels stacked vertically for 9:16 or side-by-side for 16:9
    is_portrait = img.height > img.width
    panel_top = ty + round(24 * scale)
    panel_bot = safe["bottom"] - round(16 * scale)
    gap = round(38 * scale)

    if is_portrait:
        ph = (panel_bot - panel_top - gap) // 2
        box_a = (safe["left"], panel_top, safe["right"], panel_top + ph)
        box_b = (safe["left"], panel_top + ph + gap, safe["right"], panel_bot)
        vs_cx, vs_cy = safe["cx"], panel_top + ph + gap // 2
    else:
        pw = (safe["width"] - gap) // 2
        box_a = (safe["left"], panel_top, safe["left"] + pw, panel_bot)
        box_b = (safe["left"] + pw + gap, panel_top, safe["right"], panel_bot)
        vs_cx, vs_cy = safe["left"] + pw + gap // 2, (panel_top + panel_bot) // 2

    pulse = 0.5 + 0.5 * math.sin(t_sec * 6.5)

    for side_key, box, name, stats, col in (
        ("A", box_a, name_a, stats_a, col_a),
        ("B", box_b, name_b, stats_b, col_b),
    ):
        is_win = (winner == side_key) and win_prog > 0.01
        dim_factor = 0.72 if (winner in ("A", "B") and winner != side_key and win_prog > 0.05) else 1.0
        slide_offset = round((1.0 - enter) * (42 if side_key == "A" else -42) * scale)
        bx0, by0, bx1, by1 = box[0] + slide_offset, box[1], box[2] + slide_offset, box[3]

        _paste_soft_shadow_box(img, (bx0, by0, bx1, by1), radius=round(24 * scale), blur_radius=round(18 * scale))
        draw = ImageDraw.Draw(img, "RGBA")

        border_col = (*emerald, int((195 + 55 * pulse) * min(1.0, win_prog))) if is_win else (*col, int(115 * dim_factor))
        border_w = max(3, round(4.5 * scale)) if is_win else max(2, round(2 * scale))
        draw.rounded_rectangle(
            [bx0, by0, bx1, by1],
            radius=round(24 * scale),
            fill=(14, 21, 35, int(230 * dim_factor)),
            outline=border_col,
            width=border_w,
        )
        # Top colored accent bar inside card
        draw.rounded_rectangle(
            [bx0 + round(24 * scale), by0 + round(18 * scale), bx0 + round(104 * scale), by0 + round(25 * scale)],
            radius=4,
            fill=(*(emerald if is_win else col), int(250 * dim_factor)),
        )
        draw.text(
            (bx0 + round(24 * scale), by0 + round(36 * scale)),
            name[:26],
            font=f_name,
            fill=(*txt_pri, int(255 * dim_factor)),
        )

        # Winner crown badge in top-right of winning card
        if is_win:
            f_win = _load_font("bold", round(22 * scale))
            wb = draw.textbbox((0, 0), f"★ {winner_label}", font=f_win)
            ww = (wb[2] - wb[0]) + round(34 * scale)
            _draw_pill(
                draw,
                bx1 - ww - round(22 * scale),
                by0 + round(24 * scale),
                f"★ {winner_label}",
                f_win,
                bg_rgba=(*emerald, int(238 * min(1.0, win_prog))),
                text_rgba=(8, 16, 14, 255),
                pad_x=round(17 * scale),
                pad_y=round(8 * scale),
            )

        # Animated stat bars
        n_st = min(4, len(stats))
        stat_top = by0 + round(106 * scale)
        avail_h = max(60, (by1 - stat_top) - round(24 * scale))
        row_h = avail_h // max(1, n_st)
        bar_w_max = (bx1 - bx0) - round(52 * scale)
        bar_h = max(12, round(18 * scale))

        for si, st in enumerate(stats[:n_st]):
            ry = stat_top + si * row_h
            lbl = str(st.get("label") or f"Metrik {si + 1}")
            val_num = float(st.get("value", 75))
            pct = _clamp01(val_num / 100.0 if val_num > 1.0 else val_num)
            disp_raw = str(st.get("display") or f"{round(val_num * bar_prog)}")
            # Animate numeric value smoothly during fill
            if bar_prog < 0.99:
                m_num = re.search(r"(\d+(?:\.\d+)?)", disp_raw)
                if m_num:
                    target_v = float(m_num.group(1))
                    cur_v = target_v * bar_prog
                    fmt_v = f"{cur_v:.1f}" if "." in m_num.group(1) else f"{round(cur_v)}"
                    disp_str = disp_raw[: m_num.start(1)] + fmt_v + disp_raw[m_num.end(1) :]
                else:
                    disp_str = disp_raw
            else:
                disp_str = disp_raw

            draw.text((bx0 + round(26 * scale), ry), lbl, font=f_stat, fill=(*txt_mut, int(235 * dim_factor)))
            vb = draw.textbbox((0, 0), disp_str, font=f_val)
            draw.text((bx1 - round(26 * scale) - (vb[2] - vb[0]), ry - 2), disp_str, font=f_val, fill=(*txt_pri, int(250 * dim_factor)))

            bar_y = ry + round(36 * scale)
            draw.rounded_rectangle(
                [bx0 + round(26 * scale), bar_y, bx0 + round(26 * scale) + bar_w_max, bar_y + bar_h],
                radius=bar_h // 2,
                fill=(32, 44, 68, 210),
            )
            fill_w = max(bar_h, int(bar_w_max * pct * bar_prog))
            bar_col = emerald if is_win else col
            draw.rounded_rectangle(
                [bx0 + round(26 * scale), bar_y, bx0 + round(26 * scale) + fill_w, bar_y + bar_h],
                radius=bar_h // 2,
                fill=(*bar_col, int(242 * dim_factor)),
            )

    # Center VS medallion with spring pop
    vs_scale = _ease_out_back(min(1.0, max(0.0, (u - 0.08) / 0.26)))
    vs_r = max(24, int(44 * scale * vs_scale))
    draw.ellipse(
        [vs_cx - vs_r, vs_cy - vs_r, vs_cx + vs_r, vs_cy + vs_r],
        fill=(12, 16, 28, 255),
        outline=(255, 255, 255, 195),
        width=max(2, round(3.5 * scale)),
    )
    vs_bb = draw.textbbox((0, 0), "VS", font=f_vs)
    draw.text(
        (vs_cx - (vs_bb[2] - vs_bb[0]) // 2 - vs_bb[0], vs_cy - (vs_bb[3] - vs_bb[1]) // 2 - vs_bb[1]),
        "VS",
        font=f_vs,
        fill=(255, 255, 255, 255),
    )
    return img.convert("RGB")


def _render_myth_vs_fact_frame(
    backdrop_crimson: Image.Image,
    backdrop_emerald: Image.Image,
    *,
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    t_sec: float,
    duration_sec: float,
    scale: float,
) -> Image.Image:
    """Template 4: Two-phase card — red 'YANILGI' strikethrough slam -> emerald 'GERÇEK' reveal."""
    crimson = palette["crimson"]
    emerald = palette["emerald"]
    txt_pri = palette["text_primary"]
    txt_mut = palette["text_muted"]

    myth_label = _tr_upper(str(spec.get("myth_label") or "YANILGI"))
    fact_label = _tr_upper(str(spec.get("fact_label") or "GERÇEK"))
    myth_text = str(spec.get("myth_text") or spec.get("myth") or "İnsanlar beyinlerinin yalnızca yüzde onunu kullanır.").strip()
    fact_text = str(spec.get("fact_text") or spec.get("fact") or "Beynin neredeyse tüm bölgeleri gün boyu aktif olarak çalışır ve birbirine bağlıdır.").strip()
    source_txt = str(spec.get("source") or "Kaynak: Modern Nörogörüntüleme Çalışmaları").strip()

    # Smooth atmosphere crossfade from crimson -> emerald around u=0.45..0.56
    phase_blend = _ease_in_out_cubic(_clamp01((u - 0.44) / 0.14))
    bg = Image.blend(backdrop_crimson, backdrop_emerald, phase_blend)
    img = bg.convert("RGBA")

    # Slam impact at u=0.28
    slam_u = _clamp01((u - 0.27) / 0.11)
    slam_elapsed = (u - 0.27) * duration_sec
    shake_x, shake_y = _impact_shake_px(slam_elapsed, amplitude=16.0 * scale) if u >= 0.27 and u < 0.48 else (0, 0)

    f_badge = _load_font("display", round(36 * scale))
    f_myth = _load_font("bold", round(54 * scale))
    f_myth_sm = _load_font("bold", round(31 * scale))
    f_fact = _load_font("bold", round(50 * scale))
    f_src = _load_font("regular", round(25 * scale))

    if u < 0.50:
        # PHASE 1: YANILGI card + red strikethrough slam
        enter = _ease_out_cubic(min(1.0, u / 0.16))
        exit_up = _ease_in_out_cubic(_clamp01((u - 0.43) / 0.07))
        card_h = round(560 * scale)
        cy0 = int(safe["cy"] - card_h // 2 + (1.0 - enter) * 65 * scale - exit_up * 260 * scale) + shake_y
        cx0 = safe["left"] + shake_x
        cx1 = safe["right"] + shake_x
        cy1 = cy0 + card_h
        alpha_card = int(255 * (1.0 - exit_up * 0.5))

        _paste_soft_shadow_box(img, (cx0, cy0, cx1, cy1), radius=round(28 * scale), blur_radius=round(24 * scale))
        draw = ImageDraw.Draw(img, "RGBA")
        draw.rounded_rectangle(
            [cx0, cy0, cx1, cy1],
            radius=round(28 * scale),
            fill=(24, 14, 18, min(238, alpha_card)),
            outline=(*crimson, min(225, alpha_card)),
            width=max(3, round(4 * scale)),
        )
        _draw_pill(
            draw,
            cx0 + round(36 * scale),
            cy0 + round(38 * scale),
            f"✕  {myth_label}",
            f_badge,
            bg_rgba=(*crimson, min(245, alpha_card)),
            text_rgba=(255, 255, 255, min(255, alpha_card)),
            pad_x=round(26 * scale),
            pad_y=round(12 * scale),
        )

        # Myth text lines
        m_lines = _wrap_text(draw, myth_text, f_myth, max_width=(cx1 - cx0) - round(76 * scale), max_lines=4)
        ty = cy0 + round(154 * scale)
        line_coords: list[tuple[int, int, int]] = []
        for ln in m_lines:
            bb = draw.textbbox((0, 0), ln, font=f_myth)
            lw = bb[2] - bb[0]
            draw.text((cx0 + round(38 * scale), ty), ln, font=f_myth, fill=(*txt_pri, min(255, alpha_card)))
            line_coords.append((cx0 + round(32 * scale), cx0 + round(46 * scale) + lw, ty + round(32 * scale)))
            ty += round(74 * scale)

        # Red strikethrough slam animation across each line + big diagonal stamp
        if slam_u > 0.0:
            strike_ease = _ease_out_quint(slam_u)
            for sx0, sx1, sy in line_coords:
                cur_sx1 = int(_lerp(sx0, sx1, strike_ease))
                draw.line([(sx0, sy), (cur_sx1, sy)], fill=(*crimson, 250), width=max(8, round(12 * scale)))
            # Crisp red stamp pill popping in bottom-right of card
            st_scale = _ease_out_back(slam_u)
            if st_scale > 0.2:
                f_st = _load_font("display", round(30 * scale))
                _draw_pill(
                    draw,
                    cx1 - round(240 * scale),
                    cy1 - round(92 * scale),
                    "ÇÜRÜTÜLDÜ",
                    f_st,
                    bg_rgba=(239, 68, 68, 40),
                    text_rgba=(255, 110, 110, 255),
                    border_rgba=(239, 68, 68, 240),
                    pad_x=round(22 * scale),
                    pad_y=round(10 * scale),
                )
    else:
        # PHASE 2: Condensed struck-through myth chip above + glowing emerald GERÇEK reveal card
        reveal = _ease_out_back(min(1.0, (u - 0.50) / 0.20), overshoot=1.15)
        draw = ImageDraw.Draw(img, "RGBA")

        # Condensed dimmed myth header chip in upper safe zone
        top_h = round(142 * scale)
        tx0, ty0, tx1, ty1 = safe["left"], safe["top"] + round(10 * scale), safe["right"], safe["top"] + round(10 * scale) + top_h
        draw.rounded_rectangle(
            [tx0, ty0, tx1, ty1],
            radius=round(20 * scale),
            fill=(26, 16, 20, 185),
            outline=(*crimson, 105),
            width=2,
        )
        f_sm_badge = _load_font("bold", round(20 * scale))
        _draw_pill(
            draw,
            tx0 + round(22 * scale),
            ty0 + round(18 * scale),
            f"✕ {myth_label}",
            f_sm_badge,
            bg_rgba=(*crimson, 180),
            text_rgba=(255, 255, 255, 235),
            pad_x=round(14 * scale),
            pad_y=round(5 * scale),
        )
        short_myth = _wrap_text(draw, myth_text, f_myth_sm, max_width=(tx1 - tx0) - round(48 * scale), max_lines=1)
        if short_myth:
            my_line = ty0 + round(76 * scale)
            mbb = draw.textbbox((0, 0), short_myth[0], font=f_myth_sm)
            draw.text((tx0 + round(24 * scale), my_line), short_myth[0], font=f_myth_sm, fill=(210, 195, 198, 175))
            draw.line(
                [(tx0 + round(20 * scale), my_line + round(18 * scale)), (tx0 + round(28 * scale) + (mbb[2] - mbb[0]), my_line + round(18 * scale))],
                fill=(*crimson, 210),
                width=max(3, round(4 * scale)),
            )

        # Glowing emerald GERÇEK reveal card
        card_y0 = ty1 + round(34 * scale) + round((1.0 - min(1.0, reveal)) * 90 * scale)
        card_h = min(round(680 * scale), safe["bottom"] - card_y0 - round(16 * scale))
        card_y1 = card_y0 + card_h
        _paste_soft_shadow_box(img, (safe["left"], card_y0, safe["right"], card_y1), radius=round(28 * scale), blur_radius=round(26 * scale))
        draw = ImageDraw.Draw(img, "RGBA")
        draw.rounded_rectangle(
            [safe["left"], card_y0, safe["right"], card_y1],
            radius=round(28 * scale),
            fill=(10, 26, 22, 238),
            outline=(*emerald, 240),
            width=max(3, round(4.5 * scale)),
        )

        # Animated checkmark badge + GERÇEK pill
        _draw_pill(
            draw,
            safe["left"] + round(36 * scale),
            card_y0 + round(38 * scale),
            f"✓  {fact_label}",
            f_badge,
            bg_rgba=(*emerald, 248),
            text_rgba=(6, 20, 14, 255),
            pad_x=round(26 * scale),
            pad_y=round(12 * scale),
        )

        # Animated vector checkmark draw-on in top-right corner of card
        chk_p = _ease_out_cubic(_clamp01((u - 0.56) / 0.18))
        ck_cx = safe["right"] - round(66 * scale)
        ck_cy = card_y0 + round(68 * scale)
        ck_r = round(30 * scale)
        draw.ellipse([ck_cx - ck_r, ck_cy - ck_r, ck_cx + ck_r, ck_cy + ck_r], fill=(*emerald, 45), outline=(*emerald, 225), width=3)
        p1 = (ck_cx - round(13 * scale), ck_cy + round(1 * scale))
        p2 = (ck_cx - round(3 * scale), ck_cy + round(11 * scale))
        p3 = (ck_cx + round(15 * scale), ck_cy - round(10 * scale))
        if chk_p > 0.0:
            s1 = min(1.0, chk_p * 2.2)
            draw.line([p1, (_lerp(p1[0], p2[0], s1), _lerp(p1[1], p2[1], s1))], fill=(*emerald, 255), width=max(4, round(5 * scale)))
        if chk_p > 0.45:
            s2 = min(1.0, (chk_p - 0.45) / 0.55)
            draw.line([p2, (_lerp(p2[0], p3[0], s2), _lerp(p2[1], p3[1], s2))], fill=(*emerald, 255), width=max(4, round(5 * scale)))

        # Fact body text
        f_lines = _wrap_text(draw, fact_text, f_fact, max_width=safe["width"] - round(76 * scale), max_lines=5)
        fy = card_y0 + round(150 * scale)
        for ln in f_lines:
            draw.text((safe["left"] + round(38 * scale), fy), ln, font=f_fact, fill=(*txt_pri, 255))
            fy += round(66 * scale)

        # Source footer
        if source_txt:
            draw.line(
                [(safe["left"] + round(38 * scale), card_y1 - round(76 * scale)), (safe["right"] - round(38 * scale), card_y1 - round(76 * scale))],
                fill=(*emerald, 75),
                width=2,
            )
            draw.text(
                (safe["left"] + round(38 * scale), card_y1 - round(56 * scale)),
                source_txt[:56],
                font=f_src,
                fill=(*txt_mut, 235),
            )

    return img.convert("RGB")


def _render_countdown_top5_frame(
    backdrop: Image.Image,
    *,
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    scale: float,
) -> Image.Image:
    """Template 5: Bold animated numeric rank badge + metric bar + editorial title."""
    img = backdrop.copy().convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")
    accent = palette["accent"]
    secondary = palette["secondary"]
    txt_pri = palette["text_primary"]
    txt_mut = palette["text_muted"]

    rank = int(spec.get("rank", 3))
    total_ranks = max(rank, int(spec.get("total_ranks", 5)))
    kicker = _tr_upper(str(spec.get("kicker") or f"EN ETKİLEYİCİ {total_ranks}"))
    title = str(spec.get("title") or spec.get("headline") or "Zirveye Yaklaşan Büyük Keşif").strip()
    subtitle = str(spec.get("subtitle") or "Ölçülebilir etki ve küresel ölçekte iz bırakan performans.").strip()
    metric_label = _tr_upper(str(spec.get("metric_label") or "ETKİ SKORU"))
    metric_value = float(spec.get("metric_value", 92.4))
    metric_pct = _clamp01(float(spec.get("metric_pct", metric_value / 100.0 if metric_value > 1.0 else metric_value)))
    metric_suffix = str(spec.get("metric_suffix") or " / 100")

    num_pop = _ease_out_back(min(1.0, u / 0.28), overshoot=1.5)
    text_enter = _ease_out_cubic(_clamp01((u - 0.12) / 0.26))
    bar_prog = _ease_out_quint(_clamp01((u - 0.22) / 0.48))

    # Huge subtle ghost numeral behind the rank badge for editorial depth
    f_ghost = _load_font("display", round(420 * scale))
    ghost_txt = f"{rank:02d}"
    draw.text((safe["right"] - round(380 * scale), safe["top"] + round(40 * scale)), ghost_txt, font=f_ghost, fill=(*accent, 22))

    # Top kicker pill + 5-dot rank indicator
    f_kicker = _load_font("bold", round(25 * scale))
    _draw_pill(
        draw,
        safe["left"],
        safe["top"],
        kicker,
        f_kicker,
        bg_rgba=(18, 26, 42, 224),
        text_rgba=(*accent, 255),
        border_rgba=(*accent, 140),
        pad_x=round(22 * scale),
        pad_y=round(10 * scale),
    )

    # Countdown 5-step pills
    dot_y = safe["top"] + round(76 * scale)
    step_w = round(68 * scale)
    step_h = round(10 * scale)
    for si in range(total_ranks):
        rank_num = total_ranks - si
        sx = safe["left"] + si * (step_w + round(12 * scale))
        is_active = (rank_num == rank)
        is_passed = (rank_num > rank)
        col = (*accent, 255) if is_active else ((*secondary, 145) if is_passed else (70, 86, 112, 110))
        draw.rounded_rectangle([sx, dot_y, sx + step_w, dot_y + step_h], radius=step_h // 2, fill=col)

    # Bold animated numeric rank badge
    badge_sz = max(90, int(205 * scale * min(1.08, max(0.2, num_pop))))
    bx0 = safe["left"]
    by0 = safe["top"] + round(126 * scale)
    bx1 = bx0 + badge_sz
    by1 = by0 + badge_sz
    _paste_soft_shadow_box(img, (bx0, by0, bx1, by1), radius=round(34 * scale), blur_radius=round(22 * scale))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=round(34 * scale),
        fill=(*accent, 250),
        outline=(255, 255, 255, 190),
        width=3,
    )
    f_rank = _load_font("display", max(32, int(116 * scale * min(1.08, max(0.2, num_pop)))))
    rank_str = f"#{rank}"
    rb = draw.textbbox((0, 0), rank_str, font=f_rank)
    draw.text(
        (bx0 + (badge_sz - (rb[2] - rb[0])) // 2 - rb[0], by0 + (badge_sz - (rb[3] - rb[1])) // 2 - rb[1]),
        rank_str,
        font=f_rank,
        fill=(12, 16, 26, 255),
    )

    # Editorial Title & Subtitle
    f_title = _load_font("bold", round(62 * scale))
    f_sub = _load_font("regular", round(33 * scale))
    slide_y = round((1.0 - text_enter) * 34 * scale)
    ty = by1 + round(44 * scale) + slide_y
    for ln in _wrap_text(draw, title, f_title, max_width=safe["width"], max_lines=3):
        draw.text((safe["left"], ty), ln, font=f_title, fill=(*txt_pri, int(255 * text_enter)))
        ty += round(74 * scale)

    ty += round(12 * scale)
    for sl in _wrap_text(draw, subtitle, f_sub, max_width=safe["width"], max_lines=3):
        draw.text((safe["left"], ty), sl, font=f_sub, fill=(*txt_mut, int(230 * text_enter)))
        ty += round(44 * scale)

    # Animated metric progress card in lower safe zone
    mc_h = round(176 * scale)
    mc_y1 = safe["bottom"] - round(16 * scale)
    mc_y0 = mc_y1 - mc_h
    _paste_soft_shadow_box(img, (safe["left"], mc_y0, safe["right"], mc_y1), radius=round(24 * scale), blur_radius=round(18 * scale))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rounded_rectangle(
        [safe["left"], mc_y0, safe["right"], mc_y1],
        radius=round(24 * scale),
        fill=(14, 21, 36, 232),
        outline=(255, 255, 255, 48),
        width=2,
    )
    f_mlbl = _load_font("mono", round(24 * scale))
    f_mval = _load_font("display", round(50 * scale))
    cur_val = metric_value * bar_prog
    val_txt = (f"{cur_val:.1f}" if (metric_value % 1 != 0) else f"{round(cur_val)}") + metric_suffix
    draw.text((safe["left"] + round(30 * scale), mc_y0 + round(28 * scale)), metric_label, font=f_mlbl, fill=(*txt_mut, 230))
    vb = draw.textbbox((0, 0), val_txt, font=f_mval)
    draw.text((safe["right"] - round(30 * scale) - (vb[2] - vb[0]), mc_y0 + round(18 * scale)), val_txt, font=f_mval, fill=(*accent, 255))

    bar_x0 = safe["left"] + round(30 * scale)
    bar_x1 = safe["right"] - round(30 * scale)
    bar_y0 = mc_y0 + round(106 * scale)
    bar_h = round(26 * scale)
    draw.rounded_rectangle([bar_x0, bar_y0, bar_x1, bar_y0 + bar_h], radius=bar_h // 2, fill=(30, 42, 66, 220))
    fw = max(bar_h, int((bar_x1 - bar_x0) * metric_pct * bar_prog))
    draw.rounded_rectangle([bar_x0, bar_y0, bar_x0 + fw, bar_y0 + bar_h], radius=bar_h // 2, fill=(*accent, 250))

    return img.convert("RGB")


def _render_biography_card_frame(
    backdrop: Image.Image,
    *,
    portrait_img: Image.Image | None,
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    scale: float,
) -> Image.Image:
    """Template 6: 60s Biography portrait timeline bar, birth/era milestones & quote callout."""
    img = backdrop.copy().convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")
    accent = palette["accent"]
    txt_pri = palette["text_primary"]
    txt_mut = palette["text_muted"]

    name = str(spec.get("name") or spec.get("title") or "Mimar Sinan").strip()
    era = str(spec.get("era") or spec.get("lifespan") or "1489 – 1588").strip()
    role = str(spec.get("role") or spec.get("subtitle") or "Başmimar · Klasik Dönem Dehası").strip()
    quote = str(spec.get("quote") or "“Ustalık eserim dediğim yapı, yüzyıllara meydan okuyan bir denge sanatıdır.”").strip()
    milestones = spec.get("milestones") or [
        {"year": "1489", "label": "Kayseri Ağırnas'ta doğdu"},
        {"year": "1538", "label": "Osmanlı Başmimarı atandı"},
        {"year": "1575", "label": "Selimiye Camii tamamlandı"},
    ]

    enter = _ease_out_cubic(min(1.0, u / 0.24))
    tl_prog = _ease_out_cubic(_clamp01((u - 0.16) / 0.50))
    quote_enter = _ease_out_cubic(_clamp01((u - 0.50) / 0.26))

    # Portrait medallion header
    pr = round(92 * scale)
    pcx = safe["left"] + pr + round(8 * scale)
    pcy = safe["top"] + pr + round(14 * scale)

    # Subtle outer warm gold portrait ring
    draw.ellipse(
        [pcx - pr - 7, pcy - pr - 7, pcx + pr + 7, pcy + pr + 7],
        outline=(*accent, int(235 * enter)),
        width=max(3, round(4 * scale)),
    )
    if portrait_img is not None:
        ps = pr * 2
        p_resized = portrait_img.resize((ps, ps), Image.Resampling.LANCZOS).convert("RGBA")
        mask = Image.new("L", (ps, ps), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, ps, ps], fill=255)
        img.paste(p_resized, (pcx - pr, pcy - pr), mask)
        draw = ImageDraw.Draw(img, "RGBA")
    else:
        draw.ellipse([pcx - pr, pcy - pr, pcx + pr, pcy + pr], fill=(24, 33, 52, 245))
        initials = "".join(w[0] for w in name.split()[:2] if w)[:2]
        f_init = _load_font("serif_bold", round(70 * scale))
        ib = draw.textbbox((0, 0), _tr_upper(initials), font=f_init)
        draw.text(
            (pcx - (ib[2] - ib[0]) // 2 - ib[0], pcy - (ib[3] - ib[1]) // 2 - ib[1]),
            _tr_upper(initials),
            font=f_init,
            fill=(*accent, 255),
        )

    # Name, Era pill, Role next to portrait
    nx = pcx + pr + round(34 * scale)
    f_era = _load_font("mono", round(24 * scale))
    f_name = _load_font("serif_bold", round(52 * scale))
    f_role = _load_font("regular", round(28 * scale))

    _draw_pill(
        draw,
        nx,
        safe["top"] + round(14 * scale),
        f"60 SN BİYOGRAFİ · {era}",
        f_era,
        bg_rgba=(*accent, 42),
        text_rgba=(*accent, 255),
        border_rgba=(*accent, 160),
        pad_x=round(16 * scale),
        pad_y=round(7 * scale),
    )
    ny = safe["top"] + round(72 * scale)
    for ln in _wrap_text(draw, name, f_name, max_width=safe["right"] - nx, max_lines=2):
        draw.text((nx, ny), ln, font=f_name, fill=(*txt_pri, int(255 * enter)))
        ny += round(56 * scale)
    draw.text((nx, ny + round(4 * scale)), role[:42], font=f_role, fill=(*txt_mut, int(225 * enter)))

    # Animated vertical/horizontal milestone timeline section
    tl_top = max(pcy + pr + round(56 * scale), ny + round(58 * scale))
    tl_x = safe["left"] + round(44 * scale)
    n_ms = min(4, len(milestones))
    row_step = round(112 * scale) if img.height > img.width else round(82 * scale)
    rail_end_y = tl_top + max(1, n_ms - 1) * row_step

    # Background vertical rail + active gold progress rail
    draw.line([(tl_x, tl_top), (tl_x, rail_end_y)], fill=(65, 80, 108, 150), width=max(4, round(5 * scale)))
    active_end_y = _lerp(tl_top, rail_end_y, tl_prog)
    draw.line([(tl_x, tl_top), (tl_x, active_end_y)], fill=(*accent, 245), width=max(4, round(5 * scale)))

    f_yr = _load_font("mono", round(28 * scale))
    f_ms = _load_font("regular", round(31 * scale))
    for idx, ms in enumerate(milestones[:n_ms]):
        my = tl_top + idx * row_step
        thresh = idx / max(1.0, float(n_ms - 1)) * 0.85
        node_p = _ease_out_back(_clamp01((tl_prog - thresh * 0.85) / 0.28))
        nr = max(6, round(13 * scale * min(1.1, max(0.3, node_p))))
        draw.ellipse(
            [tl_x - nr, my - nr, tl_x + nr, my + nr],
            fill=(*accent, 255) if node_p > 0.2 else (40, 52, 74, 220),
            outline=(255, 255, 255, 220),
            width=2,
        )
        if node_p > 0.05:
            a = int(255 * min(1.0, node_p))
            yr = str(ms.get("year") or "")
            lbl = str(ms.get("label") or "")
            shift_x = round((1.0 - min(1.0, node_p)) * 28 * scale)
            draw.text((tl_x + round(34 * scale) + shift_x, my - round(22 * scale)), yr, font=f_yr, fill=(*accent, a))
            draw.text((tl_x + round(142 * scale) + shift_x, my - round(22 * scale)), lbl[:42], font=f_ms, fill=(*txt_pri, a))

    # Quote callout box in lower safe zone
    q_h = round(235 * scale)
    q_y1 = safe["bottom"] - round(12 * scale)
    q_y0 = q_y1 - q_h + round((1.0 - quote_enter) * 32 * scale)
    if quote_enter > 0.02:
        _paste_soft_shadow_box(img, (safe["left"], q_y0, safe["right"], q_y1), radius=round(22 * scale), blur_radius=round(18 * scale))
        draw = ImageDraw.Draw(img, "RGBA")
        qa = int(255 * quote_enter)
        draw.rounded_rectangle(
            [safe["left"], q_y0, safe["right"], q_y1],
            radius=round(22 * scale),
            fill=(16, 22, 34, min(232, qa)),
            outline=(*accent, min(110, qa)),
            width=2,
        )
        draw.rounded_rectangle(
            [safe["left"] + round(24 * scale), q_y0 + round(28 * scale), safe["left"] + round(32 * scale), q_y1 - round(28 * scale)],
            radius=4,
            fill=(*accent, qa),
        )
        f_quote = _load_font("serif_italic", round(33 * scale))
        qlines = _wrap_text(draw, quote, f_quote, max_width=safe["width"] - round(84 * scale), max_lines=4)
        qy = q_y0 + round(34 * scale)
        for ql in qlines:
            draw.text((safe["left"] + round(52 * scale), qy), ql, font=f_quote, fill=(246, 241, 228, qa))
            qy += round(44 * scale)

    return img.convert("RGB")


def _render_news_brief_frame(
    backdrop: Image.Image,
    *,
    spec: dict[str, Any],
    palette: dict[str, Any],
    safe: dict[str, int],
    u: float,
    t_sec: float,
    scale: float,
) -> Image.Image:
    """Template 7: Clean dark-cinema breaking news headline ticker, stat counter roll-up & source badge."""
    img = backdrop.copy().convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")
    accent = palette["accent"]
    secondary = palette["secondary"]
    crimson = palette["crimson"]
    emerald = palette["emerald"]
    txt_pri = palette["text_primary"]
    txt_mut = palette["text_muted"]

    kicker = _tr_upper(str(spec.get("kicker") or "SON DAKİKA · GÜNDEM ÖZETİ"))
    headline = str(spec.get("headline") or spec.get("title") or "Küresel Teknoloji Yatırımlarında Rekor Artış").strip()
    summary = str(spec.get("summary") or spec.get("subtitle") or "Yeni çeyrek verileri yapay zekâ ve enerji altyapısında tarihi ivmeye işaret ediyor.").strip()
    stat_value = float(spec.get("stat_value", 340))
    stat_prefix = str(spec.get("stat_prefix") or "+%")
    stat_suffix = str(spec.get("stat_suffix") or "")
    stat_label = _tr_upper(str(spec.get("stat_label") or "YILLIK BÜYÜME İVMESİ"))
    stat_delta = str(spec.get("stat_delta") or "▲ Rekor Seviye").strip()
    source = str(spec.get("source") or "Kaynak: Reuters / Bloomberg").strip()
    ticker_items = spec.get("ticker_items") or [
        headline,
        "Yerel üretim ve doğrulama verileri anlık güncelleniyor",
        source,
    ]

    enter = _ease_out_cubic(min(1.0, u / 0.22))
    stat_prog = _ease_out_quint(_clamp01((u - 0.14) / 0.52))
    underline_p = _ease_out_cubic(_clamp01((u - 0.18) / 0.34))

    # Subtle architectural broadcast grid
    grid_step = max(56, round(90 * scale))
    for gx in range(0, img.width, grid_step):
        draw.line([(gx, 0), (gx, img.height)], fill=(148, 163, 184, 16), width=1)
    for gy in range(0, img.height, grid_step):
        draw.line([(0, gy), (img.width, gy)], fill=(148, 163, 184, 16), width=1)

    # Top live pulsing breaking badge + source pill
    f_badge = _load_font("bold", round(24 * scale))
    live_blink = int(175 + 80 * (0.5 + 0.5 * math.sin(t_sec * 7.5)))
    _draw_pill(
        draw,
        safe["left"],
        safe["top"],
        kicker,
        f_badge,
        bg_rgba=(*crimson, 232),
        text_rgba=(255, 255, 255, 255),
        pad_x=round(22 * scale),
        pad_y=round(10 * scale),
        dot_rgba=(255, 255, 255, live_blink),
    )

    f_src = _load_font("mono", round(22 * scale))
    _draw_pill(
        draw,
        safe["left"],
        safe["top"] + round(66 * scale),
        source[:46],
        f_src,
        bg_rgba=(14, 20, 34, 215),
        text_rgba=(226, 232, 240, 235),
        border_rgba=(255, 255, 255, 50),
        pad_x=round(18 * scale),
        pad_y=round(8 * scale),
        dot_rgba=(*emerald, 255),
    )

    # Bold breaking headline with animated underline
    f_head = _load_font("bold", round(58 * scale))
    f_sum = _load_font("regular", round(31 * scale))
    hy = safe["top"] + round(142 * scale) + round((1.0 - enter) * 28 * scale)
    for ln in _wrap_text(draw, headline, f_head, max_width=safe["width"], max_lines=3):
        draw.text((safe["left"], hy), ln, font=f_head, fill=(*txt_pri, int(255 * enter)))
        hy += round(68 * scale)

    # Animated amber rule below headline
    rule_w = int(safe["width"] * 0.42 * underline_p)
    draw.rounded_rectangle([safe["left"], hy + round(10 * scale), safe["left"] + max(8, rule_w), hy + round(18 * scale)], radius=4, fill=(*accent, 250))

    hy += round(36 * scale)
    for sl in _wrap_text(draw, summary, f_sum, max_width=safe["width"], max_lines=3):
        draw.text((safe["left"], hy), sl, font=f_sum, fill=(*txt_mut, int(232 * enter)))
        hy += round(42 * scale)

    # Stat Counter Roll-up Card
    ticker_h = round(68 * scale)
    ticker_y0 = safe["bottom"] - ticker_h
    sc_h = round(238 * scale)
    sc_y1 = ticker_y0 - round(26 * scale)
    sc_y0 = sc_y1 - sc_h
    _paste_soft_shadow_box(img, (safe["left"], sc_y0, safe["right"], sc_y1), radius=round(24 * scale), blur_radius=round(20 * scale))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rounded_rectangle(
        [safe["left"], sc_y0, safe["right"], sc_y1],
        radius=round(24 * scale),
        fill=(13, 20, 35, 236),
        outline=(*secondary, 115),
        width=2,
    )
    f_slbl = _load_font("mono", round(24 * scale))
    f_snum = _load_font("display", round(104 * scale))
    f_delta = _load_font("bold", round(24 * scale))
    draw.text((safe["left"] + round(32 * scale), sc_y0 + round(26 * scale)), stat_label, font=f_slbl, fill=(*txt_mut, 230))

    cur_stat = stat_value * stat_prog
    num_fmt = f"{cur_stat:,.1f}" if (stat_value % 1 != 0) else f"{round(cur_stat):,}"
    num_fmt = num_fmt.replace(",", ".")
    stat_str = f"{stat_prefix}{num_fmt}{stat_suffix}"
    draw.text((safe["left"] + round(30 * scale), sc_y0 + round(66 * scale)), stat_str, font=f_snum, fill=(*accent, 255))

    if stat_delta:
        _draw_pill(
            draw,
            safe["left"] + round(32 * scale),
            sc_y1 - round(54 * scale),
            stat_delta,
            f_delta,
            bg_rgba=(*emerald, 42),
            text_rgba=(*emerald, 255),
            border_rgba=(*emerald, 140),
            pad_x=round(16 * scale),
            pad_y=round(6 * scale),
        )

    # Smooth scrolling breaking news ticker strictly inside bottom safe margin
    ticker_box = (safe["left"], ticker_y0, safe["right"], safe["bottom"])
    draw.rounded_rectangle(ticker_box, radius=round(16 * scale), fill=(16, 24, 42, 238), outline=(*accent, 120), width=2)
    ticker_text = "   ●   ".join(str(x).strip() for x in ticker_items if str(x).strip())
    ticker_loop = f"{ticker_text}   ●   {ticker_text}   ●   "
    f_tick = _load_font("bold", round(26 * scale))

    # Clip scrolling ticker text cleanly inside the ticker pill using a sub-image
    tw_box = safe["width"] - round(28 * scale)
    th_box = ticker_h
    tick_layer = Image.new("RGBA", (tw_box, th_box), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(tick_layer)
    tb = tdraw.textbbox((0, 0), ticker_text + "   ●   ", font=f_tick)
    period_px = max(200, tb[2] - tb[0])
    scroll_px = int((t_sec * 165.0 * scale) % period_px)
    t_h = tb[3] - tb[1]
    tdraw.text((-scroll_px, (th_box - t_h) // 2 - tb[1]), ticker_loop, font=f_tick, fill=(248, 250, 252, 245))
    img.alpha_composite(tick_layer, dest=(safe["left"] + round(14 * scale), ticker_y0))

    return img.convert("RGB")


# ---------------------------------------------------------------------------
# Public Entry Point
# ---------------------------------------------------------------------------

def render_broadcast_2d_scene(
    spec: dict[str, Any],
    out_mp4: Path,
    duration_sec: float = 5.0,
    fps: int = 30,
    aspect_ratio: str = "9:16",
    brand_kit: dict[str, Any] | None = None,
    mascot_audio_wav: Path | None = None,
    *,
    backend: Literal["pillow", "chrome_card", "auto"] = "auto",
    ffmpeg_bin: Path | None = None,
    crf: int = 18,
    preset: str = "medium",
) -> dict[str, Any]:
    """Render a broadcast-grade 2D motion graphics scene MP4 (0 MB VRAM, atomic H.264 output).

    Args:
        spec: Scene dictionary containing ``"template"`` (one of the 7 broadcast templates) and content fields.
        out_mp4: Output ``.mp4`` file path (written atomically via ``.tmp.mp4`` + ``os.replace``).
        duration_sec: Scene duration in seconds (default ``5.0``).
        fps: Constant frame rate (default ``30``).
        aspect_ratio: ``"9:16"`` (1080x1920) or ``"16:9"`` (1920x1080).
        brand_kit: Optional brand palette/name override dict.
        mascot_audio_wav: Optional narration WAV path to drive the 2D talking mascot overlay in bottom-left safe zone.
        backend: ``"pillow"``, ``"chrome_card"``, or ``"auto"`` (uses Chrome for HTML card if requested via ``spec['use_chrome_card']``).
        ffmpeg_bin: Optional explicit FFmpeg path (defaults to ``get_settings().resolved_ffmpeg_bin``).
    """
    t0 = time.perf_counter()
    if not isinstance(spec, dict):
        raise Broadcast2DError("spec bir sözlük (dict) olmalıdır.")

    raw_template = str(spec.get("template") or spec.get("template_name") or spec.get("scene_type") or "news_brief").strip().lower()
    _alias_map = {
        "map_route_callout": "map_zoom",
        "map_route": "map_zoom",
        "map_callout": "map_zoom",
        "geo_map": "map_zoom",
        "document_highlighter": "doc_highlight",
        "doc_highlighter": "doc_highlight",
        "newspaper_highlight": "doc_highlight",
        "source_quote": "doc_highlight",
        "comparison_split": "comparison_ab",
        "split_comparison": "comparison_ab",
        "versus_split": "comparison_ab",
        "ab_compare": "comparison_ab",
        "myth_vs_fact_card": "myth_vs_fact",
        "myth_fact": "myth_vs_fact",
        "fact_check_card": "myth_vs_fact",
        "countdown_rank": "countdown_top5",
        "top5_countdown": "countdown_top5",
        "listicle_rank": "countdown_top5",
        "data_counter": "countdown_top5",
        "biography_timeline": "biography_card",
        "bio_card": "biography_card",
        "portrait_timeline": "biography_card",
        "news_headline_card": "news_brief",
        "breaking_news": "news_brief",
        "headline_ticker": "news_brief",
        "cta_loop": "news_brief",
    }
    template = _alias_map.get(raw_template, raw_template)
    if template not in BROADCAST_TEMPLATES:
        template = "news_brief"

    dur = max(0.5, float(duration_sec))
    fps_i = max(12, min(60, int(fps)))
    total_frames = max(1, int(round(dur * fps_i)))
    width, height = _parse_resolution(aspect_ratio)
    scale = (height / 1080.0) if width > height else (width / 1080.0)
    safe = _compute_safe_zone(width, height)
    palette = _resolve_brand_palette(brand_kit)
    exe_ffmpeg = _resolve_ffmpeg(ffmpeg_bin)

    use_chrome = (backend == "chrome_card") or (backend == "auto" and bool(spec.get("use_chrome_card", False)))

    # Precompute studio backdrops & film grain bank once
    grain_bank = _precompute_grain_bank(width, height, count=6, strength=7)
    backdrop_default = _make_studio_backdrop(
        width,
        height,
        palette["bg_top"],
        palette["bg_bottom"],
        palette["accent"] if template != "map_zoom" else palette["secondary"],
        glow_pos=(0.50, 0.36),
        glow_strength=0.14,
    )
    backdrop_crimson = None
    backdrop_emerald = None
    doc_card_base = None
    doc_hl_boxes: list[tuple[int, int, int, int]] = []
    portrait_img: Image.Image | None = None

    if template == "myth_vs_fact":
        backdrop_crimson = _make_studio_backdrop(width, height, (18, 8, 12), (28, 12, 18), (239, 68, 68), glow_strength=0.20)
        backdrop_emerald = _make_studio_backdrop(width, height, (7, 18, 16), (11, 28, 24), (16, 185, 129), glow_strength=0.20)
    elif template == "doc_highlight":
        card_w = round(safe["width"] * (0.94 if height > width else 0.56))
        card_h = round(safe["height"] * (0.72 if height > width else 0.84))
        doc_card_base, doc_hl_boxes = _build_archival_doc_card(
            spec, card_w=card_w, card_h=card_h, scale=scale, use_chrome=use_chrome
        )
    elif template == "biography_card":
        p_path = spec.get("portrait_path")
        if p_path and Path(str(p_path)).is_file():
            try:
                with Image.open(str(p_path)) as pim:
                    # Center square crop
                    side = min(pim.width, pim.height)
                    l0 = (pim.width - side) // 2
                    t_c = (pim.height - side) // 2
                    portrait_img = pim.crop((l0, t_c, l0 + side, t_c + side)).convert("RGBA")
            except Exception:
                portrait_img = None

    # Optional 2D Talking Mascot envelope
    mascot_env: np.ndarray | None = None
    if mascot_audio_wav is not None and Path(mascot_audio_wav).is_file():
        mascot_env = _extract_audio_rms_envelope(Path(mascot_audio_wav), total_frames, fps_i)

    out_path = Path(out_mp4).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.mp4")

    cmd = [
        str(exe_ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps_i),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        shell=False,
    )
    assert proc.stdin is not None
    assert proc.stderr is not None

    try:
        for fi in range(total_frames):
            u = fi / max(1.0, float(total_frames - 1))
            t_sec = fi / float(fps_i)

            if template == "map_zoom":
                frame = _render_map_zoom_frame(backdrop_default, spec=spec, palette=palette, safe=safe, u=u, t_sec=t_sec, scale=scale)
            elif template == "doc_highlight":
                assert doc_card_base is not None
                frame = _render_doc_highlight_frame(
                    backdrop_default,
                    doc_card_base=doc_card_base,
                    highlight_boxes=doc_hl_boxes,
                    spec=spec,
                    palette=palette,
                    safe=safe,
                    u=u,
                    scale=scale,
                )
            elif template == "comparison_ab":
                frame = _render_comparison_ab_frame(backdrop_default, spec=spec, palette=palette, safe=safe, u=u, t_sec=t_sec, scale=scale)
            elif template == "myth_vs_fact":
                assert backdrop_crimson is not None and backdrop_emerald is not None
                frame = _render_myth_vs_fact_frame(
                    backdrop_crimson,
                    backdrop_emerald,
                    spec=spec,
                    palette=palette,
                    safe=safe,
                    u=u,
                    t_sec=t_sec,
                    duration_sec=dur,
                    scale=scale,
                )
            elif template == "countdown_top5":
                frame = _render_countdown_top5_frame(backdrop_default, spec=spec, palette=palette, safe=safe, u=u, scale=scale)
            elif template == "biography_card":
                frame = _render_biography_card_frame(
                    backdrop_default,
                    portrait_img=portrait_img,
                    spec=spec,
                    palette=palette,
                    safe=safe,
                    u=u,
                    scale=scale,
                )
            else:  # news_brief
                frame = _render_news_brief_frame(backdrop_default, spec=spec, palette=palette, safe=safe, u=u, t_sec=t_sec, scale=scale)

            # Optional 2D Talking Mascot overlay synced to WAV RMS envelope
            if mascot_env is not None:
                frame_rgba = frame.convert("RGBA")
                _draw_talking_mascot(
                    frame_rgba,
                    safe=safe,
                    scale=scale,
                    t_sec=t_sec,
                    rms_level=float(mascot_env[fi]),
                    accent_rgb=palette["accent"],
                )
                frame = frame_rgba.convert("RGB")

            proc.stdin.write(_apply_film_grain(frame, grain_bank[fi % len(grain_bank)]))

        proc.stdin.close()
        stderr_bytes = proc.stderr.read()
        ret = proc.wait(timeout=120)
        if ret != 0 or not tmp_mp4.is_file() or tmp_mp4.stat().st_size == 0:
            err_msg = stderr_bytes.decode("utf-8", errors="replace")[-500:]
            raise Broadcast2DError(f"FFmpeg 2D sahne kodlama hatası (code={ret}): {err_msg}")
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        tmp_mp4.unlink(missing_ok=True)
        raise

    os.replace(tmp_mp4, out_path)
    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "output_path": str(out_path),
        "sha256": sha256_file(out_path),
        "size_bytes": out_path.stat().st_size,
        "template": template,
        "backend": "chrome_card+pillow" if (use_chrome and template == "doc_highlight" and is_headless_chrome_available()) else "pillow_numpy",
        "width": width,
        "height": height,
        "fps": fps_i,
        "duration_sec": round(dur, 3),
        "total_frames": total_frames,
        "mascot_enabled": mascot_env is not None,
        "vram_mb": 0,
        "elapsed_sec": elapsed,
    }
