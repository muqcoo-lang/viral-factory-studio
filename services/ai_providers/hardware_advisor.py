"""Universal Windows Hardware Analyzer & 3-Slot AI Tier Advisor (v7.0).

Designed to run accurately on ANY Windows PC:
- CPU-only / integrated GPU laptops -> Cloud BYOK or lightweight local Ollama
- Midrange 6-8 GB NVIDIA GPUs (RTX 3060 Ti / 4060) -> Ollama Qwen 3 8B/14B (keep_alive=0) + Wan 2.2 Q5 + VoxCPM2
- High-VRAM 12-16 GB GPUs (RTX 3060 12GB / 4070 / 4080) -> Ollama Qwen 3 14B / 30B-A3B + Wan 2.2 + VoxCPM2
- Enthusiast 24 GB+ GPUs (RTX 3090 / 4090 / 5090) -> Ollama Qwen 3 32B / 30B-A3B + Wan 2.2 Max Quality + VoxCPM2
- AMD / Intel discrete GPUs -> Detected honestly via Windows CIM (Win32_VideoController); recommends Ollama/Lemonade + Cloud Video.

Never hardcodes a specific drive letter or GPU model.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from services.models.model_manager import (
    MODEL_CATALOG,
    get_catalog_status,
    get_storage_root,
    resolve_comfy_root,
    scan_storage_drives,
)
from vf_core.config import get_settings
from vf_core.hardware import query_nvidia_gpu

CONSUMER_WEB_VS_API_NOTICE_TR = (
    "Önemli Bilgi: ChatGPT Plus, Claude Pro, Gemini Advanced, Higgsfield veya Kling web abonelikleri "
    "otomatik API kredisi içermez. Bulut sağlayıcıları kullanmak için ilgili platformun geliştirici "
    "(API) panelinden API anahtarı oluşturup buraya girmeniz gerekir. Yerel motorlar (Ollama, Lemonade, "
    "Wan 2.2, VoxCPM2) ise tamamen ücretsiz ve cihazınızda çalışır."
)


def _detect_any_gpu_windows() -> dict[str, Any]:
    """Detect NVIDIA first via nvidia-smi, else query Win32_VideoController for AMD/Intel/iGPU."""
    nv = query_nvidia_gpu()
    if nv.available:
        return {
            "available": True,
            "cuda_capable": True,
            "vendor": "nvidia",
            "name": nv.name or "NVIDIA GPU",
            "driver_version": nv.driver_version,
            "vram_total_mb": nv.vram_total_mb or 0,
            "vram_used_mb": nv.vram_used_mb,
            "vram_free_mb": nv.vram_free_mb,
            "temperature_c": nv.temperature_c,
        }

    if os.name == "nt":
        ps = (
            "Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | "
            "Select-Object -First 3 Name,AdapterRAM,DriverVersion | "
            "ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)|$($_.DriverVersion)\" }"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            best_name = None
            best_vram = 0
            best_drv = None
            for line in (proc.stdout or "").splitlines():
                if "|" not in line:
                    continue
                parts = [p.strip() for p in line.split("|")]
                if len(parts) < 2 or not parts[0]:
                    continue
                name = parts[0]
                try:
                    ram_bytes = int(parts[1]) if parts[1] else 0
                except ValueError:
                    ram_bytes = 0
                vram_mb = max(0, ram_bytes // (1024 * 1024))
                # Prefer discrete AMD/Intel Arc over Microsoft Basic Display Adapter
                if "microsoft basic" in name.lower():
                    continue
                if best_name is None or vram_mb > best_vram:
                    best_name = name
                    best_vram = vram_mb
                    best_drv = parts[2] if len(parts) > 2 else None
            if best_name:
                low = best_name.lower()
                vendor = "amd" if ("amd" in low or "radeon" in low) else "intel" if "intel" in low else "other"
                return {
                    "available": True,
                    "cuda_capable": False,
                    "vendor": vendor,
                    "name": best_name,
                    "driver_version": best_drv,
                    "vram_total_mb": best_vram,
                    "vram_used_mb": None,
                    "vram_free_mb": None,
                    "temperature_c": None,
                }
        except Exception:
            pass

    return {
        "available": False,
        "cuda_capable": False,
        "vendor": "none",
        "name": None,
        "driver_version": None,
        "vram_total_mb": 0,
        "vram_used_mb": None,
        "vram_free_mb": None,
        "temperature_c": None,
    }


def find_ollama_executable() -> Path | None:
    which = shutil.which("ollama")
    if which:
        return Path(which)
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(local_app) / "Programs" / "Ollama" / "ollama.exe" if local_app else Path("C:/Ollama/ollama.exe"),
        Path(r"C:\Program Files\Ollama\ollama.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def find_lemonade_executable() -> Path | None:
    which = shutil.which("LemonadeServer") or shutil.which("lemonade")
    if which:
        return Path(which)
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(r"F:\bin\LemonadeServer.exe"),
        Path(local_app) / "Lemonade" / "LemonadeServer.exe" if local_app else Path("C:/Lemonade/LemonadeServer.exe"),
        Path(r"C:\Program Files\Lemonade\LemonadeServer.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _scan_ollama_disk_models() -> list[str]:
    """Read local Ollama manifest library directory as fallback when daemon is stopped."""
    found: list[str] = []
    lib_dir = Path.home() / ".ollama" / "models" / "manifests" / "registry.ollama.ai" / "library"
    if not lib_dir.is_dir():
        return found
    try:
        for model_dir in sorted(lib_dir.iterdir()):
            if not model_dir.is_dir():
                continue
            for tag_file in sorted(model_dir.iterdir()):
                if tag_file.is_file():
                    found.append(f"{model_dir.name}:{tag_file.name}")
    except Exception:
        pass
    return found


def probe_ollama_status(base_url: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    exe = find_ollama_executable()
    running = False
    models: list[str] = []
    model_details: list[dict[str, Any]] = []
    version = None
    try:
        with httpx.Client(timeout=2.0) as client:
            r = client.get(f"{base_url.rstrip('/')}/api/tags")
            if r.status_code == 200:
                running = True
                for item in r.json().get("models") or []:
                    if isinstance(item, dict) and item.get("name"):
                        mname = str(item["name"])
                        models.append(mname)
                        sz_gb = round(float(item.get("size") or 0) / (1024**3), 2)
                        model_details.append({"id": mname, "size_gb": sz_gb})
            rv = client.get(f"{base_url.rstrip('/')}/api/version")
            if rv.status_code == 200:
                version = rv.json().get("version")
    except Exception:
        pass
    if not models:
        disk_models = _scan_ollama_disk_models()
        for mname in disk_models:
            if mname not in models:
                models.append(mname)
                model_details.append({"id": mname, "size_gb": 0.0})
    return {
        "installed": bool(exe or running or models),
        "executable": str(exe) if exe else None,
        "running": running,
        "version": version,
        "models": models,
        "model_details": model_details,
        "endpoint": base_url,
    }


def probe_lemonade_status() -> dict[str, Any]:
    cfg = get_settings()
    exe = find_lemonade_executable()
    running = False
    models: list[str] = []
    model_details: list[dict[str, Any]] = []
    version = None
    try:
        with httpx.Client(timeout=2.5) as client:
            r = client.get(f"{cfg.lemonade_api_url.rstrip('/')}/health")
            if r.status_code == 200:
                running = True
                d = r.json() if r.content else {}
                version = d.get("version")
            rm = client.get(f"{cfg.lemonade_api_url.rstrip('/')}/models")
            if rm.status_code != 200:
                rm = client.get(f"{cfg.lemonade_base_url.rstrip('/')}/models")
            if rm.status_code == 200:
                for item in rm.json().get("data") or []:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    downloaded = item.get("downloaded")
                    if downloaded is False:
                        continue
                    mid = str(item["id"])
                    labels = [str(x).lower() for x in (item.get("labels") or [])]
                    models.append(mid)
                    model_details.append(
                        {
                            "id": mid,
                            "size_gb": round(float(item.get("size") or 0.0), 2),
                            "labels": labels,
                            "checkpoint": str(item.get("checkpoint") or ""),
                            "recipe": str(item.get("recipe") or ""),
                        }
                    )
    except Exception:
        pass
    return {
        "installed": bool(exe or running),
        "executable": str(exe) if exe else None,
        "running": running,
        "version": version,
        "models": models,
        "model_details": model_details,
        "endpoint": cfg.lemonade_base_url,
    }


def _classify_hardware_fit(size_gb: float, vram_mb: int, slot: str) -> tuple[str, str]:
    """Informational-only badge — NEVER hides or disables user's installed models."""
    if size_gb <= 0:
        return "ideal", "Kurulu yerel model (boyut bilgisi yok)"
    if slot == "video":
        if vram_mb >= 6000 or size_gb <= 5.5:
            return "ideal", f"GPU video üretimine uygun ({size_gb:.1f} GB)"
        return "offload_needed", f"Yüksek bellekli video ağırlığı ({size_gb:.1f} GB — CPU offload gerekebilir)"
    est_mb = size_gb * 1024.0 * 1.15
    if vram_mb >= est_mb and vram_mb > 0:
        return "ideal", f"VRAM ({vram_mb // 1024} GB) içine sığar ({size_gb:.1f} GB)"
    if size_gb <= 24.0:
        return "offload_needed", f"{size_gb:.1f} GB — VRAM üstünde; RAM/CPU offload ile çalışır"
    return "heavy", f"{size_gb:.1f} GB — Büyük model; sistem RAM offload ile yavaş/yüksek bellekli çalışır"


