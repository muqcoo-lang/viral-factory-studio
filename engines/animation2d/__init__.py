"""2D Motion Graphics, Kinetic Typography & Science Explainer engine (Pillow + NumPy)."""

from __future__ import annotations

from engines.animation2d.renderer import (
    Animation2DCancelledError,
    Animation2DError,
    Animation2DProgress,
    Animation2DRenderResult,
    Animation2DSpec,
    BeatSpec,
    build_2d_spec_from_brief,
    render_2d_animation,
    resolve_windows_font,
)

__all__ = [
    "Animation2DCancelledError",
    "Animation2DError",
    "Animation2DProgress",
    "Animation2DRenderResult",
    "Animation2DSpec",
    "BeatSpec",
    "build_2d_spec_from_brief",
    "render_2d_animation",
    "resolve_windows_font",
]
