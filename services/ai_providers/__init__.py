"""Viral Video Factory v7.0 — Universal Multi-Provider AI Router & Hardware Setup Engine."""

from services.ai_providers.hardware_advisor import analyze_pc_and_recommend_v7
from services.ai_providers.router_v7 import (
    CostGuardError,
    ProviderConfigError,
    SilentCloudFallbackBlockedError,
    director_chat,
    get_router_config,
    save_provider_key,
    select_slot_provider,
    test_provider_connection,
    update_cost_guard,
)

__all__ = [
    "CostGuardError",
    "ProviderConfigError",
    "SilentCloudFallbackBlockedError",
    "analyze_pc_and_recommend_v7",
    "director_chat",
    "get_router_config",
    "save_provider_key",
    "select_slot_provider",
    "test_provider_connection",
    "update_cost_guard",
]
