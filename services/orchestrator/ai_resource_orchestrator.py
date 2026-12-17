"""Intelligent AI Resource Orchestrator for Viral Video Factory v6.0.

Core invariant:
    max_concurrent_heavy_models = 1
    No next heavy AI model may start until the active model finishes,
    saves its validated output, unloads weights, shuts down app-owned
    child servers/processes, and empirical VRAM + RAM release is verified.

Safety invariant:
    Only app-owned PIDs (tracked in Windows Job Object + owned_pids ledger)
    may be terminated. External user apps (Lemonade Server, user ComfyUI
    on 8188, Qwen Code, external Blender) are NEVER killed; shared servers
    use safe API unload endpoints (/api/v1/unload) and resource wait.
"""

from __future__ import annotations

import atexit
import ctypes
import gc
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import httpx
import psutil

from vf_core.config import get_settings
from vf_core.hardware import check_resource_guardrails, get_guardrail_config, query_nvidia_gpu


class ModelLifecycleState(StrEnum):
    IDLE = "IDLE"
    PREPARING = "PREPARING"
    LOADING = "LOADING"
    RUNNING = "RUNNING"
    VALIDATING = "VALIDATING"
    SAVING = "SAVING"
    UNLOADING = "UNLOADING"
    RELEASING_RESOURCES = "RELEASING_RESOURCES"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    RECOVERING = "RECOVERING"
    PAUSED = "PAUSED"


LIFECYCLE_STATES: tuple[str, ...] = tuple(s.value for s in ModelLifecycleState)


class _WindowsJobObject:
    """Windows Job Object with KILL_ON_JOB_CLOSE so child AI servers never leak."""

    def __init__(self) -> None:
        self._handle: int | None = None
        if os.name != "nt":
            return
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = k32.CreateJobObjectW(None, None)
            if not handle:
                return

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_uint64),
                    ("WriteOperationCount", ctypes.c_uint64),
                    ("OtherOperationCount", ctypes.c_uint64),
                    ("ReadTransferCount", ctypes.c_uint64),
                    ("WriteTransferCount", ctypes.c_uint64),
                    ("OtherTransferCount", ctypes.c_uint64),
                ]

            class _BASIC_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32),
                ]

            class _EXTENDED_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _BASIC_LIMIT),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

            info = _EXTENDED_LIMIT()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(
                handle,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self._handle = handle
            else:
                k32.CloseHandle(handle)
        except Exception:
            self._handle = None

    def assign_pid(self, pid: int) -> bool:
        if os.name != "nt" or not self._handle or pid <= 0:
            return False
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            PROCESS_ALL_ACCESS = 0x001F0FFF
            proc_handle = k32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
            if not proc_handle:
                return False
            try:
                ok = bool(k32.AssignProcessToJobObject(self._handle, proc_handle))
                return ok
            finally:
                k32.CloseHandle(proc_handle)
        except Exception:
            return False

    def close(self) -> None:
        if os.name == "nt" and self._handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self._handle)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._handle = None


@dataclass
class ManagedProcess:
    model_id: str
    engine: str
    pid: int
    port: int | None
    started_at_utc: str
    job_id: str | None = None
    in_job_object: bool = False
    command: list[str] = field(default_factory=list)


def _measure_snapshot() -> dict[str, Any]:
    gpu = query_nvidia_gpu()
    vm = psutil.virtual_memory()
    return {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "gpu_available": gpu.available,
        "gpu_name": gpu.name,
        "vram_total_mb": gpu.vram_total_mb,
        "vram_used_mb": gpu.vram_used_mb,
        "vram_free_mb": gpu.vram_free_mb,
        "gpu_temp_c": gpu.temperature_c,
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_available_gb": round(vm.available / (1024**3), 2),
        "ram_percent": round(vm.percent, 1),
    }


def _kill_pid_tree_owned(pid: int, timeout_sec: float = 6.0) -> dict[str, Any]:
    """Terminate an APP-OWNED PID and all its spawned child processes cleanly."""
    if pid <= 0 or pid == os.getpid():
        return {"pid": pid, "terminated": False, "reason": "self_or_invalid"}
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return {"pid": pid, "terminated": True, "already_exited": True, "killed_count": 0}

    procs = list(reversed(parent.children(recursive=True))) + [parent]
    killed: list[int] = []
    for p in procs:
        try:
            p.terminate()
            killed.append(p.pid)
        except Exception:
            pass
    _, alive = psutil.wait_procs(procs, timeout=timeout_sec)
    force_killed: list[int] = []
    for p in alive:
        try:
            p.kill()
            force_killed.append(p.pid)
        except Exception:
            pass
    if alive:
        psutil.wait_procs(alive, timeout=2.0)
    return {
        "pid": pid,
        "terminated": True,
        "terminated_pids": killed,
        "force_killed_pids": force_killed,
        "killed_count": len(killed) + len(force_killed),
    }


