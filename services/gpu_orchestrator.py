"""GPU Orchestrator compatibility facade delegating to AIResourceOrchestrator (v6.0)."""

from __future__ import annotations

import logging
import subprocess
import time
from typing import Any

from services.orchestrator.ai_resource_orchestrator import get_orchestrator

log = logging.getLogger("viralfactory.gpu_orchestrator")


def query_gpu_vram_mb() -> dict[str, Any]:
    """Read real GPU VRAM & temp via nvidia-smi without fabricating values."""
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        ).strip()
        first = out.splitlines()[0]
        name, tot, used, free, temp = [x.strip() for x in first.split(",")]
        return {
            "available": True,
            "gpu_name": name,
            "total_mb": int(tot),
            "used_mb": int(used),
            "free_mb": int(free),
            "temp_c": int(temp),
        }
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def unload_lemonade_models(*, base_url: str = "http://127.0.0.1:13305", timeout_sec: float = 12.0) -> dict[str, Any]:
    """Unload active LLM/Image/Whisper weights inside external Lemonade safely."""
    res = get_orchestrator().unload_lemonade_safely(base_url=base_url, timeout_sec=timeout_sec)
    time.sleep(0.6)
    return {**res, "vram_after": query_gpu_vram_mb()}


def unload_all_gpu_consumers(
    *,
    include_lemonade: bool = True,
    include_tts: bool = True,
    keep_tts_engine: str | None = None,
) -> dict[str, Any]:
    """Unload all active heavy AI consumers and empirically verify RAM/VRAM release."""
    proof = get_orchestrator().release_all_heavy_consumers(
        include_lemonade=include_lemonade,
        include_tts=include_tts,
        keep_tts_engine=keep_tts_engine,
    )
    return {
        "before": query_gpu_vram_mb(),
        "after": query_gpu_vram_mb(),
        "actions": proof.get("actions", {}),
        "orchestrator_proof": proof,
    }


def prepare_gpu_for_tts(target_engine: str, *, min_free_mb: int = 4200) -> dict[str, Any]:
    """Free VRAM before launching VoxCPM2."""
    before = query_gpu_vram_mb()
    free_now = before.get("free_mb") or 0
    if before.get("available") and free_now >= min_free_mb:
        unload_all_gpu_consumers(include_lemonade=False, include_tts=True, keep_tts_engine=target_engine)
        return {"ready": True, "already_had_room": True, "before": before, "after": query_gpu_vram_mb()}
    unload_all_gpu_consumers(include_lemonade=True, include_tts=True, keep_tts_engine=target_engine)
    after = query_gpu_vram_mb()
    return {
        "ready": not after.get("available") or (after.get("free_mb") or 0) >= min_free_mb,
        "already_had_room": False,
        "before": before,
        "after": after,
    }


def prepare_gpu_for_llm(*, min_free_mb: int = 3800) -> dict[str, Any]:
    """Unload TTS / Wan 2.2 before calling Lemonade Gemma-4."""
    before = query_gpu_vram_mb()
    free_now = before.get("free_mb") or 0
    if before.get("available") and free_now >= min_free_mb:
        return {"ready": True, "before": before, "after": before}
    unload_all_gpu_consumers(include_lemonade=False, include_tts=True, keep_tts_engine=None)
    after = query_gpu_vram_mb()
    return {
        "ready": not after.get("available") or (after.get("free_mb") or 0) >= min_free_mb,
        "before": before,
        "after": after,
    }
