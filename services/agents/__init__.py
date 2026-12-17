"""Viral Factory AI Studio — Multi-Agent Runner, Trend Radar, Independent QC & Pipeline."""

from __future__ import annotations

from .pipeline import AgentProductionPipeline, PlanningBundle
from .qc_engine import (
    FullQCResult,
    IndependentQCEngine,
    SampledFrameEvidence,
    TechnicalQCResult,
    compute_dhash_hex,
    dhash_hamming_distance,
)
from .revision_router import (
    VALID_FIX_STAGES,
    GateEvaluationResult,
    GateThresholds,
    compute_failure_signature,
    create_targeted_revision_record,
    evaluate_quality_gate,
    select_target_fix_stage,
)
from .rights_checker import AssetLicenseSnapshot, RightsPolicyChecker, RightsPolicyResult
from .runner import (
    VALID_AGENT_ROLES,
    AgentRunner,
    AgentRunResult,
    AgentValidationError,
    SchemaRegistry,
    build_deterministic_fallback,
    extract_json_object,
)
from .trend_radar import SourceCollectStatus, TrendRadarResult, TrendRadarService, compute_signal_fingerprint
from .viral_scorer import (
    CRITERION_TO_FIX_STAGE,
    HEURISTIC_DISCLAIMER,
    VIRAL_CRITERIA_WEIGHTS,
    ViralScoreResult,
    compute_viral_heuristic_score,
    derive_criteria_from_qc_evidence,
)

__all__ = [
    "CRITERION_TO_FIX_STAGE",
    "HEURISTIC_DISCLAIMER",
    "VALID_AGENT_ROLES",
    "VALID_FIX_STAGES",
    "VIRAL_CRITERIA_WEIGHTS",
    "AgentProductionPipeline",
    "AgentRunResult",
    "AgentRunner",
    "AgentValidationError",
    "AssetLicenseSnapshot",
    "FullQCResult",
    "GateEvaluationResult",
    "GateThresholds",
    "IndependentQCEngine",
    "PlanningBundle",
    "RightsPolicyChecker",
    "RightsPolicyResult",
    "SampledFrameEvidence",
    "SchemaRegistry",
    "SourceCollectStatus",
    "TechnicalQCResult",
    "TrendRadarResult",
    "TrendRadarService",
    "ViralScoreResult",
    "build_deterministic_fallback",
    "compute_dhash_hex",
    "compute_failure_signature",
    "compute_signal_fingerprint",
    "compute_viral_heuristic_score",
    "create_targeted_revision_record",
    "derive_criteria_from_qc_evidence",
    "dhash_hamming_distance",
    "evaluate_quality_gate",
    "extract_json_object",
    "select_target_fix_stage",
]
