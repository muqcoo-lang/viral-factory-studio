"""Deterministic Quality Gate & Targeted Revision Router (Section 7.3).

Exact Gate Hierarchy:
1. `technical_hard_fail OR rights_block OR policy_block` => `BLOCKED`
2. `evidence_missing OR (require_vlm_for_auto_publish AND not vlm_available) OR confidence_low` => `NEEDS_REVIEW`
3. `creative_score < creative_min OR viral_heuristic_score < viral_min` =>
   - If `revision_number >= max_revisions` OR identical failure loop detected => `NEEDS_REVIEW`
   - Else => `TARGETED_REVISION` routed to exact root-cause stage (`script|scene|audio|editing|encode|rights`)
4. Else => `ELIGIBLE_FOR_PLATFORM_POLICY_CHECK`

Preserves immutable artifact SHA-256 history on every revision via `ProductionRevision`.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vf_core.enums import ProductionStatus, QCDecision
from vf_core.models import LocalSetting, Production, ProductionRevision
from vf_core.state_machine import record_audit, transition_production

VALID_FIX_STAGES = ("script", "scene", "audio", "editing", "encode", "rights")

_SEVERITY_RANK = {"critical": 4, "major": 3, "minor": 2, "info": 1}

_CATEGORY_DEFAULT_STAGE = {
    "rights": "rights",
    "policy": "rights",
    "audio": "audio",
    "subtitle": "editing",
    "technical": "encode",
    "visual": "scene",
    "originality": "scene",
    "viral": "script",
}


@dataclass
class GateThresholds:
    creative_min: float = 85.0
    viral_heuristic_min: float = 88.0
    confidence_min: float = 0.60
    max_auto_revisions: int = 3
    require_vlm_for_auto_publish: bool = True

    @classmethod
    def from_db(cls, db: Session | None) -> GateThresholds:
        if db is None:
            return cls()
        row = db.get(LocalSetting, "system.qc_thresholds")
        if row is None or not isinstance(row.value_json, dict):
            return cls()
        cfg = row.value_json
        return cls(
            creative_min=float(cfg.get("creative_min", 85.0)),
            viral_heuristic_min=float(cfg.get("viral_heuristic_min", 88.0)),
            confidence_min=float(cfg.get("confidence_min", 0.60)),
            max_auto_revisions=int(cfg.get("max_auto_revisions", 3)),
            require_vlm_for_auto_publish=bool(cfg.get("require_vlm_for_auto_publish", True)),
        )


@dataclass
class GateEvaluationResult:
    gate_decision: str  # BLOCKED | NEEDS_REVIEW | TARGETED_REVISION | ELIGIBLE_FOR_PLATFORM_POLICY_CHECK
    qc_decision: str  # blocked | needs_review | revise | pass
    recommended_fix_stage: str | None
    allow_auto_revision: bool
    human_review_required: bool
    revision_cap_reached: bool
    repeated_loop_detected: bool
    failure_signature: str
    reasons: list[str] = field(default_factory=list)
    action_directives: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_supervisor_schema_payload(self, *, production_id: str, revision_number: int) -> dict[str, Any]:
        """Serialize strictly matching `contracts/supervisor.schema.json`."""
        return {
            "schema_version": "1.0.0",
            "agent_role": "supervisor",
            "production_id": production_id,
            "revision_number": max(1, min(10, int(revision_number))),
            "gate_decision": self.gate_decision,
            "qc_decision": self.qc_decision,
            "recommended_fix_stage": self.recommended_fix_stage,
            "allow_auto_revision": self.allow_auto_revision,
            "human_review_required": self.human_review_required,
            "reasons": self.reasons[:20] or ["Gate evaluated cleanly."],
            "action_directives": self.action_directives[:5],
            "summary": self.summary,
        }


def select_target_fix_stage(
    findings: list[dict[str, Any]],
    *,
    top_revisions: list[dict[str, Any]] | None = None,
) -> str | None:
    """Pick the single highest-priority root-cause stage from findings and viral revisions."""
    actionable = [
        f for f in findings if str(f.get("severity", "info")).lower() in ("critical", "major", "minor")
    ]
    if actionable:
        actionable.sort(
            key=lambda f: (
                _SEVERITY_RANK.get(str(f.get("severity", "info")).lower(), 0),
                float(f.get("confidence", 0.5)),
            ),
            reverse=True,
        )
        top = actionable[0]
        stage = str(top.get("fix_stage") or "").lower()
        if stage in VALID_FIX_STAGES:
            return stage
        cat = str(top.get("category") or "").lower()
        return _CATEGORY_DEFAULT_STAGE.get(cat, "scene")

    if top_revisions:
        for rev in sorted(top_revisions, key=lambda r: int(r.get("priority", 99))):
            stage = str(rev.get("target_stage") or "").lower()
            if stage in VALID_FIX_STAGES:
                return stage
    return None


def compute_failure_signature(
    findings: list[dict[str, Any]],
    *,
    recommended_fix_stage: str | None,
    reasons: list[str],
) -> str:
    """Compute stable failure fingerprint to stop repeated identical auto-revision loops."""
    tokens: list[str] = [f"stage:{recommended_fix_stage or 'none'}"]
    for f in findings:
        sev = str(f.get("severity", "info")).lower()
        if sev in ("critical", "major", "minor"):
            cat = str(f.get("category", "unknown")).lower()
            stg = str(f.get("fix_stage", "unknown")).lower()
            desc = " ".join(str(f.get("description", "")).lower().split())[:80]
            tokens.append(f"{cat}|{sev}|{stg}|{desc}")
    if len(tokens) == 1:
        for r in reasons:
            tokens.append("reason:" + " ".join(r.lower().split())[:80])
    canonical = "\n".join(sorted(set(tokens))).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def evaluate_quality_gate(
    *,
    technical_pass: bool,
    rights_pass: bool,
    policy_pass: bool,
    vlm_available: bool,
    evidence_complete: bool,
    creative_score: float | None,
    viral_heuristic_score: float | None,
    confidence: float,
    findings: list[dict[str, Any]],
    revision_number: int = 1,
    max_revisions: int | None = None,
    thresholds: GateThresholds | None = None,
    top_revisions: list[dict[str, Any]] | None = None,
    previous_failure_signatures: list[str] | None = None,
) -> GateEvaluationResult:
    """Evaluate the deterministic Section 7.3 Quality Gate and revision routing policy."""
    cfg = thresholds or GateThresholds()
    eff_max_revisions = max_revisions if max_revisions is not None else cfg.max_auto_revisions
    prior_sigs = set(previous_failure_signatures or [])
    fix_stage = select_target_fix_stage(findings, top_revisions=top_revisions)
    reasons: list[str] = []
    directives: list[dict[str, Any]] = []

    # Rule 1: technical_hard_fail OR rights_block OR policy_block => BLOCKED
    if (not technical_pass) or (not rights_pass) or (not policy_pass):
        if not technical_pass:
            reasons.append("Technical hard fail detected (corrupt decode, black/freeze, audio clipping, or spec violation).")
        if not rights_pass:
            reasons.append("Rights compliance block: missing, uncertain, or non-commercial asset license.")
        if not policy_pass:
            reasons.append("Policy compliance block: disclosure, blocked topic, or safety requirement failed.")

        if not rights_pass or not policy_pass:
            fix_stage = "rights" if not rights_pass else (fix_stage or "rights")
        elif fix_stage is None:
            fix_stage = "encode"

        sig = compute_failure_signature(findings, recommended_fix_stage=fix_stage, reasons=reasons)
        for idx, f in enumerate(findings[:5]):
            if str(f.get("severity", "")).lower() in ("critical", "major"):
                stg = str(f.get("fix_stage") or fix_stage)
                if stg not in VALID_FIX_STAGES:
                    stg = fix_stage
                directives.append(
                    {
                        "stage": stg,
                        "instruction": str(f.get("description", "Resolve blocking defect"))[:390],
                        "finding_refs": [str(f.get("frame_id") or f"finding_{idx + 1}")],
                    }
                )
        return GateEvaluationResult(
            gate_decision="BLOCKED",
            qc_decision=QCDecision.BLOCKED.value,
            recommended_fix_stage=fix_stage,
            allow_auto_revision=False,
            human_review_required=True,
            revision_cap_reached=revision_number >= eff_max_revisions,
            repeated_loop_detected=sig in prior_sigs,
            failure_signature=sig,
            reasons=reasons,
            action_directives=directives,
            summary=f"BLOCKED: {'; '.join(reasons)}",
        )

    # Rule 2: evidence_missing OR not vlm_available OR confidence_low => NEEDS_REVIEW
    if (
        (not evidence_complete)
        or (cfg.require_vlm_for_auto_publish and not vlm_available)
        or (confidence < cfg.confidence_min)
    ):
        if not vlm_available and cfg.require_vlm_for_auto_publish:
            reasons.append("Local VLM unavailable: visual frame audit did not run; auto-publish blocked pending human review.")
        if not evidence_complete:
            reasons.append("QC visual/technical evidence is incomplete; human review required.")
        if confidence < cfg.confidence_min:
            reasons.append(f"QC confidence {confidence:.2f} is below required minimum {cfg.confidence_min:.2f}.")

        sig = compute_failure_signature(findings, recommended_fix_stage=None, reasons=reasons)
        return GateEvaluationResult(
            gate_decision="NEEDS_REVIEW",
            qc_decision=QCDecision.NEEDS_REVIEW.value,
            recommended_fix_stage=None,
            allow_auto_revision=False,
            human_review_required=True,
            revision_cap_reached=revision_number >= eff_max_revisions,
            repeated_loop_detected=False,
            failure_signature=sig,
            reasons=reasons,
            action_directives=[],
            summary=f"NEEDS_REVIEW: {'; '.join(reasons)}",
        )

    # Rule 3: creative_score < threshold OR viral_score < threshold => TARGETED_REVISION (bounded)
    below_creative = creative_score is not None and creative_score < cfg.creative_min
    below_viral = viral_heuristic_score is not None and viral_heuristic_score < cfg.viral_heuristic_min
    if below_creative or below_viral:
        if below_creative and creative_score is not None:
            reasons.append(f"Creative/visual score {creative_score:.1f} < threshold {cfg.creative_min:.1f}.")
        if below_viral and viral_heuristic_score is not None:
            reasons.append(f"Viral heuristic score {viral_heuristic_score:.1f} < threshold {cfg.viral_heuristic_min:.1f}.")

        target_stage = fix_stage or "scene"
        sig = compute_failure_signature(findings, recommended_fix_stage=target_stage, reasons=reasons)
        cap_reached = revision_number >= eff_max_revisions
        loop_detected = sig in prior_sigs

        if cap_reached or loop_detected:
            if cap_reached:
                reasons.append(
                    f"Auto-revision cap reached ({revision_number}/{eff_max_revisions}); escalating to human review."
                )
            if loop_detected:
                reasons.append("Repeated identical failure signature detected; stopping revision loop and escalating to human review.")
            return GateEvaluationResult(
                gate_decision="NEEDS_REVIEW",
                qc_decision=QCDecision.NEEDS_REVIEW.value,
                recommended_fix_stage=target_stage,
                allow_auto_revision=False,
                human_review_required=True,
                revision_cap_reached=cap_reached,
                repeated_loop_detected=loop_detected,
                failure_signature=sig,
                reasons=reasons,
                action_directives=[],
                summary=f"NEEDS_REVIEW (revision stopped): {'; '.join(reasons)}",
            )

        for idx, rev in enumerate((top_revisions or [])[:3], start=1):
            stg = str(rev.get("target_stage") or target_stage)
            if stg not in VALID_FIX_STAGES:
                stg = target_stage
            directives.append(
                {
                    "stage": stg,
                    "instruction": str(rev.get("action") or "Improve quality target")[:390],
                    "finding_refs": [str(rev.get("criterion") or f"rev_{idx}")],
                }
            )
        if not directives:
            directives.append(
                {
                    "stage": target_stage,
                    "instruction": f"Execute targeted revision in `{target_stage}` to lift creative/viral craft above threshold.",
                    "finding_refs": ["score_threshold"],
                }
            )

        return GateEvaluationResult(
            gate_decision="TARGETED_REVISION",
            qc_decision=QCDecision.REVISE.value,
            recommended_fix_stage=target_stage,
            allow_auto_revision=True,
            human_review_required=False,
            revision_cap_reached=False,
            repeated_loop_detected=False,
            failure_signature=sig,
            reasons=reasons,
            action_directives=directives,
            summary=f"TARGETED_REVISION -> stage `{target_stage}` (rev {revision_number}/{eff_max_revisions}): {'; '.join(reasons)}",
        )

    # Rule 4: All gates passed -> eligible for platform policy & publish kill-switch check
    reasons.append("Technical QC, Rights/Policy QC, Visual VLM evidence, and craft thresholds all passed.")
    sig = compute_failure_signature([], recommended_fix_stage=None, reasons=reasons)
    return GateEvaluationResult(
        gate_decision="ELIGIBLE_FOR_PLATFORM_POLICY_CHECK",
        qc_decision=QCDecision.PASS.value,
        recommended_fix_stage=None,
        allow_auto_revision=False,
        human_review_required=False,
        revision_cap_reached=False,
        repeated_loop_detected=False,
        failure_signature=sig,
        reasons=reasons,
        action_directives=[],
        summary="ELIGIBLE_FOR_PLATFORM_POLICY_CHECK: all independent QC gates passed.",
    )


def create_targeted_revision_record(
    db: Session,
    production: Production,
    gate_result: GateEvaluationResult,
    *,
    previous_master_sha256: str | None = None,
    script_json: dict[str, Any] | None = None,
    storyboard_json: dict[str, Any] | None = None,
    scene_dsl_json: dict[str, Any] | None = None,
    actor: str = "revision_router",
) -> ProductionRevision:
    """Create a new immutable `ProductionRevision` preserving the prior revision's artifact SHA-256."""
    latest_rev = db.execute(
        select(ProductionRevision)
        .where(ProductionRevision.production_id == production.id)
        .order_by(ProductionRevision.revision_number.desc())
        .limit(1)
    ).scalar_one_or_none()

    # Preserve immutable SHA-256 on the prior revision if it was not yet recorded
    if latest_rev is not None and previous_master_sha256 and not latest_rev.master_sha256:
        latest_rev.master_sha256 = previous_master_sha256

    next_rev_num = max(production.current_revision, latest_rev.revision_number if latest_rev else 0) + 1
    if next_rev_num > production.max_revisions:
        raise ValueError(
            f"Cannot create revision {next_rev_num}: exceeds production.max_revisions ({production.max_revisions})"
        )

    new_rev = ProductionRevision(
        production_id=production.id,
        revision_number=next_rev_num,
        parent_revision_id=latest_rev.id if latest_rev else None,
        target_stage=gate_result.recommended_fix_stage or "scene",
        reason="; ".join(gate_result.reasons),
        script_json=script_json if script_json is not None else (latest_rev.script_json if latest_rev else None),
        storyboard_json=(
            storyboard_json if storyboard_json is not None else (latest_rev.storyboard_json if latest_rev else None)
        ),
        scene_dsl_json=scene_dsl_json if scene_dsl_json is not None else (latest_rev.scene_dsl_json if latest_rev else None),
        master_sha256=None,  # Populated once the new revision renders its own immutable artifact
    )
    db.add(new_rev)
    production.current_revision = next_rev_num

    if ProductionStatus(production.status) != ProductionStatus.REVISION:
        transition_production(
            db,
            production,
            ProductionStatus.REVISION,
            actor=actor,
            reason=f"targeted_revision:{new_rev.target_stage}",
        )

    record_audit(
        db,
        action="production.revision_created",
        entity_type="production",
        entity_id=production.id,
        actor=actor,
        old_state=str(next_rev_num - 1),
        new_state=str(next_rev_num),
        detail={
            "target_stage": new_rev.target_stage,
            "failure_signature": gate_result.failure_signature,
            "parent_revision_id": new_rev.parent_revision_id,
            "previous_master_sha256": previous_master_sha256,
        },
    )
    db.flush()
    return new_rev
