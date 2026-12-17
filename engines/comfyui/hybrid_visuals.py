"""ComfyUI + FLUX.2 [klein] GGUF + 2.5D Depth Parallax + Wan 2.2 / LTX-2 + Optional BYO-Key Cloud Video Registry.

Viral Factory AI Studio 4.1 — Hardware-aware visual engine suite for Windows 11 + RTX 3060 Ti (8 GB VRAM):
- Local 2.5D Depth Parallax Engine works IMMEDIATELY with ZERO ComfyUI dependency: takes any still image,
  synthesizes a smooth depth map (foreground vs background separation), applies eased 3D camera parallax
  (`cv2.remap`), subtle atmospheric light sweep, vignette, and organic film grain, and outputs H.264 MP4.
- Local ComfyUI auto-detection (`http://127.0.0.1:8188` + `E:\\AI_Models\\ComfyUI`) with honest checkpoint/GGUF
  inventory and ready-to-dispatch API workflow builders (`FLUX.2 [klein] GGUF`, `Wan 2.2 TI2V-5B`, `LTX-2 GGUF`).
- Optional BYO-Key Cloud Video Provider registry (`veo3`, `kling`, `runway`, `sora`) stored strictly encrypted
  in Windows DPAPI `SecretVault` — NEVER calls paid APIs without user's own stored key AND explicit opt-in.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from services.gpu_orchestrator import query_gpu_vram_mb, unload_all_gpu_consumers
from vf_core.config import Settings, get_settings
from vf_core.security import SecretVault, SecurityError, redact_secrets

DEFAULT_COMFYUI_URL = "http://127.0.0.1:8188"
PREFERRED_COMFYUI_DIRS: tuple[Path, ...] = (
    Path(r"E:\AI_Models\ComfyUI"),
    Path(r"E:\ComfyUI"),
    (Path(os.environ.get("VF_APP_ROOT") or (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "ViralFactoryAI")) / "runtime/ComfyUI"),
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SAFE_WEIGHT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/]{0,190}\.(?:safetensors|gguf)$", re.IGNORECASE)
_BLOCKED_EXTS = (".ckpt", ".pt", ".pth", ".bin", ".pkl", ".pickle", ".joblib", ".py", ".exe", ".dll")

ASPECT_RATIO_RESOLUTIONS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}

PARALLAX_MOTIONS: tuple[str, ...] = (
    "dolly_zoom",
    "dolly_in",
    "orbit_pan",
    "crane_up",
    "ken_burns_parallax",
    "handheld_cinematic",
)

CLOUD_VIDEO_PROVIDERS: dict[str, dict[str, Any]] = {
    "veo3": {
        "key": "veo3",
        "name": "Google Veo 3",
        "vault_ref": "cloud_video.veo3.api_key",
        "mode": "byo_key_opt_in",
        "description_tr": "İsteğe bağlı kendi API anahtarınızla Google Veo 3 sinematik video üretimi (ücretli harici servis).",
    },
    "kling": {
        "key": "kling",
        "name": "Kling AI Video",
        "vault_ref": "cloud_video.kling.api_key",
        "mode": "byo_key_opt_in",
        "description_tr": "İsteğe bağlı kendi API anahtarınızla Kling AI görüntüden videoya üretim (ücretli harici servis).",
    },
    "runway": {
        "key": "runway",
        "name": "Runway Gen-4",
        "vault_ref": "cloud_video.runway.api_key",
        "mode": "byo_key_opt_in",
        "description_tr": "İsteğe bağlı kendi API anahtarınızla Runway Gen-4 video üretimi (ücretli harici servis).",
    },
    "sora": {
        "key": "sora",
        "name": "OpenAI Sora",
        "vault_ref": "cloud_video.sora.api_key",
        "mode": "byo_key_opt_in",
        "description_tr": "İsteğe bağlı kendi API anahtarınızla Sora video üretimi (ücretli harici servis).",
    },
}


# ---------------------------------------------------------------------------
# Security & Helper Utilities
# ---------------------------------------------------------------------------


def _assert_loopback_comfyui_url(raw_url: str) -> str:
    cleaned = (raw_url or DEFAULT_COMFYUI_URL).strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in _LOOPBACK_HOSTS:
        raise SecurityError(
            f"ComfyUI yalnızca yerel loopback HTTP adresine (127.0.0.1/localhost) izin verir: {cleaned!r}"
        )
    return cleaned


def _validate_weight_name(name: str, field_name: str) -> str:
    val = (name or "").strip()
    if not val or ".." in val or "\\" in val or ":" in val or val.startswith("/") or "\x00" in val:
        raise SecurityError(f"Güvensiz model dosya yolu engellendi ({field_name}): {val!r}")
    low = val.lower()
    for bad in _BLOCKED_EXTS:
        if low.endswith(bad):
            raise SecurityError(
                f"Pickle/ikili model formatı ({bad}) güvenlik gereği engellendi; yalnızca .safetensors veya .gguf kullanılır."
            )
    if not _SAFE_WEIGHT_RE.fullmatch(val):
        raise SecurityError(f"Geçersiz model dosya adı ({field_name}): {val!r}")
    return val


def _resolve_ffmpeg_bin(ffmpeg_bin: Path | str | None = None) -> Path | None:
    if ffmpeg_bin:
        p = Path(ffmpeg_bin)
        return p if p.is_file() else None
    try:
        cfg_p = get_settings().resolved_ffmpeg_bin
        if cfg_p.is_file():
            return cfg_p
    except Exception:
        pass
    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def _optin_config_path(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    return cfg.data_root / "cloud_video_optin.json"


def _load_cloud_optin_flags(settings: Settings | None = None) -> dict[str, bool]:
    path = _optin_config_path(settings)
    if not path.is_file():
        return {k: False for k in CLOUD_VIDEO_PROVIDERS}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {k: bool(raw.get(k, False)) for k in CLOUD_VIDEO_PROVIDERS}
    except (OSError, ValueError):
        pass
    return {k: False for k in CLOUD_VIDEO_PROVIDERS}


def _save_cloud_optin_flags(flags: dict[str, bool], settings: Settings | None = None) -> None:
    path = _optin_config_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: bool(flags.get(k, False)) for k in CLOUD_VIDEO_PROVIDERS}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Optional BYO-Key Cloud Video Provider Registry (DPAPI SecretVault)
# ---------------------------------------------------------------------------


def get_cloud_video_providers_status(*, settings: Settings | None = None) -> dict[str, Any]:
    """Report BYO-Key cloud video providers honestly (`configured: False` by default, zero plaintext exposure)."""
    cfg = settings or get_settings()
    optin = _load_cloud_optin_flags(cfg)
    stored_refs: set[str] = set()
    vault_ok = True
    try:
        vault = SecretVault(cfg.secrets_dir)
        stored_refs = set(vault.list_refs())
    except Exception:
        vault_ok = False

    providers: dict[str, dict[str, Any]] = {}
    for key, meta in CLOUD_VIDEO_PROVIDERS.items():
        has_key = meta["vault_ref"] in stored_refs
        is_opt_in = bool(optin.get(key, False))
        providers[key] = {
            "key": key,
            "name": meta["name"],
            "description_tr": meta["description_tr"],
            "configured": has_key,
            "opt_in_enabled": has_key and is_opt_in,
            "ready_for_call": has_key and is_opt_in,
            "storage": "Windows DPAPI SecretVault",
            "billing_guard": "Kullanıcının kendi API anahtarı + açık onayı olmadan asla çağrılmaz.",
        }
    return {
        "vault_available": vault_ok,
        "any_configured": any(p["configured"] for p in providers.values()),
        "any_opt_in_active": any(p["opt_in_enabled"] for p in providers.values()),
        "providers": providers,
    }


def configure_cloud_video_provider(
    provider_key: str,
    api_key: str,
    *,
    opt_in: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Store a user-supplied BYO API key encrypted in Windows DPAPI SecretVault with explicit opt-in flag."""
    if provider_key not in CLOUD_VIDEO_PROVIDERS:
        raise ValueError(f"Desteklenmeyen bulut video sağlayıcısı: {provider_key!r}")
    cleaned_key = (api_key or "").strip()
    if len(cleaned_key) < 8:
        raise ValueError("API anahtarı en az 8 karakter olmalıdır.")

    cfg = settings or get_settings()
    vault = SecretVault(cfg.secrets_dir)
    vault.set_secret(CLOUD_VIDEO_PROVIDERS[provider_key]["vault_ref"], cleaned_key)

    flags = _load_cloud_optin_flags(cfg)
    flags[provider_key] = bool(opt_in)
    _save_cloud_optin_flags(flags, cfg)
    return get_cloud_video_providers_status(settings=cfg)


