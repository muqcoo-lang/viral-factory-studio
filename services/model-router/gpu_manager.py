"""Single-heavy-GPU coordinator and Lemonade -> Blender/NVENC VRAM handoff manager.

Enforces hardware guardrails for RTX 3060 Ti (8 GB VRAM):
- At most 1 heavy GPU operation (LLM inference, VLM inference, Blender Cycles/EEVEE, or NVENC)
  holds the GPU lease at any time.
- Cleanly unloads Lemonade models via HTTP/CLI before handing VRAM to Blender/FFmpeg.
- NEVER kills arbitrary OS processes.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psutil

from vf_core.config import Settings, get_settings
from vf_core.hardware import check_resource_guardrails

from .lemonade_client import LemonadeClient, UnloadResult


class GPUResourceError(RuntimeError):
    """Raised when VRAM, GPU temperature, or disk guardrails block an operation."""

    def __init__(self, message: str, *, violations: list[str], snapshot: dict[str, Any]) -> None:
        super().__init__(message)
        self.violations = violations
        self.snapshot = snapshot


class GPUBusyError(RuntimeError):
    """Raised when another heavy GPU operation currently holds the exclusive GPU lease."""


@dataclass
class HandoffResult:
    ready: bool
    mode: str
    owner: str
    unloaded_llm: bool
    unload_result: dict[str, Any] | None = None
    violations: list[str] = field(default_factory=list)
    resource_snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class GPUManager:
    """Coordinates exclusive single-GPU lease and clean VRAM handoff."""

    _process_lock = threading.RLock()

    def __init__(
        self,
        *,
        lemonade_client: LemonadeClient | None = None,
        settings: Settings | None = None,
        lock_file: Path | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._lemonade = lemonade_client or LemonadeClient(settings=self._settings)
        self._lock_file = lock_file or (self._settings.data_root / "gpu_lease.lock")
        self._lock_file.parent.mkdir(parents=True, exist_ok=True)
        self._active_owner: str | None = None

    def _read_lock_metadata(self) -> dict[str, Any] | None:
        if not self._lock_file.exists():
            return None
        try:
            return json.loads(self._lock_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _is_stale_lock(self, meta: dict[str, Any] | None) -> bool:
        if not meta:
            return True
        pid = meta.get("pid")
        if not isinstance(pid, int):
            return True
        if pid == os.getpid():
            return self._active_owner is None
        return not psutil.pid_exists(pid)

    def _acquire_file_lock(self, owner: str, mode: str, wait_timeout_sec: float = 0.0) -> None:
        deadline = time.monotonic() + max(0.0, wait_timeout_sec)
        while True:
            existing = self._read_lock_metadata()
            if existing is not None and self._is_stale_lock(existing):
                try:
                    self._lock_file.unlink(missing_ok=True)
                except OSError:
                    pass

            payload = json.dumps(
                {
                    "owner": owner,
                    "mode": mode,
                    "pid": os.getpid(),
                    "acquired_at": datetime.now(UTC).isoformat(),
                },
                ensure_ascii=False,
            )
            try:
                fd = os.open(str(self._lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, payload.encode("utf-8"))
                finally:
                    os.close(fd)
                self._active_owner = owner
                return
            except FileExistsError as exc:
                if time.monotonic() >= deadline:
                    holder = self._read_lock_metadata() or {}
                    raise GPUBusyError(
                        f"Exclusive GPU lease already held by {holder.get('owner', 'unknown')} "
                        f"(mode={holder.get('mode')}, pid={holder.get('pid')})"
                    ) from exc
                time.sleep(0.1)

    def _release_file_lock(self, owner: str) -> None:
        meta = self._read_lock_metadata()
        if meta and meta.get("owner") == owner and meta.get("pid") == os.getpid():
            try:
                self._lock_file.unlink(missing_ok=True)
            except OSError:
                pass
        if self._active_owner == owner:
            self._active_owner = None

    def current_lease(self) -> dict[str, Any] | None:
        meta = self._read_lock_metadata()
        if meta is None or self._is_stale_lock(meta):
            return None
        return meta

    def unload_llm_for_vram(self, model_name: str | None = None) -> UnloadResult:
        """Politely ask Lemonade to unload active LLM weights to free VRAM."""
        return self._lemonade.unload_models(model_name=model_name)

    def check_guardrails(
        self,
        *,
        min_free_vram_mb: int = 2048,
        min_free_disk_gb: float | None = None,
        max_temp_c: int | None = None,
        require_gpu: bool = True,
        simulated_override: dict[str, Any] | None = None,
    ) -> tuple[bool, list[str], dict[str, Any]]:
        return check_resource_guardrails(
            min_free_vram_mb=min_free_vram_mb,
            min_free_disk_gb=min_free_disk_gb,
            max_temp_c=max_temp_c,
            require_gpu=require_gpu,
            simulated_override=simulated_override,
        )

    def prepare_for_render(
        self,
        *,
        owner: str = "media_worker",
        min_free_vram_mb: int = 3000,
        require_gpu: bool = True,
        wait_after_unload_sec: float = 0.0,
        simulated_override: dict[str, Any] | None = None,
    ) -> HandoffResult:
        """Unload Lemonade models cleanly and verify GPU VRAM/temp/disk headroom for Blender/NVENC."""
        unload_res = self.unload_llm_for_vram()
        if unload_res.unloaded and wait_after_unload_sec > 0:
            time.sleep(wait_after_unload_sec)

        ok, violations, snapshot = self.check_guardrails(
            min_free_vram_mb=min_free_vram_mb,
            require_gpu=require_gpu,
            simulated_override=simulated_override,
        )
        return HandoffResult(
            ready=ok,
            mode="render",
            owner=owner,
            unloaded_llm=unload_res.unloaded,
            unload_result=unload_res.to_dict(),
            violations=violations,
            resource_snapshot=snapshot,
        )

    @contextmanager
    def exclusive_gpu_session(
        self,
        *,
        owner: str,
        mode: Literal["llm", "vlm", "render"] = "llm",
        min_free_vram_mb: int | None = None,
        unload_llm_first: bool = False,
        require_gpu: bool = True,
        wait_timeout_sec: float = 0.0,
        wait_after_unload_sec: float = 0.0,
        simulated_override: dict[str, Any] | None = None,
    ) -> Generator[HandoffResult, None, None]:
        """Acquire exclusive single-heavy-GPU lease, run handoff + guardrail checks, and release safely."""
        vram_req = min_free_vram_mb if min_free_vram_mb is not None else (3000 if mode == "render" else 1536)

        acquired_proc = (
            self._process_lock.acquire(blocking=True, timeout=wait_timeout_sec)
            if wait_timeout_sec > 0
            else self._process_lock.acquire(blocking=False)
        )
        if not acquired_proc:
            raise GPUBusyError(f"In-process GPU lock busy; cannot start {owner} ({mode})")

        acquired_file = False
        try:
            self._acquire_file_lock(owner, mode, wait_timeout_sec=wait_timeout_sec)
            acquired_file = True

            unload_res: UnloadResult | None = None
            if unload_llm_first or mode == "render":
                unload_res = self.unload_llm_for_vram()
                if unload_res.unloaded and wait_after_unload_sec > 0:
                    time.sleep(wait_after_unload_sec)

            ok, violations, snapshot = self.check_guardrails(
                min_free_vram_mb=vram_req,
                require_gpu=require_gpu,
                simulated_override=simulated_override,
            )
            result = HandoffResult(
                ready=ok,
                mode=mode,
                owner=owner,
                unloaded_llm=bool(unload_res.unloaded) if unload_res else False,
                unload_result=unload_res.to_dict() if unload_res else None,
                violations=violations,
                resource_snapshot=snapshot,
            )
            if not ok:
                raise GPUResourceError(
                    f"GPU resource guardrails blocked {mode} for {owner}: {'; '.join(violations)}",
                    violations=violations,
                    snapshot=snapshot,
                )
            yield result
        finally:
            if acquired_file:
                self._release_file_lock(owner)
            self._process_lock.release()
