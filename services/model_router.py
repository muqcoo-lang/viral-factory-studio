"""Python-importable shim package bridging `services.model_router` -> `services/model-router/`.

Setting `__path__` allows both:
- `from services.model_router import LemonadeClient, GPUManager, ModelRouter`
- `from services.model_router.lemonade_client import LemonadeClient`
- `from services.model_router.gpu_manager import GPUManager`
- `from services.model_router.router import ModelRouter`
without duplicating source files outside `services/model-router/`.
"""

from __future__ import annotations

from pathlib import Path

_REAL_DIR = Path(__file__).resolve().parent / "model-router"
__path__ = [str(_REAL_DIR)]
__package__ = __name__
if __spec__ is not None:
    __spec__.submodule_search_locations = __path__

from .gpu_manager import GPUBusyError, GPUManager, GPUResourceError, HandoffResult  # noqa: E402
from .lemonade_client import (  # noqa: E402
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
from .router import ModelRouteDecision, ModelRouter  # noqa: E402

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
