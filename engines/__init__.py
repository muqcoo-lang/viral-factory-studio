"""Viral Factory AI Studio — Local Media Production Engines.

Subpackages:
- ``engines.blender``: Validated SceneDSL, 6 procedural 3D templates, Blender 4.5 LTS builder & host orchestrator.
- ``engines.animation2d``: Crisp 9:16 2D kinetic typography & science explainer engine (Pillow + NumPy).
- ``engines.audio``: CC0 procedural audio synth, offline local TTS (non-verbal/Piper/SAPI5), local faster-whisper ASR, FFmpeg EBU R128 mixer.
- ``engines.editing``: FFmpeg master MP4 & clean zero-watermark platform variant exporter with provenance/rights manifests.
- ``engines.comfyui``: Hardened local-only ComfyUI HTTP/WebSocket adapter with node allowlist & safetensors-only guard.
"""

from __future__ import annotations

__all__ = [
    "animation2d",
    "audio",
    "blender",
    "comfyui",
    "editing",
]