def _walk_bounded(root: Path, max_depth: int = 4):
    """Yield files up to max_depth cleanly without hanging on symlinks or huge trees."""
    try:
        base_parts = len(root.resolve().parts)
    except Exception:
        base_parts = len(root.parts)
    stack = [root]
    seen_dirs: set[str] = set()
    while stack:
        cur = stack.pop()
        try:
            key = str(cur.resolve()).lower()
        except Exception:
            key = str(cur).lower()
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        depth = len(Path(entry.path).parts) - base_parts
                        if depth <= max_depth:
                            stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        yield Path(entry.path), entry
        except Exception:
            continue


def scan_installed_local_models(
    storage_root: Path | None = None,
    custom_dirs: list[str] | None = None,
    *,
    vram_mb_hint: int | None = None,
) -> dict[str, Any]:
    """Scan ALL installed local AI models (Lemonade, Ollama, ComfyUI/Wan2.2 & disk GGUFs) WITHOUT hardware hiding."""
    root = storage_root or get_storage_root()
    vram_mb = int(vram_mb_hint) if vram_mb_hint is not None else int(_detect_any_gpu_windows().get("vram_total_mb") or 0)

    lemonade = probe_lemonade_status()
    ollama = probe_ollama_status()

    all_models: list[dict[str, Any]] = []
    known_paths: set[str] = set()

    def _norm_path(p: str) -> str:
        try:
            return str(Path(p).resolve()).lower()
        except Exception:
            return p.lower().replace("/", "\\")

    # 1. Lemonade live installed models (ZERO hardware filtering!)
    for item in lemonade.get("model_details") or []:
        mid = str(item["id"])
        labels = list(item.get("labels") or [])
        size_gb = float(item.get("size_gb") or 0.0)
        chk = str(item.get("checkpoint") or "")
        if chk and (":" in chk[:3] or "\\" in chk or "/" in chk):
            known_paths.add(_norm_path(chk))
        is_aux = any(k in labels for k in ("image", "upscaling", "transcription", "audio")) and not any(
            k in labels for k in ("chat", "tool-calling", "custom", "llm")
        )
        slot = "auxiliary" if is_aux else "director"
        supports_vision = ("vision" in labels) or any(k in mid.lower() for k in ("vl", "vision", "gemma4", "gemma-4", "gemma3"))
        fit, note_tr = _classify_hardware_fit(size_gb, vram_mb, slot)
        all_models.append(
            {
                "id": mid,
                "name": mid,
                "provider_id": "lemonade",
                "provider_label": "Lemonade Server",
                "slot": slot,
                "installed": True,
                "size_gb": size_gb,
                "labels": labels,
                "supports_vision": supports_vision,
                "path": chk,
                "hardware_fit": fit,
                "hardware_note_tr": note_tr,
                "selectable": slot == "director",
            }
        )

    # 2. Ollama installed models (daemon or manifest fallback)
    for item in ollama.get("model_details") or []:
        mid = str(item["id"])
        size_gb = float(item.get("size_gb") or 0.0)
        supports_vision = any(k in mid.lower() for k in ("vl", "vision", "llava", "gemma3", "gemma4", "minicpm-v", "moondream"))
        fit, note_tr = _classify_hardware_fit(size_gb, vram_mb, "director")
        all_models.append(
            {
                "id": mid,
                "name": mid,
                "provider_id": "ollama",
                "provider_label": "Ollama",
                "slot": "director",
                "installed": True,
                "size_gb": size_gb,
                "labels": ["ollama", *(["vision"] if supports_vision else [])],
                "supports_vision": supports_vision,
                "path": "",
                "hardware_fit": fit,
                "hardware_note_tr": note_tr,
                "selectable": True,
            }
        )

    # 3. ComfyUI / Wan 2.2 Video models (unet, diffusion_models, checkpoints > 400 MB)
    comfy_models_dir = resolve_comfy_root(root) / "models"
    known_wan_by_filename = {
        sp.filename.lower(): sp for sp in MODEL_CATALOG.values() if sp.category == "video_diffusion"
    }
    seen_video_ids: set[str] = set()
    for sub in ("unet", "diffusion_models", "checkpoints"):
        subdir = comfy_models_dir / sub
        if not subdir.is_dir():
            continue
        for fpath, entry in _walk_bounded(subdir, max_depth=3):
            if fpath.suffix.lower() not in (".gguf", ".safetensors"):
                continue
            try:
                sz = entry.stat().st_size
            except OSError:
                continue
            if sz < 400 * 1024 * 1024:
                continue
            known_paths.add(_norm_path(str(fpath)))
            fname_low = fpath.name.lower()
            spec_hit = known_wan_by_filename.get(fname_low)
            is_ckpt_non_video = sub == "checkpoints" and not any(k in fname_low for k in ("wan", "video", "ltx", "hunyuan", "cogvideo", "mochi"))
            if is_ckpt_non_video:
                # Report as auxiliary image model (e.g. SDXL-Turbo)
                size_gb = round(sz / (1024**3), 2)
                fit, note_tr = _classify_hardware_fit(size_gb, vram_mb, "auxiliary")
                all_models.append(
                    {
                        "id": fpath.stem,
                        "name": fpath.name,
                        "provider_id": "comfyui",
                        "provider_label": f"ComfyUI ({sub})",
                        "slot": "auxiliary",
                        "installed": True,
                        "size_gb": size_gb,
                        "labels": ["image", sub],
                        "supports_vision": False,
                        "path": str(fpath),
                        "hardware_fit": fit,
                        "hardware_note_tr": note_tr,
                        "selectable": False,
                    }
                )
                continue

            vid_id = spec_hit.id if spec_hit else fpath.name
            if vid_id in seen_video_ids:
                continue
            seen_video_ids.add(vid_id)
            size_gb = round(sz / (1024**3), 2)
            fit, note_tr = _classify_hardware_fit(size_gb, vram_mb, "video")
            all_models.append(
                {
                    "id": vid_id,
                    "name": spec_hit.name if spec_hit else fpath.name,
                    "provider_id": "wan22_local",
                    "provider_label": f"Wan 2.2 / ComfyUI ({sub})",
                    "slot": "video",
                    "installed": True,
                    "size_gb": size_gb,
                    "labels": ["video", fpath.suffix.lstrip(".").lower()],
                    "supports_vision": False,
                    "path": str(fpath),
                    "hardware_fit": fit,
                    "hardware_note_tr": note_tr,
                    "selectable": True,
                }
            )

    # 4. General disk scan (C:\AI, D:\AI, E:\AI, HF cache, LM Studio, custom_dirs) — ZERO hardware filtering
    scan_candidates: list[Path] = [
        Path(r"C:\AI"),
        Path(r"D:\AI"),
        Path(r"E:\AI"),
        root,
        Path.home() / ".cache" / "huggingface" / "hub",
        Path(os.environ.get("LOCALAPPDATA", "")) / "LM-Studio" / "models",
    ]
    for d in custom_dirs or []:
        if d and str(d).strip():
            scan_candidates.append(Path(str(d).strip()))

    unique_scan_dirs: list[Path] = []
    seen_scan: set[str] = set()
    for p in scan_candidates:
        if not str(p) or not p.is_dir():
            continue
        np = _norm_path(str(p))
        if np not in seen_scan:
            seen_scan.add(np)
            unique_scan_dirs.append(p)

    shard_groups: dict[str, dict[str, Any]] = {}
    for sdir in unique_scan_dirs:
        for fpath, entry in _walk_bounded(sdir, max_depth=4):
            if fpath.suffix.lower() != ".gguf":
                continue
            low_name = fpath.name.lower()
            if "mmproj" in low_name or "umt5" in low_name or "t5xxl" in low_name or "text_encoders" in [p.lower() for p in fpath.parts]:
                continue
            try:
                sz = entry.stat().st_size
            except OSError:
                continue
            if sz < 400 * 1024 * 1024:
                continue
            nf = _norm_path(str(fpath))
            n_parent = _norm_path(str(fpath.parent))
            if nf in known_paths or n_parent in known_paths:
                continue

            # Group multi-part shards like Model-00001-of-00003.gguf or folder-level GGUFs
            shard_base = re.sub(r"-\d{5}-of-\d{5}$", "", fpath.stem, flags=re.IGNORECASE)
            gkey = _norm_path(str(fpath.parent / shard_base))
            grp = shard_groups.get(gkey)
            if grp is None:
                # Infer readable name (prefer model repo folder name if generic shard name)
                disp = shard_base
                for part in reversed(fpath.parts[:-1]):
                    if part.startswith("models--"):
                        disp = part.replace("models--", "").replace("--", "/")
                        break
                    if any(ch.isalpha() for ch in part) and part.lower() not in ("snapshots", "main", "ai", "models"):
                        if len(shard_base) <= 12 or "ud-q" in shard_base.lower() or shard_base.lower().startswith("q"):
                            disp = f"{part}/{shard_base}"
                        break
                shard_groups[gkey] = {
                    "id": disp,
                    "name": disp,
                    "size_bytes": sz,
                    "path": str(fpath.parent if shard_base != fpath.stem else fpath),
                    "files": 1,
                }
            else:
                grp["size_bytes"] += sz
                grp["files"] += 1

    for grp in shard_groups.values():
        size_gb = round(grp["size_bytes"] / (1024**3), 2)
        fit, note_tr = _classify_hardware_fit(size_gb, vram_mb, "director")
        all_models.append(
            {
                "id": grp["id"],
                "name": grp["name"],
                "provider_id": "local_disk",
                "provider_label": "Yerel Disk (GGUF)",
                "slot": "director",
                "installed": True,
                "size_gb": size_gb,
                "labels": ["gguf", "disk"],
                "supports_vision": any(k in grp["id"].lower() for k in ("vl", "vision", "gemma4", "gemma-4", "qwen4")),
                "path": grp["path"],
                "hardware_fit": fit,
                "hardware_note_tr": note_tr,
                "selectable": False,
            }
        )

    return {
        "scanned_at_utc": datetime.now(UTC).isoformat(),
        "vram_total_mb": vram_mb,
        "models": all_models,
        "director_models": [m for m in all_models if m["slot"] == "director"],
        "video_models": [m for m in all_models if m["slot"] == "video"],
        "auxiliary_models": [m for m in all_models if m["slot"] == "auxiliary"],
        "by_provider": {
            "lemonade": [m for m in all_models if m["provider_id"] == "lemonade"],
            "ollama": [m for m in all_models if m["provider_id"] == "ollama"],
            "wan22_local": [m for m in all_models if m["provider_id"] == "wan22_local"],
            "local_disk": [m for m in all_models if m["provider_id"] == "local_disk"],
        },
        "scan_dirs": [str(p) for p in unique_scan_dirs],
    }


