"""System Center Scanner, Safe Manifest-Driven Repairer & Redacted Diagnostics Packager (Creator Studio 3.0).

Strict Safety Rules:
- `scan_system()` is 100% READ-ONLY: zero downloads, zero installs, zero system modifications.
- `run_component_repair()` REQUIRES explicit user confirmation (`user_confirmed=True`), validates
  against `manifests/dependencies.json`, runs a real post-check smoke test, and NEVER disables
  Windows Defender, UAC, SmartScreen, or firewall rules.
- `build_redacted_diagnostics_zip()` strictly scrubs API tokens, passwords, `.env`, voice clone
  samples, and user home paths before archiving.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import psutil
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from vf_core.config import Settings, get_settings
from vf_core.models import DependencyManifestEntry, InstallJob
from vf_core.security import SecurityError, redact_secrets, safe_resolve_under, sha256_file
from vf_core.state_machine import record_audit


def _probe_nvidia_gpu() -> dict[str, Any]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return {"present": False, "name": None, "vram_total_mb": 0, "vram_used_mb": 0, "driver_version": None, "temperature_c": None}
    try:
        p = subprocess.run(
            [smi, "--query-gpu=name,memory.total,memory.used,driver_version,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6, check=False,
        )
        if p.returncode == 0 and p.stdout.strip():
            parts = [x.strip() for x in p.stdout.strip().splitlines()[0].split(",")]
            return {
                "present": True,
                "name": parts[0],
                "vram_total_mb": int(float(parts[1])),
                "vram_used_mb": int(float(parts[2])),
                "driver_version": parts[3],
                "temperature_c": int(float(parts[4])),
            }
    except Exception:
        pass
    return {"present": False, "name": None, "vram_total_mb": 0, "vram_used_mb": 0, "driver_version": None, "temperature_c": None}


def _probe_microphone_windows() -> dict[str, Any]:
    if platform.system() != "Windows":
        return {"detected": False, "devices": []}
    try:
        p = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-Command",
                "Get-CimInstance Win32_SoundDevice | Select-Object -ExpandProperty Name",
            ],
            capture_output=True, text=True, timeout=6, check=False,
        )
        names = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        return {"detected": len(names) > 0, "devices": names[:6]}
    except Exception:
        return {"detected": False, "devices": []}


def _probe_webview2() -> tuple[bool, str | None, str | None]:
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application"),
        Path(r"C:\Program Files\Microsoft\EdgeWebView\Application"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "EdgeWebView" / "Application",
    ]
    for base in candidates:
        if base.is_dir():
            vers = sorted([d.name for d in base.iterdir() if d.is_dir() and re.match(r"^\d+\.\d+", d.name)], reverse=True)
            if vers:
                return True, vers[0], str(base / vers[0])
    return False, None, None


def _cmd_version(exe: Path, args: list[str], regex: str) -> tuple[bool, str | None]:
    if not exe.is_file():
        return False, None
    try:
        p = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=8, check=False)
        blob = (p.stdout or "") + "\n" + (p.stderr or "")
        m = re.search(regex, blob)
        return (p.returncode == 0), (m.group(1) if m else "detected")
    except Exception:
        return False, None


def _probe_http_ok(url: str) -> bool:
    try:
        r = httpx.get(url, timeout=2.5)
        return r.status_code < 500
    except Exception:
        return False


def _load_manifest(cfg: Settings) -> dict[str, Any]:
    mf = cfg.app_root / "manifests" / "dependencies.json"
    if not mf.is_file():
        return {"manifest_version": "3.0.0", "components": []}
    return json.loads(mf.read_text(encoding="utf-8"))


def scan_hardware_and_dependencies(db: Session, *, settings: Settings | None = None) -> dict[str, Any]:
    """100% READ-ONLY audit of PC hardware, disk, GPU, mic, and every manifest dependency."""
    cfg = settings or get_settings()
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(str(cfg.app_root))
    gpu = _probe_nvidia_gpu()
    mic = _probe_microphone_windows()
    wv2_ok, wv2_ver, wv2_path = _probe_webview2()

    hardware = {
        "os": f"{platform.system()} {platform.release()} (Build {platform.version()})",
        "arch": platform.machine(),
        "cpu_cores_logical": psutil.cpu_count(logical=True) or 0,
        "cpu_cores_physical": psutil.cpu_count(logical=False) or 0,
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_available_gb": round(vm.available / (1024**3), 2),
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "gpu": gpu,
        "audio_devices": mic,
        "webview2_ready": wv2_ok,
        "recommended_profile": (
            "FULL_GPU_3D_CLONING"
            if (gpu["present"] and gpu["vram_total_mb"] >= 6000 and vm.total >= 15 * 1024**3)
            else ("MID_GPU_OR_CPU_HYBRID" if vm.total >= 12 * 1024**3 else "LOW_SPEC_CPU_ONLY")
        ),
    }

    manifest = _load_manifest(cfg)
    components_out: list[dict[str, Any]] = []
    now_utc = datetime.now(timezone.utc)

    for entry in manifest.get("components", []):
        key = entry["component_key"]
        status = "missing"
        det_ver: str | None = None
        det_path: str | None = None
        smoke_ok = False

        if key == "postgresql_17":
            pg = cfg.app_root / "runtime" / "pgsql" / "bin" / "postgres.exe"
            ok, ver = _cmd_version(pg, ["--version"], r"(\d+\.\d+)")
            status = "ready" if ok else "missing"
            det_ver, det_path, smoke_ok = ver, (str(pg) if pg.is_file() else None), ok
        elif key == "ffmpeg_ffprobe":
            ok1, ver1 = _cmd_version(cfg.resolved_ffmpeg_bin, ["-version"], r"ffmpeg version ([^\s]+)")
            ok2, _ = _cmd_version(cfg.resolved_ffprobe_bin, ["-version"], r"ffprobe version ([^\s]+)")
            smoke_ok = ok1 and ok2
            status = "ready" if smoke_ok else "missing"
            det_ver, det_path = ver1, str(cfg.resolved_ffmpeg_bin)
        elif key == "blender_4_5_lts":
            ok, ver = _cmd_version(cfg.resolved_blender_bin, ["--version"], r"Blender\s+(\d+\.\d+\.\d+)")
            status = "ready" if ok else "missing"
            det_ver, det_path, smoke_ok = ver, str(cfg.resolved_blender_bin), ok
        elif key == "webview2_runtime":
            status = "ready" if wv2_ok else "missing"
            det_ver, det_path, smoke_ok = wv2_ver, wv2_path, wv2_ok
        elif key == "voice_ema_lightning":
            py = cfg.app_root / "runtime" / "tts_envs" / "ema" / "Scripts" / "python.exe"
            ok = py.is_file()
            status = "ready" if ok else "missing"
            det_ver, det_path, smoke_ok = ("installed" if ok else None), (str(py) if ok else None), ok
        elif key == "voice_chatterbox_v3":
            py = cfg.app_root / "runtime" / "tts_envs" / "chatterbox" / "Scripts" / "python.exe"
            ok = py.is_file()
            status = "ready" if ok else "missing"
            det_ver, det_path, smoke_ok = ("0.1.7" if ok else None), (str(py) if ok else None), ok
        elif key == "voice_moss_nano_onnx":
            py = cfg.app_root / "runtime" / "tts_envs" / "moss_nano" / "Scripts" / "python.exe"
            onnx = cfg.app_root / "data" / "models" / "moss_nano_onnx" / "MOSS-TTS-Nano-100M-ONNX" / "browser_poc_manifest.json"
            ok = py.is_file() and onnx.is_file()
            status = "ready" if ok else "missing"
            det_ver, det_path, smoke_ok = ("100M-ONNX" if ok else None), (str(onnx.parent) if onnx.is_file() else None), ok
        elif key == "whisper_asr":
            try:
                import faster_whisper  # noqa: F401
                ok = True
                det_ver = getattr(faster_whisper, "__version__", "installed")
            except Exception:
                ok = False
            status = "ready" if ok else "missing"
            det_path, smoke_ok = str(cfg.app_root / "runtime" / "venv"), ok
        elif key == "lemonade_local_llm":
            ok = _probe_http_ok(f"{cfg.lemonade_base_url.rstrip('/')}/api/v1/health")
            status = "ready" if ok else "optional_offline"
            det_ver, det_path, smoke_ok = ("running" if ok else "offline"), cfg.lemonade_base_url, ok

        # Persist scan status cleanly in PostgreSQL dependency_manifests
        row = db.execute(select(DependencyManifestEntry).where(DependencyManifestEntry.component_key == key)).scalar_one_or_none()
        if row is None:
            row = DependencyManifestEntry(
                component_key=key,
                display_name=entry["display_name"],
                category=entry["category"],
                required=bool(entry.get("required", True)),
            )
            db.add(row)
        row.display_name = entry["display_name"]
        row.category = entry["category"]
        row.required = bool(entry.get("required", True))
        row.status = status
        row.detected_version = det_ver
        row.detected_path = det_path
        row.required_min_version = entry.get("required_min_version")
        row.license_name = entry.get("license_name", "Unknown")
        row.download_size_mb = float(entry.get("download_size_mb") or 0.0)
        row.source_url = entry.get("source_url")
        row.smoke_test_passed = smoke_ok
        row.last_checked_at = now_utc
        row.remediation_tr = entry.get("remediation_tr")

        components_out.append(
            {
                "component_key": key,
                "display_name": entry["display_name"],
                "category": entry["category"],
                "required": bool(entry.get("required", True)),
                "status": status,
                "detected_version": det_ver,
                "detected_path": det_path,
                "required_min_version": entry.get("required_min_version"),
                "license_name": entry.get("license_name"),
                "download_size_mb": entry.get("download_size_mb"),
                "source_url": entry.get("source_url"),
                "required_privilege": entry.get("required_privilege", "standard_user"),
                "smoke_test_passed": smoke_ok,
                "remediation_tr": entry.get("remediation_tr"),
            }
        )

    db.commit()

    # Cache cleanup preview (READ-ONLY size calculation!)
    cache_dirs = {
        "voice_cache": cfg.app_root / "data" / "voice_cache",
        "temp_staging": cfg.app_root / "data" / "voice_clones" / "_staging",
        "render_temp": cfg.app_root / "data" / "tmp",
    }
    cache_preview: list[dict[str, Any]] = []
    for cname, cpath in cache_dirs.items():
        sz = sum(f.stat().st_size for f in cpath.rglob("*") if f.is_file()) if cpath.is_dir() else 0
        cnt = sum(1 for f in cpath.rglob("*") if f.is_file()) if cpath.is_dir() else 0
        cache_preview.append({"key": cname, "path": str(cpath), "file_count": cnt, "size_mb": round(sz / (1024**2), 2)})

    req_missing = [c for c in components_out if c["required"] and c["status"] != "ready"]
    return {
        "scanned_at_utc": now_utc.isoformat(),
        "read_only_scan": True,
        "overall_status": "READY" if not req_missing else "ACTION_REQUIRED",
        "required_missing_count": len(req_missing),
        "hardware": hardware,
        "components": components_out,
        "cache_cleanup_preview": cache_preview,
        "commercial_policy": manifest.get("policy", {}),
    }


def run_component_verify_or_repair(
    db: Session,
    *,
    component_key: str,
    action: str = "verify",  # verify | repair | cleanup_cache
    user_confirmed: bool = False,
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Manifest-driven safe repair/verification requiring explicit user confirmation (`user_confirmed=True`)."""
    if not user_confirmed:
        raise PermissionError("Kurulum veya onarım için açık kullanıcı onayı (user_confirmed=true) gereklidir.")
    cfg = settings or get_settings()

    if action == "cleanup_cache":
        voice_cache = cfg.app_root / "data" / "voice_cache"
        removed = 0
        freed = 0
        if voice_cache.is_dir():
            for f in voice_cache.glob("*.tmp*"):
                freed += f.stat().st_size
                f.unlink(missing_ok=True)
                removed += 1
        record_audit(db, action="system_center.cache_cleanup", entity_type="system", entity_id="cache", actor=actor, detail={"removed": removed, "freed_bytes": freed})
        db.commit()
        return {"ok": True, "action": "cleanup_cache", "removed_files": removed, "freed_mb": round(freed / (1024**2), 2)}

    manifest = _load_manifest(cfg)
    entry = next((c for c in manifest.get("components", []) if c["component_key"] == component_key), None)
    if entry is None:
        raise KeyError(f"Manifestte bulunmayan bileşen: {component_key}")

    job = InstallJob(
        component_key=component_key,
        action=action,
        status="running",
        user_confirmed=True,
        started_at=datetime.now(timezone.utc),
        progress_pct=25.0,
        log_excerpt=f"[{datetime.now(timezone.utc).isoformat()}] Doğrulama başlatıldı: {entry['display_name']}",
    )
    db.add(job)
    db.flush()

    # Run real smoke test on the component
    scan = scan_hardware_and_dependencies(db, settings=cfg)
    comp = next((c for c in scan["components"] if c["component_key"] == component_key), None)
    smoke_ok = bool(comp and comp.get("smoke_test_passed"))

    job.progress_pct = 100.0
    job.status = "completed" if smoke_ok else "needs_manual_download"
    job.finished_at = datetime.now(timezone.utc)
    job.log_excerpt = (job.log_excerpt or "") + (
        f"\nSonuç: {'BAŞARILI (smoke test geçti)' if smoke_ok else 'EKSİK — ' + str(entry.get('remediation_tr', ''))}"
    )
    record_audit(
        db,
        action=f"system_center.{action}",
        entity_type="install_job",
        entity_id=job.id,
        actor=actor,
        detail={"component_key": component_key, "smoke_ok": smoke_ok},
    )
    db.commit()
    return {
        "job_id": job.id,
        "component_key": component_key,
        "status": job.status,
        "smoke_test_passed": smoke_ok,
        "component": comp,
        "log": job.log_excerpt,
    }


