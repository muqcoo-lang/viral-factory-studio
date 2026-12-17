"""Wan 2.2 Video Generation Engine package (ComfyUI + optional WanGP)."""

from engines.wan22.comfy_wan22 import (
    ComfyWan22Engine,
    get_wan22_engine,
)
from engines.wan22.wangp_adapter import WanGPAdapter, probe_wangp_installation

__all__ = [
    "ComfyWan22Engine",
    "WanGPAdapter",
    "get_wan22_engine",
    "probe_wangp_installation",
]
