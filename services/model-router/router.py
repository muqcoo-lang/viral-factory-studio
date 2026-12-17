"""Local-only Model Router uniting LemonadeClient, GPUManager, and DB ModelRegistry.

Routes each of the 18 agent roles to an appropriate local Lemonade model, verifies vision
capabilities honestly for `visual_qc`, and synchronizes live discovery state with PostgreSQL.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from vf_core.config import Settings, get_settings
from vf_core.models import AgentDefinition, ModelRegistry, ServiceHealth

from .gpu_manager import GPUManager
from .lemonade_client import (
    ChatCompletionResult,
    LemonadeClient,
    LemonadeError,
    LemonadeModelInfo,
    LocalOnlyViolationError,
    VisionProbeResult,
)


@dataclass
class ModelRouteDecision:
    role: str
    available: bool
    status: str  # OK | BLOCKED_VLM_UNAVAILABLE | MODEL_UNAVAILABLE
    model_id: str | None
    requires_vision: bool
    temperature: float
    max_tokens: int
    timeout_sec: int
    local_only: bool = True
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ModelRouter:
    """Strictly local model selection, registry synchronization, and inference router."""

    def __init__(
        self,
        *,
        lemonade_client: LemonadeClient | None = None,
        gpu_manager: GPUManager | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        if self._settings.allow_cloud_fallback:
            raise LocalOnlyViolationError("Cloud fallback is strictly disabled in ModelRouter.")
        self.lemonade = lemonade_client or LemonadeClient(settings=self._settings)
        self.gpu = gpu_manager or GPUManager(lemonade_client=self.lemonade, settings=self._settings)

    def resolve_route(
        self,
        role: str,
        *,
        db: Session | None = None,
        requires_vision: bool | None = None,
        override_model_id: str | None = None,
        probe_live_models: bool = True,
    ) -> ModelRouteDecision:
        """Select the exact local model for an agent role without ever falling back to cloud APIs."""
        agent_def = db.get(AgentDefinition, role) if db is not None else None
        needs_vlm = (
            requires_vision
            if requires_vision is not None
            else (bool(agent_def.requires_vision) if agent_def is not None else role == "visual_qc")
        )
        temperature = float(agent_def.temperature) if agent_def is not None else 0.25
        max_tokens = int(agent_def.max_tokens) if agent_def is not None else 2048
        timeout_sec = int(agent_def.timeout_sec) if agent_def is not None else 120

        if needs_vlm:
            return self._resolve_vision_route(
                role=role,
                override_model_id=override_model_id,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_sec=timeout_sec,
                probe_live_models=probe_live_models,
            )

        selected_model = (
            override_model_id
            or (agent_def.default_model_id if agent_def is not None else None)
            or self._settings.lemonade_default_model
        )
        if db is not None:
            reg = db.get(ModelRegistry, selected_model)
            if reg is not None and not reg.local_only:
                raise LocalOnlyViolationError(
                    f"Model {selected_model!r} is marked non-local; cloud routing is forbidden."
                )

        if probe_live_models:
            try:
                downloaded = {m.id: m for m in self.lemonade.list_models(show_all=False) if m.downloaded}
                if downloaded and selected_model not in downloaded:
                    # Pick any downloaded non-vision chat model if configured default differs
                    text_candidates = [m.id for m in downloaded.values() if not m.supports_vision]
                    if text_candidates:
                        selected_model = text_candidates[0]
                    else:
                        return ModelRouteDecision(
                            role=role,
                            available=False,
                            status="MODEL_UNAVAILABLE",
                            model_id=selected_model,
                            requires_vision=False,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            timeout_sec=timeout_sec,
                            reason=f"Configured local model {selected_model!r} is not downloaded in Lemonade.",
                        )
            except LemonadeError:
                # Server might be down; caller handles connection error cleanly on invoke
                pass

        return ModelRouteDecision(
            role=role,
            available=True,
            status="OK",
            model_id=selected_model,
            requires_vision=False,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_sec=timeout_sec,
            reason="Routed to local Lemonade text model.",
        )

    def _resolve_vision_route(
        self,
        *,
        role: str,
        override_model_id: str | None,
        temperature: float,
        max_tokens: int,
        timeout_sec: int,
        probe_live_models: bool,
    ) -> ModelRouteDecision:
        vlm_models: list[LemonadeModelInfo] = (
            self.lemonade.get_downloaded_vision_models() if probe_live_models else []
        )
        if override_model_id:
            matching = [m for m in vlm_models if m.id == override_model_id]
            if matching:
                return ModelRouteDecision(
                    role=role,
                    available=True,
                    status="OK",
                    model_id=matching[0].id,
                    requires_vision=True,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout_sec=timeout_sec,
                    reason="Routed to downloaded local Lemonade VLM.",
                )
            return ModelRouteDecision(
                role=role,
                available=False,
                status="BLOCKED_VLM_UNAVAILABLE",
                model_id=override_model_id,
                requires_vision=True,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_sec=timeout_sec,
                reason=f"Requested local VLM {override_model_id!r} is not downloaded in Lemonade.",
            )

        preferred = self._settings.lemonade_vision_model
        if preferred:
            for m in vlm_models:
                if m.id == preferred:
                    return ModelRouteDecision(
                        role=role,
                        available=True,
                        status="OK",
                        model_id=m.id,
                        requires_vision=True,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        timeout_sec=timeout_sec,
                        reason="Routed to configured downloaded local Lemonade VLM.",
                    )

        if vlm_models:
            return ModelRouteDecision(
                role=role,
                available=True,
                status="OK",
                model_id=vlm_models[0].id,
                requires_vision=True,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_sec=timeout_sec,
                reason="Routed to discovered downloaded local Lemonade VLM.",
            )

        return ModelRouteDecision(
            role=role,
            available=False,
            status="BLOCKED_VLM_UNAVAILABLE",
            model_id=None,
            requires_vision=True,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_sec=timeout_sec,
            reason=(
                "No downloaded local VLM available in Lemonade Server. "
                "Visual QC cannot auto-pass; production must route to NEEDS_REVIEW."
            ),
        )

    def complete_for_role(
        self,
        *,
        role: str,
        messages: list[dict[str, Any]],
        db: Session | None = None,
        override_model_id: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout_sec: float | None = None,
        images_b64: list[tuple[str, str]] | None = None,
        response_format: dict[str, Any] | None = None,
        probe_live_models: bool = False,
    ) -> tuple[ModelRouteDecision, ChatCompletionResult]:
        """Resolve route and run local Lemonade chat completion for an agent role."""
        route = self.resolve_route(
            role,
            db=db,
            requires_vision=bool(images_b64) or role == "visual_qc",
            override_model_id=override_model_id,
            probe_live_models=probe_live_models or bool(images_b64) or role == "visual_qc",
        )
        if not route.available or not route.model_id:
            raise LemonadeError(f"Model unavailable for role {role!r}: {route.status} ({route.reason})")

        res = self.lemonade.chat_completion(
            model=route.model_id,
            messages=messages,
            temperature=temperature if temperature is not None else route.temperature,
            max_tokens=max_tokens if max_tokens is not None else route.max_tokens,
            timeout_sec=timeout_sec if timeout_sec is not None else float(route.timeout_sec),
            images_b64=images_b64,
            response_format=response_format,
        )
        return route, res

    def probe_vision(self, model_id: str | None = None) -> VisionProbeResult:
        return self.lemonade.test_vision_capability(model_id=model_id)

    def sync_model_registry(self, db: Session) -> dict[str, Any]:
        """Sync live Lemonade health & downloaded models into `model_registry` and `service_health`."""
        now = datetime.now(UTC)
        health = self.lemonade.health()
        sh = db.get(ServiceHealth, "lemonade")
        if sh is None:
            sh = ServiceHealth(
                service_name="lemonade",
                status="healthy" if health.healthy else "down",
                endpoint=health.endpoint,
                version=health.version,
                latency_ms=health.latency_ms,
                detail_json=health.to_dict(),
                checked_at=now,
            )
            db.add(sh)
        else:
            sh.status = "healthy" if health.healthy else "down"
            sh.endpoint = health.endpoint
            sh.version = health.version
            sh.latency_ms = health.latency_ms
            sh.detail_json = health.to_dict()
            sh.checked_at = now

        synced = 0
        vlm_downloaded = False
        if health.healthy:
            try:
                models = self.lemonade.list_models(show_all=False)
                for m in models:
                    if m.downloaded and m.supports_vision:
                        vlm_downloaded = True
                    row = db.get(ModelRegistry, m.id)
                    if row is None:
                        db.add(
                            ModelRegistry(
                                id=m.id,
                                provider="lemonade",
                                recipe=m.recipe,
                                checkpoint=m.checkpoint,
                                size_gb=m.size_gb,
                                supports_json=m.supports_json,
                                supports_vision=m.supports_vision,
                                local_only=True,
                                downloaded=m.downloaded,
                                last_test_status="discovered",
                                metadata_json={"labels": m.labels, "loaded": m.loaded},
                            )
                        )
                    else:
                        row.recipe = m.recipe
                        row.checkpoint = m.checkpoint or row.checkpoint
                        if m.size_gb is not None:
                            row.size_gb = m.size_gb
                        row.supports_vision = m.supports_vision
                        row.downloaded = m.downloaded
                        row.metadata_json = {**(row.metadata_json or {}), "labels": m.labels, "loaded": m.loaded}
                    synced += 1
            except LemonadeError:
                pass

        db.flush()
        return {
            "healthy": health.healthy,
            "synced_models": synced,
            "vlm_downloaded": vlm_downloaded,
            "health": health.to_dict(),
        }