def remove_cloud_video_provider(provider_key: str, *, settings: Settings | None = None) -> dict[str, Any]:
    """Delete a stored BYO cloud video key from DPAPI SecretVault and disable opt-in."""
    if provider_key not in CLOUD_VIDEO_PROVIDERS:
        raise ValueError(f"Desteklenmeyen bulut video sağlayıcısı: {provider_key!r}")
    cfg = settings or get_settings()
    vault = SecretVault(cfg.secrets_dir)
    vault.delete_secret(CLOUD_VIDEO_PROVIDERS[provider_key]["vault_ref"])
    flags = _load_cloud_optin_flags(cfg)
    flags[provider_key] = False
    _save_cloud_optin_flags(flags, cfg)
    return get_cloud_video_providers_status(settings=cfg)


# ---------------------------------------------------------------------------
# ComfyUI Local Discovery & Visual Engine Status
# ---------------------------------------------------------------------------


def _scan_comfyui_installation(comfyui_dir: Path | str | None = None) -> dict[str, Any]:
    candidates: list[Path] = []
    if comfyui_dir is not None:
        candidates.append(Path(comfyui_dir))
    candidates.extend(PREFERRED_COMFYUI_DIRS)

    detected_dir: Path | None = None
    for cand in candidates:
        if cand.is_dir():
            detected_dir = cand
            break

    buckets: dict[str, list[str]] = {
        "checkpoints": [],
        "unet": [],
        "diffusion_models": [],
        "vae": [],
        "clip": [],
        "loras": [],
    }
    if detected_dir is not None:
        models_root = detected_dir / "models"
        for bucket in buckets:
            bdir = models_root / bucket
            if not bdir.is_dir():
                continue
            found: list[str] = []
            try:
                for p in sorted(bdir.rglob("*")):
                    if p.is_file() and p.suffix.lower() in (".safetensors", ".gguf"):
                        found.append(p.relative_to(bdir).as_posix())
            except OSError:
                pass
            buckets[bucket] = found[:64]

    all_weights = [w.lower() for lst in buckets.values() for w in lst]
    return {
        "installed": detected_dir is not None,
        "install_dir": str(detected_dir) if detected_dir else str(PREFERRED_COMFYUI_DIRS[0]),
        "weights": buckets,
        "total_weights": sum(len(v) for v in buckets.values()),
        "has_flux2_weights": any("flux" in w for w in all_weights),
        "has_wan22_weights": any("wan" in w for w in all_weights),
        "has_ltx2_weights": any("ltx" in w for w in all_weights),
    }