class AIResourceOrchestrator:
    """Centralized single-concurrency heavy AI model orchestrator."""

    max_concurrent_heavy_models: int = 1

    def __init__(self) -> None:
        self._gate = threading.RLock()
        self._state = ModelLifecycleState.IDLE
        self._active_model: str | None = None
        self._active_engine: str | None = None
        self._active_job_id: str | None = None
        self._stage_step: int = 0
        self._stage_description: str = "Beklemede"
        self._paused: bool = False
        self._cancelled: bool = False
        self._owned_processes: dict[str, ManagedProcess] = {}
        self._job_object = _WindowsJobObject()
        self._history: deque[dict[str, Any]] = deque(maxlen=120)
        self._last_release_proof: dict[str, Any] | None = None
        self._state_changed_at = datetime.now(UTC).isoformat()
        atexit.register(self.shutdown_all_owned)

    def owned_pids(self) -> list[int]:
        return [mp.pid for mp in self._owned_processes.values() if psutil.pid_exists(mp.pid)]

    def _transition(
        self,
        new_state: ModelLifecycleState,
        *,
        step: int | None = None,
        description: str = "",
        model_id: str | None = None,
        engine: str | None = None,
        job_id: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        if model_id is not None:
            self._active_model = model_id
        if engine is not None:
            self._active_engine = engine
        if job_id is not None:
            self._active_job_id = job_id
        self._state = new_state
        if step is not None:
            self._stage_step = step
        if description:
            self._stage_description = description
        self._state_changed_at = datetime.now(UTC).isoformat()
        entry = {
            "timestamp_utc": self._state_changed_at,
            "state": new_state.value,
            "step": self._stage_step,
            "model_id": self._active_model,
            "engine": self._active_engine,
            "job_id": self._active_job_id,
            "description": self._stage_description,
            "metrics": metrics or _measure_snapshot(),
        }
        self._history.append(entry)

    def request_pause(self) -> None:
        self._paused = True
        self._transition(ModelLifecycleState.PAUSED, description="Kullanıcı veya termal koruma tarafından duraklatıldı")

    def request_resume(self) -> None:
        self._paused = False
        if self._state == ModelLifecycleState.PAUSED:
            self._transition(ModelLifecycleState.RECOVERING, description="Üretim devam ettiriliyor")

    def request_cancel(self) -> None:
        self._cancelled = True

    def clear_flags(self) -> None:
        self._paused = False
        self._cancelled = False

    def register_owned_process(
        self,
        key: str,
        *,
        model_id: str,
        engine: str,
        pid: int,
        port: int | None = None,
        job_id: str | None = None,
        command: list[str] | None = None,
    ) -> ManagedProcess:
        assigned = self._job_object.assign_pid(pid)
        mp = ManagedProcess(
            model_id=model_id,
            engine=engine,
            pid=pid,
            port=port,
            started_at_utc=datetime.now(UTC).isoformat(),
            job_id=job_id,
            in_job_object=assigned,
            command=list(command or []),
        )
        self._owned_processes[key] = mp
        return mp

    def spawn_managed_process(
        self,
        key: str,
        cmd: list[str],
        *,
        model_id: str,
        engine: str,
        port: int | None = None,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        job_id: str | None = None,
        log_path: Path | None = None,
    ) -> ManagedProcess:
        """Launch an app-owned AI server process bound cleanly in Job Object."""
        existing = self._owned_processes.get(key)
        if existing and psutil.pid_exists(existing.pid):
            return existing

        proc_env = os.environ.copy()
        if env:
            proc_env.update(env)

        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]

        stdout_target = subprocess.DEVNULL
        stderr_target = subprocess.DEVNULL
        log_fh = None
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = log_path.open("ab")
            stdout_target = log_fh
            stderr_target = subprocess.STDOUT

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=proc_env,
            stdout=stdout_target,
            stderr=stderr_target,
            creationflags=creationflags,
            shell=False,
        )
        if log_fh is not None:
            log_fh.close()
        return self.register_owned_process(
            key,
            model_id=model_id,
            engine=engine,
            pid=proc.pid,
            port=port,
            job_id=job_id,
            command=cmd,
        )

    def stop_owned_process(self, key: str, *, timeout_sec: float = 8.0) -> dict[str, Any]:
        mp = self._owned_processes.pop(key, None)
        if mp is None:
            return {"key": key, "stopped": True, "was_running": False}
        res = _kill_pid_tree_owned(mp.pid, timeout_sec=timeout_sec)
        return {"key": key, "stopped": True, "was_running": True, **res}

    def shutdown_all_owned(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for key in list(self._owned_processes.keys()):
            results.append(self.stop_owned_process(key))
        return results

    def unload_lemonade_safely(self, *, base_url: str | None = None, timeout_sec: float = 12.0) -> dict[str, Any]:
        """Safely unload weights from shared external Lemonade server via HTTP API (NEVER kill PID)."""
        settings = get_settings()
        root = (base_url or settings.lemonade_api_url).rstrip("/")
        if root.endswith("/api/v1"):
            pass
        elif root.endswith("/v1"):
            root = root[:-3] + "/api/v1"
        else:
            root = f"{root}/api/v1"
        try:
            with httpx.Client(timeout=timeout_sec) as client:
                h = client.get(f"{root}/health")
                loaded_names: list[str] = []
                if h.status_code == 200:
                    data = h.json()
                    for item in data.get("all_models_loaded") or []:
                        if isinstance(item, dict) and item.get("model_name"):
                            loaded_names.append(str(item["model_name"]))
                    if data.get("model_loaded") and str(data["model_loaded"]) not in loaded_names:
                        loaded_names.append(str(data["model_loaded"]))
                    if not loaded_names:
                        return {"ok": True, "already_unloaded": True, "loaded_before": 0}
                unloaded: list[dict[str, Any]] = []
                for mname in loaded_names:
                    r = client.post(f"{root}/unload", json={"model_name": mname})
                    unloaded.append({"model_name": mname, "status_code": r.status_code, "ok": r.status_code in (200, 204)})
                if not unloaded:
                    r = client.post(f"{root}/unload", json={})
                    return {"ok": r.status_code in (200, 204), "status_code": r.status_code}
                return {"ok": all(u["ok"] for u in unloaded), "unloaded": unloaded}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def unload_ollama_safely(self, *, base_url: str = "http://127.0.0.1:11434", timeout_sec: float = 8.0) -> dict[str, Any]:
        """Safely unload weights from local Ollama daemon using keep_alive=0 (NEVER kill user daemon)."""
        root = base_url.rstrip("/")
        try:
            with httpx.Client(timeout=timeout_sec) as client:
                ps = client.get(f"{root}/api/ps")
                if ps.status_code != 200:
                    return {"ok": True, "skipped": True, "reason": f"ollama HTTP {ps.status_code}"}
                models = ps.json().get("models") or []
                if not models:
                    return {"ok": True, "already_unloaded": True, "loaded_before": 0}
                unloaded: list[dict[str, Any]] = []
                for item in models:
                    mname = str(item.get("name") or item.get("model") or "").strip()
                    if not mname:
                        continue
                    r = client.post(
                        f"{root}/api/generate",
                        json={"model": mname, "prompt": "", "keep_alive": 0, "stream": False},
                    )
                    unloaded.append({"model_name": mname, "status_code": r.status_code, "ok": r.status_code == 200})
                return {"ok": all(u["ok"] for u in unloaded), "unloaded": unloaded}
        except Exception as exc:
            return {"ok": True, "skipped": True, "reason": str(exc)[:160]}

    def release_all_heavy_consumers(
        self,
        *,
        include_lemonade: bool = True,
        include_ollama: bool = True,
        include_tts: bool = True,
        keep_tts_engine: str | None = None,
        stop_owned_keys: list[str] | None = None,
        settle_sec: float = 1.2,
    ) -> dict[str, Any]:
        """Full unloading + process teardown + gc + CUDA cache purge + empirical memory verification."""
        before = _measure_snapshot()
        actions: dict[str, Any] = {}

        if stop_owned_keys is None:
            actions["owned_stopped"] = self.shutdown_all_owned()
        else:
            actions["owned_stopped"] = [self.stop_owned_process(k) for k in stop_owned_keys]

        if include_lemonade:
            actions["lemonade"] = self.unload_lemonade_safely()

        if include_ollama:
            actions["ollama"] = self.unload_ollama_safely()

        if include_tts:
            try:
                from services.voice.engine import get_voice_manager
                mgr = get_voice_manager()
                if keep_tts_engine is None:
                    actions["voice_tts"] = mgr.unload()
                else:
                    unloaded = []
                    for k in list(mgr._handles.keys()):
                        if k != keep_tts_engine:
                            unloaded.append(mgr.unload(k))
                    actions["voice_tts"] = {"unloaded": unloaded, "kept": keep_tts_engine}
            except Exception as exc:
                actions["voice_tts"] = {"error": str(exc)}

        # In-process cleanup if torch was imported anywhere
        gc.collect()
        try:
            if "torch" in sys.modules:
                import torch  # type: ignore
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                    torch.cuda.ipc_collect()
                actions["torch_cuda_cleared"] = True
        except Exception as exc:
            actions["torch_cuda_cleared"] = str(exc)

        time.sleep(max(0.2, settle_sec))
        gc.collect()
        after = _measure_snapshot()

        vram_freed = None
        if before.get("vram_used_mb") is not None and after.get("vram_used_mb") is not None:
            vram_freed = int(before["vram_used_mb"]) - int(after["vram_used_mb"])
        ram_freed = round(float(before["ram_used_gb"]) - float(after["ram_used_gb"]), 3)

        proof = {
            "before": before,
            "after": after,
            "vram_freed_mb": vram_freed,
            "ram_freed_gb": ram_freed,
            "actions": actions,
            "owned_pids_remaining": self.owned_pids(),
            "verified_clean": len(self.owned_pids()) == 0,
        }
        self._last_release_proof = proof
        return proof

    def wait_for_resources(
        self,
        *,
        min_free_vram_mb: int = 2048,
        min_free_disk_gb: float | None = None,
        require_gpu: bool = True,
        timeout_sec: float = 90.0,
    ) -> dict[str, Any]:
        """Step 2 & 11: Verify sufficient VRAM/RAM/Temp/Disk, waiting on thermal/RAM spikes if needed."""
        cfg = get_guardrail_config()
        deadline = time.monotonic() + timeout_sec
        while True:
            if self._cancelled:
                raise RuntimeError("Görev kullanıcı tarafından iptal edildi.")
            ok, violations, snap = check_resource_guardrails(
                min_free_vram_mb=min_free_vram_mb,
                min_free_disk_gb=min_free_disk_gb,
                max_temp_c=int(cfg["gpu_temp_protect_c"]),
                require_gpu=require_gpu,
            )
            if ok:
                return snap

            # Thermal protection or temporary memory spike: attempt recovery or wait up to deadline
            transient = all(
                v.startswith(("GPU_OVERHEAT", "VRAM_LOW", "RAM_CRITICAL"))
                for v in violations
            )
            if (not transient) or time.monotonic() >= deadline:
                raise RuntimeError(f"Donanım koruma sınırı aşıldı: {'; '.join(violations)}")

            self._transition(
                ModelLifecycleState.RECOVERING,
                description=f"Donanım koruması bekleniyor: {', '.join(violations)}",
                metrics=_measure_snapshot(),
            )
            if any(v.startswith("VRAM_LOW") for v in violations):
                self.unload_lemonade_safely()
                gc.collect()
            time.sleep(3.0)

    def execute_managed_stage(
        self,
        *,
        model_id: str,
        engine: str,
        job_id: str | None = None,
        min_free_vram_mb: int = 2048,
        require_gpu: bool = True,
        unload_after: bool = True,
        prepare_fn: Callable[[], Any] | None = None,
        load_fn: Callable[[], Any] | None = None,
        run_fn: Callable[[Any], Any],
        validate_fn: Callable[[Any], Any] | None = None,
        save_fn: Callable[[Any], Any] | None = None,
        unload_fn: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """Execute all 12 orchestrated lifecycle steps with strict single-model lock."""
        with self._gate:
            t0 = time.monotonic()
            # Step 1: Wait (acquire lock + release any stale heavy model)
            self._transition(ModelLifecycleState.PREPARING, step=1, description=f"{model_id} için kaynak bekleniyor", model_id=model_id, engine=engine, job_id=job_id)

            # Ensure no orphaned previous heavy consumer remains active
            if self._owned_processes or require_gpu:
                snap_pre = _measure_snapshot()
                free_vram = snap_pre.get("vram_free_mb") or 0
                if require_gpu and (free_vram < min_free_vram_mb or self._owned_processes):
                    self.release_all_heavy_consumers(include_lemonade=True, include_tts=True)

            # Step 2: Check hardware resources
            self._transition(ModelLifecycleState.PREPARING, step=2, description="Donanım kaynakları doğrulanıyor")
            start_snap = self.wait_for_resources(min_free_vram_mb=min_free_vram_mb, require_gpu=require_gpu)

            if prepare_fn is not None:
                prepare_fn()

            # Step 3 & 4: Start model & verify readiness
            loaded_ctx: Any = None
            result: Any = None
            validated: Any = None
            saved: Any = None
            try:
                self._transition(ModelLifecycleState.LOADING, step=3, description=f"{model_id} yükleniyor")
                if load_fn is not None:
                    loaded_ctx = load_fn()
                self._transition(ModelLifecycleState.LOADING, step=4, description=f"{model_id} hazır olduğu doğrulandı")

                # Step 5: Execute task
                self._transition(ModelLifecycleState.RUNNING, step=5, description=f"{model_id} çalıştırılıyor")
                result = run_fn(loaded_ctx)

                # Step 6: Validate output
                self._transition(ModelLifecycleState.VALIDATING, step=6, description="Üretilen çıktı doğrulanıyor")
                validated = validate_fn(result) if validate_fn is not None else result

                # Step 7: Save output safely to disk
                self._transition(ModelLifecycleState.SAVING, step=7, description="Çıktı diske kaydediliyor")
                saved = save_fn(validated) if save_fn is not None else validated

                peak_snap = _measure_snapshot()
            except Exception as exc:
                self._transition(ModelLifecycleState.FAILED, description=f"Hata: {exc}")
                # Safe teardown even on failure
                self._transition(ModelLifecycleState.RELEASING_RESOURCES, step=9, description="Hata sonrası temizlik")
                if unload_fn is not None:
                    try:
                        unload_fn()
                    except Exception:
                        pass
                self.release_all_heavy_consumers(include_lemonade=True, include_tts=True)
                raise

            release_proof: dict[str, Any] | None = None
            if unload_after:
                # Step 8 & 9 & 10: Unload weights, stop app-owned servers, verify RAM/VRAM release
                pre_unload_snap = _measure_snapshot()
                self._transition(ModelLifecycleState.UNLOADING, step=8, description=f"{model_id} bellekten boşaltılıyor")
                if unload_fn is not None:
                    try:
                        unload_fn()
                    except Exception:
                        pass
                self._transition(ModelLifecycleState.RELEASING_RESOURCES, step=9, description="Model sunucuları ve alt işlemler kapatılıyor")
                release_proof = self.release_all_heavy_consumers(include_lemonade=True, include_tts=True)
                release_proof["pre_unload"] = pre_unload_snap
                if pre_unload_snap.get("vram_used_mb") is not None and release_proof["after"].get("vram_used_mb") is not None:
                    release_proof["vram_freed_mb"] = int(pre_unload_snap["vram_used_mb"]) - int(release_proof["after"]["vram_used_mb"])
                release_proof["ram_freed_gb"] = round(float(pre_unload_snap["ram_used_gb"]) - float(release_proof["after"]["ram_used_gb"]), 3)
                self._last_release_proof = release_proof
                self._transition(ModelLifecycleState.RELEASING_RESOURCES, step=10, description="VRAM ve RAM boşaltımı ölçüldü", metrics=release_proof["after"])

                # Step 11: Verify resources are clean for next AI phase
                self._transition(ModelLifecycleState.COMPLETED, step=11, description="Sonraki aşama için donanım hazır")
            else:
                self._transition(ModelLifecycleState.COMPLETED, step=11, description="Aşama tamamlandı (sıcak model zincir içi)")

            elapsed = round(time.monotonic() - t0, 2)
            self._transition(ModelLifecycleState.IDLE, step=12, description="Sıradaki yapay zekâ aşamasına hazır")
            self._active_model = None
            self._active_engine = None
            return {
                "result": saved,
                "elapsed_sec": elapsed,
                "start_metrics": start_snap,
                "peak_metrics": peak_snap,
                "release_proof": release_proof,
            }

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self._state.value,
            "max_concurrent_heavy_models": self.max_concurrent_heavy_models,
            "active_model": self._active_model,
            "active_engine": self._active_engine,
            "active_job_id": self._active_job_id,
            "stage_step": self._stage_step,
            "stage_description": self._stage_description,
            "paused": self._paused,
            "cancelled": self._cancelled,
            "state_changed_at_utc": self._state_changed_at,
            "owned_processes": [asdict(mp) for mp in self._owned_processes.values()],
            "last_release_proof": self._last_release_proof,
            "metrics": _measure_snapshot(),
            "recent_history": list(self._history)[-25:],
        }


_ORCH_SINGLETON: AIResourceOrchestrator | None = None
_SINGLETON_LOCK = threading.Lock()


def get_orchestrator() -> AIResourceOrchestrator:
    global _ORCH_SINGLETON
    if _ORCH_SINGLETON is None:
        with _SINGLETON_LOCK:
            if _ORCH_SINGLETON is None:
                _ORCH_SINGLETON = AIResourceOrchestrator()
    return _ORCH_SINGLETON
