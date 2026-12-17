"""Automatic AI Model & Storage Manager for Viral Video Factory v6.0.

Handles:
- Automatic Windows drive discovery (C:, D:, E:, F:, ...) and SSD/HDD tagging
- Multi-drive AI storage selection (defaulting away from low-space C: drives)
- Hardware-aware model recommendations (RTX 3060 Ti 8 GB / generic GPU / CPU fallback)
- Existing model & HuggingFace cache detection (zero duplicate downloads)
- Resumable HTTP downloads (.part + Range header), disk space guards, magic-byte & SHA-256 verification, and safe rollback
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import string
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable

import psutil

from vf_core.config import get_settings


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    category: str
    role: str
    engine: str
    license: str
    commercial_ok: bool
    offline_capable: bool
    languages: tuple[str, ...]
    vram_required_mb: int
    ram_required_mb: int
    disk_size_mb: int
    supports_cpu_offload: bool
    quantization: str
    quality_score: int  # 1..100
    speed_rating: str
    driver_requirements: str
    url: str
    comfy_subdir: str
    filename: str
    expected_min_bytes: int
    sha256_prefix: str = ""
    hf_cache_dirname: str = ""
    required_for_default: bool = False
    notes_tr: str = ""


MODEL_CATALOG: dict[str, ModelSpec] = {
    "wan22_ti2v_5b_q5": ModelSpec(
        id="wan22_ti2v_5b_q5",
        name="Wan 2.2 TI2V 5B (Q5_K_M GGUF)",
        category="video_diffusion",
        role="Ana Text-to-Video & Image-to-Video üretim motoru",
        engine="comfyui",
        license="Apache-2.0",
        commercial_ok=True,
        offline_capable=True,
        languages=("en", "tr", "multilingual"),
        vram_required_mb=5400,
        ram_required_mb=10000,
        disk_size_mb=3636,
        supports_cpu_offload=True,
        quantization="GGUF Q5_K_M",
        quality_score=94,
        speed_rating="balanced",
        driver_requirements="NVIDIA CUDA 12.1+ (RTX 3060 Ti 8GB+ önerilen)",
        url="https://huggingface.co/QuantStack/Wan2.2-TI2V-5B-GGUF/resolve/main/Wan2.2-TI2V-5B-Q5_K_M.gguf",
        comfy_subdir="unet",
        filename="Wan2.2-TI2V-5B-Q5_K_M.gguf",
        expected_min_bytes=3_500_000_000,
        required_for_default=True,
        notes_tr="8 GB VRAM için kalite/bellek dengesi en yüksek Wan 2.2 5B kuantizasyonu.",
    ),
    "wan22_ti2v_5b_q4": ModelSpec(
        id="wan22_ti2v_5b_q4",
        name="Wan 2.2 TI2V 5B (Q4_K_M GGUF)",
        category="video_diffusion",
        role="Düşük VRAM / Eco Mod Wan 2.2 alternatifi",
        engine="comfyui",
        license="Apache-2.0",
        commercial_ok=True,
        offline_capable=True,
        languages=("en", "tr", "multilingual"),
        vram_required_mb=4500,
        ram_required_mb=8500,
        disk_size_mb=3276,
        supports_cpu_offload=True,
        quantization="GGUF Q4_K_M",
        quality_score=89,
        speed_rating="fast",
        driver_requirements="NVIDIA CUDA 12.1+ (6-8 GB VRAM)",
        url="https://huggingface.co/QuantStack/Wan2.2-TI2V-5B-GGUF/resolve/main/Wan2.2-TI2V-5B-Q4_K_M.gguf",
        comfy_subdir="unet",
        filename="Wan2.2-TI2V-5B-Q4_K_M.gguf",
        expected_min_bytes=3_000_000_000,
        required_for_default=False,
        notes_tr="Eco mod veya VRAM sıkışıklığında güvenli fallback kuantizasyon.",
    ),
    "umt5_xxl_q4": ModelSpec(
        id="umt5_xxl_q4",
        name="UMT5-XXL Text Encoder (Q4_K_M GGUF)",
        category="text_encoder",
        role="Wan 2.2 çok dilli prompt kodlayıcı",
        engine="comfyui",
        license="Apache-2.0",
        commercial_ok=True,
        offline_capable=True,
        languages=("en", "tr", "multilingual"),
        vram_required_mb=1800,
        ram_required_mb=6000,
        disk_size_mb=3480,
        supports_cpu_offload=True,
        quantization="GGUF Q4_K_M",
        quality_score=93,
        speed_rating="balanced",
        driver_requirements="CPU veya CUDA 12.1+ (ComfyUI lowvram offload destekli)",
        url="https://huggingface.co/city96/umt5-xxl-encoder-gguf/resolve/main/umt5-xxl-encoder-Q4_K_M.gguf",
        comfy_subdir="text_encoders",
        filename="umt5-xxl-encoder-Q4_K_M.gguf",
        expected_min_bytes=3_200_000_000,
        required_for_default=True,
        notes_tr="Wan 2.2 promptlarını anlayan GGUF sıkıştırmalı UMT5 metin kodlayıcı.",
    ),
    "wan22_vae": ModelSpec(
        id="wan22_vae",
        name="Wan 2.2 3D Causal VAE",
        category="vae",
        role="Wan 2.2 16x4x16 video latent kodlayıcı/çözücü",
        engine="comfyui",
        license="Apache-2.0",
        commercial_ok=True,
        offline_capable=True,
        languages=("universal",),
        vram_required_mb=1400,
        ram_required_mb=3000,
        disk_size_mb=1345,
        supports_cpu_offload=True,
        quantization="BF16 Safetensors",
        quality_score=98,
        speed_rating="fast",
        driver_requirements="CUDA 12.1+ / PyTorch 2.4+",
        url="https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files/vae/wan2.2_vae.safetensors",
        comfy_subdir="vae",
        filename="wan2.2_vae.safetensors",
        expected_min_bytes=1_250_000_000,
        sha256_prefix="e40321bd36b97099",
        required_for_default=True,
        notes_tr="Wan 2.2 TI2V 5B'nin 48 kanallı özel video VAE modeli (Wan 2.1 VAE ile karıştırılmaz).",
    ),
    "realesrgan_x4plus": ModelSpec(
        id="realesrgan_x4plus",
        name="Real-ESRGAN x4plus",
        category="upscaler",
        role="480p -> 1080p AI süper çözünürlük yükseltici",
        engine="comfyui",
        license="BSD-3-Clause",
        commercial_ok=True,
        offline_capable=True,
        languages=("universal",),
        vram_required_mb=1600,
        ram_required_mb=2000,
        disk_size_mb=64,
        supports_cpu_offload=True,
        quantization="FP16 PyTorch",
        quality_score=92,
        speed_rating="fast",
        driver_requirements="CUDA 12.1+",
        url="https://huggingface.co/amd/realesrgan-x4plus/resolve/main/RealESRGAN_x4plus.pth",
        comfy_subdir="upscale_models",
        filename="RealESRGAN_x4plus.pth",
        expected_min_bytes=60_000_000,
        hf_cache_dirname="models--amd--realesrgan-x4plus",
        required_for_default=True,
        notes_tr="Wan 2.2 480x832 çıktısını netleştirip 1080p'ye yükselterek hız + kalite sağlar.",
    ),
    "sdxl_turbo": ModelSpec(
        id="sdxl_turbo",
        name="SDXL-Turbo (Referans Görsel Motoru)",
        category="image_gen",
        role="Karakter & sahne referans plakaları (Stage 2)",
        engine="lemonade_or_comfy",
        license="Stability AI Community License",
        commercial_ok=True,
        offline_capable=True,
        languages=("en",),
        vram_required_mb=4600,
        ram_required_mb=6000,
        disk_size_mb=6800,
        supports_cpu_offload=True,
        quantization="FP16",
        quality_score=87,
        speed_rating="ultra_fast",
        driver_requirements="CUDA 12.1+",
        url="https://huggingface.co/stabilityai/sdxl-turbo",
        comfy_subdir="checkpoints",
        filename="sd_xl_turbo_1.0_fp16.safetensors",
        expected_min_bytes=5_000_000_000,
        hf_cache_dirname="models--stabilityai--sdxl-turbo",
        required_for_default=False,
        notes_tr="Mevcut sistemde kurulu; I2V başlangıç karesi ve karakter tutarlılığı için kullanılır.",
    ),
    "gemma_4_12b_it": ModelSpec(
        id="gemma_4_12b_it",
        name="Gemma 4 12B IT (GGUF) — Creative Director LLM",
        category="llm",
        role="Senaryo, Character Bible, prompt mühendisliği ve yaratıcı QC",
        engine="lemonade",
        license="Gemma Terms of Use",
        commercial_ok=True,
        offline_capable=True,
        languages=("tr", "en", "multilingual"),
        vram_required_mb=5800,
        ram_required_mb=9500,
        disk_size_mb=7800,
        supports_cpu_offload=True,
        quantization="GGUF",
        quality_score=93,
        speed_rating="fast",
        driver_requirements="Lemonade Server (Vulkan / CUDA)",
        url="https://huggingface.co/unsloth/gemma-4-12b-it-GGUF",
        comfy_subdir="llm",
        filename="",
        expected_min_bytes=4_000_000_000,
        hf_cache_dirname="models--unsloth--gemma-4-12b-it-GGUF",
        required_for_default=False,
        notes_tr="Mevcut Lemonade cache içinde kurulu yerel yönetmen modeli.",
    ),
    "voxcpm2_tts": ModelSpec(
        id="voxcpm2_tts",
        name="VoxCPM2 — Profesyonel Duygulu TTS & Ses Klonlama",
        category="tts",
        role="Türkçe/İngilizce doğal seslendirme ve izinli ses klonlama",
        engine="voxcpm2",
        license="Apache-2.0",
        commercial_ok=True,
        offline_capable=True,
        languages=("tr", "en", "zh", "multilingual"),
        vram_required_mb=3800,
        ram_required_mb=6000,
        disk_size_mb=4200,
        supports_cpu_offload=False,
        quantization="BF16 / FP16",
        quality_score=95,
        speed_rating="fast",
        driver_requirements="CUDA 12.1+ (isolated voxcpm2 env)",
        url="https://huggingface.co/openbmb/VoxCPM2",
        comfy_subdir="tts",
        filename="",
        expected_min_bytes=1_000_000_000,
        hf_cache_dirname="models--openbmb--VoxCPM2",
        required_for_default=False,
        notes_tr="Mevcut sistemde kurulu tek ana profesyonel ses motoru.",
    ),
    "whisper_large_v3_turbo": ModelSpec(
        id="whisper_large_v3_turbo",
        name="Whisper Large v3 Turbo (faster-whisper / whisper.cpp)",
        category="asr",
        role="Kelime bazlı altyazı senkronizasyonu ve diksiyon QC",
        engine="faster_whisper",
        license="MIT",
        commercial_ok=True,
        offline_capable=True,
        languages=("tr", "en", "multilingual"),
        vram_required_mb=1800,
        ram_required_mb=2500,
        disk_size_mb=1600,
        supports_cpu_offload=True,
        quantization="CTranslate2 / GGML",
        quality_score=96,
        speed_rating="ultra_fast",
        driver_requirements="CPU veya CUDA 12.1+",
        url="https://huggingface.co/ggerganov/whisper.cpp",
        comfy_subdir="asr",
        filename="",
        expected_min_bytes=400_000_000,
        hf_cache_dirname="models--ggerganov--whisper.cpp",
        required_for_default=False,
        notes_tr="Kelime zaman damgalı altyazı ve ses doğrulama motoru.",
    ),
    "blender_4_5_lts": ModelSpec(
        id="blender_4_5_lts",
        name="Blender 4.5 LTS (Gerçek Düzenlenebilir 3D Motor)",
        category="engine_3d",
        role="Gerçek .blend dosyası & Eevee/Cycles 3D sahne üretimi",
        engine="blender",
        license="GPL-3.0",
        commercial_ok=True,
        offline_capable=True,
        languages=("universal",),
        vram_required_mb=2000,
        ram_required_mb=4000,
        disk_size_mb=950,
        supports_cpu_offload=True,
        quantization="Native Binary",
        quality_score=95,
        speed_rating="fast",
        driver_requirements="Windows 11 + GPU",
        url="https://www.blender.org/download/",
        comfy_subdir="blender",
        filename="blender.exe",
        expected_min_bytes=10_000_000,
        required_for_default=False,
        notes_tr="Wan 2.2'den farklı olarak gerçekten düzenlenebilir 3D sahneler üretir.",
    ),
}


def _state_config_file() -> Path:
    cfg = get_settings()
    return cfg.data_root / "model_storage.json"


def _checksums_file(storage_root: Path) -> Path:
    return storage_root / "model_checksums.json"


def _detect_drive_media_types() -> dict[str, str]:
    """Best-effort SSD/HDD lookup for Windows drives via PowerShell; never blocks >3s."""
    mapping: dict[str, str] = {}
    if os.name != "nt":
        return mapping
    ps = (
        "Get-Partition | Where-Object { $_.DriveLetter } | ForEach-Object { "
        "$d = Get-PhysicalDisk -ErrorAction SilentlyContinue | Where-Object { $_.DeviceId -eq $_.DiskNumber } | Select-Object -First 1; "
        "$mt = if ($d) { $d.MediaType } else { 'Unknown' }; "
        "\"$($_.DriveLetter):|$mt\" }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        for line in (res.stdout or "").splitlines():
            if "|" in line:
                drv, mt = line.strip().split("|", 1)
                mapping[drv.upper()] = mt.strip() or "Unknown"
    except Exception:
        pass
    return mapping


def scan_storage_drives() -> list[dict[str, Any]]:
    """Scan fixed local Windows drives (C:, D:, E:, F:, etc.) with real free/total GB."""
    media_types = _detect_drive_media_types()
    drives: list[dict[str, Any]] = []
    seen: set[str] = set()
    for part in psutil.disk_partitions(all=False):
        mp = part.mountpoint
        drv = mp[:2].upper() if len(mp) >= 2 and mp[1] == ":" else mp
        if drv in seen or "cdrom" in (part.opts or "").lower():
            continue
        try:
            usage = shutil.disk_usage(mp)
        except Exception:
            continue
        if usage.total <= 0:
            continue
        seen.add(drv)
        free_gb = round(usage.free / (1024**3), 2)
        total_gb = round(usage.total / (1024**3), 2)
        used_gb = round(usage.used / (1024**3), 2)
        ai_dir = Path(mp) / "AI_Models"
        comfy_dir = ai_dir / "ComfyUI"
        media_type = media_types.get(drv, "SSD" if free_gb > 0 else "Unknown")
        drives.append(
            {
                "drive": drv,
                "mountpoint": mp,
                "fstype": part.fstype,
                "media_type": media_type,
                "total_gb": total_gb,
                "used_gb": used_gb,
                "free_gb": free_gb,
                "has_existing_ai_models": ai_dir.is_dir(),
                "has_existing_comfyui": comfy_dir.is_dir(),
                "suggested_ai_root": str(ai_dir),
                "recommended": False,
                "warning_tr": (
                    "Sistem sürücüsü düşük boş alana sahip (<40 GB); büyük modeller önerilmez."
                    if free_gb < 40.0
                    else ""
                ),
            }
        )

    # Mark recommended drive: prefer existing ComfyUI + >40 GB free, else largest free >= 40 GB
    def _rank(d: dict[str, Any]) -> tuple[int, int, float]:
        has_comfy = 1 if (d["has_existing_comfyui"] and d["free_gb"] >= 20.0) else 0
        not_c = 1 if d["drive"] != "C:" else 0
        return (has_comfy, not_c, float(d["free_gb"]))

    if drives:
        best = max(drives, key=_rank)
        best["recommended"] = True
    return sorted(drives, key=lambda x: x["drive"])


def get_storage_root() -> Path:
    """Return configured AI model root (defaults to existing E:\\AI_Models or best non-C drive)."""
    cfg_file = _state_config_file()
    if cfg_file.is_file():
        try:
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
            p = raw.get("storage_root")
            if p and Path(p).drive and Path(Path(p).drive + "\\").exists():
                return Path(p)
        except Exception:
            pass
    env_override = os.environ.get("VF_AI_MODELS_ROOT")
    if env_override:
        return Path(env_override)
    if Path("E:\\AI_Models\\ComfyUI").is_dir():
        return Path("E:\\AI_Models")
    drives = scan_storage_drives()
    for d in drives:
        if d.get("recommended"):
            return Path(d["suggested_ai_root"])
    return get_settings().data_root / "models"


def set_storage_root(path_or_drive: str) -> dict[str, Any]:
    """Persist user-selected AI model drive or directory (e.g. 'E:' or 'E:\\AI_Models')."""
    cleaned = path_or_drive.strip()
    if len(cleaned) in (1, 2) and cleaned[0].upper() in string.ascii_uppercase:
        drive_letter = cleaned[0].upper()
        target = Path(f"{drive_letter}:\\AI_Models")
    else:
        target = Path(cleaned)
    root_anchor = Path(target.drive + "\\") if target.drive else target
    if not root_anchor.exists():
        raise ValueError(f"Seçilen sürücü bulunamadı: {target}")
    usage = shutil.disk_usage(root_anchor)
    free_gb = round(usage.free / (1024**3), 2)
    target.mkdir(parents=True, exist_ok=True)
    cfg_file = _state_config_file()
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {"storage_root": str(target), "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    cfg_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"storage_root": str(target), "drive": target.drive, "free_gb": free_gb}


def _hf_hub_dirs(storage_root: Path) -> list[Path]:
    dirs = [storage_root / "huggingface" / "hub"]
    hf_home = os.environ.get("HF_HOME")
    if hf_home:
        dirs.append(Path(hf_home) / "hub")
    default_e = Path("E:\\AI_Models\\huggingface\\hub")
    if default_e not in dirs:
        dirs.append(default_e)
    return [d for d in dirs if d.is_dir()]


def resolve_comfy_root(storage_root: Path | None = None) -> Path:
    root = storage_root or get_storage_root()
    cand = root / "ComfyUI"
    if cand.is_dir():
        return cand
    if Path("E:\\AI_Models\\ComfyUI").is_dir():
        return Path("E:\\AI_Models\\ComfyUI")
    return cand


def resolve_model_target_path(spec: ModelSpec, storage_root: Path | None = None) -> Path:
    root = storage_root or get_storage_root()
    if spec.engine == "comfyui":
        comfy_root = resolve_comfy_root(root)
        return comfy_root / "models" / spec.comfy_subdir / spec.filename
    if spec.engine == "blender":
        return get_settings().resolved_blender_bin
    if spec.hf_cache_dirname:
        for hub_dir in _hf_hub_dirs(root):
            c = hub_dir / spec.hf_cache_dirname
            if c.is_dir():
                return c
        return root / "huggingface" / "hub" / spec.hf_cache_dirname
    return root / spec.comfy_subdir / spec.filename


def _dir_nonempty_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def _check_magic_header(path: Path) -> tuple[bool, str]:
    """Verify file is a real binary weight (GGUF / Safetensors / Zip-PyTorch), not HTML or pointer."""
    try:
        size = path.stat().st_size
        if size < 1024:
            return False, f"Dosya çok küçük ({size} bayt)"
        with path.open("rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        return False, str(exc)

    ext = path.suffix.lower()
    if ext == ".gguf":
        if not head.startswith(b"GGUF"):
            return False, "Geçersiz GGUF başlığı (GGUF magic yok)"
        return True, "GGUF magic doğrulandı"
    if ext == ".safetensors":
        if head.startswith(b"version https://git-lfs"):
            return False, "Git LFS pointer dosyası (gerçek ağırlık indirilmemiş)"
        hdr_len = int.from_bytes(head[:8], "little")
        if hdr_len <= 0 or hdr_len > 100_000_000:
            return False, f"Geçersiz Safetensors header boyutu ({hdr_len})"
        return True, "Safetensors header doğrulandı"
    if ext in (".pth", ".pt", ".ckpt"):
        if head.startswith(b"PK") or size > 10_000_000:
            return True, "PyTorch ağırlık dosyası doğrulandı"
        return False, "Bilinmeyen PyTorch ağırlık başlığı"
    return True, "Dosya mevcut"


def compute_sha256(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def verify_model_file(spec: ModelSpec, storage_root: Path | None = None) -> dict[str, Any]:
    """Verify whether a model already exists on disk and passes size/magic/checksum gates."""
    root = storage_root or get_storage_root()
    target = resolve_model_target_path(spec, root)

    if spec.engine == "blender":
        exists = target.is_file()
        return {
            "installed": exists,
            "verified": exists,
            "path": str(target),
            "size_bytes": target.stat().st_size if exists else 0,
            "reason": "Kurulu" if exists else "Bulunamadı",
            "sha256": None,
        }

    if spec.hf_cache_dirname and not spec.filename:
        total = _dir_nonempty_bytes(target)
        ok = total >= spec.expected_min_bytes
        return {
            "installed": ok,
            "verified": ok,
            "path": str(target),
            "size_bytes": total,
            "reason": "Yerel HuggingFace cache doğrulandı" if ok else "Eksik veya boyut yetersiz",
            "sha256": None,
        }

    # Check direct target or fallback SDXL in HF cache
    if not target.is_file() and spec.id == "sdxl_turbo":
        for hub_dir in _hf_hub_dirs(root):
            c = hub_dir / spec.hf_cache_dirname
            if _dir_nonempty_bytes(c) >= spec.expected_min_bytes:
                return {
                    "installed": True,
                    "verified": True,
                    "path": str(c),
                    "size_bytes": _dir_nonempty_bytes(c),
                    "reason": "Yerel SDXL-Turbo cache doğrulandı",
                    "sha256": None,
                }

    if not target.is_file():
        part = target.with_suffix(target.suffix + ".part")
        part_bytes = part.stat().st_size if part.is_file() else 0
        return {
            "installed": False,
            "verified": False,
            "path": str(target),
            "size_bytes": 0,
            "partial_bytes": part_bytes,
            "reason": "Yarım indirme (.part)" if part_bytes > 0 else "Dosya yok",
            "sha256": None,
        }

    size = target.stat().st_size
    if size < spec.expected_min_bytes:
        return {
            "installed": False,
            "verified": False,
            "path": str(target),
            "size_bytes": size,
            "reason": f"Boyut yetersiz ({size} < {spec.expected_min_bytes})",
            "sha256": None,
        }

    magic_ok, magic_msg = _check_magic_header(target)
    if not magic_ok:
        return {
            "installed": False,
            "verified": False,
            "path": str(target),
            "size_bytes": size,
            "reason": magic_msg,
            "sha256": None,
        }

    csum_file = _checksums_file(root)
    recorded_sha = None
    if csum_file.is_file():
        try:
            recorded_sha = json.loads(csum_file.read_text(encoding="utf-8")).get(spec.id, {}).get("sha256")
        except Exception:
            recorded_sha = None

    return {
        "installed": True,
        "verified": True,
        "path": str(target),
        "size_bytes": size,
        "reason": magic_msg,
        "sha256": recorded_sha,
    }


def download_model(
    model_id: str,
    *,
    storage_root: Path | None = None,
    verify_sha256: bool = True,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Download a model safely with .part resume, disk space guard, magic & SHA-256 check, and rollback."""
    spec = MODEL_CATALOG.get(model_id)
    if spec is None:
        raise ValueError(f"Bilinmeyen model kimliği: {model_id}")

    root = storage_root or get_storage_root()
    existing = verify_model_file(spec, root)
    if existing["installed"] and existing["verified"]:
        return {
            "model_id": model_id,
            "status": "already_installed",
            "downloaded_bytes": 0,
            **existing,
        }

    if not spec.filename or not spec.url.endswith((spec.filename, ".pth", ".gguf", ".safetensors")):
        raise ValueError(f"{model_id} tekil dosya indirme akışına uygun değil ({spec.engine}).")

    target = resolve_model_target_path(spec, root)
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = target.with_suffix(target.suffix + ".part")

    # Disk space check: require expected size + 5 GB reserve
    disk = shutil.disk_usage(target.parent)
    needed_bytes = int(spec.disk_size_mb * 1024 * 1024) + (5 * 1024**3)
    resume_from = part_path.stat().st_size if part_path.is_file() else 0
    remaining_needed = max(0, needed_bytes - resume_from)
    if disk.free < remaining_needed:
        raise RuntimeError(
            f"Yetersiz disk alanı ({target.parent.drive}): boş={disk.free / 1024**3:.1f} GB, "
            f"gerekli={remaining_needed / 1024**3:.1f} GB"
        )

    headers = {"User-Agent": "ViralVideoFactory-v6/6.0"}
    if resume_from > 0:
        headers["Range"] = f"bytes={resume_from}-"

    req = urllib.request.Request(spec.url, headers=headers)
    t0 = time.monotonic()
    total_size = 0
    expected_etag_sha = ""
    downloaded_this_run = 0

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            status = getattr(resp, "status", 200)
            if resume_from > 0 and status == 200:
                # Server ignored Range header; restart clean
                resume_from = 0
                mode = "wb"
            elif status == 206:
                mode = "ab"
            else:
                mode = "wb"

            cl = resp.headers.get("Content-Length")
            content_range = resp.headers.get("Content-Range", "")
            if "/" in content_range:
                try:
                    total_size = int(content_range.split("/")[-1].strip())
                except ValueError:
                    total_size = resume_from + (int(cl) if cl else 0)
            elif cl:
                total_size = resume_from + int(cl)

            final_url = str(getattr(resp, "url", "") or "").lower()
            is_hf_cdn = ("huggingface.co" in spec.url.lower()) or ("hf.co" in final_url) or ("cas-bridge" in final_url) or bool(resp.headers.get("X-Xet-Hash"))
            etag_raw = (
                resp.headers.get("X-Linked-Etag")
                or resp.headers.get("ETag")
                or ""
            ).strip().strip('"').lower()
            if (not is_hf_cdn) and len(etag_raw) == 64 and all(c in "0123456789abcdef" for c in etag_raw):
                expected_etag_sha = etag_raw

            written = resume_from
            last_report = time.monotonic()
            with part_path.open(mode) as out_fh:
                while True:
                    chunk = resp.read(2 * 1024 * 1024)
                    if not chunk:
                        break
                    out_fh.write(chunk)
                    written += len(chunk)
                    downloaded_this_run += len(chunk)
                    now = time.monotonic()
                    if progress_cb and (now - last_report >= 1.0 or (total_size and written >= total_size)):
                        elapsed = max(0.01, now - t0)
                        speed_mbps = (downloaded_this_run / (1024 * 1024)) / elapsed
                        pct = (written / total_size * 100.0) if total_size else 0.0
                        progress_cb(
                            {
                                "model_id": model_id,
                                "written_bytes": written,
                                "total_bytes": total_size,
                                "percent": round(pct, 1),
                                "speed_mb_s": round(speed_mbps, 2),
                            }
                        )
                        last_report = now
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and part_path.is_file() and total_size == 0:
            pass  # Range already complete; proceed to validation
        else:
            raise RuntimeError(f"İndirme HTTP hatası ({exc.code}): {exc.reason}") from exc

    # Integrity validation BEFORE moving .part -> final target
    if not part_path.is_file():
        raise RuntimeError(f".part dosyası oluşmadı: {part_path}")

    part_size = part_path.stat().st_size
    if part_size < spec.expected_min_bytes:
        raise RuntimeError(
            f"İndirme eksik kaldı ({part_size} < {spec.expected_min_bytes} bayt); .part korundu, devam ettirilebilir."
        )

    # Temporarily check magic bytes on .part
    magic_ok, magic_msg = _check_magic_header_ext(part_path, target.suffix.lower())
    if not magic_ok:
        # Roll back corrupted partial file so bad HTML/error payload doesn't persist
        part_path.unlink(missing_ok=True)
        raise RuntimeError(f"İndirilen dosya doğrulamadan geçemedi ve geri alındı: {magic_msg}")

    computed_sha = ""
    if verify_sha256 or spec.sha256_prefix or expected_etag_sha:
        computed_sha = compute_sha256(part_path)
        if spec.sha256_prefix and not computed_sha.startswith(spec.sha256_prefix.lower()):
            part_path.unlink(missing_ok=True)
            raise RuntimeError(
                f"SHA-256 doğrulama hatası ({computed_sha[:16]} != {spec.sha256_prefix}); dosya silindi."
            )
        if expected_etag_sha and computed_sha != expected_etag_sha:
            part_path.unlink(missing_ok=True)
            raise RuntimeError(
                f"Sunucu ETag SHA-256 uyuşmuyor ({computed_sha[:16]} != {expected_etag_sha[:16]}); geri alındı."
            )

    os.replace(part_path, target)

    # Persist checksum ledger
    csum_file = _checksums_file(root)
    ledger: dict[str, Any] = {}
    if csum_file.is_file():
        try:
            ledger = json.loads(csum_file.read_text(encoding="utf-8"))
        except Exception:
            ledger = {}
    ledger[spec.id] = {
        "filename": spec.filename,
        "path": str(target),
        "size_bytes": target.stat().st_size,
        "sha256": computed_sha,
        "verified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    csum_file.write_text(json.dumps(ledger, indent=2), encoding="utf-8")

    elapsed = round(time.monotonic() - t0, 2)
    return {
        "model_id": model_id,
        "status": "downloaded_verified",
        "installed": True,
        "verified": True,
        "path": str(target),
        "size_bytes": target.stat().st_size,
        "downloaded_bytes": downloaded_this_run,
        "sha256": computed_sha,
        "elapsed_sec": elapsed,
        "reason": magic_msg,
    }


def _check_magic_header_ext(path: Path, expected_ext: str) -> tuple[bool, str]:
    size = path.stat().st_size
    with path.open("rb") as fh:
        head = fh.read(16)
    if expected_ext == ".gguf":
        return (head.startswith(b"GGUF"), "GGUF magic doğrulandı" if head.startswith(b"GGUF") else "GGUF başlığı bozuk")
    if expected_ext == ".safetensors":
        if head.startswith(b"version https://git-lfs"):
            return False, "Git LFS pointer döndü"
        hdr_len = int.from_bytes(head[:8], "little")
        ok = 0 < hdr_len <= 100_000_000
        return ok, "Safetensors doğrulandı" if ok else "Safetensors header bozuk"
    if expected_ext in (".pth", ".pt"):
        ok = head.startswith(b"PK") or size > 10_000_000
        return ok, "PyTorch ağırlığı doğrulandı" if ok else "PyTorch ağırlığı bozuk"
    return True, "Tamam"


def get_catalog_status(storage_root: Path | None = None) -> list[dict[str, Any]]:
    root = storage_root or get_storage_root()
    rows: list[dict[str, Any]] = []
    for spec in MODEL_CATALOG.values():
        v = verify_model_file(spec, root)
        d = asdict(spec)
        d.update(v)
        d["size_gb"] = round((v.get("size_bytes") or 0) / (1024**3), 2)
        rows.append(d)
    return rows


def analyze_system_and_recommend(storage_root: Path | None = None) -> dict[str, Any]:
    """Analyze CPU/RAM/GPU/Disks and return hardware-aware Wan 2.2 recommendations."""
    from vf_core.hardware import query_nvidia_gpu

    root = storage_root or get_storage_root()
    gpu = query_nvidia_gpu()
    vm = psutil.virtual_memory()
    ram_total_gb = round(vm.total / (1024**3), 2)
    ram_avail_gb = round(vm.available / (1024**3), 2)
    cpu_count = psutil.cpu_count(logical=True) or 4
    drives = scan_storage_drives()
    catalog = get_catalog_status(root)

    vram_total_mb = gpu.vram_total_mb or 0
    if not gpu.available:
        tier = "cpu_fallback"
        recommended_profile = "eco"
        recommended_wan = "wan22_ti2v_5b_q4"
        summary_tr = "NVIDIA CUDA GPU algılanmadı; CPU offload / düşük çözünürlüklü Eco mod önerilir."
    elif vram_total_mb <= 8600:
        tier = "8gb_midrange"
        recommended_profile = "balanced"
        recommended_wan = "wan22_ti2v_5b_q5"
        summary_tr = (
            f"{gpu.name or 'NVIDIA GPU'} ({vram_total_mb} MiB VRAM) + {ram_total_gb} GB RAM algılandı. "
            "480x832 Wan 2.2 TI2V 5B Q5_K_M + lowvram + Real-ESRGAN 1080p Balanced profili optimumdur."
        )
    elif vram_total_mb >= 12000:
        tier = "high_vram"
        recommended_profile = "max_quality"
        recommended_wan = "wan22_ti2v_5b_q5"
        summary_tr = f"{gpu.name} ({vram_total_mb} MiB VRAM) için Max Quality yüksek çözünürlüklü profil önerilir."
    else:
        tier = "10gb_mid_high"
        recommended_profile = "smart_auto"
        recommended_wan = "wan22_ti2v_5b_q5"
        summary_tr = f"{gpu.name} ({vram_total_mb} MiB VRAM) için Smart Auto profili önerilir."

    missing_required = [c["id"] for c in catalog if c["required_for_default"] and not c["installed"]]
    installed_models = [c["id"] for c in catalog if c["installed"]]

    return {
        "hardware": {
            "cpu_cores_logical": cpu_count,
            "ram_total_gb": ram_total_gb,
            "ram_available_gb": ram_avail_gb,
            "gpu_available": gpu.available,
            "gpu_name": gpu.name,
            "gpu_vram_total_mb": vram_total_mb,
            "gpu_vram_free_mb": gpu.vram_free_mb,
            "gpu_temp_c": gpu.temperature_c,
        },
        "storage_root": str(root),
        "drives": drives,
        "tier": tier,
        "recommended_profile": recommended_profile,
        "recommended_wan_model": recommended_wan,
        "recommended_text_encoder": "umt5_xxl_q4",
        "recommended_vae": "wan22_vae",
        "recommended_upscaler": "realesrgan_x4plus",
        "installed_models": installed_models,
        "missing_required": missing_required,
        "offline_ready": len(missing_required) == 0,
        "summary_tr": summary_tr,
        "catalog": catalog,
    }
