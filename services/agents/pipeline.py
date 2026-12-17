"""End-to-End Multi-Agent Creative, Scene DSL, and Independent QC Orchestrator.

Coordinates the 18 studio roles cleanly across phases while respecting RTX 3060 Ti (8 GB VRAM)
handoff boundaries:
- Phase A (Planning & Scene DSL): Trend Radar -> trend_analyst -> strategy_planner ->
  creative_director -> script_writer -> research_fact_check -> storyboard_artist ->
  technical_director (validated Scene DSL) -> motion_3d_designer -> cinematographer ->
  sound_designer -> editor.
- Phase B (GPU Handoff): Unloads local Lemonade LLM via `GPUManager` so Blender/NVENC
  receives clean VRAM headroom.
- Phase C (Independent QC & Gate): Runs `IndependentQCEngine.run_full_qc` + Section 7.3 Gate
  and routes targeted revisions (`<= max_revisions`) or prepares `publisher_planner` drafts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from services.model_router import GPUManager, ModelRouter
from vf_core.config import Settings, get_settings
from vf_core.models import ChannelProfile, Production, ProductionRevision

from .qc_engine import FullQCResult, IndependentQCEngine
from .revision_router import GateThresholds, create_targeted_revision_record
from .runner import AgentRunner, AgentRunResult
from .trend_radar import TrendRadarService


@dataclass
class PlanningBundle:
    trend_mode: str
    signals: list[dict[str, Any]]
    stage_outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    stage_telemetry: dict[str, dict[str, Any]] = field(default_factory=dict)
    scene_dsl: dict[str, Any] = field(default_factory=dict)
    asset_ids: list[str] = field(default_factory=list)
    vram_unloaded_after_planning: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AgentProductionPipeline:
    """High-level orchestration layer bridging the 18 agents, Trend Radar, GPU handoff, and QC."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        model_router: ModelRouter | None = None,
        gpu_manager: GPUManager | None = None,
        agent_runner: AgentRunner | None = None,
        trend_radar: TrendRadarService | None = None,
        qc_engine: IndependentQCEngine | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self.router = model_router or ModelRouter(settings=self._settings)
        self.gpu = gpu_manager or self.router.gpu
        self.runner = agent_runner or AgentRunner(router=self.router, settings=self._settings)
        self.trend_radar = trend_radar or TrendRadarService()
        self.qc_engine = qc_engine or IndependentQCEngine(
            settings=self._settings,
            model_router=self.router,
            agent_runner=self.runner,
        )

    def _record_step(
        self,
        bundle: PlanningBundle,
        res: AgentRunResult,
    ) -> dict[str, Any]:
        bundle.stage_outputs[res.role] = res.output
        bundle.stage_telemetry[res.role] = {
            "prompt_version": res.prompt_version,
            "prompt_sha256": res.prompt_sha256,
            "model_id": res.model_id,
            "attempts": res.attempts,
            "latency_ms": res.latency_ms,
            "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens,
            "total_tokens": res.total_tokens,
            "api_cost_usd": res.api_cost_usd,
            "input_artifact_sha256": res.input_artifact_sha256,
            "injection_flags": res.injection_flags,
            "offline_fallback_used": res.offline_fallback_used,
        }
        return res.output

    def run_planning_pipeline(
        self,
        *,
        brief_text: str,
        channel: ChannelProfile | None = None,
        feed_urls: list[str] | None = None,
        render_profile: str = "balanced",
        seed: int = 42,
        target_duration_sec: int | None = None,
        unload_llm_when_done: bool = True,
        offline_fallback: bool = False,
        db: Session | None = None,
        production: Production | None = None,
    ) -> PlanningBundle:
        """Execute Planning & Scene DSL stages and cleanly unload Lemonade VRAM for rendering."""
        duration = target_duration_sec or (
            int((channel.duration_min_sec + channel.duration_max_sec) / 2) if channel else 18
        )
        brand = channel.brand_name if channel else "Kinetic Atelier Shorts"
        language = channel.locale if channel else "en-US"
        blocked_topics = list(channel.blocked_topics) if channel else []
        palette = dict(channel.brand_palette) if channel else {}

        # 1. Trend collection (or automatic evergreen fallback)
        if feed_urls:
            radar_res = self.trend_radar.collect_rss_feeds(
                feed_urls,
                db=db,
                channel=channel,
                fallback_to_evergreen=True,
                language=language.split("-")[0],
            )
            signals = radar_res.signals
            trend_mode = radar_res.mode
        else:
            signals = self.trend_radar.generate_evergreen_fallback(
                channel=channel,
                count=3,
                db=db,
                language=language.split("-")[0],
            )
            trend_mode = "evergreen_fallback"

        bundle = PlanningBundle(trend_mode=trend_mode, signals=signals)

        # 2. Trend Analyst (signals wrapped in untrusted_fields!)
        trend_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "trend_analyst",
                {"mode_hint": trend_mode, "channel_brand": brand, "signals": signals},
                untrusted_fields={"external_signals": signals, "user_brief": brief_text},
                db=db,
                offline_fallback=offline_fallback,
            ),
        )

        # 3. Strategy Planner
        strategy_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "strategy_planner",
                {
                    "channel_brand": brand,
                    "blocked_topics": blocked_topics,
                    "target_duration_sec": duration,
                    "trend_clusters": trend_out.get("clusters", []),
                },
                untrusted_fields={"user_brief": brief_text},
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        rec_cand = next(
            (
                c
                for c in strategy_out["candidate_topics"]
                if c["candidate_id"] == strategy_out["recommended_candidate_id"]
            ),
            strategy_out["candidate_topics"][0],
        )

        # 4. Creative Director (3 original ideas -> select 1)
        creative_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "creative_director",
                {
                    "title": rec_cand["title"],
                    "template_name": rec_cand["template_name"],
                    "target_duration_sec": rec_cand["target_duration_sec"],
                    "candidate": rec_cand,
                    "brand_palette": palette,
                },
                untrusted_fields={"user_brief": brief_text},
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        selected_idea = next(
            (i for i in creative_out["ideas"] if i["idea_id"] == creative_out["selected_idea_id"]),
            creative_out["ideas"][0],
        )

        # 5. Script Writer & Fact Check
        script_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "script_writer",
                {
                    "title": selected_idea["title"],
                    "language": language,
                    "non_verbal": (channel.voice_id is None) if channel else True,
                    "target_duration_sec": creative_out["target_duration_sec"],
                    "selected_idea": selected_idea,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        fact_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "research_fact_check",
                {
                    "title": script_out["title"],
                    "factual_claims": script_out.get("factual_claims", []),
                    "blocked_topics": blocked_topics,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )

        # 6. Storyboard Artist
        storyboard_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "storyboard_artist",
                {
                    "title": script_out["title"],
                    "template_name": selected_idea["template_name"],
                    "target_duration_sec": creative_out["target_duration_sec"],
                    "script": script_out,
                    "fact_check": fact_out,
                    "brand_palette": palette,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )

        # 7. Technical Director -> strict Scene DSL (no arbitrary Python!)
        td_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "technical_director",
                {
                    "title": script_out["title"],
                    "template_name": selected_idea["template_name"],
                    "target_duration_sec": creative_out["target_duration_sec"],
                    "render_profile": render_profile,
                    "seed": seed,
                    "storyboard": storyboard_out,
                    "gpu_max_vram_mb": self._settings.gpu_max_vram_mb,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        bundle.scene_dsl = dict(td_out["scene_dsl"])

        # 8. Motion/3D Designer, Cinematographer, Sound Designer, Editor
        motion_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "motion_3d_designer",
                {
                    "template_name": selected_idea["template_name"],
                    "target_duration_sec": creative_out["target_duration_sec"],
                    "scene_dsl": bundle.scene_dsl,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        self._record_step(
            bundle,
            self.runner.run_agent(
                "cinematographer",
                {
                    "storyboard": storyboard_out,
                    "scene_dsl": bundle.scene_dsl,
                    "brand_palette": palette,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        sound_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "sound_designer",
                {
                    "target_duration_sec": creative_out["target_duration_sec"],
                    "voice_id": channel.voice_id if channel else None,
                    "music_policy": channel.music_policy if channel else "procedural_royalty_free",
                    "storyboard": storyboard_out,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )
        editor_out = self._record_step(
            bundle,
            self.runner.run_agent(
                "editor",
                {
                    "target_duration_sec": creative_out["target_duration_sec"],
                    "script": script_out,
                    "storyboard": storyboard_out,
                    "sound": sound_out,
                },
                db=db,
                offline_fallback=offline_fallback,
            ),
        )

        # Collect unique asset IDs across all planning artifacts for Rights QC
        all_assets: list[str] = []
        for src_list in (
            bundle.scene_dsl.get("asset_ids", []),
            td_out.get("required_asset_ids", []),
            motion_out.get("asset_ids", []),
            sound_out.get("asset_ids", []),
            editor_out.get("asset_ids", []),
        ):
            for aid in src_list:
                if aid not in all_assets:
                    all_assets.append(aid)
        bundle.asset_ids = all_assets

        # Persist initial ProductionRevision snapshot when DB production is given
        if db is not None and production is not None:
            rev = ProductionRevision(
                production_id=production.id,
                revision_number=production.current_revision,
                target_stage="full",
                reason="Initial multi-agent planning & Scene DSL generation",
                script_json=script_out,
                storyboard_json=storyboard_out,
                scene_dsl_json=bundle.scene_dsl,
            )
            db.add(rev)
            db.flush()

        # Release VRAM from Lemonade cleanly before Blender / FFmpeg NVENC starts
        if unload_llm_when_done and not offline_fallback:
            unload_res = self.gpu.unload_llm_for_vram()
            bundle.vram_unloaded_after_planning = unload_res.unloaded

        return bundle

    def run_qc_and_revision_gate(
        self,
        *,
        video_path: Path | str,
        planning_bundle: PlanningBundle | None = None,
        asset_ids: list[str] | None = None,
        channel: ChannelProfile | None = None,
        production: Production | None = None,
        artifact_id: str | None = None,
        previous_failure_signatures: list[str] | None = None,
        thresholds: GateThresholds | None = None,
        probe_live_vlm: bool = True,
        auto_create_revision_row: bool = True,
        db: Session | None = None,
    ) -> tuple[FullQCResult, ProductionRevision | None]:
        """Run independent QC on rendered MP4 and optionally create a targeted revision record."""
        resolved_assets = list(asset_ids or (planning_bundle.asset_ids if planning_bundle else []))
        script_data = planning_bundle.stage_outputs.get("script_writer") if planning_bundle else None
        creative_data = planning_bundle.stage_outputs.get("creative_director") if planning_bundle else None
        fact_data = planning_bundle.stage_outputs.get("research_fact_check") if planning_bundle else None
        editor_data = planning_bundle.stage_outputs.get("editor") if planning_bundle else None

        texts: list[str] = []
        if production:
            texts.extend([production.title, production.brief_text])
        if script_data:
            texts.append(str(script_data.get("title", "")))
            for seg in script_data.get("segments", []):
                if seg.get("narration_text"):
                    texts.append(str(seg["narration_text"]))
                if seg.get("on_screen_text"):
                    texts.append(str(seg["on_screen_text"]))

        subtitles_meta = (
            editor_data.get("subtitles", {}).get("entries", [])
            if isinstance(editor_data, dict)
            else None
        )

        qc_res = self.qc_engine.run_full_qc(
            video_path,
            asset_ids=resolved_assets,
            content_texts=texts,
            channel=channel,
            factual_check_status=str((fact_data or {}).get("overall_status", "clear")),
            script_data=script_data,
            creative_data=creative_data,
            trend_mode=planning_bundle.trend_mode if planning_bundle else "evergreen_fallback",
            subtitles_metadata=subtitles_meta,
            probe_live_vlm=probe_live_vlm,
            revision_number=production.current_revision if production else 1,
            max_revisions=production.max_revisions if production else 3,
            previous_failure_signatures=previous_failure_signatures,
            thresholds=thresholds,
            db=db,
            production_id=production.id if production else None,
            artifact_id=artifact_id,
        )

        new_rev: ProductionRevision | None = None
        if (
            auto_create_revision_row
            and db is not None
            and production is not None
            and qc_res.gate.gate_decision == "TARGETED_REVISION"
            and qc_res.gate.allow_auto_revision
        ):
            new_rev = create_targeted_revision_record(
                db,
                production,
                qc_res.gate,
                previous_master_sha256=qc_res.artifact_sha256,
                script_json=script_data,
                storyboard_json=(
                    planning_bundle.stage_outputs.get("storyboard_artist") if planning_bundle else None
                ),
                scene_dsl_json=planning_bundle.scene_dsl if planning_bundle else None,
            )

        return qc_res, new_rev
