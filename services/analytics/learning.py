"""Cohort-based performance analysis, A/B experiment engine, and rollbackable strategy versions.

Core guarantees (MET-02):
- Strictly compares productions within matching ``(channel_id, platform, category, period)`` cohorts.
- Missing/unavailable/deleted metrics (``metric_value is None``) are tracked separately and NEVER
  averaged as ``0``.
- Enforces ``min_sample_size`` (default 10) before recommending strategy adoption; smaller cohorts are
  explicitly flagged as low-confidence hypotheses only.
- Strategy proposals may modify ONLY narrow creative parameters:
  ``hook_style``, ``duration_band``, ``camera_style``, ``pacing``, ``template_rotation``, ``post_slot``.
  Any attempt to modify security, approval, model, payment, publish-permission, or rights rules is
  strictly rejected with ``StrategyPolicyError``.
- Full ``rollback_strategy_version()`` cleanly restores any prior ``StrategyVersion`` with audit trail.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any

from scipy import stats as scipy_stats
from sqlalchemy import and_, desc, select
from sqlalchemy.orm import Session

from vf_core.models import (
    Approval,
    ChannelProfile,
    Experiment,
    MetricSnapshot,
    PlatformPost,
    Production,
    StrategyVersion,
    utcnow,
)
from vf_core.state_machine import record_audit

ALLOWED_CREATIVE_STRATEGY_KEYS: frozenset[str] = frozenset(
    {
        "hook_style",
        "duration_band",
        "camera_style",
        "pacing",
        "template_rotation",
        "post_slot",
    }
)

FORBIDDEN_DOMAIN_KEYWORDS: tuple[str, ...] = (
    "security",
    "secret",
    "token",
    "auth",
    "approval",
    "model",
    "llm",
    "vlm",
    "payment",
    "billing",
    "price",
    "publish",
    "kill_switch",
    "auto_publish",
    "rights",
    "license",
    "policy",
    "qc_threshold",
    "ssrf",
    "sandbox",
)

DEFAULT_MIN_SAMPLE_SIZE = 10


class StrategyPolicyError(ValueError):
    """Raised when a learning proposal or experiment attempts to touch forbidden parameters."""


def validate_creative_strategy_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """Enforce strict narrow-creative whitelist; reject any security/approval/model/publish/rights key."""
    if not isinstance(changes, dict) or not changes:
        raise StrategyPolicyError("Strategy parameter changes must be a non-empty dictionary")

    validated: dict[str, Any] = {}
    for raw_key, value in changes.items():
        key = str(raw_key).strip()
        lower_key = key.lower()
        for bad in FORBIDDEN_DOMAIN_KEYWORDS:
            if bad in lower_key:
                raise StrategyPolicyError(
                    f"Learning engine is strictly forbidden from modifying '{key}' "
                    f"(protected domain '{bad}'; only {sorted(ALLOWED_CREATIVE_STRATEGY_KEYS)} are allowed)"
                )
        if key not in ALLOWED_CREATIVE_STRATEGY_KEYS:
            raise StrategyPolicyError(
                f"Parameter '{key}' is outside allowed creative strategy parameters: "
                f"{sorted(ALLOWED_CREATIVE_STRATEGY_KEYS)}"
            )
        if key == "template_rotation":
            if not isinstance(value, list) or not value or not all(isinstance(x, str) and x.strip() for x in value):
                raise StrategyPolicyError("template_rotation must be a non-empty list of template names")
            validated[key] = [x.strip() for x in value]
        else:
            if not isinstance(value, str) or not value.strip():
                raise StrategyPolicyError(f"Creative parameter '{key}' must be a non-empty string")
            validated[key] = value.strip()
    return validated


@dataclass(slots=True)
class CohortBucketStat:
    dimension: str
    value: str
    sample_size: int
    missing_count: int
    mean: float | None
    median: float | None
    sufficient_sample: bool


@dataclass(slots=True)
class CohortAnalysisReport:
    channel_id: str
    platform: str
    category: str
    period: str
    target_metric: str
    sample_size: int
    missing_count: int
    min_sample_size: int
    sufficient_sample: bool
    confidence_level: str  # "statistically_actionable" | "low_confidence_hypothesis" | "no_data"
    mean: float | None
    median: float | None
    min_value: float | None
    max_value: float | None
    breakdowns: list[CohortBucketStat] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ExperimentEvaluation:
    experiment_id: str
    variable_name: str
    control_value: str
    variant_value: str
    control_n: int
    variant_n: int
    missing_excluded: int
    min_sample_size: int
    control_mean: float | None
    variant_mean: float | None
    relative_lift_pct: float | None
    p_value: float | None
    sufficient_sample: bool
    conclusion: str  # "variant_wins" | "control_wins" | "inconclusive" | "insufficient_sample_low_confidence"
    recommended_change: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)


def _extract_dimension(production: Production, dimension: str) -> str | None:
    snap = production.config_snapshot or {}
    if dimension in snap and snap[dimension] is not None:
        return str(snap[dimension])
    if dimension == "template_rotation":
        return production.template_name
    if dimension == "duration_band":
        dur = production.target_duration_sec
        if dur <= 18:
            return "15-18s"
        if dur <= 24:
            return "19-24s"
        if dur <= 35:
            return "25-35s"
        return "36s+"
    return None


def _latest_cohort_observations(
    db: Session,
    *,
    channel_id: str,
    platform: str,
    category: str,
    period: str,
    target_metric: str,
) -> list[tuple[Production, MetricSnapshot]]:
    """Load latest snapshot per production strictly matching (channel_id, platform, category, period)."""
    stmt = (
        select(Production, MetricSnapshot)
        .join(MetricSnapshot, MetricSnapshot.production_id == Production.id)
        .where(
            and_(
                Production.channel_id == channel_id,
                Production.category == category,
                Production.deleted_at.is_(None),
                MetricSnapshot.platform == platform.lower(),
                MetricSnapshot.period == period,
                MetricSnapshot.metric_name == target_metric,
            )
        )
        .order_by(desc(MetricSnapshot.collected_at))
    )
    rows = db.execute(stmt).all()
    seen_productions: set[str] = set()
    latest: list[tuple[Production, MetricSnapshot]] = []
    for prod, snap in rows:
        if prod.id in seen_productions:
            continue
        seen_productions.add(prod.id)
        latest.append((prod, snap))
    return latest


def analyze_cohort(
    db: Session,
    *,
    channel_id: str,
    platform: str,
    category: str,
    period: str = "72h",
    target_metric: str = "views",
    min_sample_size: int = DEFAULT_MIN_SAMPLE_SIZE,
) -> CohortAnalysisReport:
    """Compare performance strictly within one (channel, platform, category, period) cohort."""
    obs = _latest_cohort_observations(
        db,
        channel_id=channel_id,
        platform=platform,
        category=category,
        period=period,
        target_metric=target_metric,
    )

    valid_vals: list[float] = []
    missing_count = 0
    for _, snap in obs:
        if snap.availability_status == "available" and snap.metric_value is not None:
            valid_vals.append(float(snap.metric_value))
        else:
            missing_count += 1

    sample_size = len(valid_vals)
    sufficient = sample_size >= min_sample_size
    warnings: list[str] = []
    if sample_size == 0:
        confidence = "no_data"
        warnings.append("No available numeric metric observations in this cohort.")
    elif not sufficient:
        confidence = "low_confidence_hypothesis"
        warnings.append(
            f"Sample size n={sample_size} is below min_sample_size={min_sample_size}; "
            "treat findings strictly as low-confidence hypotheses."
        )
    else:
        confidence = "statistically_actionable"

    if missing_count > 0:
        warnings.append(
            f"{missing_count} observation(s) had NULL/unavailable/deleted metrics and were excluded "
            "(never coerced to 0)."
        )

    # Breakdown across allowed creative dimensions
    breakdowns: list[CohortBucketStat] = []
    for dim in sorted(ALLOWED_CREATIVE_STRATEGY_KEYS):
        grouped_vals: dict[str, list[float]] = {}
        grouped_missing: dict[str, int] = {}
        for prod, snap in obs:
            dim_val = _extract_dimension(prod, dim)
            if not dim_val:
                continue
            if snap.availability_status == "available" and snap.metric_value is not None:
                grouped_vals.setdefault(dim_val, []).append(float(snap.metric_value))
            else:
                grouped_missing[dim_val] = grouped_missing.get(dim_val, 0) + 1
        all_keys = sorted(set(grouped_vals.keys()) | set(grouped_missing.keys()))
        for val_key in all_keys:
            vals = grouped_vals.get(val_key, [])
            miss = grouped_missing.get(val_key, 0)
            breakdowns.append(
                CohortBucketStat(
                    dimension=dim,
                    value=val_key,
                    sample_size=len(vals),
                    missing_count=miss,
                    mean=round(statistics.fmean(vals), 3) if vals else None,
                    median=round(statistics.median(vals), 3) if vals else None,
                    sufficient_sample=len(vals) >= max(3, min_sample_size // 2),
                )
            )

    return CohortAnalysisReport(
        channel_id=channel_id,
        platform=platform.lower(),
        category=category,
        period=period,
        target_metric=target_metric,
        sample_size=sample_size,
        missing_count=missing_count,
        min_sample_size=min_sample_size,
        sufficient_sample=sufficient,
        confidence_level=confidence,
        mean=round(statistics.fmean(valid_vals), 3) if valid_vals else None,
        median=round(statistics.median(valid_vals), 3) if valid_vals else None,
        min_value=min(valid_vals) if valid_vals else None,
        max_value=max(valid_vals) if valid_vals else None,
        breakdowns=breakdowns,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# A/B Experiment Lifecycle
# ---------------------------------------------------------------------------


def create_experiment(
    db: Session,
    *,
    channel_id: str,
    name: str,
    hypothesis: str,
    variable_name: str,
    control_value: str,
    variant_value: str,
    target_metric: str = "views",
    min_sample_size: int = DEFAULT_MIN_SAMPLE_SIZE,
    actor: str = "learning_analyst",
) -> Experiment:
    """Create a scoped creative A/B experiment (strictly limited to allowed creative keys)."""
    validate_creative_strategy_changes({variable_name: variant_value})
    if db.get(ChannelProfile, channel_id) is None:
        raise ValueError(f"ChannelProfile '{channel_id}' not found")
    if min_sample_size < 2:
        raise ValueError("min_sample_size must be >= 2")

    exp = Experiment(
        channel_id=channel_id,
        name=name.strip(),
        hypothesis=hypothesis.strip(),
        variable_name=variable_name.strip(),
        control_value=control_value.strip(),
        variant_value=variant_value.strip(),
        target_metric=target_metric.strip(),
        min_sample_size=int(min_sample_size),
        current_sample_size=0,
        status="active",
        result_summary_json={},
    )
    db.add(exp)
    db.flush()
    record_audit(
        db,
        action="experiment.created",
        entity_type="experiment",
        entity_id=exp.id,
        actor=actor,
        new_state=exp.status,
        detail={
            "variable_name": exp.variable_name,
            "control_value": exp.control_value,
            "variant_value": exp.variant_value,
            "min_sample_size": exp.min_sample_size,
        },
    )
    return exp


def evaluate_experiment(
    db: Session,
    experiment_id: str,
    *,
    platform: str,
    category: str,
    period: str = "72h",
    alpha: float = 0.05,
) -> ExperimentEvaluation:
    """Evaluate a creative A/B experiment strictly within a single matching cohort."""
    exp = db.get(Experiment, experiment_id)
    if exp is None:
        raise ValueError(f"Experiment '{experiment_id}' not found")

    obs = _latest_cohort_observations(
        db,
        channel_id=exp.channel_id,
        platform=platform,
        category=category,
        period=period,
        target_metric=exp.target_metric,
    )

    control_vals: list[float] = []
    variant_vals: list[float] = []
    missing_excluded = 0

    for prod, snap in obs:
        dim_val = _extract_dimension(prod, exp.variable_name)
        if dim_val not in (exp.control_value, exp.variant_value):
            continue
        if snap.availability_status != "available" or snap.metric_value is None:
            missing_excluded += 1
            continue
        if dim_val == exp.control_value:
            control_vals.append(float(snap.metric_value))
        else:
            variant_vals.append(float(snap.metric_value))

    c_n = len(control_vals)
    v_n = len(variant_vals)
    total_n = c_n + v_n
    exp.current_sample_size = total_n

    c_mean = round(statistics.fmean(control_vals), 3) if c_n else None
    v_mean = round(statistics.fmean(variant_vals), 3) if v_n else None

    rel_lift: float | None = None
    if c_mean is not None and v_mean is not None and c_mean != 0:
        rel_lift = round(((v_mean - c_mean) / abs(c_mean)) * 100.0, 2)

    p_value: float | None = None
    if c_n >= 2 and v_n >= 2:
        c_var = statistics.variance(control_vals)
        v_var = statistics.variance(variant_vals)
        if c_var == 0.0 and v_var == 0.0:
            p_value = 0.0 if c_mean != v_mean else 1.0
        else:
            t_res = scipy_stats.ttest_ind(variant_vals, control_vals, equal_var=False)
            raw_p = float(t_res.pvalue)
            if math.isfinite(raw_p):
                p_value = round(raw_p, 6)

    min_per_arm = max(2, exp.min_sample_size // 2)
    sufficient = total_n >= exp.min_sample_size and c_n >= min_per_arm and v_n >= min_per_arm
    notes: list[str] = []
    recommended_change: dict[str, Any] | None = None

    if not sufficient:
        conclusion = "insufficient_sample_low_confidence"
        notes.append(
            f"Total valid sample n={total_n} (control={c_n}, variant={v_n}) is below "
            f"min_sample_size={exp.min_sample_size}; hypothesis only, not promoting."
        )
    elif p_value is not None and p_value <= alpha and c_mean is not None and v_mean is not None:
        if v_mean > c_mean:
            conclusion = "variant_wins"
            recommended_change = {exp.variable_name: exp.variant_value}
            notes.append(f"Variant outperformed control by {rel_lift}% (p={p_value} <= {alpha}).")
        else:
            conclusion = "control_wins"
            notes.append(f"Control outperformed variant (p={p_value} <= {alpha}); retain control.")
    else:
        conclusion = "inconclusive"
        notes.append(f"No statistically significant difference at alpha={alpha} (p={p_value}).")

    if missing_excluded > 0:
        notes.append(f"Excluded {missing_excluded} NULL/unavailable metric snapshot(s) without zero-coercion.")

    exp.result_summary_json = {
        "platform": platform.lower(),
        "category": category,
        "period": period,
        "control_n": c_n,
        "variant_n": v_n,
        "missing_excluded": missing_excluded,
        "control_mean": c_mean,
        "variant_mean": v_mean,
        "relative_lift_pct": rel_lift,
        "p_value": p_value,
        "sufficient_sample": sufficient,
        "conclusion": conclusion,
        "evaluated_at": utcnow().isoformat(),
    }
    if sufficient and conclusion in ("variant_wins", "control_wins"):
        exp.status = "concluded"
    db.flush()

    return ExperimentEvaluation(
        experiment_id=exp.id,
        variable_name=exp.variable_name,
        control_value=exp.control_value,
        variant_value=exp.variant_value,
        control_n=c_n,
        variant_n=v_n,
        missing_excluded=missing_excluded,
        min_sample_size=exp.min_sample_size,
        control_mean=c_mean,
        variant_mean=v_mean,
        relative_lift_pct=rel_lift,
        p_value=p_value,
        sufficient_sample=sufficient,
        conclusion=conclusion,
        recommended_change=recommended_change,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Versioned Strategy Proposals, Activation & Clean Rollback (MET-02)
# ---------------------------------------------------------------------------


def get_active_strategy(db: Session, channel_id: str) -> StrategyVersion | None:
    return db.execute(
        select(StrategyVersion)
        .where(
            StrategyVersion.channel_id == channel_id,
            StrategyVersion.status == "active",
        )
        .order_by(desc(StrategyVersion.version_number))
        .limit(1)
    ).scalar_one_or_none()


def propose_strategy_version(
    db: Session,
    *,
    channel_id: str,
    parameter_changes: dict[str, Any],
    evidence_summary: str,
    sample_size: int,
    min_sample_size: int = DEFAULT_MIN_SAMPLE_SIZE,
    actor: str = "learning_analyst",
) -> StrategyVersion:
    """Create a new versioned StrategyVersion proposal limited strictly to creative parameters.

    Proposals start in ``status="proposed"`` — never auto-activated without explicit approval.
    """
    if db.get(ChannelProfile, channel_id) is None:
        raise ValueError(f"ChannelProfile '{channel_id}' not found")

    validated = validate_creative_strategy_changes(parameter_changes)

    active = get_active_strategy(db, channel_id)
    latest_num = db.execute(
        select(StrategyVersion.version_number)
        .where(StrategyVersion.channel_id == channel_id)
        .order_by(desc(StrategyVersion.version_number))
        .limit(1)
    ).scalar_one_or_none()
    next_version = int(latest_num or 0) + 1

    base_config = dict(active.config_json) if active else {}
    # Only preserve allowed creative keys when carrying forward strategy config
    new_config = {k: v for k, v in base_config.items() if k in ALLOWED_CREATIVE_STRATEGY_KEYS}
    new_config.update(validated)

    final_evidence = evidence_summary.strip()
    is_low_conf = sample_size < min_sample_size
    if is_low_conf:
        prefix = f"[LOW-CONFIDENCE HYPOTHESIS: sample_size={sample_size} < min_sample_size={min_sample_size}] "
        if not final_evidence.startswith("[LOW-CONFIDENCE"):
            final_evidence = prefix + final_evidence

    sv = StrategyVersion(
        channel_id=channel_id,
        version_number=next_version,
        parent_version_id=active.id if active else None,
        status="proposed",
        config_json=new_config,
        evidence_summary=final_evidence,
        approved_by=None,
    )
    db.add(sv)
    db.flush()

    record_audit(
        db,
        action="strategy_version.proposed",
        entity_type="strategy_version",
        entity_id=sv.id,
        actor=actor,
        old_state=f"v{active.version_number}" if active else None,
        new_state=f"v{sv.version_number}:proposed",
        detail={
            "channel_id": channel_id,
            "changed_keys": sorted(validated.keys()),
            "sample_size": sample_size,
            "min_sample_size": min_sample_size,
            "low_confidence_hypothesis": is_low_conf,
        },
    )
    db.flush()
    return sv


def activate_strategy_version(
    db: Session,
    strategy_version_id: str,
    *,
    approved_by: str = "local_studio_user",
    notes: str | None = None,
) -> StrategyVersion:
    """Approve and activate a proposed StrategyVersion, archiving the previous active version."""
    target = db.get(StrategyVersion, strategy_version_id)
    if target is None:
        raise ValueError(f"StrategyVersion '{strategy_version_id}' not found")

    # Re-validate config keys defensively before activation
    validate_creative_strategy_changes(target.config_json)

    prev_active = get_active_strategy(db, target.channel_id)
    if prev_active is not None and prev_active.id != target.id:
        prev_active.status = "archived"

    old_status = target.status
    target.status = "active"
    target.approved_by = approved_by

    db.add(
        Approval(
            entity_type="strategy_version",
            entity_id=target.id,
            artifact_sha256=None,
            decision="approved",
            actor=approved_by,
            notes=notes or f"Activated strategy v{target.version_number}",
        )
    )
    record_audit(
        db,
        action="strategy_version.activated",
        entity_type="strategy_version",
        entity_id=target.id,
        actor=approved_by,
        old_state=f"v{prev_active.version_number}" if prev_active else old_status,
        new_state=f"v{target.version_number}:active",
        detail={"channel_id": target.channel_id, "config": target.config_json},
    )
    db.flush()
    return target


def rollback_strategy_version(
    db: Session,
    *,
    channel_id: str,
    target_version_id: str | None = None,
    target_version_number: int | None = None,
    actor: str = "local_studio_user",
    reason: str = "manual_rollback",
) -> StrategyVersion:
    """Cleanly revert a channel's active StrategyVersion back to any prior StrategyVersion (MET-02)."""
    current = get_active_strategy(db, channel_id)
    if current is None:
        raise ValueError(f"No active StrategyVersion found for channel '{channel_id}'")

    target: StrategyVersion | None = None
    if target_version_id is not None:
        target = db.get(StrategyVersion, target_version_id)
    elif target_version_number is not None:
        target = db.execute(
            select(StrategyVersion).where(
                StrategyVersion.channel_id == channel_id,
                StrategyVersion.version_number == target_version_number,
            )
        ).scalar_one_or_none()
    elif current.parent_version_id is not None:
        target = db.get(StrategyVersion, current.parent_version_id)
    else:
        target = db.execute(
            select(StrategyVersion)
            .where(
                StrategyVersion.channel_id == channel_id,
                StrategyVersion.version_number < current.version_number,
            )
            .order_by(desc(StrategyVersion.version_number))
            .limit(1)
        ).scalar_one_or_none()

    if target is None or target.channel_id != channel_id:
        raise ValueError(f"Target prior StrategyVersion not found for channel '{channel_id}'")
    if target.id == current.id:
        raise ValueError("Target rollback version is already the active StrategyVersion")

    current.status = "rolled_back"
    target.status = "active"

    record_audit(
        db,
        action="strategy_version.rolled_back",
        entity_type="strategy_version",
        entity_id=target.id,
        actor=actor,
        old_state=f"v{current.version_number}:active",
        new_state=f"v{target.version_number}:active",
        detail={
            "channel_id": channel_id,
            "rolled_back_version_id": current.id,
            "rolled_back_version_number": current.version_number,
            "restored_version_id": target.id,
            "restored_version_number": target.version_number,
            "reason": reason,
        },
    )
    db.flush()
    return target


