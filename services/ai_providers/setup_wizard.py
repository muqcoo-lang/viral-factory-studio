"""Guided 1-Click Hardware & Local/Cloud AI Auto-Setup Wizard Service (v7.0).

Supports universal installation on ANY Windows PC:
- Selects optimal target drive (avoiding low-space C:) and persists storage root
- Downloads & silently installs official Ollama (`https://ollama.com/download/OllamaSetup.exe`) when missing
- Starts `ollama serve` with `OLLAMA_MODELS` pointed to the user's chosen drive
- Pulls hardware-matched Qwen 3 model (`qwen3:8b`, `qwen3:14b`, `qwen3:30b-a3b`, or `qwen3:32b`)
- Starts Lemonade Server when installed & selected
- Downloads missing Wan 2.2 GGUF/VAE/Real-ESRGAN weights onto chosen drive (resumable + SHA-256 verified)
- Configures active 3-slot AI Router choices & verifies live health
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.ai_providers.hardware_advisor import (
    analyze_pc_and_recommend_v7,
    find_lemonade_executable,
    find_ollama_executable,
    probe_ollama_status,
)
from services.ai_providers.router_v7 import (
    PROVIDER_REGISTRY,
    select_slot_provider,
    set_onboarding_completed,
    test_provider_connection,
)
from services.models.model_manager import download_model, get_catalog_status, set_storage_root
from vf_core.config import get_settings
from vf_core.security import redact_secrets, validate_outbound_url

OLLAMA_OFFICIAL_WIN_INSTALLER_URL = "https://ollama.com/download/OllamaSetup.exe"

_SETUP_LOCK = threading.Lock()
_SETUP_TASKS: dict[str, dict[str, Any]] = {}


def _append_log(task: dict[str, Any], step: str, pct: float, msg: str) -> None:
    with _SETUP_LOCK:
        task["current_step"] = step
        task["progress_pct"] = round(min(100.0, max(0.0, pct)), 1)
        task["logs"].append(
            {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "step": step,
                "message": msg,
            }
        )
        if len(task["logs"]) > 200:
            task["logs"] = task["logs"][-200:]
        task["updated_at_utc"] = datetime.now(UTC).isoformat()


def ensure_ollama_started(storage_root: Path, *, timeout_sec: float = 20.0) -> dict[str, Any]:
    """Start local Ollama daemon detached with OLLAMA_MODELS directed to the chosen drive."""
    st = probe_ollama_status()
    if st.get("running"):
        return {"ok": True, "already_running": True, **st}

    exe = find_ollama_executable()
    if exe is None:
        return {"ok": False, "installed": False, "error": "Ollama kurulu değil."}

    models_dir = storage_root / "ollama_models"
    models_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["OLLAMA_MODELS"] = str(models_dir)
    env["OLLAMA_HOST"] = "127.0.0.1:11434"

    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]

    try:
        subprocess.Popen(
            [str(exe), "serve"],
            cwd=str(exe.parent),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
            shell=False,
        )
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        time.sleep(0.75)
        st = probe_ollama_status()
        if st.get("running"):
            return {"ok": True, "started": True, "models_dir": str(models_dir), **st}
    return {"ok": False, "error": "Ollama başlatıldı ancak 127.0.0.1:11434 yanıt vermedi."}


def install_ollama_official(storage_root: Path, task: dict[str, Any]) -> Path:
    """Download official OllamaSetup.exe from ollama.com and install per-user silently."""
    existing = find_ollama_executable()
    if existing is not None:
        _append_log(task, "ollama_install", 25.0, f"Ollama zaten kurulu: {existing}")
        return existing

    dl_dir = get_settings().data_root / "installers"
    dl_dir.mkdir(parents=True, exist_ok=True)
    installer_path = dl_dir / "OllamaSetup.exe"
    tmp_path = installer_path.with_suffix(".exe.part")

    _append_log(task, "ollama_install", 15.0, "Resmi Ollama Windows kurulum dosyası indiriliyor (ollama.com)...")
    validate_outbound_url(OLLAMA_OFFICIAL_WIN_INSTALLER_URL, allow_local_service=False, allowed_hosts={"ollama.com"})
    req = urllib.request.Request(OLLAMA_OFFICIAL_WIN_INSTALLER_URL, headers={"User-Agent": "ViralFactoryStudio/7.0"})
    with urllib.request.urlopen(req, timeout=180) as resp, tmp_path.open("wb") as fh:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)
    if tmp_path.stat().st_size < 10_000_000:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("İndirilen Ollama kurulum dosyası beklenenden küçük; iptal edildi.")
    os.replace(tmp_path, installer_path)

    _append_log(task, "ollama_install", 28.0, "Ollama sessiz kurulumu çalıştırılıyor (/VERYSILENT)...")
    proc = subprocess.run(
        [str(installer_path), "/VERYSILENT", "/NORESTART"],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Ollama kurulumu tamamlanamadı (kod={proc.returncode}).")

    # Wait briefly for executable to appear
    for _ in range(20):
        exe = find_ollama_executable()
        if exe is not None:
            _append_log(task, "ollama_install", 36.0, f"Ollama başarıyla kuruldu: {exe}")
            return exe
        time.sleep(1.0)
    raise RuntimeError("Ollama kuruldu ancak ollama.exe PATH veya LocalAppData altında bulunamadı.")


def pull_ollama_model(model_tag: str, storage_root: Path, task: dict[str, Any]) -> dict[str, Any]:
    exe = find_ollama_executable()
    if exe is None:
        raise RuntimeError("Ollama kurulu değil.")
    models_dir = storage_root / "ollama_models"
    models_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["OLLAMA_MODELS"] = str(models_dir)
    env["OLLAMA_HOST"] = "127.0.0.1:11434"

    _append_log(task, "ollama_pull", 45.0, f"Ollama modeli indiriliyor: {model_tag} -> {models_dir}")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # type: ignore[attr-defined]
    proc = subprocess.run(
        [str(exe), "pull", model_tag],
        env=env,
        capture_output=True,
        text=True,
        timeout=1800,
        creationflags=flags,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ollama pull {model_tag} başarısız: {redact_secrets((proc.stderr or proc.stdout)[-240:])}")
    _append_log(task, "ollama_pull", 68.0, f"{model_tag} başarıyla indirildi ve doğrulandı.")
    return {"ok": True, "model": model_tag, "models_dir": str(models_dir)}


def start_guided_auto_setup(
    *,
    drive_or_path: str | None = None,
    director_provider: str = "ollama",
    director_model: str | None = None,
    video_provider: str = "wan22_local",
    video_model: str | None = None,
    voice_provider: str = "voxcpm2_local",
    voice_model: str | None = None,
    install_local_llm: bool = True,
    pull_local_llm_model: bool = True,
    download_missing_wan22: bool = False,
) -> dict[str, Any]:
    """Launch background guided setup configuring storage, local engines, model downloads & 3-slot router."""
    task_id = f"setup_{uuid.uuid4().hex[:10]}"
    task: dict[str, Any] = {
        "task_id": task_id,
        "status": "running",
        "current_step": "init",
        "progress_pct": 2.0,
        "logs": [],
        "results": {},
        "error": None,
        "started_at_utc": datetime.now(UTC).isoformat(),
        "updated_at_utc": datetime.now(UTC).isoformat(),
    }
    with _SETUP_LOCK:
        _SETUP_TASKS[task_id] = task

    def _worker() -> None:
        try:
            _append_log(task, "hardware_scan", 5.0, "Donanım ve sürücüler analiz ediliyor...")
            analysis = analyze_pc_and_recommend_v7()
            rec = analysis["recommendation"]

            # 1. Storage drive selection
            if drive_or_path and drive_or_path.strip():
                st_res = set_storage_root(drive_or_path.strip())
                storage_root = Path(st_res["storage_root"])
                _append_log(task, "storage", 12.0, f"AI model depolama diski ayarlandı: {storage_root} ({st_res['free_gb']} GB boş)")
            else:
                storage_root = Path(analysis["storage_root"])
                _append_log(task, "storage", 12.0, f"Mevcut AI model depolama dizini korunuyor: {storage_root}")
            task["results"]["storage_root"] = str(storage_root)

            def _resolve_model(slot_provider: str, requested_model: str | None, rec_slot: dict[str, Any]) -> str:
                if requested_model and requested_model.strip():
                    return requested_model.strip()
                if slot_provider == rec_slot.get("provider") and rec_slot.get("model"):
                    return str(rec_slot["model"])
                spec = PROVIDER_REGISTRY.get(slot_provider)
                return spec.default_model if spec else ""

            # 2. Local Director Setup (Ollama or Lemonade)
            eff_dir_model = _resolve_model(director_provider, director_model, rec["recommended_director"])
            eff_vid_model = _resolve_model(video_provider, video_model, rec["recommended_video"])
            eff_voice_model = _resolve_model(voice_provider, voice_model, rec["recommended_voice"])
            if director_provider == "ollama" and install_local_llm:
                install_ollama_official(storage_root, task)
                started = ensure_ollama_started(storage_root)
                if not started.get("ok"):
                    raise RuntimeError(started.get("error") or "Ollama başlatılamadı.")
                task["results"]["ollama_server"] = started
                if pull_local_llm_model:
                    installed_tags = set(started.get("models") or [])
                    if eff_dir_model not in installed_tags and f"{eff_dir_model}:latest" not in installed_tags:
                        task["results"]["ollama_pull"] = pull_ollama_model(eff_dir_model, storage_root, task)
                    else:
                        _append_log(task, "ollama_pull", 68.0, f"Ollama modeli zaten kurulu: {eff_dir_model}")
            elif director_provider == "lemonade":
                exe = find_lemonade_executable()
                if exe is not None:
                    from services.model_router.lemonade_client import ensure_lemonade_server_running

                    ok_lem = ensure_lemonade_server_running(timeout_sec=15.0)
                    _append_log(
                        task,
                        "lemonade_start",
                        65.0,
                        "Lemonade Server çalışıyor (127.0.0.1:13305)." if ok_lem else "Lemonade Server başlatılamadı; manuel kontrol edin.",
                    )
                else:
                    _append_log(task, "lemonade_start", 65.0, "Lemonade kurulu değil; resmi GitHub sürümünden kurabilirsiniz.")

            # 3. Optional Wan 2.2 downloads onto chosen drive (re-scanned AFTER storage_root update!)
            if video_provider == "wan22_local" and download_missing_wan22:
                fresh_catalog = get_catalog_status(storage_root)
                missing = [c["id"] for c in fresh_catalog if c["required_for_default"] and not c["installed"]]
                if missing:
                    _append_log(task, "wan22_download", 72.0, f"Eksik Wan 2.2 ağırlıkları indiriliyor: {', '.join(missing)}")
                    dl_results: dict[str, Any] = {}
                    for i, mid in enumerate(missing):
                        last_logged = {"pct": -10.0, "ts": 0.0}

                        def _throttled_cb(p: dict[str, Any], _m: str = mid, _idx: int = i, _ll: dict[str, float] = last_logged) -> None:
                            pct_val = float(p.get("percent") or 0.0)
                            now_m = time.monotonic()
                            if pct_val >= 100.0 or (pct_val - _ll["pct"] >= 5.0) or (now_m - _ll["ts"] >= 2.0):
                                _ll["pct"] = pct_val
                                _ll["ts"] = now_m
                                _append_log(
                                    task,
                                    "wan22_download",
                                    72.0 + ((_idx + (pct_val / 100.0)) / max(1, len(missing))) * 18.0,
                                    f"{_m}: %{pct_val:.0f} ({p.get('speed_mb_s', 0)} MB/s)",
                                )

                        dl_results[mid] = download_model(
                            mid,
                            storage_root=storage_root,
                            verify_sha256=True,
                            progress_cb=_throttled_cb,
                        )
                    task["results"]["wan22_downloads"] = dl_results
                else:
                    _append_log(task, "wan22_download", 88.0, "Gerekli tüm Wan 2.2 ağırlıkları zaten kurulu ve doğrulanmış.")

            # 4. Save 3-slot Router Selections
            _append_log(task, "router_config", 92.0, "3 slotlu AI yönlendirici yapılandırılıyor...")
            select_slot_provider("director", director_provider, model=eff_dir_model)
            select_slot_provider("video", video_provider, model=eff_vid_model)
            select_slot_provider("voice", voice_provider, model=eff_voice_model)

            # 5. Run live health tests on all 3 selected slots
            _append_log(task, "health_test", 96.0, "Seçili 3 AI slotu canlı olarak test ediliyor...")
            checks = {
                "director": test_provider_connection(director_provider),
                "video": test_provider_connection(video_provider),
                "voice": test_provider_connection(voice_provider),
            }
            task["results"]["health_checks"] = checks
            set_onboarding_completed(True)
            _append_log(task, "completed", 100.0, "Kurulum ve 3 slotlu AI yapılandırması tamamlandı.")
            task["status"] = "completed"
        except Exception as exc:
            task["status"] = "failed"
            task["error"] = redact_secrets(str(exc))
            _append_log(task, "failed", task.get("progress_pct", 0.0), f"Kurulum hatası: {task['error']}")

    t = threading.Thread(target=_worker, daemon=True, name=f"vf-setup-{task_id}")
    t.start()
    return dict(task)


def _snapshot_task(t: dict[str, Any]) -> dict[str, Any]:
    return {
        **t,
        "logs": list(t.get("logs") or []),
        "results": dict(t.get("results") or {}),
    }


def get_setup_task(task_id: str | None = None) -> dict[str, Any]:
    with _SETUP_LOCK:
        if task_id:
            t = _SETUP_TASKS.get(task_id)
            return _snapshot_task(t) if t else {"status": "not_found", "task_id": task_id}
        return {"tasks": [_snapshot_task(t) for t in list(_SETUP_TASKS.values())[-10:]]}
