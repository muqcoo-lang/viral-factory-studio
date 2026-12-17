"""Genuine 9:16 2D Motion Graphics & Kinetic Typography / Science Explainer Engine (Pillow + NumPy).

Features:
- Clean 9:16 portrait profiles (``preview`` 360x640, ``balanced`` 720x1280 or 1080x1920, ``premium`` 1080x1920)
  at constant 24/30/60 fps for 15-35s explainers.
- Smooth cubic/quintic eased geometric motion: concentric orbital reticles, animated data/progress arcs,
  waveform/bar telemetry, floating parallax particles, and kinetic headline reveals.
- Strict 9:16 platform safe zones (top >= 14%, bottom >= 22%, left >= 8%, right >= 14% clear).
- Native Windows system fonts (Segoe UI / Arial) with complete Turkish UTF-8 support (çğışöüÇĞİŞÖÜ).
- Atomic PNG writes + ``frame_manifest.json`` + ``--resume`` recovery (VID-03 / VID-04).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from engines.blender.scene_builder import is_valid_png
from engines.blender.scene_dsl import RESOLUTION_PROFILES
from vf_core.security import sha256_file


class Animation2DError(RuntimeError):
    """Raised when 2D animation rendering fails."""


class Animation2DCancelledError(Animation2DError):
    """Raised when 2D animation rendering is cleanly cancelled."""


_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

_WINDOWS_FONT_CANDIDATES: dict[str, list[Path]] = {
    "bold": [
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\seguisb.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path(r"C:\Windows\Fonts\calibrib.ttf"),
    ],
    "semibold": [
        Path(r"C:\Windows\Fonts\seguisb.ttf"),
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
    ],
    "regular": [
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path(r"C:\Windows\Fonts\calibri.ttf"),
    ],
}


def resolve_windows_font(weight: Literal["bold", "semibold", "regular"] = "regular") -> Path | None:
    """Return the first available Windows TTF font supporting Latin + Turkish UTF-8 glyphs."""
    for candidate in _WINDOWS_FONT_CANDIDATES.get(weight, _WINDOWS_FONT_CANDIDATES["regular"]):
        if candidate.is_file():
            return candidate
    return None


def _load_font(weight: Literal["bold", "semibold", "regular"], size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = resolve_windows_font(weight)
    if font_path is not None:
        try:
            return ImageFont.truetype(str(font_path), size=max(10, int(size_px)))
        except OSError:
            pass
    return ImageFont.load_default()


def _hex_to_rgb(color_hex: str) -> tuple[int, int, int]:
    raw = color_hex.strip().lstrip("#")
    return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (min(x, 1.0))


def _ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_out_quint(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 5


class BeatSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat_id: str = Field(min_length=1, max_length=48)
    kicker: str = Field(default="INSIGHT", max_length=40)
    headline: str = Field(min_length=1, max_length=96)
    subtext: str = Field(default="", max_length=160)
    metric_value: float = Field(default=0.78, ge=0.05, le=1.0)
    metric_display: str = Field(default="78%", max_length=18)
    metric_label: str = Field(default="EFFICIENCY", max_length=36)
    visual_mode: Literal["arc_gauge", "orbit_nodes", "signal_bars", "concentric_pulse"] = "arc_gauge"
    weight: float = Field(default=1.0, ge=0.25, le=4.0)
    beat_cue: Literal["none", "impact", "tick", "chime", "whoosh", "lock"] = "chime"


class Animation2DPalette(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bg_top_hex: str = "#090D16"
    bg_bottom_hex: str = "#131C2E"
    surface_hex: str = "#1A253A"
    text_primary_hex: str = "#F8FAFC"
    text_muted_hex: str = "#94A3B8"
    accent_hex: str = "#38BDF8"
    secondary_accent_hex: str = "#F59E0B"

    @field_validator(
        "bg_top_hex",
        "bg_bottom_hex",
        "surface_hex",
        "text_primary_hex",
        "text_muted_hex",
        "accent_hex",
        "secondary_accent_hex",
    )
    @classmethod
    def _validate_hex(cls, v: str) -> str:
        if not _HEX_RE.fullmatch(v.strip()):
            raise ValueError(f"Invalid hex color: {v!r}")
        return v.strip().upper()


class Animation2DSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    brand_label: str = Field(default="VIRAL FACTORY STUDIO", max_length=48)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    fps: Literal[24, 30, 60] = 30
    duration_sec: int = Field(default=20, ge=3, le=60)
    render_profile: Literal["preview", "balanced", "premium"] = "balanced"
    width: int = Field(default=1080, ge=360, le=1080)
    height: int = Field(default=1920, ge=640, le=1920)
    style: Literal["editorial_dark", "science_blueprint", "kinetic_ivory"] = "editorial_dark"
    palette: Animation2DPalette = Field(default_factory=Animation2DPalette)
    beats: list[BeatSpec] = Field(min_length=2, max_length=8)
    asset_ids: list[str] = Field(
        default_factory=lambda: [
            "procedural:vf-2d-kinetic-engine-v1",
            "font:windows-segoe-ui-local",
        ]
    )

    @model_validator(mode="after")
    def _validate_aspect(self) -> Animation2DSpec:
        if abs((self.width / self.height) - (9.0 / 16.0)) > 0.01:
            raise ValueError(f"2D resolution {self.width}x{self.height} must be 9:16 portrait")
        if self.width % 2 != 0 or self.height % 2 != 0:
            raise ValueError("Width and height must be even integers")
        if self.duration_sec * self.fps > 2400:
            raise ValueError("Total 2D frames exceed safe limit 2400")
        return self

    @property
    def total_frames(self) -> int:
        return self.duration_sec * self.fps

    def beat_frame_ranges(self) -> list[tuple[BeatSpec, int, int]]:
        total = self.total_frames
        w_sum = sum(b.weight for b in self.beats)
        ranges: list[tuple[BeatSpec, int, int]] = []
        cur = 1
        for idx, beat in enumerate(self.beats):
            if idx == len(self.beats) - 1:
                end_f = total
            else:
                span = max(12, round(total * (beat.weight / w_sum)))
                end_f = min(total - (len(self.beats) - 1 - idx), cur + span - 1)
            ranges.append((beat, cur, end_f))
            cur = end_f + 1
        return ranges

    def to_timeline_shots(self) -> list[dict[str, Any]]:
        """Export beat ranges in the same shot schema used by audio synth & exporter."""
        shots: list[dict[str, Any]] = []
        for idx, (beat, sf, ef) in enumerate(self.beat_frame_ranges()):
            shots.append(
                {
                    "shot_id": beat.beat_id,
                    "label": beat.headline,
                    "start_frame": sf,
                    "end_frame": ef,
                    "energy_level": round(0.58 + 0.1 * (idx % 3), 2),
                    "beat_cue": beat.beat_cue,
                }
            )
        return shots


@dataclass
class Animation2DProgress:
    frame: int
    completed: int
    total: int
    resumed: bool
    measured_fps: float | None = None
    eta_seconds: float | None = None

    @property
    def progress_pct(self) -> float:
        return round((self.completed / max(1, self.total)) * 100.0, 2)


@dataclass
class Animation2DRenderResult:
    title: str
    render_profile: str
    width: int
    height: int
    fps: int
    frames_dir: Path
    spec_json_path: Path
    spec_sha256: str
    manifest_path: Path
    completed_frames: int
    resumed_frames: int
    total_target_frames: int
    measured_fps: float | None
    elapsed_sec: float
    frame_files: list[Path] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)


_STYLE_PALETTES: dict[str, Animation2DPalette] = {
    "editorial_dark": Animation2DPalette(
        bg_top_hex="#090D16",
        bg_bottom_hex="#131D30",
        surface_hex="#1A263D",
        text_primary_hex="#F8FAFC",
        text_muted_hex="#94A3B8",
        accent_hex="#38BDF8",
        secondary_accent_hex="#F59E0B",
    ),
    "science_blueprint": Animation2DPalette(
        bg_top_hex="#071321",
        bg_bottom_hex="#0D223A",
        surface_hex="#133152",
        text_primary_hex="#F1F5F9",
        text_muted_hex="#93C5FD",
        accent_hex="#22D3EE",
        secondary_accent_hex="#34D399",
    ),
    "kinetic_ivory": Animation2DPalette(
        bg_top_hex="#F7F6F2",
        bg_bottom_hex="#EAE6DC",
        surface_hex="#DDD7C8",
        text_primary_hex="#111827",
        text_muted_hex="#4B5563",
        accent_hex="#0F766E",
        secondary_accent_hex="#C2410C",
    ),
}


def build_2d_spec_from_brief(
    brief: str,
    *,
    title: str | None = None,
    duration_sec: int = 20,
    seed: int = 42,
    render_profile: Literal["preview", "balanced", "premium"] = "balanced",
    resolution: tuple[int, int] | None = None,
    fps: Literal[24, 30, 60] = 30,
    style: Literal["editorial_dark", "science_blueprint", "kinetic_ivory"] | None = None,
    palette: Animation2DPalette | dict[str, str] | None = None,
    beats: list[dict[str, Any]] | None = None,
    brand_label: str = "VIRAL FACTORY STUDIO",
) -> Animation2DSpec:
    """Create a multi-beat kinetic explainer specification deterministically from a brief."""
    digest = hashlib.sha256(f"{seed}|{brief.strip().lower()}".encode()).hexdigest()
    rng = random.Random(int(digest[:16], 16))

    styles: tuple[Literal["editorial_dark", "science_blueprint", "kinetic_ivory"], ...] = (
        "editorial_dark",
        "science_blueprint",
        "kinetic_ivory",
    )
    chosen_style: Literal["editorial_dark", "science_blueprint", "kinetic_ivory"] = (
        style if style is not None else rng.choice(styles)
    )
    if isinstance(palette, Animation2DPalette):
        chosen_palette = palette
    elif isinstance(palette, dict):
        base = _STYLE_PALETTES[chosen_style].model_dump()
        for k, v in palette.items():
            if k in base and isinstance(v, str) and _HEX_RE.fullmatch(v.strip()):
                base[k] = v.strip().upper()
        chosen_palette = Animation2DPalette(**base)
    else:
        chosen_palette = _STYLE_PALETTES[chosen_style]

    if resolution is not None:
        width, height = resolution
    elif render_profile == "balanced":
        width, height = (720, 1280)
    else:
        width, height = RESOLUTION_PROFILES[render_profile]

    clean_brief = re.sub(r"\s+", " ", brief or "Precision Visual Science Explainer").strip()
    resolved_title = (title or clean_brief[:64]).strip() or "Kinetic Visual Explainer"

    if beats:
        beat_models = [BeatSpec.model_validate(b) for b in beats]
    else:
        # Split brief sentences/clauses cleanly into 4 rhythmic visual beats
        clauses = [c.strip() for c in re.split(r"[.!?\n;]+", clean_brief) if c.strip()]
        hook_text = clauses[0][:72] if clauses else resolved_title[:72]
        detail_1 = clauses[1][:110] if len(clauses) > 1 else "Gerçek zamanlı veri ve hassas zamanlama ile görsel anlatım."
        detail_2 = clauses[2][:110] if len(clauses) > 2 else "Dengeli kompozisyon, okunaklı tipografi ve güvenli 9:16 kadraj."
        visual_modes: list[Literal["arc_gauge", "orbit_nodes", "signal_bars", "concentric_pulse"]] = [
            "concentric_pulse",
            "arc_gauge",
            "signal_bars",
            "orbit_nodes",
        ]
        m1 = rng.randint(72, 96)
        m2 = round(rng.uniform(2.1, 4.8), 1)
        m3 = rng.randint(84, 99)
        beat_models = [
            BeatSpec(
                beat_id="beat_01_hook",
                kicker="01 · HOOK",
                headline=hook_text,
                subtext="İlk 2 saniyede net görsel odak ve ritmik açılış.",
                metric_value=0.88,
                metric_display="01",
                metric_label="KEY INSIGHT",
                visual_mode=visual_modes[0],
                weight=1.0,
                beat_cue="impact",
            ),
            BeatSpec(
                beat_id="beat_02_mechanism",
                kicker="02 · MECHANISM",
                headline="Nasıl Çalışır?",
                subtext=detail_1,
                metric_value=round(m1 / 100.0, 2),
                metric_display=f"{m1}%",
                metric_label="PRECISION INDEX",
                visual_mode=visual_modes[1],
                weight=1.15,
                beat_cue="chime",
            ),
            BeatSpec(
                beat_id="beat_03_evidence",
                kicker="03 · DYNAMICS",
                headline="Ölçülebilir Etki",
                subtext=detail_2,
                metric_value=min(0.98, round(m2 / 5.0, 2)),
                metric_display=f"{m2}x",
                metric_label="CLARITY GAIN",
                visual_mode=visual_modes[2],
                weight=1.15,
                beat_cue="whoosh",
            ),
            BeatSpec(
                beat_id="beat_04_payoff",
                kicker="04 · TAKEAWAY",
                headline=resolved_title[:68],
                subtext="Özgün tasarım · Doğrulanmış yerel üretim · 9:16 Master.",
                metric_value=round(m3 / 100.0, 2),
                metric_display=f"{m3}%",
                metric_label="RETENTION FIT",
                visual_mode=visual_modes[3],
                weight=1.0,
                beat_cue="lock",
            ),
        ]

    return Animation2DSpec(
        title=resolved_title,
        brand_label=brand_label,
        seed=seed,
        fps=fps,
        duration_sec=max(3, min(60, int(duration_sec))),
        render_profile=render_profile,
        width=width,
        height=height,
        style=chosen_style,
        palette=chosen_palette,
        beats=beat_models,
    )


def _create_backdrop_image(spec: Animation2DSpec) -> Image.Image:
    """Build a crisp vectorized radial + vertical studio gradient backdrop once per job."""
    w, h = spec.width, spec.height
    top_rgb = np.array(_hex_to_rgb(spec.palette.bg_top_hex), dtype=np.float32)
    bot_rgb = np.array(_hex_to_rgb(spec.palette.bg_bottom_hex), dtype=np.float32)
    acc_rgb = np.array(_hex_to_rgb(spec.palette.accent_hex), dtype=np.float32)

    y_lin = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    x_lin = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

    # Vertical gradient
    base = top_rgb * (1.0 - y_lin[:, :, None]) + bot_rgb * y_lin[:, :, None]

    # Subtle radial spotlight + clean backdrop (animated architectural grid & kinetic ribbons drawn per-frame)
    dx = (x_lin - 0.48) * 1.15
    dy = (y_lin - 0.34) * 1.45
    dist2 = dx * dx + dy * dy
    glow = np.exp(-dist2 * 3.8)[:, :, None] * (0.08 if spec.style == "kinetic_ivory" else 0.14)
    img_arr = np.clip(base * (1.0 - glow) + acc_rgb * glow, 0, 255).astype(np.uint8)
    return Image.fromarray(img_arr, mode="RGB")


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 3,
) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
            if len(lines) >= max_lines - 1:
                break
    lines.append(current)
    # Append remaining words cleanly if truncated
    used = sum(len(line.split()) for line in lines)
    if used < len(words) and lines:
        last = lines[-1]
        if len(last) > 3:
            lines[-1] = last.rstrip(".,;:") + "…"
    return lines[:max_lines]


def _draw_visual_module(
    draw: ImageDraw.ImageDraw,
    *,
    cx: int,
    cy: int,
    radius: int,
    beat: BeatSpec,
    local_t: float,
    global_t: float,
    spec: Animation2DSpec,
    font_metric: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    font_label: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> None:
    """Render crisp, eased vector-style geometric data visuals in the hero zone."""
    accent = _hex_to_rgb(spec.palette.accent_hex)
    accent2 = _hex_to_rgb(spec.palette.secondary_accent_hex)
    surface = _hex_to_rgb(spec.palette.surface_hex)
    txt_pri = _hex_to_rgb(spec.palette.text_primary_hex)
    txt_mut = _hex_to_rgb(spec.palette.text_muted_hex)

    enter = _ease_out_cubic(min(1.0, local_t / 0.24))
    exit_fade = 1.0 - _ease_in_out_cubic(max(0.0, (local_t - 0.88) / 0.12))
    alpha_f = _clamp01(enter * exit_fade)
    stroke_w = max(4, int(radius * 0.085))
    thin_w = max(2, int(radius * 0.015))

    # Outer subtle reticle ring rotating smoothly
    outer_r = int(radius * 1.16)
    draw.ellipse(
        [cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r],
        outline=(*txt_mut, int(55 * alpha_f)),
        width=thin_w,
    )
    tick_count = 24
    rot_base = global_t * 2.0 * math.pi * 0.35
    for i in range(tick_count):
        ang = rot_base + (2.0 * math.pi * i) / tick_count
        r0 = outer_r - (10 if i % 3 == 0 else 5)
        r1 = outer_r + (6 if i % 3 == 0 else 2)
        draw.line(
            [
                (cx + math.cos(ang) * r0, cy + math.sin(ang) * r0),
                (cx + math.cos(ang) * r1, cy + math.sin(ang) * r1),
            ],
            fill=(*txt_mut, int((110 if i % 3 == 0 else 45) * alpha_f)),
            width=thin_w,
        )

    if beat.visual_mode == "arc_gauge":
        # Background track arc
        bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
        draw.arc(bbox, start=0, end=360, fill=(*surface, int(190 * alpha_f)), width=stroke_w)
        # Animated eased data sweep arc with subtle continuous kinetic breathing
        sweep = 360.0 * beat.metric_value * _ease_out_quint(min(1.0, local_t / 0.55))
        draw.arc(bbox, start=-90, end=-90 + sweep, fill=(*accent, int(245 * alpha_f)), width=stroke_w)
        # Continuous orbital scanner arc inside the gauge so hold frames remain visibly alive
        inner_r = int(radius * 0.78)
        inner_bbox = [cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r]
        scan_deg = (global_t * 360.0 * 1.8) % 360.0
        draw.arc(inner_bbox, start=scan_deg, end=scan_deg + 85.0, fill=(*accent2, int(195 * alpha_f)), width=max(4, stroke_w // 3))
        draw.arc(inner_bbox, start=scan_deg + 180.0, end=scan_deg + 235.0, fill=(*accent, int(145 * alpha_f)), width=max(3, stroke_w // 4))
        # Leading glowing tip dot
        tip_rad = math.radians(-90.0 + sweep)
        tx = cx + math.cos(tip_rad) * (radius - stroke_w * 0.5)
        ty = cy + math.sin(tip_rad) * (radius - stroke_w * 0.5)
        dot_r = max(5, int(stroke_w * 0.58))
        draw.ellipse([tx - dot_r, ty - dot_r, tx + dot_r, ty + dot_r], fill=(*accent2, int(255 * alpha_f)))

    elif beat.visual_mode == "signal_bars":
        bar_count = 9
        total_w = int(radius * 1.75)
        bar_w = max(8, int(total_w / (bar_count * 1.65)))
        gap = (total_w - bar_count * bar_w) / max(1, bar_count - 1)
        x0 = cx - total_w / 2.0
        base_y = cy + int(radius * 0.52)
        max_h = int(radius * 1.15)
        for idx in range(bar_count):
            phase = idx * 0.55 + global_t * 9.0
            norm = 0.28 + 0.62 * abs(math.sin(phase * 0.5)) * beat.metric_value
            h_cur = int(max_h * norm * enter)
            bx = x0 + idx * (bar_w + gap)
            col = accent if idx % 3 != 1 else accent2
            draw.rounded_rectangle(
                [bx, base_y - h_cur, bx + bar_w, base_y],
                radius=max(3, bar_w // 3),
                fill=(*col, int(230 * alpha_f)),
            )
        # Clean baseline rule
        draw.line(
            [(x0 - 12, base_y + 6), (x0 + total_w + 12, base_y + 6)],
            fill=(*txt_mut, int(120 * alpha_f)),
            width=thin_w,
        )

    elif beat.visual_mode == "orbit_nodes":
        for ring_i, frac in enumerate((0.55, 0.85, 1.05)):
            rr = int(radius * frac)
            draw.ellipse(
                [cx - rr, cy - rr, cx + rr, cy + rr],
                outline=(*(accent if ring_i == 1 else surface), int(150 * alpha_f)),
                width=max(2, thin_w + (1 if ring_i == 1 else 0)),
            )
            ang = global_t * (2.6 + ring_i * 1.2) * (1 if ring_i % 2 == 0 else -1) + ring_i * 2.1
            nx = cx + math.cos(ang) * rr
            ny = cy + math.sin(ang) * rr
            nr = max(7, int(radius * (0.075 - ring_i * 0.01)))
            col = accent2 if ring_i == 0 else accent
            draw.ellipse([nx - nr, ny - nr, nx + nr, ny + nr], fill=(*col, int(245 * alpha_f)))

    else:  # concentric_pulse
        for k in range(3):
            pulse = (local_t * 1.6 + k * 0.33) % 1.0
            rr = int(radius * (0.35 + 0.78 * _ease_out_cubic(pulse)))
            p_alpha = int((1.0 - pulse) * 200 * alpha_f)
            draw.ellipse(
                [cx - rr, cy - rr, cx + rr, cy + rr],
                outline=(*(accent if k % 2 == 0 else accent2), p_alpha),
                width=max(3, int(stroke_w * 0.45)),
            )
        core_r = int(radius * 0.56 * enter)
        draw.ellipse(
            [cx - core_r, cy - core_r, cx + core_r, cy + core_r],
            fill=(*surface, int(215 * alpha_f)),
            outline=(*accent, int(230 * alpha_f)),
            width=max(3, thin_w + 1),
        )

    # Crisp centered metric readout with true bbox baseline centering (zero label overlap)
    text_cy = cy - int(radius * 0.72) if beat.visual_mode == "signal_bars" else cy - int(radius * 0.10)
    m_bbox = draw.textbbox((0, 0), beat.metric_display, font=font_metric)
    mw, mh = m_bbox[2] - m_bbox[0], m_bbox[3] - m_bbox[1]
    draw.text(
        (cx - mw / 2.0 - m_bbox[0], text_cy - mh / 2.0 - m_bbox[1]),
        beat.metric_display,
        font=font_metric,
        fill=(*txt_pri, int(255 * alpha_f)),
    )
    l_bbox = draw.textbbox((0, 0), beat.metric_label, font=font_label)
    lw = l_bbox[2] - l_bbox[0]
    draw.text(
        (cx - lw / 2.0 - l_bbox[0], text_cy + mh * 0.55 + int(radius * 0.09) - l_bbox[1]),
        beat.metric_label,
        font=font_label,
        fill=(*txt_mut, int(225 * alpha_f)),
    )


def render_2d_animation(
    spec: Animation2DSpec | dict[str, Any],
    work_dir: Path,
    *,
    resume: bool = True,
    start_frame: int | None = None,
    end_frame: int | None = None,
    progress_cb: Callable[[Animation2DProgress], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Animation2DRenderResult:
    """Render an atomic 9:16 PNG sequence for a validated Animation2DSpec (VID-03 / VID-04)."""
    model = spec if isinstance(spec, Animation2DSpec) else Animation2DSpec.model_validate(spec)
    work_dir = Path(work_dir).resolve()
    frames_dir = work_dir / "frames"
    work_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)

    spec_json_path = work_dir / "animation2d_spec.json"
    tmp_spec = work_dir / "animation2d_spec.json.tmp"
    tmp_spec.write_text(json.dumps(model.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_spec, spec_json_path)

    total_frames = model.total_frames
    f_start = 1 if start_frame is None else max(1, int(start_frame))
    f_end = total_frames if end_frame is None else min(total_frames, int(end_frame))
    if f_end < f_start:
        raise Animation2DError(f"Invalid frame range {f_start}..{f_end}")

    w, h = model.width, model.height
    scale = w / 1080.0

    # Strict 9:16 social safe-zone coordinates
    safe_left = int(w * 0.085)
    safe_right = int(w * 0.855)
    safe_width = safe_right - safe_left
    safe_top = int(h * 0.14)
    safe_bottom = int(h * 0.775)

    # Fonts (Turkish UTF-8 native via Windows Segoe UI / Arial)
    font_brand = _load_font("semibold", int(24 * scale))
    font_kicker = _load_font("bold", int(26 * scale))
    font_headline = _load_font("bold", int(64 * scale))
    font_subtext = _load_font("regular", int(34 * scale))
    font_metric = _load_font("bold", int(82 * scale))
    font_label = _load_font("semibold", int(24 * scale))

    backdrop_base = _create_backdrop_image(model)
    beat_ranges = model.beat_frame_ranges()

    # Deterministic parallax ambient particles
    rng = random.Random(model.seed + 997)
    particles = [
        (
            rng.uniform(0.05, 0.95),
            rng.uniform(0.06, 0.94),
            rng.uniform(2.0, 5.5) * scale,
            rng.uniform(0.3, 1.4),
            rng.uniform(0.0, 2.0 * math.pi),
        )
        for _ in range(32)
    ]

    accent_rgb = _hex_to_rgb(model.palette.accent_hex)
    accent2_rgb = _hex_to_rgb(model.palette.secondary_accent_hex)
    surface_rgb = _hex_to_rgb(model.palette.surface_hex)
    txt_pri = _hex_to_rgb(model.palette.text_primary_hex)
    txt_mut = _hex_to_rgb(model.palette.text_muted_hex)

    manifest_path = frames_dir / "frame_manifest.json"
    target_frames = list(range(f_start, f_end + 1))
    total_target = len(target_frames)
    completed = 0
    resumed_count = 0
    render_times: list[float] = []
    frames_map: dict[str, Any] = {}

    manifest: dict[str, Any] = {
        "engine": "animation_2d",
        "title": model.title,
        "render_profile": model.render_profile,
        "resolution": {"width": w, "height": h},
        "fps": model.fps,
        "frame_start": f_start,
        "frame_end": f_end,
        "total_target_frames": total_target,
        "completed_frames": 0,
        "resumed_frames": 0,
        "measured_fps": None,
        "avg_frame_sec": None,
        "eta_seconds": None,
        "status": "RENDERING",
        "updated_at": datetime.now(UTC).isoformat(),
        "frames": frames_map,
    }

    def _save_manifest() -> None:
        tmp_m = manifest_path.with_name(manifest_path.name + ".tmp")
        tmp_m.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_m, manifest_path)

    _save_manifest()
    t_job_start = time.perf_counter()

    for frame_num in target_frames:
        if cancel_check is not None and cancel_check():
            manifest["status"] = "CANCELLED"
            manifest["updated_at"] = datetime.now(UTC).isoformat()
            _save_manifest()
            raise Animation2DCancelledError(f"2D render cancelled at frame {frame_num}; valid frames preserved.")

        key = f"{frame_num:04d}"
        final_path = frames_dir / f"frame_{key}.png"
        tmp_path = frames_dir / f"frame_{key}.tmp.png"

        if resume and is_valid_png(final_path):
            completed += 1
            resumed_count += 1
            frames_map[key] = {
                "file": final_path.name,
                "size_bytes": final_path.stat().st_size,
                "render_sec": 0.0,
                "resumed": True,
            }
        else:
            t0 = time.perf_counter()
            global_t = (frame_num - 1) / max(1.0, float(total_frames - 1))

            # Locate active beat
            active_idx = 0
            active_beat, bs, be = beat_ranges[-1]
            for b_idx, (b_obj, b_start, b_end) in enumerate(beat_ranges):
                if b_start <= frame_num <= b_end:
                    active_idx = b_idx
                    active_beat, bs, be = b_obj, b_start, b_end
                    break
            local_t = (frame_num - bs) / max(1.0, float(be - bs))
            enter_t = _ease_out_cubic(min(1.0, local_t / 0.22))
            exit_t = 1.0 - _ease_in_out_cubic(max(0.0, (local_t - 0.88) / 0.12))
            vis_alpha = _clamp01(enter_t * exit_t)

            frame_img = backdrop_base.copy()
            draw = ImageDraw.Draw(frame_img, "RGBA")

            # 0. Subtle drifting architectural grid & kinetic horizon ribbons (prevents static holds)
            grid_step = max(44, w // 10)
            grid_alpha = 28 if model.style == "science_blueprint" else 20
            drift_x = int((global_t * grid_step * 6.0) % grid_step)
            drift_y = int((global_t * grid_step * 9.0) % grid_step)
            for gx in range(drift_x, w, grid_step):
                draw.line([(gx, 0), (gx, h)], fill=(*txt_mut, grid_alpha), width=max(1, int(1.5 * scale)))
            for gy in range(drift_y, h, grid_step):
                draw.line([(0, gy), (w, gy)], fill=(*txt_mut, grid_alpha), width=max(1, int(1.5 * scale)))

            # Dual translucent kinetic sine ribbons across the canvas for continuous organic depth
            wave_pts_a: list[tuple[float, float]] = []
            wave_pts_b: list[tuple[float, float]] = []
            wave_base_y = h * 0.48
            for wx in range(0, w + 36, 36):
                u = wx / max(1.0, float(w))
                ya = wave_base_y + math.sin(u * 2.0 * math.pi * 1.4 + global_t * 14.0) * (58.0 * scale)
                yb = wave_base_y + math.cos(u * 2.0 * math.pi * 1.8 - global_t * 11.0) * (44.0 * scale) + 34.0 * scale
                wave_pts_a.append((float(wx), ya))
                wave_pts_b.append((float(wx), yb))
            if len(wave_pts_a) >= 2:
                draw.line(wave_pts_a, fill=(*accent_rgb, 68), width=max(3, int(5 * scale)))
                draw.line(wave_pts_b, fill=(*accent2_rgb, 56), width=max(2, int(4 * scale)))

            # Subtle sweeping studio light beam moving cleanly along Y-axis
            beam_y = int(((global_t * 2.4) % 1.25 - 0.12) * h)
            beam_h = int(110 * scale)
            draw.rectangle([0, beam_y, w, beam_y + beam_h], fill=(*accent_rgb, 14))
            draw.rectangle([0, beam_y + beam_h // 3, w, beam_y + (beam_h * 2) // 3], fill=(*accent_rgb, 18))

            # 1. Floating ambient particles
            for px_u, py_u, pr, speed, phase in particles:
                px = px_u * w + math.sin(global_t * 2.0 * math.pi * speed * 2.2 + phase) * 34.0 * scale
                py = ((py_u - global_t * 0.35 * speed) % 1.0) * h
                p_col = accent_rgb if phase > math.pi else accent2_rgb
                draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=(*p_col, 72))

            # 2. Top Safe-Zone Brand Header & Segmented Chapter Bar
            draw.text((safe_left, safe_top), model.brand_label, font=font_brand, fill=(*txt_mut, 210))
            seg_y = safe_top + int(42 * scale)
            seg_h = max(4, int(6 * scale))
            seg_gap = max(6, int(10 * scale))
            n_beats = len(beat_ranges)
            seg_w = (safe_width - seg_gap * (n_beats - 1)) / max(1, n_beats)
            for s_idx in range(n_beats):
                sx0 = safe_left + s_idx * (seg_w + seg_gap)
                draw.rounded_rectangle(
                    [sx0, seg_y, sx0 + seg_w, seg_y + seg_h],
                    radius=seg_h // 2,
                    fill=(*surface_rgb, 210),
                )
                if s_idx < active_idx:
                    fill_frac = 1.0
                elif s_idx == active_idx:
                    fill_frac = _clamp01(local_t)
                else:
                    fill_frac = 0.0
                if fill_frac > 0.01:
                    draw.rounded_rectangle(
                        [sx0, seg_y, sx0 + seg_w * fill_frac, seg_y + seg_h],
                        radius=seg_h // 2,
                        fill=(*accent_rgb, 240),
                    )

            # 3. Hero Geometric Data / Kinetic Visual Module (Upper-Middle Safe Zone)
            hero_cx = safe_left + safe_width // 2
            hero_cy = int(h * 0.385)
            hero_r = int(min(safe_width * 0.34, h * 0.145))
            _draw_visual_module(
                draw,
                cx=hero_cx,
                cy=hero_cy,
                radius=hero_r,
                beat=active_beat,
                local_t=local_t,
                global_t=global_t,
                spec=model,
                font_metric=font_metric,
                font_label=font_label,
            )

            # 4. Kinetic Typography Area (Lower-Middle Safe Zone, Eased Slide-Up Reveal)
            slide_px = int((1.0 - enter_t) * 44.0 * scale)
            typo_top = int(h * 0.565) + slide_px

            # Crisp accent vertical guide bar
            bar_h = int(165 * scale * enter_t)
            draw.rounded_rectangle(
                [safe_left, typo_top, safe_left + max(4, int(6 * scale)), typo_top + bar_h],
                radius=3,
                fill=(*accent_rgb, int(245 * vis_alpha)),
            )

            text_x = safe_left + int(24 * scale)
            text_max_w = safe_right - text_x

            # Kicker
            draw.text(
                (text_x, typo_top),
                active_beat.kicker.upper(),
                font=font_kicker,
                fill=(*accent_rgb, int(240 * vis_alpha)),
            )

            # Kinetic Headline (wrapped strictly within safe zone)
            head_y = typo_top + int(42 * scale)
            head_lines = _wrap_text(draw, active_beat.headline, font_headline, text_max_w, max_lines=2)
            line_step_h = int(76 * scale)
            for l_idx, line in enumerate(head_lines):
                draw.text(
                    (text_x, head_y + l_idx * line_step_h),
                    line,
                    font=font_headline,
                    fill=(*txt_pri, int(255 * vis_alpha)),
                )

            # Animated underline accent
            under_y = head_y + len(head_lines) * line_step_h + int(10 * scale)
            under_w = int(text_max_w * 0.42 * _ease_out_quint(min(1.0, local_t / 0.4)))
            draw.rounded_rectangle(
                [text_x, under_y, text_x + under_w, under_y + max(3, int(4 * scale))],
                radius=2,
                fill=(*accent2_rgb, int(235 * vis_alpha)),
            )

            # Body subtext
            if active_beat.subtext:
                sub_y = under_y + int(20 * scale)
                sub_lines = _wrap_text(draw, active_beat.subtext, font_subtext, text_max_w, max_lines=3)
                sub_step = int(44 * scale)
                for s_idx, s_line in enumerate(sub_lines):
                    y_pos = sub_y + s_idx * sub_step
                    if y_pos + sub_step < safe_bottom:
                        draw.text(
                            (text_x, y_pos),
                            s_line,
                            font=font_subtext,
                            fill=(*txt_mut, int(235 * vis_alpha)),
                        )

            # 5. Subtle timeline progress bar & live kinetic pulse bars pinned at safe_bottom boundary
            prog_y = safe_bottom
            eq_bars = 28
            eq_w = max(4, int((safe_width - (eq_bars - 1) * 8 * scale) / eq_bars))
            eq_step = safe_width / eq_bars
            for eq_i in range(eq_bars):
                eq_amp = 0.25 + 0.75 * abs(math.sin(global_t * 24.0 + eq_i * 0.45 + active_idx))
                eq_h = int((8 + 26 * eq_amp) * scale)
                ex = safe_left + eq_i * eq_step
                col = accent_rgb if eq_i / eq_bars <= global_t else surface_rgb
                draw.rounded_rectangle(
                    [ex, prog_y - int(12 * scale) - eq_h, ex + eq_w, prog_y - int(12 * scale)],
                    radius=max(2, eq_w // 3),
                    fill=(*col, 175 if eq_i / eq_bars <= global_t else 120),
                )
            draw.rounded_rectangle(
                [safe_left, prog_y, safe_right, prog_y + max(3, int(4 * scale))],
                radius=2,
                fill=(*surface_rgb, 160),
            )
            draw.rounded_rectangle(
                [safe_left, prog_y, safe_left + int(safe_width * global_t), prog_y + max(3, int(4 * scale))],
                radius=2,
                fill=(*accent2_rgb, 210),
            )

            frame_img.save(tmp_path, format="PNG", compress_level=3)
            if not is_valid_png(tmp_path):
                raise Animation2DError(f"2D frame {frame_num} failed PNG verification")
            os.replace(tmp_path, final_path)

            elapsed = round(time.perf_counter() - t0, 4)
            completed += 1
            render_times.append(elapsed)
            frames_map[key] = {
                "file": final_path.name,
                "size_bytes": final_path.stat().st_size,
                "render_sec": elapsed,
                "resumed": False,
            }

        avg_sec = round(sum(render_times) / len(render_times), 4) if render_times else None
        measured_fps = round(1.0 / avg_sec, 3) if avg_sec and avg_sec > 0 else None
        eta_sec = round(avg_sec * (total_target - completed), 2) if avg_sec is not None else None

        # Write manifest every 5 frames and on final frame for high speed + crash safety
        if completed % 5 == 0 or completed == total_target:
            manifest.update(
                {
                    "completed_frames": completed,
                    "resumed_frames": resumed_count,
                    "measured_fps": measured_fps,
                    "avg_frame_sec": avg_sec,
                    "eta_seconds": eta_sec,
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            )
            _save_manifest()

        if progress_cb is not None:
            progress_cb(
                Animation2DProgress(
                    frame=frame_num,
                    completed=completed,
                    total=total_target,
                    resumed=frames_map[key]["resumed"],
                    measured_fps=measured_fps,
                    eta_seconds=eta_sec,
                )
            )

    manifest["status"] = "COMPLETED"
    manifest["completed_frames"] = completed
    manifest["resumed_frames"] = resumed_count
    manifest["eta_seconds"] = 0.0
    manifest["updated_at"] = datetime.now(UTC).isoformat()
    _save_manifest()

    valid_frames = [p for p in sorted(frames_dir.glob("frame_*.png")) if is_valid_png(p)]
    if len(valid_frames) < total_target:
        raise Animation2DError(f"Expected {total_target} valid 2D PNGs, found {len(valid_frames)}")

    return Animation2DRenderResult(
        title=model.title,
        render_profile=model.render_profile,
        width=w,
        height=h,
        fps=model.fps,
        frames_dir=frames_dir,
        spec_json_path=spec_json_path,
        spec_sha256=sha256_file(spec_json_path),
        manifest_path=manifest_path,
        completed_frames=completed,
        resumed_frames=resumed_count,
        total_target_frames=total_target,
        measured_fps=manifest.get("measured_fps"),
        elapsed_sec=round(time.perf_counter() - t_job_start, 3),
        frame_files=valid_frames,
        manifest=manifest,
    )