def summarize_channel_learning(db: Session, *, channel_id: str, period: str = "72h") -> dict[str, Any]:
    """Run cohort summary across active platform/category slices for scheduled WF11 runs."""
    posts = (
        db.execute(
            select(PlatformPost, Production)
            .join(Production, Production.id == PlatformPost.production_id)
            .where(Production.channel_id == channel_id, Production.deleted_at.is_(None))
        )
        .all()
    )
    slices = sorted({(post.platform, prod.category) for post, prod in posts})
    reports: list[dict[str, Any]] = []
    for plat, cat in slices:
        rep = analyze_cohort(
            db,
            channel_id=channel_id,
            platform=plat,
            category=cat,
            period=period,
        )
        reports.append(
            {
                "platform": rep.platform,
                "category": rep.category,
                "period": rep.period,
                "sample_size": rep.sample_size,
                "missing_count": rep.missing_count,
                "sufficient_sample": rep.sufficient_sample,
                "confidence_level": rep.confidence_level,
                "mean": rep.mean,
                "median": rep.median,
                "warnings": rep.warnings,
            }
        )
    active = get_active_strategy(db, channel_id)
    return {
        "channel_id": channel_id,
        "active_strategy_version": active.version_number if active else None,
        "cohorts_analyzed": len(reports),
        "reports": reports,
    }