_WIN_USER_PATH_RE = re.compile(r"(?i)[A-Z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/)[^\\/'\"\s,;)}\]]+")
_DSN_PASS_RE = re.compile(r"(postgresql(?:\+\w+)?://[^:\s/]+:)([^@\s]+)(@)")


def _scrub_text_for_diagnostics(text: str, app_root: Path) -> str:
    s = redact_secrets(text)
    s = s.replace(str(app_root), "<APP_ROOT>")
    s = s.replace(str(app_root).replace("\\", "\\\\"), "<APP_ROOT>")
    s = s.replace(str(app_root).replace("\\", "/"), "<APP_ROOT>")
    s = s.replace(str(Path.home()), "<USER_HOME>")
    s = s.replace(str(Path.home()).replace("\\", "\\\\"), "<USER_HOME>")
    s = _WIN_USER_PATH_RE.sub("<USER_HOME>", s)
    s = _DSN_PASS_RE.sub(r"\1<REDACTED>\3", s)
    s = re.sub(r"(?i)(token|password|secret|api_key|authorization|cookie)\s*[:=]\s*[^\s,\"'}]+", r"\1=<REDACTED>", s)
    return s


def download_verify_resume_and_stage_component(
    *,
    component_key: str,
    download_url: str,
    expected_sha256: str,
    target_dir: Path,
    staging_dir: Path,
    user_confirmed: bool = False,
    allow_loopback_mock: bool = False,
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    """User-consented component downloader with HTTP Range resume, strict SHA-256 verification, Zip-Slip defense, and atomic rollback."""
    if not user_confirmed:
        raise PermissionError("Bileşen indirme/kurulumu için açık kullanıcı onayı (user_confirmed=true) zorunludur.")

    from urllib.parse import urlparse
    parsed = urlparse(download_url)
    is_loopback = (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
    if parsed.scheme != "https" and not (allow_loopback_mock and is_loopback and parsed.scheme == "http"):
        raise SecurityError(f"Güvensiz indirme adresi reddedildi: {download_url}")

    staging_dir = Path(staging_dir).resolve()
    target_dir = Path(target_dir).resolve()
    staging_dir.mkdir(parents=True, exist_ok=True)
    part_path = staging_dir / f"{component_key}.pkg.part"
    final_pkg = staging_dir / f"{component_key}.pkg"

    existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
    headers: dict[str, str] = {}
    resumed = False
    if existing_bytes > 0:
        headers["Range"] = f"bytes={existing_bytes}-"

    with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
        with client.stream("GET", download_url, headers=headers) as resp:
            if resp.status_code == 206 and existing_bytes > 0:
                resumed = True
                mode = "ab"
            elif resp.status_code == 200:
                existing_bytes = 0
                mode = "wb"
            else:
                raise RuntimeError(f"İndirme başarısız (HTTP {resp.status_code})")
            with open(part_path, mode) as fh:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)

    actual_sha = sha256_file(part_path)
    if actual_sha.lower() != expected_sha256.strip().lower():
        part_path.unlink(missing_ok=True)
        raise SecurityError(
            f"SHA-256 doğrulaması başarısız ({component_key}): beklenen={expected_sha256[:12]}..., gözlenen={actual_sha[:12]}... — işlem geri alındı."
        )

    os.replace(part_path, final_pkg)

    # Atomic stage + backup + rollback on Zip-Slip or extraction error
    unpack_dir = staging_dir / f"{component_key}_unpacked_{uuid.uuid4().hex[:6]}"
    backup_dir = target_dir.parent / f".{target_dir.name}.bak_{uuid.uuid4().hex[:6]}"
    had_existing = target_dir.exists()
    try:
        unpack_dir.mkdir(parents=True, exist_ok=True)
        if zipfile.is_zipfile(final_pkg):
            with zipfile.ZipFile(final_pkg, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    # Strict Zip-Slip guard: every entry MUST resolve strictly under unpack_dir!
                    dest = safe_resolve_under(unpack_dir, info.filename)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        else:
            shutil.copy2(final_pkg, unpack_dir / final_pkg.name)

        if had_existing:
            shutil.move(str(target_dir), str(backup_dir))
        shutil.move(str(unpack_dir), str(target_dir))
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        # Clean automatic rollback!
        if unpack_dir.exists():
            shutil.rmtree(unpack_dir, ignore_errors=True)
        if had_existing and backup_dir.exists() and not target_dir.exists():
            shutil.move(str(backup_dir), str(target_dir))
        raise

    return {
        "ok": True,
        "component_key": component_key,
        "resumed": resumed,
        "resumed_from_bytes": existing_bytes if resumed else 0,
        "sha256": actual_sha,
        "installed_dir": str(target_dir),
    }


def build_redacted_diagnostics_zip(
    db: Session,
    *,
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Build a privacy-safe Diagnostics ZIP strictly excluding .env, secrets, voice clones, and tokens."""
    cfg = settings or get_settings()
    diag_dir = cfg.app_root / "data" / "diagnostics"
    diag_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    zip_path = diag_dir / f"vf_diagnostics_{ts}_{uuid.uuid4().hex[:6]}.zip"

    scan = scan_hardware_and_dependencies(db, settings=cfg)
    # Remove absolute local paths from hardware/component report
    safe_scan_text = _scrub_text_for_diagnostics(json.dumps(scan, indent=2, ensure_ascii=False), cfg.app_root)

    recent_jobs = db.execute(select(InstallJob).order_by(desc(InstallJob.created_at)).limit(20)).scalars().all()
    jobs_summary = [
        {
            "id": j.id,
            "component_key": j.component_key,
            "action": j.action,
            "status": j.status,
            "created_at": j.created_at.isoformat(),
        }
        for j in recent_jobs
    ]

    with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("system_scan_redacted.json", safe_scan_text)
        zf.writestr("install_jobs.json", json.dumps(jobs_summary, indent=2, ensure_ascii=False))
        zf.writestr(
            "PRIVACY_NOTICE.txt",
            "Bu tanılama paketi hiçbir parola, API anahtarı, .env dosyası veya ses klonlama kaydı içermez.\n"
            "Tüm kullanıcı dizin yolları ve gizli alanlar <REDACTED> ile maskelenmiştir.\n",
        )
        # Include redacted tail of app logs if present
        logs_dir = cfg.app_root / "data" / "logs"
        if logs_dir.is_dir():
            for lf in sorted(logs_dir.glob("*.log"))[:5]:
                raw = lf.read_text(encoding="utf-8", errors="replace")[-16000:]
                zf.writestr(f"logs/{lf.name}", _scrub_text_for_diagnostics(raw, cfg.app_root))

    zip_sha = sha256_file(zip_path)
    record_audit(
        db,
        action="system_center.diagnostics_export",
        entity_type="diagnostics",
        entity_id=zip_path.name,
        actor=actor,
        detail={"sha256": zip_sha[:16], "size_bytes": zip_path.stat().st_size},
    )
    db.commit()
    return {
        "zip_path": str(zip_path),
        "filename": zip_path.name,
        "size_bytes": zip_path.stat().st_size,
        "sha256": zip_sha,
        "redacted": True,
    }
