"""Real-time Windows hardware telemetry and RTX 3060 Ti 8 GB VRAM guardrails.

Never fabricates metrics: unavailable sensors explicitly return None (rendered as N/A).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil

from vf_core.config import get_settings

DEFAULT_GUARDRAILS: dict[str, Any] = {
    "ram_reserve_gb": 5.5,
    "vram_reserve_mb": 900,
    "gpu_temp_warn_c": 80,
    "gpu_temp_protect_c": 85,
    "ram_warn_pct": 85.0,
    "ram_critical_pct": 92.0,
    "min_free_disk_gb": 10.0,
}


def get_guardrail_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_GUARDRAILS)
    s = get_settings()
    cfg["min_free_disk_gb"] = float(s.min_free_disk_gb)
    cfg["gpu_temp_protect_c"] = int(max(85, s.gpu_max_temp_c))
    p = s.data_root / "hardware_guardrails.json"
    if p.is_file():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update({k: v for k, v in loaded.items() if k in cfg and v is not None})
        except Exception:
            pass
    return cfg


def set_guardrail_config(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = get_guardrail_config()
    for k in DEFAULT_GUARDRAILS:
        if k in updates and updates[k] is not None:
            cfg[k] = updates[k]
    p = get_settings().data_root / "hardware_guardrails.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def query_cpu_temperature_c() -> float | None:
    """Read real CPU temperature if exposed by OS/sensor; never fabricate."""
    try:
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures() or {}
            for key in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "acpitz"):
                entries = temps.get(key)
                if entries:
                    val = entries[0].current
                    if val and 5.0 < val < 120.0:
                        return round(float(val), 1)
    except Exception:
        pass
    return None


@dataclass
class GPUStatus:
    available: bool
    vendor: str = "unknown"
    name: str | None = None
    driver_version: str | None = None
    vram_total_mb: int | None = None
    vram_used_mb: int | None = None
    vram_free_mb: int | None = None
    temperature_c: int | None = None
    utilization_pct: int | None = None
    error: str | None = None


@dataclass
class SystemResources:
    cpu_percent: float
    cpu_cores_logical: int
    ram_total_gb: float
    ram_used_gb: float
    ram_free_gb: float
    ram_percent: float
    app_disk_drive: str
    app_disk_total_gb: float
    app_disk_free_gb: float
    media_disk_drive: str
    media_disk_total_gb: float
    media_disk_free_gb: float
    gpu: GPUStatus
    cpu_temperature_c: float | None = None
    pagefile_total_gb: float = 0.0
    pagefile_used_gb: float = 0.0
    pagefile_percent: float = 0.0
    all_drives: list[dict[str, Any]] = field(default_factory=list)
    active_ai_processes: list[dict[str, Any]] = field(default_factory=list)
    guardrails: dict[str, Any] = field(default_factory=get_guardrail_config)
    measured_at_utc: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["gpu_measured"] = bool(self.gpu.available and self.gpu.vram_used_mb is not None)
        d["gpu_vram_used_mb"] = self.gpu.vram_used_mb if self.gpu.available else None
        d["gpu_vram_total_mb"] = self.gpu.vram_total_mb if self.gpu.available else None
        d["gpu_temp_c"] = self.gpu.temperature_c if self.gpu.available else None
        d["cpu_temp_c"] = self.cpu_temperature_c
        d["disk_free_gb"] = self.media_disk_free_gb
        d["ram_available_gb"] = self.ram_free_gb
        return d


def query_nvidia_gpu() -> GPUStatus:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return GPUStatus(available=False, error="nvidia-smi not found")
    try:
        proc = subprocess.run(
            [
                nvidia_smi,
                "--query-gpu=name,driver_version,memory.total,memory.used,memory.free,temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return GPUStatus(available=False, error=proc.stderr.strip() or "nvidia-smi failed")
        first_line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        if len(parts) < 7:
            return GPUStatus(available=False, error="Unexpected nvidia-smi CSV output")

        def _int_or_none(val: str) -> int | None:
            try:
                return int(float(val))
            except ValueError:
                return None

        return GPUStatus(
            available=True,
            vendor="nvidia",
            name=parts[0],
            driver_version=parts[1],
            vram_total_mb=_int_or_none(parts[2]),
            vram_used_mb=_int_or_none(parts[3]),
            vram_free_mb=_int_or_none(parts[4]),
            temperature_c=_int_or_none(parts[5]),
            utilization_pct=_int_or_none(parts[6]),
        )
    except Exception as exc:
        return GPUStatus(available=False, vendor="none", error=str(exc))


def _scan_ai_processes() -> list[dict[str, Any]]:
    """List running AI engine processes cleanly distinguishing app-owned vs external."""
    keywords = ("comfy", "lemonade", "ollama", "llama-server", "whisper", "voxcpm", "blender", "wangp", "python")
    owned_pids: set[int] = set()
    try:
        from services.orchestrator.ai_resource_orchestrator import get_orchestrator
        owned_pids = set(get_orchestrator().owned_pids())
    except Exception:
        pass
    out: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "cmdline", "memory_info"]):
        try:
            name = (proc.info.get("name") or "").lower()
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            if not any(k in name or k in cmd for k in keywords):
                continue
            if "python" in name and not any(k in cmd for k in ("comfy", "voxcpm", "whisper", "wangp", "worker", "uvicorn")):
                continue
            mem = proc.info.get("memory_info")
            out.append(
                {
                    "pid": proc.info["pid"],
                    "name": proc.info.get("name"),
                    "owned_by_app": proc.info["pid"] in owned_pids,
                    "ram_mb": round((mem.rss / (1024 * 1024)), 1) if mem else 0.0,
                    "cmdline_short": cmd[:140],
                }
            )
        except Exception:
            continue
    return out


def _quick_drives_snapshot() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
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
        rows.append(
            {
                "drive": drv,
                "total_gb": round(usage.total / (1024**3), 2),
                "free_gb": round(usage.free / (1024**3), 2),
                "used_gb": round(usage.used / (1024**3), 2),
            }
        )
    return sorted(rows, key=lambda x: x["drive"])


def get_system_resources(media_root: Path | None = None) -> SystemResources:
    settings = get_settings()
    app_root = settings.app_root
    m_root = media_root or settings.resolved_media_root
    m_root.mkdir(parents=True, exist_ok=True)

    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    app_usage = shutil.disk_usage(str(app_root))
    media_usage = shutil.disk_usage(str(m_root))

    return SystemResources(
        cpu_percent=round(psutil.cpu_percent(interval=0.1), 1),
        cpu_cores_logical=psutil.cpu_count(logical=True) or 1,
        ram_total_gb=round(vm.total / (1024**3), 2),
        ram_used_gb=round(vm.used / (1024**3), 2),
        ram_free_gb=round(vm.available / (1024**3), 2),
        ram_percent=round(vm.percent, 1),
        app_disk_drive=app_root.drive or str(app_root),
        app_disk_total_gb=round(app_usage.total / (1024**3), 2),
        app_disk_free_gb=round(app_usage.free / (1024**3), 2),
        media_disk_drive=m_root.drive or str(m_root),
        media_disk_total_gb=round(media_usage.total / (1024**3), 2),
        media_disk_free_gb=round(media_usage.free / (1024**3), 2),
        gpu=query_nvidia_gpu(),
        cpu_temperature_c=query_cpu_temperature_c(),
        pagefile_total_gb=round(swap.total / (1024**3), 2),
        pagefile_used_gb=round(swap.used / (1024**3), 2),
        pagefile_percent=round(swap.percent, 1),
        all_drives=_quick_drives_snapshot(),
        active_ai_processes=_scan_ai_processes(),
        guardrails=get_guardrail_config(),
    )


def check_resource_guardrails(
    *,
    min_free_vram_mb: int = 2048,
    min_free_disk_gb: float | None = None,
    max_temp_c: int | None = None,
    require_gpu: bool = True,
    simulated_override: dict[str, Any] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify safe VRAM, RAM, GPU temperature, and disk headroom before launching heavy tasks."""
    cfg = get_guardrail_config()
    disk_limit = min_free_disk_gb if min_free_disk_gb is not None else float(cfg["min_free_disk_gb"])
    temp_limit = max_temp_c if max_temp_c is not None else int(cfg["gpu_temp_protect_c"])
    ram_crit_pct = float(cfg["ram_critical_pct"])

    res = get_system_resources()
    snapshot = res.to_dict()
    if simulated_override:
        if "media_disk_free_gb" in simulated_override:
            snapshot["media_disk_free_gb"] = simulated_override["media_disk_free_gb"]
        if "ram_percent" in simulated_override:
            snapshot["ram_percent"] = simulated_override["ram_percent"]
        if "gpu" in simulated_override:
            snapshot["gpu"].update(simulated_override["gpu"])

    violations: list[str] = []
    warnings: list[str] = []
    if snapshot["media_disk_free_gb"] < disk_limit:
        violations.append(
            f"DISK_LOW: {snapshot['media_disk_free_gb']} GB free < required {disk_limit} GB"
        )
    if snapshot["app_disk_free_gb"] < max(2.0, disk_limit * 0.25):
        violations.append(
            f"APP_DISK_LOW: {snapshot['app_disk_free_gb']} GB free on {snapshot['app_disk_drive']}"
        )

    ram_pct = float(snapshot.get("ram_percent") or 0.0)
    if ram_pct >= ram_crit_pct:
        violations.append(f"RAM_CRITICAL: {ram_pct}% >= critical {ram_crit_pct}%")
    elif ram_pct >= float(cfg["ram_warn_pct"]):
        warnings.append(f"RAM_HIGH: {ram_pct}% >= warn {cfg['ram_warn_pct']}%")

    gpu = snapshot["gpu"]
    if require_gpu:
        if not gpu.get("available"):
            violations.append(f"GPU_UNAVAILABLE: {gpu.get('error') or 'no NVIDIA GPU'}")
        else:
            free_vram = gpu.get("vram_free_mb")
            if free_vram is not None and free_vram < min_free_vram_mb:
                violations.append(
                    f"VRAM_LOW: {free_vram} MiB free < required {min_free_vram_mb} MiB"
                )
            temp = gpu.get("temperature_c")
            if temp is not None:
                if temp >= temp_limit:
                    violations.append(f"GPU_OVERHEAT: {temp}C >= max safe {temp_limit}C")
                elif temp >= int(cfg["gpu_temp_warn_c"]):
                    warnings.append(f"GPU_WARM: {temp}C >= warn {cfg['gpu_temp_warn_c']}C")

    snapshot["warnings"] = warnings
    snapshot["violations"] = violations
    return len(violations) == 0, violations, snapshot
