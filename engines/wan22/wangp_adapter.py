"""Optional WanGP adapter for Wan 2.2 (mutually exclusive with ComfyUI via Orchestrator)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from services.models.model_manager import get_storage_root


def probe_wangp_installation() -> dict[str, Any]:
    """Detect whether DeepBeepMeep/Wan2GP exists locally; never fabricate availability."""
    candidates = [
        get_storage_root() / "Wan2GP",
        Path("E:\\AI_Models\\Wan2GP"),
        Path("C:\\AI_Models\\Wan2GP"),
    ]
    for p in candidates:
        entry = p / "wgp.py"
        if entry.is_file():
            return {"installed": True, "path": str(p), "entrypoint": str(entry), "engine": "wangp"}
    return {
        "installed": False,
        "path": None,
        "engine": "wangp",
        "note_tr": "WanGP isteğe bağlı alternatif olarak desteklenir; varsayılan ve doğrulanan motor ComfyUI (127.0.0.1:8189) + GGUF Q5_K_M'dir.",
    }


class WanGPAdapter:
    """Adapter interface mirroring ComfyWan22Engine when WanGP is explicitly installed & selected."""

    def __init__(self) -> None:
        self.probe = probe_wangp_installation()

    def is_available(self) -> bool:
        return bool(self.probe.get("installed"))

    def status(self) -> dict[str, Any]:
        return {**self.probe, "mutually_exclusive_with": "comfyui_wan22_8189"}