def probe_voxcpm2_status() -> dict[str, Any]:
    try:
        from services.voice.engine import get_voice_manager

        h = get_voice_manager().health()
        v = (h.get("engines") or {}).get("voxcpm2") or {}
        return {
            "installed": bool(v.get("installed")),
            "ready": bool(v.get("installed")),
            "loaded": bool(v.get("loaded_in_memory")),
            "python_path": v.get("python_path"),
        }
    except Exception as exc:
        return {"installed": False, "ready": False, "loaded": False, "error": str(exc)[:160]}


def recommend_tier_from_specs(
    *,
    cuda_capable: bool,
    gpu_vendor: str,
    vram_mb: int,
    ram_gb: float,
    gpu_name: str | None = None,
) -> dict[str, Any]:
    """Pure deterministic hardware tier recommender (easy to unit-test for ALL PC classes)."""
    if (not cuda_capable) or vram_mb < 5800:
        can_local_llm = ram_gb >= 15.5
        return {
            "tier_id": "tier_cpu_or_low_vram",
            "tier_label_tr": "Bulut Öncelikli / Hafif PC",
            "can_run_local_wan22": False,
            "can_run_local_voxcpm2": False,
            "can_run_local_llm": can_local_llm,
            "recommended_director": {
                "provider": "ollama" if can_local_llm else "openai",
                "model": "qwen3:8b" if can_local_llm else "gpt-4o-mini",
                "alternatives": ["gemini", "claude", "openrouter", "ollama"],
                "reason_tr": (
                    "NVIDIA 6+ GB CUDA GPU tespit edilmedi. Yönetmen/Senaryo için RAM yeterli olduğu için "
                    "Ollama Qwen 3 8B (yerel) veya OpenAI / Gemini / Claude bulut API önerilir."
                    if can_local_llm
                    else "Düşük RAM/VRAM nedeniyle Yönetmen/Senaryo için OpenAI, Gemini veya Claude API önerilir."
                ),
            },
            "recommended_video": {
                "provider": "higgsfield",
                "model": "dop-turbo",
                "profile": "eco",
                "alternatives": ["kling", "fal_ai"],
                "reason_tr": (
                    f"Algılanan GPU ({gpu_name or 'Yok'}, {vram_mb} MB, {gpu_vendor}) yerel Wan 2.2 CUDA video "
                    "üretimi için yeterli değil (en az 6-8 GB NVIDIA CUDA VRAM gerekir). "
                    "Slaytsız gerçek AI video için Higgsfield, Kling veya fal.ai bağlayın."
                ),
            },
            "recommended_voice": {
                "provider": "elevenlabs",
                "model": "eleven_multilingual_v2",
                "alternatives": ["openai_tts"],
                "reason_tr": "Yerel VoxCPM2 NVIDIA CUDA gerektirdiğinden ElevenLabs veya OpenAI TTS önerilir.",
            },
        }

    if vram_mb < 9500:
        # 6 - 8 GB NVIDIA CUDA (e.g. RTX 3060 Ti 8GB, RTX 4060 8GB, RTX 3070 8GB)
        qwen_model = "qwen3:14b" if ram_gb >= 24.0 else "qwen3:8b"
        return {
            "tier_id": "tier_mid_6_8gb",
            "tier_label_tr": "Orta-Üst Yerel GPU (6–8 GB NVIDIA CUDA)",
            "can_run_local_wan22": True,
            "can_run_local_voxcpm2": True,
            "can_run_local_llm": True,
            "recommended_director": {
                "provider": "ollama",
                "model": qwen_model,
                "alternatives": ["lemonade", "openai", "gemini", "claude", "openrouter"],
                "reason_tr": (
                    f"{gpu_name or 'NVIDIA GPU'} ({vram_mb} MB VRAM) + {ram_gb:.0f} GB RAM için Ollama + {qwen_model} "
                    "(keep_alive=0 ile her aşama sonrası VRAM otomatik boşaltılır) Gemma 4'e göre çok daha güçlü Türkçe senaryo "
                    "ve JSON üretimi sunar."
                ),
            },
            "recommended_video": {
                "provider": "wan22_local",
                "model": "wan22_ti2v_5b_q5" if vram_mb >= 7500 else "wan22_ti2v_5b_q4",
                "profile": "balanced" if vram_mb >= 7500 else "eco",
                "alternatives": ["higgsfield", "kling", "fal_ai"],
                "reason_tr": (
                    "Wan 2.2 TI2V 5B (GGUF Q5_K_M, 480p -> Real-ESRGAN 1080p) tekil model orkestrasyonu (Max=1) ile "
                    "8 GB VRAM'de ücretsiz ve slaytsız gerçek video üretir."
                ),
            },
            "recommended_voice": {
                "provider": "voxcpm2_local",
                "model": "VoxCPM2-48kHz",
                "alternatives": ["elevenlabs", "openai_tts"],
                "reason_tr": "VoxCPM2 48 kHz yerel GPU seslendirme + ses tasarlama & klonlama ücretsiz ve doğal Türkçe sunar.",
            },
        }

    if vram_mb < 15000:
        # 10 - 14 GB NVIDIA CUDA (e.g. RTX 3060 12GB, RTX 4070 12GB)
        return {
            "tier_id": "tier_mid_high_10_14gb",
            "tier_label_tr": "Güçlü Yerel GPU (10–14 GB NVIDIA CUDA)",
            "can_run_local_wan22": True,
            "can_run_local_voxcpm2": True,
            "can_run_local_llm": True,
            "recommended_director": {
                "provider": "ollama",
                "model": "qwen3:14b",
                "alternatives": ["lemonade", "openai", "gemini", "claude"],
                "reason_tr": f"{gpu_name or 'NVIDIA GPU'} ({vram_mb} MB VRAM) ile Ollama Qwen 3 14B tam hızda GPU'da çalışır.",
            },
            "recommended_video": {
                "provider": "wan22_local",
                "model": "wan22_ti2v_5b_q5",
                "profile": "smart_auto",
                "alternatives": ["higgsfield", "kling", "fal_ai"],
                "reason_tr": "Wan 2.2 TI2V 5B Q5_K_M yüksek adım & 1080p Real-ESRGAN ile akıcı yerel üretim sağlar.",
            },
            "recommended_voice": {
                "provider": "voxcpm2_local",
                "model": "VoxCPM2-48kHz",
                "alternatives": ["elevenlabs", "openai_tts"],
                "reason_tr": "VoxCPM2 48 kHz yerel GPU üzerinde yüksek hızda çalışır.",
            },
        }

    if vram_mb < 22000:
        # 16 - 20 GB NVIDIA CUDA (e.g. RTX 4080 16GB / RTX 4070 Ti Super 16GB)
        return {
            "tier_id": "tier_high_16_20gb",
            "tier_label_tr": "Üst Düzey Stüdyo GPU (16–20 GB NVIDIA CUDA)",
            "can_run_local_wan22": True,
            "can_run_local_voxcpm2": True,
            "can_run_local_llm": True,
            "recommended_director": {
                "provider": "ollama",
                "model": "qwen3:30b-a3b",
                "alternatives": ["ollama:qwen3:14b", "lemonade", "openai", "claude", "gemini"],
                "reason_tr": f"{gpu_name or 'NVIDIA GPU'} ({vram_mb} MB VRAM) için MoE mimarili Ollama Qwen 3 30B-A3B hem çok hızlı hem de yüksek senaryo kalitesi verir.",
            },
            "recommended_video": {
                "provider": "wan22_local",
                "model": "wan22_ti2v_5b_q5",
                "profile": "max_quality",
                "alternatives": ["higgsfield", "kling", "fal_ai"],
                "reason_tr": "16+ GB VRAM ile Wan 2.2 Max Quality profili yüksek kalite ve hızda çalışır.",
            },
            "recommended_voice": {
                "provider": "voxcpm2_local",
                "model": "VoxCPM2-48kHz",
                "alternatives": ["elevenlabs", "openai_tts"],
                "reason_tr": "VoxCPM2 48 kHz tam GPU hızında ücretsiz çalışır.",
            },
        }

    # 24 GB+ Enthusiast (RTX 3090 / 4090 / 5090)
    return {
        "tier_id": "tier_enthusiast_24gb_plus",
        "tier_label_tr": "Amiral Gemisi GPU (24 GB+ NVIDIA CUDA)",
        "can_run_local_wan22": True,
        "can_run_local_voxcpm2": True,
        "can_run_local_llm": True,
        "recommended_director": {
            "provider": "ollama",
            "model": "qwen3:32b",
            "alternatives": ["ollama:qwen3:30b-a3b", "lemonade", "openai", "claude", "gemini"],
            "reason_tr": f"{gpu_name or 'NVIDIA GPU'} ({vram_mb} MB VRAM) üzerinde Ollama Qwen 3 32B stüdyo kalitesinde yerel yönetmenlik yapar.",
        },
        "recommended_video": {
            "provider": "wan22_local",
            "model": "wan22_ti2v_5b_q5",
            "profile": "max_quality",
            "alternatives": ["higgsfield", "kling", "fal_ai"],
            "reason_tr": "24+ GB VRAM ile Wan 2.2 Max Quality + 4K Real-ESRGAN en yüksek kalitede yerel çalışır.",
        },
        "recommended_voice": {
            "provider": "voxcpm2_local",
            "model": "VoxCPM2-48kHz",
            "alternatives": ["elevenlabs", "openai_tts"],
            "reason_tr": "VoxCPM2 48 kHz anlık GPU hızında çalışır.",
        },
    }


