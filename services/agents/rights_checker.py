"""Fail-closed Rights & Policy Compliance Checker (`QC-04`).

Non-negotiable enforcement:
- Inspects `asset_licenses` for EVERY `asset_id` referenced in the production manifest.
- Missing license, `license_uncertain=True`, or `commercial_allowed=False` =>
  `rights_pass=False` and `decision="blocked"` — EVEN IF viral heuristic score is 99!
- Checks AI disclosure, sponsor disclosure, blocked topics from `ChannelProfile`,
  child safety, personal data (PII), synthetic media policy, and unverified factual claims.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vf_core.models import AssetLicense, ChannelProfile

_PII_PATTERNS = [
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b\d{3}[-.\s]?\d{2}[-.\s]?\d{4}\b"),  # SSN-like
    re.compile(r"\+?\d{1,3}[-.\s]?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"),
]

_CHILD_SAFETY_PATTERNS = [
    re.compile(r"(?i)\b(?:child\s+exploitation|minor\s+sexual|underage\s+explicit)\b"),
]

_SYNTHETIC_POLICY_PATTERNS = [
    re.compile(r"(?i)\b(?:deepfake\s+celebrity|impersonat(?:e|ing)\s+real\s+person|fake\s+breaking\s+news)\b"),
]


@dataclass
class AssetLicenseSnapshot:
    asset_id: str
    license_spdx: str | None
    commercial_allowed: bool
    license_uncertain: bool
    attribution_required: bool = False
    attribution_text: str | None = None


@dataclass
class RightsPolicyResult:
    rights_pass: bool
    policy_pass: bool
    decision: str  # pass | blocked | needs_review
    checked_assets: list[dict[str, Any]] = field(default_factory=list)
    disclosures: dict[str, bool] = field(default_factory=dict)
    safety_checks: dict[str, Any] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_agent_schema_payload(self) -> dict[str, Any]:
        """Return dict strictly conforming to `contracts/rights_policy_qc.schema.json`."""
        return {
            "schema_version": "1.0.0",
            "agent_role": "rights_policy_qc",
            "rights_pass": self.rights_pass,
            "policy_pass": self.policy_pass,
            "decision": self.decision,
            "checked_assets": self.checked_assets,
            "disclosures": self.disclosures,
            "safety_checks": self.safety_checks,
            "findings": self.findings,
            "summary": self.summary,
        }


class RightsPolicyChecker:
    """Deterministic fail-closed checker for asset rights, disclosures, and platform safety."""

    def _load_licenses(
        self,
        asset_ids: list[str],
        *,
        db: Session | None = None,
        license_override: dict[str, AssetLicenseSnapshot | dict[str, Any]] | None = None,
    ) -> dict[str, AssetLicenseSnapshot]:
        result: dict[str, AssetLicenseSnapshot] = {}

        if db is not None and asset_ids:
            rows = (
                db.execute(select(AssetLicense).where(AssetLicense.asset_id.in_(asset_ids)))
                .scalars()
                .all()
            )
            for row in rows:
                result[row.asset_id] = AssetLicenseSnapshot(
                    asset_id=row.asset_id,
                    license_spdx=row.license_spdx,
                    commercial_allowed=bool(row.commercial_allowed),
                    license_uncertain=bool(row.license_uncertain),
                    attribution_required=bool(row.attribution_required),
                    attribution_text=row.attribution_text,
                )

        if license_override:
            for aid, val in license_override.items():
                if isinstance(val, AssetLicenseSnapshot):
                    result[aid] = val
                elif isinstance(val, dict):
                    result[aid] = AssetLicenseSnapshot(
                        asset_id=aid,
                        license_spdx=val.get("license_spdx"),
                        commercial_allowed=bool(val.get("commercial_allowed", False)),
                        license_uncertain=bool(val.get("license_uncertain", True)),
                        attribution_required=bool(val.get("attribution_required", False)),
                        attribution_text=val.get("attribution_text"),
                    )

        return result

    def evaluate(
        self,
        *,
        asset_ids: list[str],
        content_texts: list[str] | None = None,
        channel: ChannelProfile | None = None,
        blocked_topics_override: list[str] | None = None,
        ai_disclosure_policy: str | None = None,
        ai_disclosure_present: bool = True,
        is_synthetic_media: bool = True,
        is_sponsored: bool = False,
        sponsor_disclosure_present: bool = False,
        factual_check_status: str = "clear",  # clear | needs_disclaimer | revision_required
        db: Session | None = None,
        license_override: dict[str, AssetLicenseSnapshot | dict[str, Any]] | None = None,
    ) -> RightsPolicyResult:
        """Audit licenses, disclosures, blocked topics, and safety policies (fail-closed)."""
        unique_assets = list(dict.fromkeys(str(a).strip() for a in asset_ids if str(a).strip()))
        licenses = self._load_licenses(unique_assets, db=db, license_override=license_override)

        findings: list[dict[str, Any]] = []
        checked_assets: list[dict[str, Any]] = []
        rights_pass = True
        policy_pass = True

        # 1. Asset licensing verification (QC-04 fail-closed)
        if not unique_assets:
            rights_pass = False
            findings.append(
                {
                    "category": "rights",
                    "severity": "critical",
                    "description": "Production manifest declares zero asset_ids; asset provenance cannot be verified.",
                    "fix_stage": "rights",
                    "confidence": 1.0,
                }
            )
        else:
            for aid in unique_assets:
                snap = licenses.get(aid)
                if snap is None:
                    rights_pass = False
                    checked_assets.append(
                        {
                            "asset_id": aid,
                            "license_spdx": None,
                            "commercial_allowed": False,
                            "license_uncertain": True,
                            "status": "blocked_missing_license",
                        }
                    )
                    findings.append(
                        {
                            "category": "rights",
                            "severity": "critical",
                            "description": f"Asset {aid!r} has no registered license in asset_licenses; publication is blocked.",
                            "fix_stage": "rights",
                            "confidence": 1.0,
                        }
                    )
                elif snap.license_uncertain:
                    rights_pass = False
                    checked_assets.append(
                        {
                            "asset_id": aid,
                            "license_spdx": snap.license_spdx,
                            "commercial_allowed": snap.commercial_allowed,
                            "license_uncertain": True,
                            "status": "blocked_uncertain",
                        }
                    )
                    findings.append(
                        {
                            "category": "rights",
                            "severity": "critical",
                            "description": f"Asset {aid!r} is marked license_uncertain=True; publication is blocked until verified.",
                            "fix_stage": "rights",
                            "confidence": 1.0,
                        }
                    )
                elif not snap.commercial_allowed:
                    rights_pass = False
                    checked_assets.append(
                        {
                            "asset_id": aid,
                            "license_spdx": snap.license_spdx,
                            "commercial_allowed": False,
                            "license_uncertain": False,
                            "status": "blocked_non_commercial",
                        }
                    )
                    findings.append(
                        {
                            "category": "rights",
                            "severity": "critical",
                            "description": f"Asset {aid!r} (license={snap.license_spdx}) does not allow commercial use; publication is blocked.",
                            "fix_stage": "rights",
                            "confidence": 1.0,
                        }
                    )
                else:
                    checked_assets.append(
                        {
                            "asset_id": aid,
                            "license_spdx": snap.license_spdx,
                            "commercial_allowed": True,
                            "license_uncertain": False,
                            "status": "approved",
                        }
                    )

        # 2. Disclosures
        eff_ai_policy = ai_disclosure_policy or (
            channel.ai_disclosure_policy if channel is not None else "disclose_realistic_and_synthetic"
        )
        ai_disclosure_required = is_synthetic_media and eff_ai_policy != "never"
        if ai_disclosure_required and not ai_disclosure_present:
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "critical",
                    "description": "AI/synthetic media disclosure is required by channel policy but missing.",
                    "fix_stage": "rights",
                    "confidence": 1.0,
                }
            )

        if is_sponsored and not sponsor_disclosure_present:
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "critical",
                    "description": "Sponsored content requires explicit sponsor_disclosure flag before publishing.",
                    "fix_stage": "rights",
                    "confidence": 1.0,
                }
            )

        disclosures = {
            "ai_disclosure_required": ai_disclosure_required,
            "ai_disclosure_present": bool(ai_disclosure_present),
            "sponsor_disclosure_required": bool(is_sponsored),
            "sponsor_disclosure_present": bool(sponsor_disclosure_present),
        }

        # 3. Safety & blocked topics checks
        combined_text = "\n".join(str(t) for t in (content_texts or []) if t)
        combined_lower = combined_text.lower()
        blocked_topics = (
            list(blocked_topics_override)
            if blocked_topics_override is not None
            else (list(channel.blocked_topics) if channel is not None else [])
        )
        blocked_hits = [topic for topic in blocked_topics if topic and topic.lower() in combined_lower]
        if blocked_hits:
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "critical",
                    "description": f"Content matched channel blocked topics: {', '.join(blocked_hits)}.",
                    "fix_stage": "script",
                    "confidence": 0.95,
                }
            )

        child_safety_ok = not any(p.search(combined_text) for p in _CHILD_SAFETY_PATTERNS)
        if not child_safety_ok:
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "critical",
                    "description": "Child safety policy violation detected in content text.",
                    "fix_stage": "script",
                    "confidence": 1.0,
                }
            )

        personal_data_ok = not any(p.search(combined_text) for p in _PII_PATTERNS)
        if not personal_data_ok:
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "critical",
                    "description": "Potential personal data (email/phone/ID pattern) detected in script/overlays.",
                    "fix_stage": "script",
                    "confidence": 0.9,
                }
            )

        synthetic_media_policy_ok = not any(p.search(combined_text) for p in _SYNTHETIC_POLICY_PATTERNS)
        if not synthetic_media_policy_ok:
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "critical",
                    "description": "Synthetic media / impersonation policy violation detected.",
                    "fix_stage": "script",
                    "confidence": 0.95,
                }
            )

        # 4. Factual claim status check
        needs_review_only = False
        if factual_check_status == "revision_required":
            policy_pass = False
            findings.append(
                {
                    "category": "policy",
                    "severity": "major",
                    "description": "Fact-check flagged unsupported claims requiring script revision before publishing.",
                    "fix_stage": "script",
                    "confidence": 0.9,
                }
            )
        elif factual_check_status == "needs_disclaimer":
            needs_review_only = True
            findings.append(
                {
                    "category": "policy",
                    "severity": "minor",
                    "description": "Fact-check flagged uncertain claims; human review recommended.",
                    "fix_stage": "script",
                    "confidence": 0.85,
                }
            )

        safety_checks = {
            "child_safety_ok": child_safety_ok,
            "personal_data_ok": personal_data_ok,
            "synthetic_media_policy_ok": synthetic_media_policy_ok,
            "blocked_topic_hits": blocked_hits,
        }

        if not rights_pass or not policy_pass:
            decision = "blocked"
            summary = (
                f"BLOCKED by Rights & Policy QC (rights_pass={rights_pass}, policy_pass={policy_pass}; "
                f"{len(findings)} finding(s))."
            )
        elif needs_review_only:
            decision = "needs_review"
            summary = "Rights verified; policy check requests human review for uncertain claims."
        else:
            decision = "pass"
            summary = f"Rights and policy compliance verified across {len(checked_assets)} asset(s)."

        return RightsPolicyResult(
            rights_pass=rights_pass,
            policy_pass=policy_pass,
            decision=decision,
            checked_assets=checked_assets,
            disclosures=disclosures,
            safety_checks=safety_checks,
            findings=findings,
            summary=summary,
        )
