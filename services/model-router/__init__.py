"""Local-only Model Router package (`services/model-router`)."""

from __future__ import annotations

from .gpu_manager import GPUBusyError, GPUManager, GPUResourceError, HandoffResult
from .lemonade_client import (
    ChatCompletionResult,
    LemonadeClient,
    LemonadeError,
    LemonadeHealthResult,
    LemonadeModelInfo,
    LocalOnlyViolationError,
    UnloadResult,
    VisionProbeResult,
    assert_local_loopback_url,
)
from .router import ModelRouteDecision, ModelRouter

__all__ = [
    "ChatCompletionResult",
    "GPUBusyError",
    "GPUManager",
    "GPUResourceError",
    "HandoffResult",
    "LemonadeClient",
    "LemonadeError",
    "LemonadeHealthResult",
    "LemonadeModelInfo",
    "LocalOnlyViolationError",
    "ModelRouteDecision",
    "ModelRouter",
    "UnloadResult",
    "VisionProbeResult",
    "assert_local_loopback_url",
]
