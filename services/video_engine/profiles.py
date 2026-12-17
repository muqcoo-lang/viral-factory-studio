"""Hardware-adaptive performance profiles for Wan 2.2 TI2V 5B."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

import psutil

from vf_core.hardware import query_nvidia_gpu


@dataclass(frozen=True)
class PerformanceProfileSpec:
    id: str
    name_tr: str
    description_tr: str
    wan_model_id: str
    width_portrait: int
    height_portrait: int
    width_landscape: int
    height_landscape: int
    width_square: int
    height_square: int
    scene_seconds: float
    fps_native: int
    frame_count: int  # Must satisfy (frame_count - 1) % 4 == 0 for Wan 2.2 4x temporal compression
    steps: int
    cfg: float
    sampler_name: str
    scheduler: str
    comfy_vram_flags: tuple[str, ...]
    upscale_to_1080p: bool
    rife_interpolate: bool
    process_priority: str
    batch_size: int = 1


# Dimensions are strictly divisible by 32 (required by Wan22ImageToVideoLatent)
# Frame counts strictly satisfy (N - 1) % 4 == 0 -> 25, 33, 49
PERFORMANCE_PROFILES: dict[str, PerformanceProfileSpec] = {
    "eco": PerformanceProfileSpec(
        id="eco",
        name_tr="Eco Mode (Düşük Kaynak)",
        description_tr="Bilgisayarı aynı anda başka işler için kullananlar; düşük öncelik, hızlı sahne, hafif VRAM kullanımı.",
        wan_model_id="wan22_ti2v_5b_q4",
        width_portrait=416,
        height_portrait=736,
        width_landscape=736,
        height_landscape=416,
        width_square=512,
        height_square=512,
        scene_seconds=2.5,
        fps_native=16,
        frame_count=25,
        steps=10,
        cfg=4.5,
        sampler_name="uni_pc",
        scheduler="simple",
        comfy_vram_flags=("--lowvram", "--disable-auto-launch"),
        upscale_to_1080p=False,
        rife_interpolate=False,
        process_priority="below_normal",
    ),
    "balanced": PerformanceProfileSpec(
        id="balanced",
        name_tr="Balanced Mode (RTX 3060 Ti Varsayılan)",
        description_tr="8 GB VRAM için optimize edilmiş: 480x832 üretim, CPU offload, ardından Real-ESRGAN 1080p yükseltme.",
        wan_model_id="wan22_ti2v_5b_q5",
        width_portrait=480,
        height_portrait=832,
        width_landscape=832,
        height_landscape=480,
        width_square=640,
        height_square=640,
        scene_seconds=3.0,
        fps_native=16,
        frame_count=33,
        steps=12,
        cfg=5.0,
        sampler_name="uni_pc",
        scheduler="simple",
        comfy_vram_flags=("--lowvram", "--disable-auto-launch"),
        upscale_to_1080p=True,
        rife_interpolate=False,
        process_priority="normal",
    ),
    "max_quality": PerformanceProfileSpec(
        id="max_quality",
        name_tr="Max Quality Mode (Yüksek Kalite)",
        description_tr="Daha fazla örnekleme adımı, uzun sahne karesi, 1080p Real-ESRGAN ve sıkı kalite kontrolü.",
        wan_model_id="wan22_ti2v_5b_q5",
        width_portrait=480,
        height_portrait=832,
        width_landscape=832,
        height_landscape=480,
        width_square=640,
        height_square=640,
        scene_seconds=3.5,
        fps_native=16,
        frame_count=49,
        steps=16,
        cfg=5.2,
        sampler_name="uni_pc",
        scheduler="simple",
        comfy_vram_flags=("--lowvram", "--disable-auto-launch"),
        upscale_to_1080p=True,
        rife_interpolate=True,
        process_priority="normal",
    ),
}


def resolve_dimensions(spec: PerformanceProfileSpec, aspect_ratio: str) -> tuple[int, int]:
    ratio = (aspect_ratio or "9:16").strip()
    if ratio in ("16:9", "youtube", "landscape"):
        return spec.width_landscape, spec.height_landscape
    if ratio in ("1:1", "square"):
        return spec.width_square, spec.height_square
    return spec.width_portrait, spec.height_portrait


def resolve_performance_profile(
    profile_name: str | None = "balanced",
    *,
    aspect_ratio: str = "9:16",
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve explicit or Smart Auto hardware-tuned profile with safe VRAM clamping."""
    requested = (profile_name or "balanced").strip().lower()
    gpu = query_nvidia_gpu()
    vm = psutil.virtual_memory()
    vram_total = gpu.vram_total_mb or 0
    vram_free = gpu.vram_free_mb or vram_total

    if requested == "smart_auto":
        if not gpu.available or vram_total < 7000 or vm.available < 8 * 1024**3:
            chosen = PERFORMANCE_PROFILES["eco"]
        elif vram_total >= 12000 and vm.available >= 14 * 1024**3:
            chosen = PERFORMANCE_PROFILES["max_quality"]
        else:
            chosen = PERFORMANCE_PROFILES["balanced"]
    else:
        chosen = PERFORMANCE_PROFILES.get(requested, PERFORMANCE_PROFILES["balanced"])

    d = asdict(chosen)
    d["requested_profile"] = requested
    w, h = resolve_dimensions(chosen, aspect_ratio)

    # Dynamic high-VRAM boost for 12GB+ GPUs under max_quality
    if chosen.id == "max_quality" and gpu.available and vram_total >= 12000:
        if aspect_ratio == "16:9":
            w, h = 960, 544
        elif aspect_ratio == "1:1":
            w, h = 768, 768
        else:
            w, h = 544, 960

    # Dynamic OOM prevention: fall back to Q4 or smaller latent on tight VRAM
    if gpu.available and vram_total <= 8600:
        d["comfy_vram_flags"] = ["--lowvram", "--disable-auto-launch"]
        if vram_free and vram_free < 5500 and chosen.id == "eco":
            w, h = (416, 736) if aspect_ratio == "9:16" else (w, h)
    elif not gpu.available:
        d["comfy_vram_flags"] = ["--cpu", "--disable-auto-launch"]
        d["steps"] = min(8, int(d["steps"]))
        d["frame_count"] = 25

    # Ensure strictly divisible by 32
    d["width"] = max(256, (w // 32) * 32)
    d["height"] = max(256, (h // 32) * 32)

    # Check if Q4 file exists when requested, fallback to Q5 if only Q5 is installed
    try:
        from services.models.model_manager import MODEL_CATALOG, verify_model_file
        pref = MODEL_CATALOG.get(d["wan_model_id"])
        if pref and not verify_model_file(pref).get("installed"):
            alt_id = "wan22_ti2v_5b_q5" if d["wan_model_id"] == "wan22_ti2v_5b_q4" else "wan22_ti2v_5b_q4"
            alt = MODEL_CATALOG.get(alt_id)
            if alt and verify_model_file(alt).get("installed"):
                d["wan_model_id"] = alt_id
    except Exception:
        pass

    if overrides:
        for key in ("steps", "cfg", "frame_count", "fps_native", "upscale_to_1080p", "rife_interpolate"):
            if key in overrides and overrides[key] is not None:
                d[key] = overrides[key]
        if "width" in overrides and overrides["width"]:
            d["width"] = max(256, (int(overrides["width"]) // 32) * 32)
        if "height" in overrides and overrides["height"]:
            d["height"] = max(256, (int(overrides["height"]) // 32) * 32)

    # Enforce (frame_count - 1) % 4 == 0
    fc = max(9, int(d["frame_count"]))
    d["frame_count"] = ((fc - 1) // 4) * 4 + 1
    return d