def _probe_comfyui_server(comfyui_url: str) -> dict[str, Any]:
    url = _assert_loopback_comfyui_url(comfyui_url)
    try:
        with httpx.Client(timeout=3.5, follow_redirects=False) as client:
            resp = client.get(f"{url}/system_stats")
        if resp.status_code == 200:
            stats = resp.json() if resp.content else {}
            return {"running": True, "endpoint": url, "status": "healthy", "system_stats": stats, "error": None}
        return {"running": False, "endpoint": url, "status": "http_error", "system_stats": None, "error": f"HTTP {resp.status_code}"}
    except (httpx.HTTPError, ValueError, OSError) as exc:
        return {"running": False, "endpoint": url, "status": "stopped", "system_stats": None, "error": redact_secrets(str(exc))}


def get_visual_engines_status(
    *,
    comfyui_url: str | None = None,
    comfyui_dir: Path | str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Honestly report status of Local 2.5D Parallax, Local ComfyUI, Workflows, and BYO Cloud Video."""
    cfg = settings or get_settings()
    resolved_url = (comfyui_url or cfg.comfyui_url or DEFAULT_COMFYUI_URL).strip()
    server = _probe_comfyui_server(resolved_url)
    install = _scan_comfyui_installation(comfyui_dir)

    cv2_ok = False
    try:
        import cv2  # noqa: F401

        cv2_ok = True
    except ImportError:
        cv2_ok = False

    ffmpeg_path = _resolve_ffmpeg_bin()
    parallax_ready = cv2_ok and (ffmpeg_path is not None)

    return {
        "ok": True,
        "gpu": query_gpu_vram_mb(),
        "parallax_2_5d": {
            "available": parallax_ready,
            "status": "ready" if parallax_ready else "missing_dependency",
            "opencv_available": cv2_ok,
            "ffmpeg_path": str(ffmpeg_path) if ffmpeg_path else None,
            "supported_motions": list(PARALLAX_MOTIONS),
            "supported_aspect_ratios": list(ASPECT_RATIO_RESOLUTIONS.keys()),
            "description_tr": "Yerel derinlik ağırlıklı 2.5D kamera paralaksı + ışık süpürmesi + film greni (ComfyUI gerektirmez).",
        },
        "comfyui": {
            "running": server["running"],
            "endpoint": server["endpoint"],
            "status": server["status"],
            "error": server["error"],
            "installed": install["installed"],
            "install_dir": install["install_dir"],
            "total_weights": install["total_weights"],
            "weights": install["weights"],
            "workflow_builders": {
                "flux2_klein_gguf": {
                    "builder": "build_flux2_klein_workflow",
                    "weights_detected": install["has_flux2_weights"],
                    "vram_note": "RTX 3060 Ti 8 GB için Q4_K_M GGUF önerilir.",
                },
                "wan22_ti2v_5b": {
                    "builder": "build_wan22_i2v_workflow",
                    "weights_detected": install["has_wan22_weights"],
                    "vram_note": "8 GB VRAM için VAEDecodeTiled + Q4_K_M GGUF kullanılır.",
                },
                "ltx2_gguf": {
                    "builder": "build_ltx2_gguf_workflow",
                    "weights_detected": install["has_ltx2_weights"],
                    "vram_note": "8 GB VRAM için GGUF + tiled VAE çözme kullanılır.",
                },
            },
        },
        "cloud_video_byo": get_cloud_video_providers_status(settings=cfg),
    }


# ---------------------------------------------------------------------------
# ComfyUI Workflow JSON Builders (RTX 3060 Ti 8 GB VRAM Optimized)
# ---------------------------------------------------------------------------


def build_flux2_klein_workflow(
    prompt: str,
    *,
    negative_prompt: str = "blurry, watermark, lowres, deformed, text artifacts",
    width: int = 1024,
    height: int = 1536,
    steps: int = 6,
    cfg: float = 1.0,
    seed: int = 42,
    unet_name: str = "flux-2-klein-4b-Q4_K_M.gguf",
    clip_name: str = "qwen_3_4b_fp8.safetensors",
    vae_name: str = "ae.safetensors",
    filename_prefix: str = "vf_flux2_klein",
) -> dict[str, Any]:
    """Build a ComfyUI API workflow JSON for FLUX.2 [klein] GGUF/safetensors 9:16 editorial art."""
    clean_unet = _validate_weight_name(unet_name, "unet_name")
    clean_clip = _validate_weight_name(clip_name, "clip_name")
    clean_vae = _validate_weight_name(vae_name, "vae_name")
    loader_class = "UnetLoaderGGUF" if clean_unet.lower().endswith(".gguf") else "UNETLoader"
    unet_inputs: dict[str, Any] = (
        {"unet_name": clean_unet}
        if loader_class == "UnetLoaderGGUF"
        else {"unet_name": clean_unet, "weight_dtype": "fp8_e4m3fn"}
    )

    w = max(512, min(1536, int(width) - (int(width) % 16)))
    h = max(512, min(1920, int(height) - (int(height) % 16)))

    return {
        "1": {"class_type": loader_class, "inputs": unet_inputs},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clean_clip, "type": "flux"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": clean_vae}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": str(prompt).strip(), "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": str(negative_prompt).strip(), "clip": ["2", 0]}},
        "6": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "seed": int(seed),
                "steps": max(4, min(30, int(steps))),
                "cfg": float(cfg),
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["6", 0],
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": str(filename_prefix), "images": ["8", 0]}},
    }


def build_wan22_i2v_workflow(
    prompt: str,
    *,
    image_name: str = "input_frame.png",
    negative_prompt: str = "blurry, static, jitter, watermark, text, distorted limbs",
    width: int = 720,
    height: int = 1280,
    frames: int = 49,
    fps: int = 16,
    steps: int = 20,
    cfg: float = 5.0,
    seed: int = 42,
    unet_name: str = "wan2.2_ti2v_5B_Q4_K_M.gguf",
    clip_name: str = "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    vae_name: str = "wan2.2_vae.safetensors",
    filename_prefix: str = "vf_wan22_i2v",
) -> dict[str, Any]:
    """Build a ComfyUI API workflow JSON for Wan 2.2 TI2V-5B I2V tuned for 8 GB VRAM (`VAEDecodeTiled`)."""
    clean_unet = _validate_weight_name(unet_name, "unet_name")
    clean_clip = _validate_weight_name(clip_name, "clip_name")
    clean_vae = _validate_weight_name(vae_name, "vae_name")
    if "/" in image_name or "\\" in image_name or ".." in image_name:
        raise SecurityError(f"Güvensiz girdi görsel adı: {image_name!r}")

    loader_class = "UnetLoaderGGUF" if clean_unet.lower().endswith(".gguf") else "UNETLoader"
    unet_inputs: dict[str, Any] = (
        {"unet_name": clean_unet}
        if loader_class == "UnetLoaderGGUF"
        else {"unet_name": clean_unet, "weight_dtype": "fp8_e4m3fn"}
    )
    w = max(480, min(1088, int(width) - (int(width) % 16)))
    h = max(480, min(1280, int(height) - (int(height) % 16)))
    length = max(17, min(81, int(frames)))

    return {
        "1": {"class_type": loader_class, "inputs": unet_inputs},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clean_clip, "type": "wan"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": clean_vae}},
        "4": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": str(prompt).strip(), "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": str(negative_prompt).strip(), "clip": ["2", 0]}},
        "7": {
            "class_type": "WanImageToVideo",
            "inputs": {
                "positive": ["5", 0],
                "negative": ["6", 0],
                "vae": ["3", 0],
                "width": w,
                "height": h,
                "length": length,
                "batch_size": 1,
                "start_image": ["4", 0],
            },
        },
        "8": {
            "class_type": "KSampler",
            "inputs": {
                "seed": int(seed),
                "steps": max(8, min(35, int(steps))),
                "cfg": float(cfg),
                "sampler_name": "uni_pc",
                "scheduler": "simple",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["7", 0],
                "negative": ["7", 1],
                "latent_image": ["7", 2],
            },
        },
        "9": {
            "class_type": "VAEDecodeTiled",
            "inputs": {"samples": ["8", 0], "vae": ["3", 0], "tile_size": 256, "overlap": 64},
        },
        "10": {
            "class_type": "VHS_VideoCombine",
            "inputs": {
                "images": ["9", 0],
                "frame_rate": int(fps),
                "loop_count": 0,
                "filename_prefix": str(filename_prefix),
                "format": "video/h264-mp4",
                "pix_fmt": "yuv420p",
                "crf": 19,
                "save_output": True,
            },
        },
    }


def build_ltx2_gguf_workflow(
    prompt: str,
    *,
    image_name: str | None = None,
    negative_prompt: str = "low quality, worst quality, deformed, jittery, watermark",
    width: int = 768,
    height: int = 1280,
    frames: int = 65,
    fps: int = 24,
    steps: int = 18,
    cfg: float = 3.0,
    seed: int = 42,
    unet_name: str = "ltx-2-gguf-Q4_K_M.gguf",
    clip_name: str = "t5xxl_fp8_e4m3fn.safetensors",
    vae_name: str = "ltx2_vae.safetensors",
    filename_prefix: str = "vf_ltx2",
) -> dict[str, Any]:
    """Build a ComfyUI API workflow JSON for LTX-2 GGUF text/image-to-video on 8 GB VRAM."""
    clean_unet = _validate_weight_name(unet_name, "unet_name")
    clean_clip = _validate_weight_name(clip_name, "clip_name")
    clean_vae = _validate_weight_name(vae_name, "vae_name")

    loader_class = "UnetLoaderGGUF" if clean_unet.lower().endswith(".gguf") else "UNETLoader"
    unet_inputs: dict[str, Any] = (
        {"unet_name": clean_unet}
        if loader_class == "UnetLoaderGGUF"
        else {"unet_name": clean_unet, "weight_dtype": "fp8_e4m3fn"}
    )
    w = max(512, min(1024, int(width) - (int(width) % 32)))
    h = max(512, min(1280, int(height) - (int(height) % 32)))
    length = max(17, min(97, int(frames)))

    graph: dict[str, Any] = {
        "1": {"class_type": loader_class, "inputs": unet_inputs},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clean_clip, "type": "ltxv"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": clean_vae}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": str(prompt).strip(), "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": str(negative_prompt).strip(), "clip": ["2", 0]}},
        "6": {
            "class_type": "EmptyLTXVLatentVideo",
            "inputs": {"width": w, "height": h, "length": length, "batch_size": 1},
        },
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "seed": int(seed),
                "steps": max(8, min(32, int(steps))),
                "cfg": float(cfg),
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["6", 0],
            },
        },
        "8": {
            "class_type": "VAEDecodeTiled",
            "inputs": {"samples": ["7", 0], "vae": ["3", 0], "tile_size": 256, "overlap": 64},
        },
        "9": {
            "class_type": "VHS_VideoCombine",
            "inputs": {
                "images": ["8", 0],
                "frame_rate": int(fps),
                "loop_count": 0,
                "filename_prefix": str(filename_prefix),
                "format": "video/h264-mp4",
                "pix_fmt": "yuv420p",
                "crf": 19,
                "save_output": True,
            },
        },
    }
    if image_name:
        if "/" in image_name or "\\" in image_name or ".." in image_name:
            raise SecurityError(f"Güvensiz girdi görsel adı: {image_name!r}")
        graph["10"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    return graph


def dispatch_comfyui_workflow(
    workflow: dict[str, Any],
    *,
    comfyui_url: str = DEFAULT_COMFYUI_URL,
    timeout_sec: float = 15.0,
    prepare_gpu: bool = True,
) -> dict[str, Any]:
    """Safely release VRAM if needed and submit a workflow JSON directly to local ComfyUI `POST /prompt`."""
    url = _assert_loopback_comfyui_url(comfyui_url)
    if prepare_gpu:
        try:
            vram = query_gpu_vram_mb()
            if vram.get("available") and int(vram.get("free_mb") or 0) < 4200:
                unload_all_gpu_consumers(include_lemonade=True, include_tts=True)
        except Exception:
            pass

    cid = str(uuid.uuid4())
    try:
        with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
            resp = client.post(f"{url}/prompt", json={"prompt": workflow, "client_id": cid})
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "prompt_id": None,
                    "client_id": cid,
                    "endpoint": url,
                    "error": f"ComfyUI HTTP {resp.status_code}: {redact_secrets(resp.text[:320])}",
                }
            body = resp.json()
            return {
                "ok": True,
                "prompt_id": body.get("prompt_id"),
                "client_id": cid,
                "endpoint": url,
                "error": None,
            }
    except (httpx.HTTPError, ValueError, OSError) as exc:
        return {
            "ok": False,
            "prompt_id": None,
            "client_id": cid,
            "endpoint": url,
            "error": f"ComfyUI sunucusuna bağlanılamadı: {redact_secrets(str(exc))}",
        }


# ---------------------------------------------------------------------------
# Local 2.5D Depth Parallax Engine (Works Immediately, Zero ComfyUI Needed)
# ---------------------------------------------------------------------------


def _ease_in_out_sine(t: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))


def _synthesize_pseudo_depth_map(rgb_overscan: np.ndarray) -> np.ndarray:
    """Compute a smooth continuous pseudo-depth map in [0.0, 1.0] (1.0=foreground, 0.0=background).

    Combines:
    - Local visual sharpness / edge saliency (in-focus foreground subjects have higher gradient energy),
    - Radial hero prominence (subject near optical center slightly forward),
    - Vertical perspective cue (lower plane closer, upper sky deeper),
    heavily Gaussian-smoothed so 2.5D parallax warping stays fluid with zero tearing.
    """
    import cv2

    h, w = rgb_overscan.shape[:2]
    small_w, small_h = 270, max(160, int(round(270 * (h / float(w)))))
    small = cv2.resize(rgb_overscan, (small_w, small_h), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0

    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.sqrt(gx * gx + gy * gy)
    grad_smooth = cv2.GaussianBlur(grad, (0, 0), sigmaX=14.0, sigmaY=14.0)
    g_max = float(np.percentile(grad_smooth, 98)) or 1.0
    saliency = np.clip(grad_smooth / g_max, 0.0, 1.0)

    yy, xx = np.mgrid[0:small_h, 0:small_w].astype(np.float32)
    yn = yy / max(1.0, float(small_h - 1))
    xn = xx / max(1.0, float(small_w - 1))

    # Radial focal dome centered slightly above geometric center (classic portrait rule-of-thirds)
    r2 = ((xn - 0.5) / 0.44) ** 2 + ((yn - 0.46) / 0.40) ** 2
    radial = np.exp(-r2 * 1.15)
    # Perspective ground plane cue (bottom slightly closer than top sky)
    vertical = np.clip(0.22 + 0.78 * (yn ** 1.15), 0.0, 1.0)

    depth_small = 0.42 * saliency + 0.36 * radial + 0.22 * vertical
    depth_small = cv2.GaussianBlur(depth_small.astype(np.float32), (0, 0), sigmaX=16.0, sigmaY=16.0)
    d_min, d_max = float(depth_small.min()), float(depth_small.max())
    if d_max - d_min > 1e-5:
        depth_small = (depth_small - d_min) / (d_max - d_min)
    else:
        depth_small = np.full_like(depth_small, 0.5)

    return cv2.resize(depth_small, (w, h), interpolation=cv2.INTER_CUBIC).astype(np.float32)


def generate_editorial_hero_still(
    out_png: Path | str,
    *,
    width: int = 1080,
    height: int = 1920,
    accent_hex: str = "#E8A838",
    secondary_hex: str = "#38BDF8",
    seed: int = 42,
) -> Path:
    """Create a rich multi-layered procedural editorial studio still suitable for 2.5D parallax."""
    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    raw_a = accent_hex.strip().lstrip("#")
    raw_b = secondary_hex.strip().lstrip("#")
    acc = (232, 168, 56) if len(raw_a) != 6 else (int(raw_a[0:2], 16), int(raw_a[2:4], 16), int(raw_a[4:6], 16))
    sec = (56, 189, 248) if len(raw_b) != 6 else (int(raw_b[0:2], 16), int(raw_b[2:4], 16), int(raw_b[4:6], 16))

    yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    top = np.array([8.0, 12.0, 24.0], dtype=np.float32)
    bot = np.array([22.0, 30.0, 48.0], dtype=np.float32)
    bg = top * (1.0 - yy[:, :, None]) + bot * yy[:, :, None]

    # Atmospheric radial cinema glow
    r2 = ((xx - 0.52) * 1.15) ** 2 + ((yy - 0.40) * 1.45) ** 2
    glow = np.exp(-r2 * 4.5)[:, :, None]
    arr = np.clip(bg + glow * np.array(acc, dtype=np.float32) * 0.42, 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB")

    # Midground geometric architectural horizons + crisp foreground focal emblem
    draw = ImageDraw.Draw(img, "RGBA")
    cx, cy = width // 2, int(height * 0.46)
    for idx, rad in enumerate((int(width * 0.42), int(width * 0.31), int(width * 0.21))):
        col = sec if idx % 2 == 0 else acc
        draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=(*col, 130 + idx * 35), width=max(3, 8 - idx * 2))

    # Crisp layered silhouette monoliths in foreground for strong parallax depth cue
    rng = np.random.default_rng(seed)
    for i in range(7):
        bx = int((0.12 + i * 0.125) * width)
        bw = int(width * 0.085)
        bh = int(height * (0.14 + 0.14 * float(rng.random())))
        by0 = int(height * 0.78) - bh
        draw.rounded_rectangle(
            [bx - bw // 2, by0, bx + bw // 2, int(height * 0.86)],
            radius=12,
            fill=(16, 24, 38, 225),
            outline=(*sec, 120),
            width=2,
        )

    # Central crisp luminous focal core
    core_r = int(width * 0.12)
    draw.ellipse([cx - core_r, cy - core_r, cx + core_r, cy + core_r], fill=(*acc, 215), outline=(255, 248, 232, 240), width=5)

    img = img.filter(ImageFilter.SMOOTH_MORE)
    img.save(out_p, format="PNG")
    return out_p


def render_2_5d_parallax_clip(
    image_path: Path | str,
    out_mp4: Path | str,
    *,
    duration_sec: float = 4.0,
    fps: int = 30,
    motion: str = "dolly_zoom",
    aspect_ratio: str = "9:16",
    add_grain: bool = True,
    ffmpeg_bin: Path | str | None = None,
    light_sweep: bool = True,
    vignette: bool = True,
) -> dict[str, Any]:
    """Render a smooth depth-weighted 2.5D parallax H.264 MP4 clip from any still image."""
    import cv2

    src_p = Path(image_path)
    if not src_p.is_file():
        raise FileNotFoundError(f"2.5D kaynak görsel bulunamadı: {src_p}")

    ff_exe = _resolve_ffmpeg_bin(ffmpeg_bin)
    if ff_exe is None:
        raise FileNotFoundError("FFmpeg çalıştırılabilir dosyası bulunamadı.")

    out_p = Path(out_mp4).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)

    target_w, target_h = ASPECT_RATIO_RESOLUTIONS.get(aspect_ratio, (1080, 1920))
    fps_i = max(12, min(60, int(fps)))
    dur_f = max(0.8, min(30.0, float(duration_sec)))
    total_frames = max(12, int(round(dur_f * fps_i)))
    resolved_motion = motion if motion in PARALLAX_MOTIONS else "dolly_zoom"

    t0 = time.perf_counter()

    # Load safely with Pillow (handles Turkish Unicode paths cleanly on Windows)
    with Image.open(src_p) as pil_img:
        src_rgb = np.asarray(pil_img.convert("RGB"), dtype=np.uint8)

    # Overscan 1.18x to preserve crisp resolution with zero black borders under parallax displacement
    overscan = 1.18
    os_w = int(round(target_w * overscan))
    os_h = int(round(target_h * overscan))
    sh, sw = src_rgb.shape[:2]
    src_ar = sw / float(max(1, sh))
    dst_ar = os_w / float(os_h)
    if src_ar > dst_ar:
        crop_w = int(round(sh * dst_ar))
        x0 = max(0, (sw - crop_w) // 2)
        cropped = src_rgb[:, x0 : x0 + crop_w]
    else:
        crop_h = int(round(sw / dst_ar))
        y0 = max(0, (sh - crop_h) // 2)
        cropped = src_rgb[y0 : y0 + crop_h, :]

    canvas = cv2.resize(cropped, (os_w, os_h), interpolation=cv2.INTER_LANCZOS4)
    depth_os = _synthesize_pseudo_depth_map(canvas)

    # Precompute target grid mapped into overscan center coordinates
    pad_x = (os_w - target_w) * 0.5
    pad_y = (os_h - target_h) * 0.5
    grid_y, grid_x = np.mgrid[0:target_h, 0:target_w].astype(np.float32)
    base_x = grid_x + pad_x
    base_y = grid_y + pad_y

    # Normalized centered coordinates [-1, 1] for radial zoom & light/vignette
    nx = (grid_x / float(target_w - 1) - 0.5) * 2.0
    ny = (grid_y / float(target_h - 1) - 0.5) * 2.0

    # Sample depth field aligned to target frame
    depth_crop = depth_os[int(pad_y) : int(pad_y) + target_h, int(pad_x) : int(pad_x) + target_w]
    # Weight factor: foreground (depth=1) moves 2.6x more than background (depth=0)
    parallax_weight = (0.38 + 0.92 * depth_crop).astype(np.float32)

    # Precompute subtle cinematic vignette mask
    if vignette:
        vr2 = (nx * 0.85) ** 2 + (ny * 0.85) ** 2
        vig_mask = np.clip(1.0 - 0.24 * (vr2 ** 1.4), 0.72, 1.0)[:, :, None].astype(np.float32)
    else:
        vig_mask = None

    # Precompute diagonal axis for sweeping atmospheric light beam
    diag_coord = (nx * 0.65 + ny * 0.75).astype(np.float32)

    tmp_mp4 = out_p.with_name(out_p.stem + ".tmp.mp4")
    ff_cmd = [
        str(ff_exe),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{target_w}x{target_h}",
        "-r",
        str(fps_i),
        "-i",
        "pipe:0",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "19",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]

    proc = subprocess.Popen(
        ff_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        shell=False,
    )

    rng = np.random.default_rng(2026)
    max_shift_x = pad_x * 0.72
    max_shift_y = pad_y * 0.72
    cx_os = os_w * 0.5
    cy_os = os_h * 0.5

    try:
        assert proc.stdin is not None
        for f_idx in range(total_frames):
            t_lin = f_idx / float(max(1, total_frames - 1))
            t_e = _ease_in_out_sine(t_lin)

            if resolved_motion == "dolly_zoom":
                # Vertigo-style differential zoom: foreground zooms stronger while background expands slightly slower
                zoom_fg = 1.0 + 0.115 * t_e
                zoom_bg = 1.0 + 0.035 * t_e
                zoom_field = zoom_bg + (zoom_fg - zoom_bg) * depth_crop
                shift_x = math.sin(t_lin * math.pi) * (max_shift_x * 0.35)
                shift_y = -0.18 * max_shift_y * t_e
            elif resolved_motion == "dolly_in":
                zoom_field = 1.0 + (0.045 + 0.085 * depth_crop) * t_e
                shift_x = 0.0
                shift_y = -0.12 * max_shift_y * t_e
            elif resolved_motion == "orbit_pan":
                zoom_field = 1.02 + 0.045 * depth_crop
                shift_x = (-0.65 + 1.30 * t_e) * max_shift_x
                shift_y = math.sin(t_lin * math.pi) * (max_shift_y * 0.25)
            elif resolved_motion == "crane_up":
                zoom_field = 1.0 + (0.03 + 0.05 * depth_crop) * (1.0 - t_e)
                shift_x = (-0.20 + 0.40 * t_e) * max_shift_x
                shift_y = (0.58 - 1.16 * t_e) * max_shift_y
            elif resolved_motion == "handheld_cinematic":
                zoom_field = 1.03 + 0.055 * depth_crop * t_e
                shift_x = (math.sin(t_lin * 2.0 * math.pi * 1.2) * 0.45 + 0.20 * t_e) * max_shift_x
                shift_y = math.cos(t_lin * 2.0 * math.pi * 0.9) * 0.30 * max_shift_y
            else:  # ken_burns_parallax
                zoom_field = 1.0 + (0.04 + 0.075 * depth_crop) * t_e
                shift_x = (-0.42 + 0.84 * t_e) * max_shift_x
                shift_y = (-0.25 + 0.50 * t_e) * max_shift_y

            inv_zoom = 1.0 / zoom_field
            map_x = (cx_os + (base_x - cx_os) * inv_zoom + shift_x * parallax_weight).astype(np.float32)
            map_y = (cy_os + (base_y - cy_os) * inv_zoom + shift_y * parallax_weight).astype(np.float32)

            warped = cv2.remap(
                canvas,
                map_x,
                map_y,
                interpolation=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REFLECT_101,
            )

            frame_f = warped.astype(np.float32)

            # Subtle sweeping volumetric cinema light ray across frame
            if light_sweep:
                beam_pos = -1.35 + 2.70 * t_lin
                beam = np.exp(-((diag_coord - beam_pos) ** 2) * 5.2)[:, :, None]
                frame_f += beam * np.array([22.0, 17.0, 10.0], dtype=np.float32)

            if vig_mask is not None:
                frame_f *= vig_mask

            if add_grain:
                # Subtle photographic luma grain (prevents H.264 gradient banding)
                grain = rng.normal(0.0, 3.2, size=(target_h, target_w, 1)).astype(np.float32)
                frame_f += grain

            frame_u8 = np.clip(frame_f, 0.0, 255.0).astype(np.uint8)
            proc.stdin.write(frame_u8.tobytes())

        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait(timeout=60)
        if rc != 0 or not tmp_mp4.is_file():
            raise RuntimeError(f"FFmpeg 2.5D MP4 kodlama başarısız (rc={rc}): {stderr_out[:400]}")
    except Exception:
        with contextlib.suppress(Exception):
            proc.kill()
            proc.wait(timeout=5)
        with contextlib.suppress(OSError):
            if tmp_mp4.exists():
                tmp_mp4.unlink()
        raise

    os.replace(tmp_mp4, out_p)
    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "ok": True,
        "engine": "2_5d_parallax",
        "source_image": str(src_p),
        "out_mp4": str(out_p),
        "motion": resolved_motion,
        "aspect_ratio": aspect_ratio,
        "resolution": [target_w, target_h],
        "fps": fps_i,
        "duration_sec": round(total_frames / float(fps_i), 2),
        "frames_rendered": total_frames,
        "add_grain": add_grain,
        "file_size_bytes": out_p.stat().st_size,
        "elapsed_sec": elapsed,
    }


def generate_lemonade_scene_image(
    prompt: str,
    *,
    aspect_ratio: str = "9:16",
    out_path: Path | str | None = None,
    steps: int = 6,
    unload_llm_first: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Generate a cinematic local scene frame via Lemonade `SDXL-Turbo` in native aspect ratio."""
    import io
    from PIL import ImageFilter
    from services.model_router.lemonade_client import LemonadeClient, LemonadeError

    cfg = settings or get_settings()
    target_w, target_h = ASPECT_RATIO_RESOLUTIONS.get(aspect_ratio, (1080, 1920))
    if aspect_ratio == "9:16":
        size_candidates = ("512x896", "512x768", "512x512")
    elif aspect_ratio == "16:9":
        size_candidates = ("896x512", "768x512", "512x512")
    elif aspect_ratio == "4:5":
        size_candidates = ("512x640", "512x512")
    else:
        size_candidates = ("512x512",)

    clean_prompt = re.sub(r"\s+", " ", (prompt or "").strip())
    clean_prompt = re.sub(
        r"\b(glowing\s+text|with\s+text|showing\s+text|readable\s+text|displaying\s+text|showing\s+a\s+date[^,]*|digital\s+text|neon\s+text|text\s+on\s+screen|holographic\s+text|written\s+words)\b",
        "",
        clean_prompt,
        flags=re.IGNORECASE,
    )
    clean_prompt = re.sub(r"\b(digital\s+tablet\s+screen|tablet\s+screen)\b", "glowing frosted glass device reflecting light", clean_prompt, flags=re.IGNORECASE)
    clean_prompt = re.sub(r"\s*,\s*,+", ", ", clean_prompt)
    clean_prompt = re.sub(r"\s+", " ", clean_prompt).strip(" ,")
    enriched_prompt = (
        f"{clean_prompt}, cinematic 35mm film still, Kodak Vision3 color grading, "
        "dramatic volumetric lighting, sharp focus, rich natural detail, clean framing, "
        "no text, no letters, no watermarks"
    )

    client = LemonadeClient(settings=cfg)
    client.ensure_server_running()

    raw_res: dict[str, Any] | None = None
    last_exc: Exception | None = None
    for idx_sz, gen_size in enumerate(size_candidates):
        try:
            raw_res = client.generate_image(
                prompt=enriched_prompt,
                model=getattr(cfg, "lemonade_image_model", "SDXL-Turbo"),
                size=gen_size,
                steps=steps,
                cfg_scale=1.0,
                timeout_sec=240.0,
                unload_llm_first=unload_llm_first if idx_sz == 0 else False,
            )
            break
        except LemonadeError as exc:
            last_exc = exc
            msg_low = str(exc).lower()
            if ("400" in msg_low or "size" in msg_low or "dimension" in msg_low) and idx_sz < len(size_candidates) - 1:
                continue
            raise
    if raw_res is None:
        raise last_exc or LemonadeError("SDXL-Turbo görsel üretemedi")

    if out_path is None:
        previews_dir = cfg.resolved_media_root / "previews"
        previews_dir.mkdir(parents=True, exist_ok=True)
        dest = previews_dir / f"ai_scene_{uuid.uuid4().hex[:10]}.png"
    else:
        dest = Path(out_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(io.BytesIO(raw_res["image_bytes"])) as im:
        rgb = im.convert("RGB")
        # Cover-fit crop to exact target aspect ratio cleanly without distortion
        src_ratio = rgb.width / float(max(1, rgb.height))
        tgt_ratio = target_w / float(max(1, target_h))
        if abs(src_ratio - tgt_ratio) > 0.01:
            if src_ratio > tgt_ratio:
                new_w = max(16, int(round(rgb.height * tgt_ratio)))
                x0 = max(0, (rgb.width - new_w) // 2)
                rgb = rgb.crop((x0, 0, x0 + new_w, rgb.height))
            else:
                new_h = max(16, int(round(rgb.width / tgt_ratio)))
                y0 = max(0, (rgb.height - new_h) // 2)
                rgb = rgb.crop((0, y0, rgb.width, y0 + new_h))
        upscaled = rgb.resize((target_w, target_h), Image.Resampling.LANCZOS).filter(
            ImageFilter.UnsharpMask(radius=1.2, percent=95, threshold=3)
        )
        tmp_dest = dest.with_suffix(".tmp.png")
        upscaled.save(tmp_dest, format="PNG", optimize=True)
        os.replace(tmp_dest, dest)

    return {
        "ok": True,
        "path": str(dest),
        "filename": dest.name,
        "model_used": raw_res["model_id"],
        "width": target_w,
        "height": target_h,
        "aspect_ratio": aspect_ratio,
        "latency_ms": raw_res["latency_ms"],
    }


__all__ = [
    "ASPECT_RATIO_RESOLUTIONS",
    "CLOUD_VIDEO_PROVIDERS",
    "DEFAULT_COMFYUI_URL",
    "PARALLAX_MOTIONS",
    "build_flux2_klein_workflow",
    "build_ltx2_gguf_workflow",
    "build_wan22_i2v_workflow",
    "configure_cloud_video_provider",
    "dispatch_comfyui_workflow",
    "generate_editorial_hero_still",
    "generate_lemonade_scene_image",
    "get_cloud_video_providers_status",
    "get_visual_engines_status",
    "remove_cloud_video_provider",
    "render_2_5d_parallax_clip",
]
