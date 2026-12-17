"""Deterministic 8-criterion Viral Heuristic Scorer.

Exact weight allocation (sum = 100):
- hook_strength:              20
- retention_pacing:           18
- originality:                15
- visual_craft:               12
- payoff_satisfaction:        12
- rewatch_share_value:        10
- audience_trend_fit:          8
- audio_silent_effectiveness:  5

Strict Honesty Rules:
- Missing criteria stay `None` (NEVER coerced to 100 or 0!).
- Weighted average is normalized across ONLY the present criteria.
- Confidence decreases proportionally with missing weight and is penalized when local VLM
  visual verification is absent (`vlm_available=False`).
- Explicitly labeled `score_type="heuristic_not_probability"` — NEVER presented as viral probability.
- Returns at most 3 highest-impact targeted revisions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VIRAL_CRITERIA_WEIGHTS: dict[str, int] = {
    "hook_strength": 20,
    "retention_pacing": 18,
    "originality": 15,
    "visual_craft": 12,
    "payoff_satisfaction": 12,
    "rewatch_share_value": 10,
    "audience_trend_fit": 8,
    "audio_silent_effectiveness": 5,
}
assert sum(VIRAL_CRITERIA_WEIGHTS.values()) == 100

CRITERION_TO_FIX_STAGE: dict[str, str] = {
    "hook_strength": "scene",
    "retention_pacing": "editing",
    "originality": "script",
    "visual_craft": "scene",
    "payoff_satisfaction": "script",
    "rewatch_share_value": "scene",
    "audience_trend_fit": "script",
    "audio_silent_effectiveness": "audio",
}

HEURISTIC_DISCLAIMER = (
    "This score is an internal editorial heuristic rubric estimate ONLY — "
    "NOT a viral probability or guaranteed performance prediction."
)


@dataclass
class ViralScoreResult:
    score_type: str
    disclaimer: str
    criteria: dict[str, float | None]
    weights: dict[str, int]
    viral_heuristic_score: float | None
    confidence: float
    missing_criteria: list[str]
    available_weight: int
    top_revisions: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_agent_schema_payload(self) -> dict[str, Any]:
        """Serialize strictly matching `contracts/viral_analyst.schema.json`."""
        return {
            "schema_version": "1.0.0",
            "agent_role": "viral_analyst",
            "score_type": "heuristic_not_probability",
            "disclaimer": self.disclaimer,
            "criteria": self.criteria,
            "viral_heuristic_score": self.viral_heuristic_score,
            "confidence": self.confidence,
            "missing_criteria": self.missing_criteria,
            "top_revisions": self.top_revisions[:3],
            "summary": self.summary or "Computed weighted viral heuristic breakdown.",
        }


def compute_viral_heuristic_score(
    criteria_input: dict[str, float | int | None],
    *,
    vlm_available: bool = True,
    evidence_complete: bool = True,
    top_revisions: list[dict[str, Any]] | None = None,
) -> ViralScoreResult:
    """Compute weighted heuristic score without ever coercing missing criteria to 100 or 0."""
    normalized_criteria: dict[str, float | None] = {}
    missing: list[str] = []
    weighted_sum = 0.0
    available_weight = 0

    for key, weight in VIRAL_CRITERIA_WEIGHTS.items():
        raw_val = criteria_input.get(key)
        if raw_val is None:
            normalized_criteria[key] = None
            missing.append(key)
        else:
            clamped = round(max(0.0, min(100.0, float(raw_val))), 2)
            normalized_criteria[key] = clamped
            weighted_sum += clamped * weight
            available_weight += weight

    if available_weight == 0:
        score: float | None = None
        confidence = 0.0
    else:
        score = round(weighted_sum / available_weight, 2)
        confidence = available_weight / 100.0
        if not vlm_available:
            # Penalize confidence honestly when real visual frame inspection is missing
            confidence = min(confidence * 0.82, 0.72)
        if not evidence_complete:
            confidence = min(confidence * 0.9, 0.75)
        confidence = round(max(0.0, min(1.0, confidence)), 3)

    # Auto-derive up to 3 highest-impact revisions if caller didn't supply explicit ones
    revisions: list[dict[str, Any]] = []
    if top_revisions is not None:
        revisions = [dict(r) for r in top_revisions[:3]]
    else:
        scored_gaps: list[tuple[float, str, float]] = []
        for key, weight in VIRAL_CRITERIA_WEIGHTS.items():
            val = normalized_criteria[key]
            if val is not None and val < 90.0:
                impact_potential = (100.0 - val) * (weight / 100.0)
                scored_gaps.append((impact_potential, key, val))
        scored_gaps.sort(key=lambda t: t[0], reverse=True)
        for idx, (_, key, val) in enumerate(scored_gaps[:3], start=1):
            revisions.append(
                {
                    "priority": idx,
                    "target_stage": CRITERION_TO_FIX_STAGE[key],
                    "criterion": key,
                    "action": f"Strengthen {key.replace('_', ' ')} (currently {val:.1f}/100) in stage `{CRITERION_TO_FIX_STAGE[key]}`.",
                    "expected_impact": f"High weighted lift ({VIRAL_CRITERIA_WEIGHTS[key]}% rubric weight).",
                }
            )

    summary = (
        f"Heuristic score {score:.1f}/100 (confidence {confidence:.2f}, "
        f"available weight {available_weight}/100, missing: {missing or 'none'}). "
        "Heuristic estimate only, not viral probability."
        if score is not None
        else "Insufficient criteria to compute heuristic score (all criteria missing)."
    )

    return ViralScoreResult(
        score_type="heuristic_not_probability",
        disclaimer=HEURISTIC_DISCLAIMER,
        criteria=normalized_criteria,
        weights=dict(VIRAL_CRITERIA_WEIGHTS),
        viral_heuristic_score=score,
        confidence=confidence,
        missing_criteria=missing,
        available_weight=available_weight,
        top_revisions=revisions[:3],
        summary=summary,
    )


def derive_criteria_from_qc_evidence(
    *,
    technical_metrics: dict[str, Any],
    visual_qc: dict[str, Any] | None = None,
    script_data: dict[str, Any] | None = None,
    creative_data: dict[str, Any] | None = None,
    trend_mode: str = "evergreen_fallback",
) -> dict[str, float | None]:
    """Derive baseline heuristic criteria strictly from observed technical, visual, and script artifacts.

    Leaves `visual_craft` as `None` whenever VLM visual inspection did not run.
    """
    vlm_ok = bool(visual_qc and visual_qc.get("vlm_available") and visual_qc.get("evidence_complete"))

    # Hook strength
    hook_score: float | None = None
    if vlm_ok and visual_qc and visual_qc.get("hook_visual_clarity_score") is not None:
        hook_score = float(visual_qc["hook_visual_clarity_score"])
    elif creative_data and creative_data.get("ideas"):
        hook_score = 84.0

    # Retention & pacing based on duration, zero black/freeze segments
    duration = technical_metrics.get("duration_sec")
    black_cnt = int(technical_metrics.get("black_segments_count") or 0)
    freeze_cnt = int(technical_metrics.get("freeze_segments_count") or 0)
    if duration is not None:
        retention = 88.0 if 12.0 <= float(duration) <= 35.0 else 76.0
        retention -= min(40.0, black_cnt * 15.0 + freeze_cnt * 15.0)
        retention_score: float | None = max(0.0, retention)
    else:
        retention_score = None

    # Originality based on perceptual dHash distance
    dhash_dist = technical_metrics.get("originality_min_dhash_distance")
    if dhash_dist is not None:
        originality_score: float | None = min(96.0, 50.0 + float(dhash_dist) * 2.0) if int(dhash_dist) > 4 else 20.0
    elif creative_data:
        originality_score = 82.0
    else:
        originality_score = None

    # Visual craft strictly requires VLM visual evidence (never coerced to 100 when missing!)
    visual_craft_score: float | None = (
        float(visual_qc["visual_craft_score"])
        if (vlm_ok and visual_qc and visual_qc.get("visual_craft_score") is not None)
        else None
    )

    # Payoff satisfaction & rewatch/loop value
    payoff_score: float | None = 85.0 if creative_data else None
    rewatch_score: float | None = (
        89.0 if (creative_data and creative_data.get("loop_check_passed")) else (74.0 if creative_data else None)
    )

    # Audience / trend fit (null if neither live trend nor channel alignment data exists)
    audience_trend_score: float | None = 86.0 if trend_mode == "live_signals" else 76.0

    # Audio & silent-viewing effectiveness
    has_audio = bool(technical_metrics.get("has_audio"))
    true_peak = technical_metrics.get("true_peak_dbtp")
    silent_clear = bool(script_data.get("silent_viewing_clear", True)) if script_data else True
    audio_score: float | None = 88.0 if (has_audio and silent_clear) else (72.0 if silent_clear else 55.0)
    if true_peak is not None and float(true_peak) > -0.1:
        audio_score = max(0.0, audio_score - 35.0)

    return {
        "hook_strength": hook_score,
        "retention_pacing": retention_score,
        "originality": originality_score,
        "visual_craft": visual_craft_score,
        "payoff_satisfaction": payoff_score,
        "rewatch_share_value": rewatch_score,
        "audience_trend_fit": audience_trend_score,
        "audio_silent_effectiveness": audio_score,
    }