def analyze_pc_and_recommend_v7(storage_root: Path | None = None) -> dict[str, Any]:
    """Full universal PC analysis: CPU, RAM, NVIDIA/AMD/Intel GPU, drives, local engines, and 3-slot recommendations."""
    root = storage_root or get_storage_root()
    gpu = _detect_any_gpu_windows()
    vm = psutil.virtual_memory()
    ram_total_gb = round(vm.total / (1024**3), 2)
    ram_avail_gb = round(vm.available / (1024**3), 2)
    cpu_logical = psutil.cpu_count(logical=True) or 4
    cpu_physical = psutil.cpu_count(logical=False) or max(1, cpu_logical // 2)
    drives = scan_storage_drives()
    catalog = get_catalog_status(root)
    ollama = probe_ollama_status()
    lemonade = probe_lemonade_status()
    voxcpm2 = probe_voxcpm2_status()
    cfg = get_settings()

    missing_wan = [c["id"] for c in catalog if c["required_for_default"] and not c["installed"]]
    wan_ready = len(missing_wan) == 0

    recommendation = recommend_tier_from_specs(
        cuda_capable=bool(gpu.get("cuda_capable")),
        gpu_vendor=str(gpu.get("vendor") or "none"),
        vram_mb=int(gpu.get("vram_total_mb") or 0),
        ram_gb=ram_total_gb,
        gpu_name=gpu.get("name"),
    )
    installed_scan = scan_installed_local_models(
        root,
        vram_mb_hint=int(gpu.get("vram_total_mb") or 0),
    )

    return {
        "hardware": {
            "os": f"{platform.system()} {platform.release()}",
            "cpu_name": platform.processor() or "Windows CPU",
            "cpu_cores_physical": cpu_physical,
            "cpu_cores_logical": cpu_logical,
            "ram_total_gb": ram_total_gb,
            "ram_available_gb": ram_avail_gb,
            "gpu": gpu,
        },
        "storage_root": str(root),
        "drives": drives,
        "local_engines": {
            "ollama": ollama,
            "lemonade": lemonade,
            "wan22": {
                "installed": wan_ready,
                "missing_required": missing_wan,
                "storage_root": str(root),
            },
            "voxcpm2": voxcpm2,
            "ffmpeg_ready": cfg.resolved_ffmpeg_bin.exists() and cfg.resolved_ffprobe_bin.exists(),
            "blender_ready": cfg.resolved_blender_bin.exists(),
        },
        "installed_local_models": installed_scan,
        "recommendation": recommendation,
        "consumer_web_vs_api_notice_tr": CONSUMER_WEB_VS_API_NOTICE_TR,
        "catalog": catalog,
    }
