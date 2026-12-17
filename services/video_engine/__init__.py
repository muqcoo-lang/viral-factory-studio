"""Next-Generation Wan 2.2 Video Engine package (Viral Video Factory v6.0)."""

from services.video_engine.profiles import PERFORMANCE_PROFILES, resolve_performance_profile
from services.video_engine.studios import (
    STUDIO_DEFINITIONS,
    build_studio_prompt,
    get_studio_catalog,
)

__all__ = [
    "PERFORMANCE_PROFILES",
    "STUDIO_DEFINITIONS",
    "build_studio_prompt",
    "get_studio_catalog",
    "resolve_performance_profile",
]
