"""Transactional idempotent publication outbox and pre-flight safety gate.

Enforces:
- PUB-01: Default dry_run=True performs zero outbound HTTP calls.
- PUB-02: Account connection_status, scope, and token_expires_at verified before every call.
- PUB-03: 429 Retry-After + exponential backoff + jitter; 401/403 -> BLOCKED_EXTERNAL;
          timeout/ambiguous upload -> UNKNOWN_REMOTE_STATE with mandatory reconcile().
- PUB-04: Atomic reserve_publish_intent() via unique (platform, account_id, artifact_sha256,
          intended_slot) + deterministic idempotency_key prevents duplicate publish intents.
- PUB-05: Global publish_kill_switch re-checked BEFORE EVERY outbound attempt & retry.
- PUB-08: TikTok direct API gated behind audit_status=='audited' + user_consent_confirmed==True;
          default TikTok workflow produces local Export & Approval Center bundle.
- QC-04 / QC-05 / QC-06: Technical & rights QC pass, exact artifact_sha256 Approval match,
          and VLM gate for auto-publish are strictly verified before outbound publishing.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import and_, desc, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from services.publishers.base import (
    AuthBlockedError,
    BasePublisher,
    PublisherError,
    PublishPolicyError,
    RateLimitError,
    ReconcileResult,
    UnknownRemoteStateError,
    UploadResult,
    compute_backoff_seconds,
    is_token_expired,
    sanitize_summary,
)
from services.publishers.instagram import InstagramPublisher
from services.publishers.tiktok import TikTokPublisher
from services.publishers.youtube import YouTubePublisher
from vf_core.config import Settings, get_settings
from vf_core.enums import Platform, PublishMode, PublishStatus
from vf_core.models import (
    Approval,
    Artifact,
    ChannelProfile,
    LocalSetting,
    PlatformAccount,
    PlatformPost,
    Production,
    PublishAttempt,
    PublishIntent,
    QCReport,
    utcnow,
)
from vf_core.security import SecretVault, safe_resolve_under, sha256_file
from vf_core.state_machine import record_audit, transition_publish_intent


@dataclass(slots=True)
class PublishLockState:
    status: str  # "locked" | "unlocked" | "unknown"
    locked: bool
    reason: str
    verified_at_utc: str


@dataclass(slots=True)
class PreflightResult:
    allowed: bool
    blocked_reasons: list[str] = field(default_factory=list)
    gate_checks: dict[str, Any] = field(default_factory=dict)
    recommended_status: PublishStatus | None = None


@dataclass(slots=True)
class OutboxExecutionResult:
    intent_id: str
    platform: Platform
    status: PublishStatus
    outcome: str
    dry_run: bool
    attempts: int
    remote_id: str | None = None
    permalink: str | None = None
    export_dir: str | None = None
    verified_via_api: bool = False
    blocked_reasons: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


def build_publish_idempotency_key(
    *,
    platform: str,
    account_id: str | None,
    artifact_sha256: str,
    intended_slot: str,
    channel_id: str | None = None,
    content_version: int = 1,
    schedule_occurrence_utc: datetime | None = None,
) -> str:
    """Build deterministic idempotency key unique across platform/account/hash/slot and channel/version/occurrence."""
    occ = schedule_occurrence_utc.isoformat() if schedule_occurrence_utc else ""
    raw = (
        f"{platform.lower()}|{account_id or 'local'}|{artifact_sha256.lower()}|"
        f"{intended_slot.strip()}|{channel_id or ''}|v{int(content_version or 1)}|{occ}"
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"pub:{platform.lower()}:{digest}"


def read_publish_lock_state(db: Session, settings: Settings | None = None) -> PublishLockState:
    """Fail-closed publish lock reader.

    Returns unlocked ONLY when DB state is readable and BOTH system.publish_kill_switch
    and system.emergency_stops (when present) explicitly confirm publish is unlocked.
    Any missing, corrupted, non-boolean, or unreadable state fails CLOSED (`status='unknown'`).
    """
    now_iso = utcnow().isoformat()
    try:
        ks_row = db.get(LocalSetting, "system.publish_kill_switch")
        es_row = db.get(LocalSetting, "system.emergency_stops")
    except Exception as exc:
        return PublishLockState(
            status="unknown",
            locked=True,
            reason=f"Kilit durumu veritabanından okunamadı (fail-closed): {type(exc).__name__}",
            verified_at_utc=now_iso,
        )

    if ks_row is None and es_row is None:
        return PublishLockState(
            status="unknown",
            locked=True,
            reason="Kilit kaydı bulunamadı — bilinmeyen kilit durumunda yayın reddedilir (fail-closed).",
            verified_at_utc=now_iso,
        )

    ks_val = ks_row.value_json if (ks_row and isinstance(ks_row.value_json, dict)) else None
    es_val = es_row.value_json if (es_row and isinstance(es_row.value_json, dict)) else None

    if (ks_row is not None and ks_val is None) or (es_row is not None and es_val is None):
        return PublishLockState(
            status="unknown",
            locked=True,
            reason="Kilit kaydı bozuk JSON içeriyor — yayın reddedildi (fail-closed).",
            verified_at_utc=now_iso,
        )

    ks_enabled = ks_val.get("enabled") if ks_val is not None else None
    es_stopped = es_val.get("publish_stopped") if es_val is not None else None

    if (ks_enabled is not None and not isinstance(ks_enabled, bool)) or (
        es_stopped is not None and not isinstance(es_stopped, bool)
    ):
        return PublishLockState(
            status="unknown",
            locked=True,
            reason="Kilit değeri geçersiz tipte — yayın reddedildi (fail-closed).",
            verified_at_utc=now_iso,
        )

    if ks_enabled is True or es_stopped is True:
        reason = (
            (es_val or {}).get("reason")
            or (ks_val or {}).get("reason")
            or "Acil yayın durdurma kilidi aktif"
        )
        return PublishLockState(status="locked", locked=True, reason=str(reason), verified_at_utc=now_iso)

    if ks_enabled is False or es_stopped is False:
        # If one key is present and False and the other key is absent, check both agree if both exist
        if (ks_enabled is None or ks_enabled is False) and (es_stopped is None or es_stopped is False):
            return PublishLockState(
                status="unlocked",
                locked=False,
                reason="Yayın kilidi kullanıcı tarafından açık olarak doğrulandı.",
                verified_at_utc=now_iso,
            )

    return PublishLockState(
        status="unknown",
        locked=True,
        reason="Kilit durumu belirsiz — yayın engellendi (fail-closed).",
        verified_at_utc=now_iso,
    )


def is_publish_kill_switch_enabled(db: Session, settings: Settings | None = None) -> tuple[bool, str]:
    """Read live global publish kill switch from DB (strictly fail-closed on missing/corrupt state)."""
    state = read_publish_lock_state(db, settings=settings)
    return state.locked, state.reason


def check_publish_authorization(
    db: Session,
    *,
    stage: str,
    dry_run: bool = False,
    settings: Settings | None = None,
) -> PublishLockState:
    """3-Point Server-Side Publish Authorization Gate (api_ingress | queue_enqueue | pre_transport)."""
    lock = read_publish_lock_state(db, settings=settings)
    if dry_run:
        return lock
    if lock.locked:
        raise PublishPolicyError(
            f"Yayın reddedildi ({stage}): {lock.reason}",
            code="publish_lock_unknown" if lock.status == "unknown" else "publish_kill_switch_active",
            detail={"stage": stage, "lock_status": lock.status, "verified_at_utc": lock.verified_at_utc},
        )
    return lock


def set_publish_kill_switch(
    db: Session,
    *,
    enabled: bool,
    reason: str = "",
    actor: str = "local_studio_user",
) -> LocalSetting:
    """Toggle global publish kill switch atomically with audit trail."""
    row = db.get(LocalSetting, "system.publish_kill_switch")
    old_state = str(bool((row.value_json or {}).get("enabled", True))) if row else "unknown"
    payload = {
        "enabled": bool(enabled),
        "reason": reason or ("Acil yayın durdurma aktif" if enabled else "Kullanıcı canlı yayın kilidini açtı"),
        "updated_by": actor,
        "updated_at": utcnow().isoformat(),
    }
    if row is None:
        row = LocalSetting(
            key="system.publish_kill_switch",
            value_json=payload,
            description="Acil yayın durdurma anahtarı",
        )
        db.add(row)
    else:
        row.value_json = payload
        row.updated_at = utcnow()
    # Keep system.emergency_stops synchronized so both keys always agree
    es_row = db.get(LocalSetting, "system.emergency_stops")
    if es_row is not None and isinstance(es_row.value_json, dict):
        es_copy = dict(es_row.value_json)
        es_copy["publish_stopped"] = bool(enabled)
        es_copy["updated_at"] = payload["updated_at"]
        es_copy["reason"] = payload["reason"]
        es_row.value_json = es_copy
        es_row.updated_at = utcnow()
    record_audit(
        db,
        action="system.publish_kill_switch.updated",
        entity_type="local_setting",
        entity_id="system.publish_kill_switch",
        actor=actor,
        old_state=old_state,
        new_state=str(bool(enabled)),
        detail={"reason": payload["reason"]},
    )
    db.flush()
    return row


class PublishOutboxService:
    """Transactional idempotent outbox orchestrating all platform publishers."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        vault: SecretVault | None = None,
        adapters: dict[Platform, BasePublisher] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.vault = vault or SecretVault(self.settings.secrets_dir)
        if adapters is not None:
            self._adapters = adapters
        elif self.settings.publish_transport.lower() == "fake":
            from services.publishers.fake_transport import build_fake_adapters

            self._adapters = build_fake_adapters()
        else:
            self._adapters = {
                Platform.YOUTUBE: YouTubePublisher(settings=self.settings, vault=self.vault),
                Platform.INSTAGRAM: InstagramPublisher(settings=self.settings, vault=self.vault),
                Platform.TIKTOK: TikTokPublisher(settings=self.settings, vault=self.vault),
            }

    def get_adapter(self, platform: Platform | str) -> BasePublisher:
        plat = Platform(str(platform).lower())
        adapter = self._adapters.get(plat)
        if adapter is None:
            raise PublishPolicyError(f"No publisher adapter registered for platform '{plat.value}'")
        return adapter

    # ------------------------------------------------------------------
    # PUB-04: Atomic Idempotent Intent Reservation
    # ------------------------------------------------------------------

    def reserve_publish_intent(
        self,
        db: Session,
        *,
        production_id: str,
        artifact_id: str,
        platform: Platform | str,
        intended_slot: str,
        title: str,
        account_id: str | None = None,
        description: str = "",
        tags: list[str] | None = None,
        privacy_status: str = "private",
        ai_disclosure: bool = True,
        sponsor_disclosure: bool = False,
        user_consent_confirmed: bool = False,
        scheduled_for: datetime | None = None,
        channel_id: str | None = None,
        content_version: int = 1,
        schedule_occurrence_utc: datetime | None = None,
        mode: PublishMode | str | None = None,
        actor: str = "system",
    ) -> tuple[PublishIntent, bool]:
        """Atomically reserve a PublishIntent; duplicate calls return ``(existing, False)``."""
        plat = Platform(str(platform).lower())
        artifact = db.get(Artifact, artifact_id)
        if artifact is None:
            raise PublishPolicyError(f"Artifact '{artifact_id}' not found")
        if artifact.production_id != production_id:
            raise PublishPolicyError(
                f"Artifact '{artifact_id}' belongs to production '{artifact.production_id}', not '{production_id}'"
            )

        production = db.get(Production, production_id)
        if production is None:
            raise PublishPolicyError(f"Production '{production_id}' not found")

        resolved_channel_id = channel_id or production.channel_id
        channel = db.get(ChannelProfile, resolved_channel_id) if resolved_channel_id else None
        resolved_mode = (
            PublishMode(str(mode)).value
            if mode is not None
            else (channel.publish_mode if channel else self.settings.default_publish_mode)
        )
        ver_int = max(1, int(content_version or production.current_revision or 1))

        idem_key = build_publish_idempotency_key(
            platform=plat.value,
            account_id=account_id,
            artifact_sha256=artifact.sha256,
            intended_slot=intended_slot,
            channel_id=resolved_channel_id,
            content_version=ver_int,
            schedule_occurrence_utc=schedule_occurrence_utc,
        )

        # Fast-path lookup for existing intent (either by idempotency_key OR permanent channel+version+occurrence key)
        existing = db.execute(
            select(PublishIntent).where(PublishIntent.idempotency_key == idem_key)
        ).scalar_one_or_none()
        if existing is None and resolved_channel_id and schedule_occurrence_utc is not None:
            existing = db.execute(
                select(PublishIntent).where(
                    PublishIntent.channel_id == resolved_channel_id,
                    PublishIntent.content_version == ver_int,
                    PublishIntent.schedule_occurrence_utc == schedule_occurrence_utc,
                )
            ).scalar_one_or_none()
        if existing is not None:
            return existing, False

        intent = PublishIntent(
            production_id=production_id,
            artifact_id=artifact.id,
            artifact_sha256=artifact.sha256,
            platform=plat.value,
            account_id=account_id,
            channel_id=resolved_channel_id,
            content_version=ver_int,
            schedule_occurrence_utc=schedule_occurrence_utc,
            intended_slot=intended_slot,
            idempotency_key=idem_key,
            mode=resolved_mode,
            status=PublishStatus.DRAFT.value,
            title=title.strip() or production.title,
            description=description,
            tags_json=list(tags or []),
            privacy_status=(privacy_status or "private").strip().lower(),
            ai_disclosure=bool(ai_disclosure),
            sponsor_disclosure=bool(sponsor_disclosure),
            user_consent_confirmed=bool(user_consent_confirmed),
            scheduled_for=scheduled_for or schedule_occurrence_utc,
        )

        # Atomic savepoint handles concurrent race on BOTH unique constraints cleanly
        try:
            with db.begin_nested():
                db.add(intent)
                db.flush()
        except IntegrityError:
            conds = [
                PublishIntent.idempotency_key == idem_key,
                and_(
                    PublishIntent.platform == plat.value,
                    PublishIntent.account_id == account_id,
                    PublishIntent.artifact_sha256 == artifact.sha256,
                    PublishIntent.intended_slot == intended_slot,
                ),
            ]
            if resolved_channel_id and schedule_occurrence_utc is not None:
                conds.append(
                    and_(
                        PublishIntent.channel_id == resolved_channel_id,
                        PublishIntent.content_version == ver_int,
                        PublishIntent.schedule_occurrence_utc == schedule_occurrence_utc,
                    )
                )
            existing = db.execute(select(PublishIntent).where(or_(*conds))).scalar_one_or_none()
            if existing is not None:
                return existing, False
            raise

        record_audit(
            db,
            action="publish_intent.reserved",
            entity_type="publish_intent",
            entity_id=intent.id,
            actor=actor,
            new_state=intent.status,
            detail={
                "platform": plat.value,
                "artifact_sha256": artifact.sha256,
                "intended_slot": intended_slot,
                "idempotency_key": idem_key,
                "mode": resolved_mode,
            },
        )
        db.flush()
        return intent, True

    # ------------------------------------------------------------------
    # Pre-Flight Safety Gate (Re-checked BEFORE EVERY outbound call)
    # ------------------------------------------------------------------

    def evaluate_preflight_gates(
        self,
        db: Session,
        intent: PublishIntent,
        *,
        dry_run: bool = True,
        media_path: Path | None = None,
        use_direct_tiktok_api: bool = False,
    ) -> PreflightResult:
        """Verify all safety, QC, rights, approval, kill-switch, and auth gates."""
        blocked: list[str] = []
        checks: dict[str, Any] = {"dry_run": dry_run}
        recommended_status: PublishStatus | None = None

        plat = Platform(intent.platform)
        is_local_tiktok_export = plat == Platform.TIKTOK and not use_direct_tiktok_api
        is_outbound_live = (not dry_run) and (not is_local_tiktok_export)

        production = db.get(Production, intent.production_id)
        artifact = db.get(Artifact, intent.artifact_id)
        channel = db.get(ChannelProfile, production.channel_id) if production else None
        account = db.get(PlatformAccount, intent.account_id) if intent.account_id else None

        # 1. Intent terminal/reconciliation guard (PUB-03, PUB-04)
        cur_status = PublishStatus(intent.status)
        if cur_status in (PublishStatus.PUBLISHED, PublishStatus.USER_REPORTED_PUBLISHED):
            blocked.append(f"intent_already_published:{cur_status.value}")
        elif cur_status == PublishStatus.UNKNOWN_REMOTE_STATE and not dry_run:
            blocked.append("unknown_remote_state_requires_reconcile")

        # 2. Artifact existence & immutability hash check (QC-06)
        if artifact is None:
            blocked.append("artifact_missing")
            checks["artifact_hash_match"] = False
        else:
            hash_ok = artifact.sha256 == intent.artifact_sha256
            if hash_ok and media_path is not None and media_path.exists():
                hash_ok = sha256_file(media_path) == intent.artifact_sha256
            checks["artifact_hash_match"] = hash_ok
            if not hash_ok:
                blocked.append("artifact_sha256_mismatch")

        # 3. Technical & Rights/Policy QC Gate (QC-04, QC-05)
        latest_qc = db.execute(
            select(QCReport)
            .where(
                QCReport.production_id == intent.production_id,
                QCReport.artifact_sha256 == intent.artifact_sha256,
            )
            .order_by(desc(QCReport.created_at))
            .limit(1)
        ).scalar_one_or_none()

        if latest_qc is None:
            checks["qc_present"] = False
            blocked.append("missing_qc_report_for_artifact_sha256")
        else:
            checks["qc_present"] = True
            checks["technical_pass"] = bool(latest_qc.technical_pass)
            checks["rights_pass"] = bool(latest_qc.rights_pass)
            checks["policy_pass"] = bool(latest_qc.policy_pass)
            checks["vlm_available"] = bool(latest_qc.vlm_available)
            checks["qc_decision"] = latest_qc.decision
            if not latest_qc.technical_pass:
                blocked.append("technical_qc_failed")
            if not latest_qc.rights_pass:
                blocked.append("rights_qc_failed")
            if not latest_qc.policy_pass:
                blocked.append("policy_qc_failed")
            if latest_qc.decision == "blocked":
                blocked.append("qc_decision_blocked")

        # 4. Global Publish Kill Switch (PUB-05, strictly fail-closed on unknown/missing state!)
        lock_state = read_publish_lock_state(db, self.settings)
        checks["publish_kill_switch"] = {
            "status": lock_state.status,
            "enabled": lock_state.locked,
            "reason": lock_state.reason,
            "verified_at_utc": lock_state.verified_at_utc,
        }
        if is_outbound_live and lock_state.locked:
            prefix = "publish_lock_unknown" if lock_state.status == "unknown" else "publish_kill_switch_enabled"
            blocked.append(f"{prefix}:{lock_state.reason}")
            recommended_status = PublishStatus.BLOCKED_EXTERNAL

        # 5. Channel publish_mode & Exact Artifact Hash Approval Gate
        channel_mode = channel.publish_mode if channel else PublishMode.LOCAL_DRAFT.value
        checks["channel_publish_mode"] = channel_mode
        if is_outbound_live and channel_mode == PublishMode.LOCAL_DRAFT.value:
            blocked.append("channel_publish_mode_is_LOCAL_DRAFT")

        approval = db.execute(
            select(Approval)
            .where(
                Approval.decision == "approved",
                Approval.artifact_sha256 == intent.artifact_sha256,
                Approval.entity_id.in_([intent.id, intent.production_id]),
                Approval.entity_type.in_(["publish_intent", "production"]),
            )
            .order_by(desc(Approval.created_at))
            .limit(1)
        ).scalar_one_or_none()
        checks["approval_hash_matched"] = approval is not None

        if is_outbound_live:
            auto_setting = db.get(LocalSetting, "system.automation_mode")
            auto_mode_val = str((auto_setting.value_json or {}).get("mode", "draft_only")) if auto_setting else "draft_only"
            can_auto_waive = (
                channel_mode == PublishMode.AUTO_WHERE_ALLOWED.value
                and auto_mode_val == "auto_publish_allowed"
                and account is not None
                and bool(account.auto_publish_allowed)
                and latest_qc is not None
                and bool(latest_qc.vlm_available)
                and bool(latest_qc.evidence_complete)
                and latest_qc.decision == "pass"
            )
            checks["auto_publish_eligible"] = can_auto_waive
            if approval is None and not can_auto_waive:
                if channel_mode == PublishMode.AUTO_WHERE_ALLOWED.value and latest_qc and not latest_qc.vlm_available:
                    blocked.append("vlm_unavailable_blocks_auto_publish_QC05")
                else:
                    blocked.append("missing_approval_matching_artifact_sha256")

        # 6. Platform Account Connection & Token Expiry Check (PUB-02)
        if is_outbound_live:
            if account is None:
                blocked.append("missing_platform_account")
                recommended_status = recommended_status or PublishStatus.BLOCKED_EXTERNAL
            else:
                checks["account_connection_status"] = account.connection_status
                checks["account_audit_status"] = account.audit_status
                checks["token_expired"] = is_token_expired(account.token_expires_at)
                if account.connection_status != "connected":
                    blocked.append(f"account_not_connected:{account.connection_status}")
                    recommended_status = recommended_status or PublishStatus.BLOCKED_EXTERNAL
                if not account.token_secret_ref:
                    blocked.append("account_missing_token_secret_ref")
                    recommended_status = recommended_status or PublishStatus.BLOCKED_EXTERNAL
                if is_token_expired(account.token_expires_at):
                    blocked.append("account_token_expired")
                    recommended_status = recommended_status or PublishStatus.BLOCKED_EXTERNAL

                # 7. TikTok Direct Content Posting API Gate (PUB-08)
                if plat == Platform.TIKTOK and use_direct_tiktok_api:
                    if account.audit_status != "audited":
                        blocked.append(f"tiktok_app_unaudited:{account.audit_status}")
                        recommended_status = recommended_status or PublishStatus.BLOCKED_EXTERNAL
                    if not intent.user_consent_confirmed:
                        blocked.append("tiktok_per_post_user_consent_required")
                        recommended_status = recommended_status or PublishStatus.NEEDS_CONSENT

        return PreflightResult(
            allowed=len(blocked) == 0,
            blocked_reasons=blocked,
            gate_checks=checks,
            recommended_status=recommended_status,
        )

    def _resolve_artifact_path(self, artifact: Artifact, override: Path | None = None) -> Path:
        if override is not None:
            return override
        return safe_resolve_under(self.settings.resolved_media_root, artifact.relative_path)

    def _next_attempt_number(self, db: Session, intent_id: str) -> int:
        last = db.execute(
            select(PublishAttempt.attempt_number)
            .where(PublishAttempt.publish_intent_id == intent_id)
            .order_by(desc(PublishAttempt.attempt_number))
            .limit(1)
        ).scalar_one_or_none()
        return int(last or 0) + 1

    def _record_attempt(
        self,
        db: Session,
        *,
        intent_id: str,
        dry_run: bool,
        outcome: str,
        http_status: int | None = None,
        remote_id: str | None = None,
        response_summary: dict[str, Any] | None = None,
    ) -> PublishAttempt:
        attempt = PublishAttempt(
            publish_intent_id=intent_id,
            attempt_number=self._next_attempt_number(db, intent_id),
            dry_run=dry_run,
            http_status=http_status,
            outcome=outcome,
            remote_id=remote_id,
            response_summary=sanitize_summary(response_summary or {}),
        )
        db.add(attempt)
        db.flush()
        return attempt

    def _ensure_transition_to_uploading(self, db: Session, intent: PublishIntent, actor: str) -> None:
        cur = PublishStatus(intent.status)
        if cur in (
            PublishStatus.DRAFT,
            PublishStatus.NEEDS_CONSENT,
            PublishStatus.BLOCKED_EXTERNAL,
            PublishStatus.FAILED,
        ):
            transition_publish_intent(db, intent, PublishStatus.SCHEDULED, actor=actor, reason="preflight_passed")
        if PublishStatus(intent.status) == PublishStatus.SCHEDULED:
            transition_publish_intent(db, intent, PublishStatus.UPLOADING, actor=actor, reason="upload_started")

    # ------------------------------------------------------------------
    # Execute Publication (Dry-Run Default + Retries + Kill-Switch Re-check)
    # ------------------------------------------------------------------

    def execute_publish(
        self,
        db: Session,
        intent_id: str,
        *,
        dry_run: bool = True,
        max_retries: int = 2,
        media_path: Path | None = None,
        poster_path: Path | None = None,
        extra: dict[str, Any] | None = None,
        actor: str = "publisher_outbox",
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> OutboxExecutionResult:
        """Execute a publish intent safely with pre-flight re-checks before every outbound call."""
        extra = dict(extra or {})
        intent = db.get(PublishIntent, intent_id)
        if intent is None:
            raise PublishPolicyError(f"PublishIntent '{intent_id}' not found")

        plat = Platform(intent.platform)
        adapter = self.get_adapter(plat)
        production = db.get(Production, intent.production_id)
        artifact = db.get(Artifact, intent.artifact_id)
        channel = db.get(ChannelProfile, production.channel_id) if production else None
        account = db.get(PlatformAccount, intent.account_id) if intent.account_id else None

        if artifact is None:
            raise PublishPolicyError(f"Artifact '{intent.artifact_id}' missing for PublishIntent '{intent.id}'")

        resolved_media = self._resolve_artifact_path(artifact, media_path)
        use_direct_tiktok_api = bool(extra.get("use_direct_api", False))

        # Idempotent short-circuit if already published
        cur_status = PublishStatus(intent.status)
        if cur_status in (PublishStatus.PUBLISHED, PublishStatus.USER_REPORTED_PUBLISHED):
            existing_post = db.execute(
                select(PlatformPost)
                .where(PlatformPost.publish_intent_id == intent.id)
                .order_by(desc(PlatformPost.created_at))
                .limit(1)
            ).scalar_one_or_none()
            return OutboxExecutionResult(
                intent_id=intent.id,
                platform=plat,
                status=cur_status,
                outcome="already_published",
                dry_run=dry_run,
                attempts=0,
                remote_id=existing_post.remote_video_id if existing_post else None,
                permalink=existing_post.permalink if existing_post else None,
                verified_via_api=bool(existing_post.verified_via_api) if existing_post else False,
            )

        # PUB-01: Pure in-memory Dry-Run — ZERO DB writes (no attempts, no jobs, no metrics, no audit) & ZERO network calls!
        if dry_run:
            preflight = self.evaluate_preflight_gates(
                db,
                intent,
                dry_run=True,
                media_path=resolved_media,
                use_direct_tiktok_api=use_direct_tiktok_api,
            )
            prepared = adapter.prepare_metadata(intent, production, channel, extra=extra)
            upload_res = adapter.upload(
                intent,
                account,
                resolved_media,
                prepared,
                dry_run=True,
                poster_path=poster_path,
                extra=extra,
            )
            masked_summary = sanitize_summary(
                {
                    "platform": plat.value,
                    "intent_id": intent.id,
                    "idempotency_key": intent.idempotency_key,
                    "channel_id": intent.channel_id,
                    "content_version": intent.content_version,
                    "schedule_occurrence_utc": (
                        intent.schedule_occurrence_utc.isoformat() if intent.schedule_occurrence_utc else None
                    ),
                    "headers": {"Authorization": "Bearer [REDACTED]", "Idempotency-Key": intent.idempotency_key},
                    "title": prepared.title,
                    "privacy_status": prepared.privacy_status,
                    "adapter_preview": upload_res.response_summary,
                }
            )
            in_memory_plan = {
                "persisted": False,
                "would_deliver_live": False,
                "preflight_dry_run_allowed": preflight.allowed,
                "blocked_reasons": preflight.blocked_reasons,
                "gate_checks": preflight.gate_checks,
                "target_slot": intent.intended_slot,
            }
            return OutboxExecutionResult(
                intent_id=intent.id,
                platform=plat,
                status=PublishStatus(intent.status),
                outcome="dry_run_ok",
                dry_run=True,
                attempts=0,
                verified_via_api=False,
                blocked_reasons=preflight.blocked_reasons,
                detail={
                    "persisted": False,
                    "plan": in_memory_plan,
                    "masked_request_summary": masked_summary,
                },
            )

        # Prepare metadata once
        prepared = adapter.prepare_metadata(intent, production, channel, extra=extra)

        # TikTok default Export & Approval Center (local only, zero outbound HTTP)
        if plat == Platform.TIKTOK and not use_direct_tiktok_api:
            preflight = self.evaluate_preflight_gates(
                db,
                intent,
                dry_run=False,
                media_path=resolved_media,
                use_direct_tiktok_api=False,
            )
            if not preflight.allowed:
                intent.error_message = "; ".join(preflight.blocked_reasons)
                self._record_attempt(
                    db,
                    intent_id=intent.id,
                    dry_run=False,
                    outcome="failed",
                    response_summary={"blocked_reasons": preflight.blocked_reasons},
                )
                return OutboxExecutionResult(
                    intent_id=intent.id,
                    platform=plat,
                    status=PublishStatus(intent.status),
                    outcome="policy_blocked",
                    dry_run=False,
                    attempts=1,
                    blocked_reasons=preflight.blocked_reasons,
                    detail=preflight.gate_checks,
                )

            export_res = adapter.upload(
                intent,
                account,
                resolved_media,
                prepared,
                dry_run=False,
                poster_path=poster_path,
                extra=extra,
            )
            intent.export_dir = export_res.export_dir
            intent.error_message = None
            if PublishStatus(intent.status) != PublishStatus.NEEDS_CONSENT:
                transition_publish_intent(
                    db, intent, PublishStatus.NEEDS_CONSENT, actor=actor, reason="tiktok_export_bundle_ready"
                )
            self._record_attempt(
                db,
                intent_id=intent.id,
                dry_run=False,
                outcome="export_ready",
                response_summary=export_res.response_summary,
            )
            return OutboxExecutionResult(
                intent_id=intent.id,
                platform=plat,
                status=PublishStatus.NEEDS_CONSENT,
                outcome="export_ready",
                dry_run=False,
                attempts=1,
                export_dir=export_res.export_dir,
                verified_via_api=False,
                detail=export_res.response_summary,
            )

        # Live outbound platform API loop — PRE-FLIGHT RE-CHECKED BEFORE EVERY ATTEMPT!
        attempts_made = 0
        max_total_attempts = max(1, 1 + max_retries)
        for attempt_idx in range(1, max_total_attempts + 1):
            preflight = self.evaluate_preflight_gates(
                db,
                intent,
                dry_run=False,
                media_path=resolved_media,
                use_direct_tiktok_api=use_direct_tiktok_api,
            )
            if not preflight.allowed:
                intent.error_message = "; ".join(preflight.blocked_reasons)
                target = preflight.recommended_status
                if target is not None and PublishStatus(intent.status) != target:
                    try:
                        transition_publish_intent(
                            db, intent, target, actor=actor, reason=preflight.blocked_reasons[0]
                        )
                    except ValueError:
                        pass
                self._record_attempt(
                    db,
                    intent_id=intent.id,
                    dry_run=False,
                    outcome="auth_blocked" if target == PublishStatus.BLOCKED_EXTERNAL else "failed",
                    response_summary={"blocked_reasons": preflight.blocked_reasons, "gates": preflight.gate_checks},
                )
                return OutboxExecutionResult(
                    intent_id=intent.id,
                    platform=plat,
                    status=PublishStatus(intent.status),
                    outcome="policy_blocked",
                    dry_run=False,
                    attempts=attempts_made,
                    blocked_reasons=preflight.blocked_reasons,
                    detail=preflight.gate_checks,
                )

            # Point-3 Authorization Gate: re-verify immediately before transport delivery!
            from services.publishers.fake_transport import FakePlatformPublisher, assert_outbound_publish_allowed

            check_publish_authorization(db, stage="pre_transport", dry_run=False, settings=self.settings)
            if not isinstance(adapter, FakePlatformPublisher):
                assert_outbound_publish_allowed(self.settings)

            self._ensure_transition_to_uploading(db, intent, actor=actor)
            attempts_made += 1

            try:
                upload_res: UploadResult = adapter.upload(
                    intent,
                    account,
                    resolved_media,
                    prepared,
                    dry_run=False,
                    poster_path=poster_path,
                    extra=extra,
                )
            except AuthBlockedError as err:
                intent.error_message = str(err)
                if account is not None and err.http_status in (401, 403):
                    account.connection_status = "reconnect_required" if err.http_status == 401 else "auth_error"
                transition_publish_intent(
                    db, intent, PublishStatus.BLOCKED_EXTERNAL, actor=actor, reason="auth_blocked"
                )
                self._record_attempt(
                    db,
                    intent_id=intent.id,
                    dry_run=False,
                    http_status=err.http_status,
                    outcome="auth_blocked",
                    response_summary={"error": str(err), **err.detail},
                )
                return OutboxExecutionResult(
                    intent_id=intent.id,
                    platform=plat,
                    status=PublishStatus.BLOCKED_EXTERNAL,
                    outcome="auth_blocked",
                    dry_run=False,
                    attempts=attempts_made,
                    blocked_reasons=[str(err)],
                    detail=err.detail,
                )
            except UnknownRemoteStateError as err:
                # PUB-03: NEVER blind retry! Persist UNKNOWN_REMOTE_STATE and require reconcile()
                intent.error_message = str(err)
                transition_publish_intent(
                    db, intent, PublishStatus.UNKNOWN_REMOTE_STATE, actor=actor, reason="unknown_remote_state"
                )
                self._record_attempt(
                    db,
                    intent_id=intent.id,
                    dry_run=False,
                    http_status=err.http_status,
                    remote_id=err.remote_id,
                    outcome="unknown_remote",
                    response_summary={"error": str(err), **err.detail},
                )
                return OutboxExecutionResult(
                    intent_id=intent.id,
                    platform=plat,
                    status=PublishStatus.UNKNOWN_REMOTE_STATE,
                    outcome="unknown_remote",
                    dry_run=False,
                    attempts=attempts_made,
                    remote_id=err.remote_id,
                    blocked_reasons=[str(err)],
                    detail=err.detail,
                )
            except RateLimitError as err:
                intent.error_message = str(err)
                delay = compute_backoff_seconds(attempt_idx, retry_after=err.retry_after_seconds)
                self._record_attempt(
                    db,
                    intent_id=intent.id,
                    dry_run=False,
                    http_status=err.http_status,
                    outcome="rate_limited",
                    response_summary={
                        "error": str(err),
                        "retry_after_seconds": err.retry_after_seconds,
                        "computed_backoff_seconds": delay,
                    },
                )
                if attempt_idx < max_total_attempts:
                    # Transition back to FAILED -> re-checked before next attempt (kill switch respected!)
                    transition_publish_intent(
                        db, intent, PublishStatus.FAILED, actor=actor, reason="rate_limited_retry_wait"
                    )
                    sleep_fn(delay)
                    continue
                transition_publish_intent(
                    db, intent, PublishStatus.FAILED, actor=actor, reason="rate_limit_retries_exhausted"
                )
                return OutboxExecutionResult(
                    intent_id=intent.id,
                    platform=plat,
                    status=PublishStatus.FAILED,
                    outcome="rate_limited",
                    dry_run=False,
                    attempts=attempts_made,
                    blocked_reasons=[str(err)],
                    detail={"backoff_seconds": delay},
                )
            except PublisherError as err:
                intent.error_message = str(err)
                self._record_attempt(
                    db,
                    intent_id=intent.id,
                    dry_run=False,
                    http_status=err.http_status,
                    outcome="failed",
                    response_summary={"error": str(err), "retryable": err.retryable, **err.detail},
                )
                if err.retryable and attempt_idx < max_total_attempts:
                    delay = compute_backoff_seconds(attempt_idx)
                    transition_publish_intent(
                        db, intent, PublishStatus.FAILED, actor=actor, reason="transient_error_retry_wait"
                    )
                    sleep_fn(delay)
                    continue
                transition_publish_intent(
                    db, intent, PublishStatus.FAILED, actor=actor, reason=err.code
                )
                return OutboxExecutionResult(
                    intent_id=intent.id,
                    platform=plat,
                    status=PublishStatus.FAILED,
                    outcome="failed",
                    dry_run=False,
                    attempts=attempts_made,
                    blocked_reasons=[str(err)],
                    detail=err.detail,
                )

            # Upload succeeded (PROCESSING or confirmed PUBLISHED)
            intent.error_message = None
            transition_publish_intent(
                db, intent, upload_res.status, actor=actor, reason=upload_res.outcome
            )
            self._record_attempt(
                db,
                intent_id=intent.id,
                dry_run=False,
                http_status=upload_res.http_status,
                outcome=upload_res.outcome,
                remote_id=upload_res.remote_id,
                response_summary=upload_res.response_summary,
            )

            if upload_res.remote_id:
                self._upsert_platform_post(
                    db,
                    intent=intent,
                    remote_id=upload_res.remote_id,
                    permalink=upload_res.permalink,
                    remote_status=upload_res.status.value,
                    verified_via_api=upload_res.verified_via_api,
                )

            return OutboxExecutionResult(
                intent_id=intent.id,
                platform=plat,
                status=upload_res.status,
                outcome=upload_res.outcome,
                dry_run=False,
                attempts=attempts_made,
                remote_id=upload_res.remote_id,
                permalink=upload_res.permalink,
                verified_via_api=upload_res.verified_via_api,
                detail=upload_res.response_summary,
            )

        # Unreachable safeguard
        return OutboxExecutionResult(
            intent_id=intent.id,
            platform=plat,
            status=PublishStatus(intent.status),
            outcome="failed",
            dry_run=False,
            attempts=attempts_made,
        )

    # ------------------------------------------------------------------
    # PUB-03: Reconciliation for UNKNOWN_REMOTE_STATE & PROCESSING
    # ------------------------------------------------------------------

    def reconcile_intent(
        self,
        db: Session,
        intent_id: str,
        *,
        actor: str = "publisher_reconciler",
    ) -> ReconcileResult:
        """Query remote platform state to safely resolve UNKNOWN_REMOTE_STATE or PROCESSING."""
        intent = db.get(PublishIntent, intent_id)
        if intent is None:
            raise PublishPolicyError(f"PublishIntent '{intent_id}' not found")
        account = db.get(PlatformAccount, intent.account_id) if intent.account_id else None
        if account is None:
            raise AuthBlockedError(f"Cannot reconcile PublishIntent '{intent_id}': no PlatformAccount linked")

        plat = Platform(intent.platform)
        adapter = self.get_adapter(plat)

        # Find most recent known remote_id from PlatformPost or PublishAttempt
        post = db.execute(
            select(PlatformPost)
            .where(PlatformPost.publish_intent_id == intent.id)
            .order_by(desc(PlatformPost.created_at))
            .limit(1)
        ).scalar_one_or_none()
        known_remote_id = post.remote_video_id if post else None
        if not known_remote_id:
            last_att = db.execute(
                select(PublishAttempt)
                .where(
                    PublishAttempt.publish_intent_id == intent.id,
                    PublishAttempt.remote_id.is_not(None),
                )
                .order_by(desc(PublishAttempt.attempt_number))
                .limit(1)
            ).scalar_one_or_none()
            known_remote_id = last_att.remote_id if last_att else None

        res = adapter.reconcile(intent, account, remote_id=known_remote_id)

        if PublishStatus(intent.status) != res.status:
            transition_publish_intent(
                db,
                intent,
                res.status,
                actor=actor,
                reason=f"reconciled:{res.remote_status or res.status.value}",
            )

        if res.found and res.remote_id:
            self._upsert_platform_post(
                db,
                intent=intent,
                remote_id=res.remote_id,
                permalink=res.permalink,
                remote_status=res.remote_status or res.status.value,
                verified_via_api=res.verified_via_api,
            )

        record_audit(
            db,
            action="publish_intent.reconciled",
            entity_type="publish_intent",
            entity_id=intent.id,
            actor=actor,
            new_state=res.status.value,
            detail={
                "found": res.found,
                "remote_id": res.remote_id,
                "safe_to_retry": res.safe_to_retry,
                "verified_via_api": res.verified_via_api,
            },
        )
        db.flush()
        return res

    @staticmethod
    def _upsert_platform_post(
        db: Session,
        *,
        intent: PublishIntent,
        remote_id: str,
        permalink: str | None,
        remote_status: str,
        verified_via_api: bool,
    ) -> PlatformPost:
        existing = db.execute(
            select(PlatformPost)
            .where(PlatformPost.publish_intent_id == intent.id)
            .limit(1)
        ).scalar_one_or_none()
        now = utcnow()
        if existing is None:
            post = PlatformPost(
                publish_intent_id=intent.id,
                production_id=intent.production_id,
                platform=intent.platform,
                account_id=intent.account_id,
                remote_video_id=remote_id,
                permalink=permalink,
                remote_status=remote_status,
                privacy_status=intent.privacy_status,
                verified_via_api=verified_via_api,
                published_at=now if verified_via_api else None,
            )
            db.add(post)
            db.flush()
            return post

        existing.remote_video_id = remote_id
        if permalink:
            existing.permalink = permalink
        existing.remote_status = remote_status
        existing.verified_via_api = verified_via_api
        if verified_via_api and existing.published_at is None:
            existing.published_at = now
        db.flush()
        return existing
