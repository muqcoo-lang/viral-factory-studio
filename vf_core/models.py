"""Complete 27-table PostgreSQL relational schema for Viral Factory AI Studio.

All timestamps are stored in UTC (`timezone=True`). Sensitive credentials are NEVER stored
in plaintext in the database — only encrypted vault references (`token_secret_ref`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from vf_core.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> str:
    return str(uuid.uuid4())


# 1. local_settings
class LocalSetting(Base):
    __tablename__ = "local_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 2. channel_profiles
class ChannelProfile(Base):
    __tablename__ = "channel_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    brand_name: Mapped[str] = mapped_column(String(120), nullable=False)
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="en-US")
    audience: Mapped[str] = mapped_column(String(240), nullable=False, default="Global curious short-form viewers")
    niches: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    allowed_topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    blocked_topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    brand_palette: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    typeface: Mapped[str] = mapped_column(String(120), nullable=False, default="Segoe UI")
    content_format: Mapped[str] = mapped_column(String(64), nullable=False, default="mechanical_loop_3d")
    duration_min_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    duration_max_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=35)
    voice_id: Mapped[str | None] = mapped_column(String(120), nullable=True)  # None => silent/non-verbal
    music_policy: Mapped[str] = mapped_column(String(64), nullable=False, default="procedural_royalty_free")
    quality_policy: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    daily_publish_cap: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    publish_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="LOCAL_DRAFT")
    schedule_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    ai_disclosure_policy: Mapped[str] = mapped_column(String(64), nullable=False, default="disclose_realistic_and_synthetic")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 3. platform_accounts
class PlatformAccount(Base):
    __tablename__ = "platform_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channel_profiles.id", ondelete="SET NULL"), nullable=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)  # youtube, instagram, tiktok
    external_account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(180), nullable=False)
    login_method: Mapped[str] = mapped_column(String(64), nullable=False, default="oauth2_pkce")
    scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    token_secret_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    audit_status: Mapped[str] = mapped_column(String(48), nullable=False, default="unaudited")
    connection_status: Mapped[str] = mapped_column(String(32), nullable=False, default="disconnected")
    auto_publish_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("platform", "external_account_id", name="uq_platform_external_account"),
    )


# 4. model_registry
class ModelRegistry(Base):
    __tablename__ = "model_registry"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider: Mapped[str] = mapped_column(String(48), nullable=False, default="lemonade")
    recipe: Mapped[str] = mapped_column(String(48), nullable=False, default="llamacpp")
    checkpoint: Mapped[str | None] = mapped_column(String(300), nullable=True)
    size_gb: Mapped[float | None] = mapped_column(Float, nullable=True)
    context_length: Mapped[int] = mapped_column(Integer, nullable=False, default=8192)
    supports_json: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    supports_vision: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    local_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    downloaded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    vram_profile_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_test_status: Mapped[str] = mapped_column(String(32), nullable=False, default="untested")
    last_test_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 5. agent_definitions
class AgentDefinition(Base):
    __tablename__ = "agent_definitions"

    role: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    default_model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    requires_vision: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.3)
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=2048)
    timeout_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    schema_path: Mapped[str] = mapped_column(String(240), nullable=False)
    active_prompt_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 6. prompt_versions
class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    agent_role: Mapped[str] = mapped_column(ForeignKey("agent_definitions.role", ondelete="CASCADE"), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_by_user: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("agent_role", "version", name="uq_agent_prompt_version"),)


# 7. trend_signals
class TrendSignal(Base):
    __tablename__ = "trend_signals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    topic: Mapped[str] = mapped_column(String(240), nullable=False)
    source: Mapped[str] = mapped_column(String(120), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    region: Mapped[str] = mapped_column(String(16), nullable=False, default="GLOBAL")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    metric_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    permission_status: Mapped[str] = mapped_column(String(32), nullable=False, default="allowed")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="new")  # new, saved, rejected, evergreen
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    raw_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


# 8. content_ideas
class ContentIdea(Base):
    __tablename__ = "content_ideas"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channel_profiles.id", ondelete="CASCADE"), nullable=False)
    trend_signal_id: Mapped[str | None] = mapped_column(ForeignKey("trend_signals.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    hook_promise: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    novelty_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="proposed")  # proposed, selected, rejected
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 9. productions
class Production(Base):
    __tablename__ = "productions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channel_profiles.id", ondelete="RESTRICT"), nullable=False)
    idea_id: Mapped[str | None] = mapped_column(ForeignKey("content_ideas.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    brief_text: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="mechanical_loop_3d")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en-US")
    target_duration_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    render_profile: Mapped[str] = mapped_column(String(32), nullable=False, default="balanced")
    engine_type: Mapped[str] = mapped_column(String(32), nullable=False, default="blender_3d")
    template_name: Mapped[str] = mapped_column(String(64), nullable=False, default="mechanical_loop")
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="IDEA", index=True)
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_revisions: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    strategy_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    master_artifact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    poster_artifact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 10. production_revisions
class ProductionRevision(Base):
    __tablename__ = "production_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    production_id: Mapped[str] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_revision_id: Mapped[str | None] = mapped_column(ForeignKey("production_revisions.id", ondelete="SET NULL"), nullable=True)
    target_stage: Mapped[str] = mapped_column(String(48), nullable=False, default="full")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    script_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    storyboard_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    scene_dsl_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    master_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("production_id", "revision_number", name="uq_production_revision_num"),
    )


# 11. jobs
class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    production_id: Mapped[str | None] = mapped_column(ForeignKey("productions.id", ondelete="SET NULL"), nullable=True, index=True)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)  # full_pipeline, render_3d, render_2d, qc, revision, publish, analytics
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED", index=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    progress_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    frames_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    frames_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    eta_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)  # Only populated from real frame rate measurements
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    requires_gpu: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fence_token: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    queue_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wait_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    active_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    child_pids_json: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    work_dir: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_trigger: Mapped[str] = mapped_column(String(48), nullable=False, default="manual")
    qc_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_jobs_queue_claim", "status", "priority", "created_at"),
    )


# 12. job_attempts
class JobAttempt(Base):
    __tablename__ = "job_attempts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RUNNING")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    peak_vram_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_class: Mapped[str | None] = mapped_column(String(32), nullable=True)  # transient, permanent
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


# 13. job_events
class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True, index=True)
    production_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# 14. artifacts
class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    production_id: Mapped[str] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    artifact_type: Mapped[str] = mapped_column(String(48), nullable=False)  # master_mp4, variant_youtube, poster_png, blend_project, scene_json, subtitles_srt, qc_json, rights_json, etc.
    relative_path: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    parent_artifact_id: Mapped[str | None] = mapped_column(ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 15. asset_licenses
class AssetLicense(Base):
    __tablename__ = "asset_licenses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    asset_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    asset_type: Mapped[str] = mapped_column(String(48), nullable=False)  # procedural_mesh, font, sfx, music, hdri, model_weight, tts_voice, user_upload
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    license_spdx: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attribution_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attribution_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    commercial_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    derivative_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_uncertain: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 16. qc_reports
class QCReport(Base):
    __tablename__ = "qc_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    production_id: Mapped[str] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    technical_pass: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rights_pass: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    policy_pass: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    vlm_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    creative_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    viral_heuristic_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)  # pass, revise, needs_review, blocked
    recommended_fix_stage: Mapped[str | None] = mapped_column(String(48), nullable=True)
    technical_metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    viral_breakdown_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    sampled_frames_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# 17. qc_findings
class QCFinding(Base):
    __tablename__ = "qc_findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    qc_report_id: Mapped[str] = mapped_column(ForeignKey("qc_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(48), nullable=False)  # technical, visual, audio, subtitle, rights, policy, originality, viral
    severity: Mapped[str] = mapped_column(String(24), nullable=False)  # info, minor, major, critical
    timestamp_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frame_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    fix_stage: Mapped[str] = mapped_column(String(48), nullable=False)  # script, scene, audio, editing, encode, rights
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


# 18. publish_intents
class PublishIntent(Base):
    __tablename__ = "publish_intents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    production_id: Mapped[str] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), nullable=False, index=True)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id", ondelete="RESTRICT"), nullable=False)
    artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str | None] = mapped_column(ForeignKey("platform_accounts.id", ondelete="SET NULL"), nullable=True)
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channel_profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    content_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    schedule_occurrence_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    intended_slot: Mapped[str] = mapped_column(String(64), nullable=False)  # ISO UTC slot or 'manual'
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="LOCAL_DRAFT")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT", index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    privacy_status: Mapped[str] = mapped_column(String(32), nullable=False, default="private")
    ai_disclosure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sponsor_disclosure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    user_consent_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    export_dir: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("platform", "account_id", "artifact_sha256", "intended_slot", name="uq_publish_intent_slot"),
        UniqueConstraint("channel_id", "content_version", "schedule_occurrence_utc", name="uq_publish_channel_version_occurrence"),
    )


# 19. publish_attempts
class PublishAttempt(Base):
    __tablename__ = "publish_attempts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    publish_intent_id: Mapped[str] = mapped_column(ForeignKey("publish_intents.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str] = mapped_column(String(48), nullable=False)  # dry_run_ok, uploaded, processing, published, rate_limited, auth_blocked, unknown_remote, failed
    remote_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    response_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 20. platform_posts
class PlatformPost(Base):
    __tablename__ = "platform_posts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    publish_intent_id: Mapped[str] = mapped_column(ForeignKey("publish_intents.id", ondelete="CASCADE"), nullable=False)
    production_id: Mapped[str] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    remote_video_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    permalink: Mapped[str | None] = mapped_column(String(500), nullable=True)
    remote_status: Mapped[str] = mapped_column(String(48), nullable=False)
    privacy_status: Mapped[str] = mapped_column(String(32), nullable=False, default="private")
    verified_via_api: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 21. metric_snapshots
class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    platform_post_id: Mapped[str | None] = mapped_column(ForeignKey("platform_posts.id", ondelete="CASCADE"), nullable=True, index=True)
    production_id: Mapped[str | None] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), nullable=True, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    remote_video_id: Mapped[str] = mapped_column(String(160), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)  # NULL = N/A (never coerced to 0)
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="count")
    source: Mapped[str] = mapped_column(String(64), nullable=False)  # youtube_analytics_api, instagram_insights, manual_csv, unavailable
    period: Mapped[str] = mapped_column(String(32), nullable=False, default="24h")  # 1h, 6h, 24h, 72h, 7d
    is_cumulative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    api_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    definition_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    availability_status: Mapped[str] = mapped_column(String(32), nullable=False, default="available")  # available, unavailable, deleted_or_private, blocked_external
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# 22. experiments
class Experiment(Base):
    __tablename__ = "experiments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channel_profiles.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    variable_name: Mapped[str] = mapped_column(String(64), nullable=False)  # hook_style, duration_band, camera_style, pacing, post_slot
    control_value: Mapped[str] = mapped_column(String(120), nullable=False)
    variant_value: Mapped[str] = mapped_column(String(120), nullable=False)
    target_metric: Mapped[str] = mapped_column(String(64), nullable=False, default="views_72h")
    min_sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    current_sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")  # draft, active, concluded, rolled_back
    result_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 23. strategy_versions
class StrategyVersion(Base):
    __tablename__ = "strategy_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channel_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_version_id: Mapped[str | None] = mapped_column(ForeignKey("strategy_versions.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="proposed")  # proposed, active, rolled_back, archived
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    evidence_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("channel_id", "version_number", name="uq_channel_strategy_version"),)


# 24. approvals
class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)  # production, publish_intent, prompt_version, strategy_version
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)  # approved, rejected
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="local_studio_user")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 25. audit_events
class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    action: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    old_state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new_state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# 26. service_health
class ServiceHealth(Base):
    __tablename__ = "service_health"

    service_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # healthy, degraded, down, unconfigured
    endpoint: Mapped[str | None] = mapped_column(String(240), nullable=True)
    version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 27. backup_records
class BackupRecord(Base):
    __tablename__ = "backup_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    archive_path: Mapped[str] = mapped_column(String(500), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    includes_media: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    includes_encrypted_secrets: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    verified_restore: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --- Story Engine & Turkish Voice Upgrade Tables (28..33) ---


# 28. story_series
class StorySeries(Base):
    __tablename__ = "story_series"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channel_profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    slug: Mapped[str] = mapped_column(String(96), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    genre: Mapped[str] = mapped_column(String(48), nullable=False, default="mystery_thriller")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr-TR")
    premise: Mapped[str] = mapped_column(Text, nullable=False)
    style_bible_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    world_rules_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    timeline_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    inventory_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    unresolved_questions_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    revealed_facts_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    canonical_branch: Mapped[str] = mapped_column(String(64), nullable=False, default="root")
    current_season: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    current_episode: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    vote_policy_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=lambda: {
            "window_hours": 24,
            "tie_breaker": "editorial_default_A",
            "no_vote_default": "A",
            "dedupe_per_platform_voter": True,
            "ignore_ambiguous_comments": True,
        },
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 29. story_characters
class StoryCharacter(Base):
    __tablename__ = "story_characters"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    series_id: Mapped[str] = mapped_column(ForeignKey("story_series.id", ondelete="CASCADE"), nullable=False, index=True)
    character_key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="protagonist")
    age_range: Mapped[str] = mapped_column(String(32), nullable=False, default="25-32")
    appearance_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    voice_engine: Mapped[str] = mapped_column(String(48), nullable=False, default="ema_lightning")
    voice_id: Mapped[str] = mapped_column(String(120), nullable=False, default="tr_narrator_dramatic")
    voice_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    voice_params_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reference_sheet_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    goals_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    relationships_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    state_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("series_id", "character_key", name="uq_series_character_key"),)


# 30. story_episodes
class StoryEpisode(Base):
    __tablename__ = "story_episodes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    series_id: Mapped[str] = mapped_column(ForeignKey("story_series.id", ondelete="CASCADE"), nullable=False, index=True)
    production_id: Mapped[str | None] = mapped_column(ForeignKey("productions.id", ondelete="SET NULL"), nullable=True, index=True)
    season_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    episode_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    branch_key: Mapped[str] = mapped_column(String(64), nullable=False, default="root")
    parent_episode_id: Mapped[str | None] = mapped_column(ForeignKey("story_episodes.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    genre: Mapped[str] = mapped_column(String(48), nullable=False, default="mystery_thriller")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr-TR")
    target_duration_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=75)
    hook_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recap_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    script_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    storyboard_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    choice_a_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    choice_b_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    choice_a_continuation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    choice_b_continuation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    voting_status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")  # draft, voting_open, voting_closed, branch_locked
    voting_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    winning_branch: Mapped[str | None] = mapped_column(String(16), nullable=True)  # A or B
    branch_locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    vote_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    platform_post_ids_json: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    continuity_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("series_id", "season_number", "episode_number", "branch_key", name="uq_series_ep_branch"),
    )


# 31. story_shots
class StoryShot(Base):
    __tablename__ = "story_shots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    episode_id: Mapped[str] = mapped_column(ForeignKey("story_episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    shot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    shot_index: Mapped[int] = mapped_column(Integer, nullable=False)
    environment_key: Mapped[str] = mapped_column(String(64), nullable=False)
    framing: Mapped[str] = mapped_column(String(48), nullable=False, default="medium")
    camera_motion: Mapped[str] = mapped_column(String(48), nullable=False, default="slow_push_in")
    lighting_preset: Mapped[str] = mapped_column(String(48), nullable=False, default="mountain_night_amber")
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)
    action_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    character_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    dialogue_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    asset_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    animation_clips_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    sfx_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    continuity_in_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    continuity_out_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    render_settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    risk_flags_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    render_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")  # pending, animatic, rendered, failed
    clip_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    clip_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    poster_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("episode_id", "shot_id", name="uq_episode_shot_id"),)


# 32. audience_votes
class AudienceVote(Base):
    __tablename__ = "audience_votes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    episode_id: Mapped[str] = mapped_column(ForeignKey("story_episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)  # youtube, instagram, tiktok, manual, simulation
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # official_api, manual_entry, simulation
    voter_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    raw_comment_sanitized: Mapped[str | None] = mapped_column(String(400), nullable=True)
    parsed_choice: Mapped[str] = mapped_column(String(16), nullable=False)  # A, B, AMBIGUOUS, INVALID
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(96), nullable=True)
    is_simulation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 33. voice_jobs
class VoiceJob(Base):
    __tablename__ = "voice_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    episode_id: Mapped[str | None] = mapped_column(ForeignKey("story_episodes.id", ondelete="SET NULL"), nullable=True, index=True)
    scene_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    line_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    character_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    engine_name: Mapped[str] = mapped_column(String(48), nullable=False)
    voice_id: Mapped[str] = mapped_column(String(120), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr")
    text_original: Mapped[str] = mapped_column(Text, nullable=False)
    text_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    emotion: Mapped[str] = mapped_column(String(48), nullable=False, default="calm_mystery")
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    speed: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    applied_params_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    cache_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    wav_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    wav_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    word_timings_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    asr_wer: Mapped[float | None] = mapped_column(Float, nullable=True)
    asr_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --- VIRAL FACTORY AI 3.0 — CREATOR STUDIO TABLES (34..43) ---


# 34. voice_profiles
class VoiceProfile(Base):
    __tablename__ = "voice_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(96), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="user_clone")  # builtin, user_clone, licensed_actor
    engine_name: Mapped[str] = mapped_column(String(48), nullable=False, default="chatterbox_v3")
    engine_version: Mapped[str] = mapped_column(String(48), nullable=False, default="0.1.7")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr")
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    consent_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_statement: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    permission_scope: Mapped[str] = mapped_column(String(32), nullable=False, default="personal")  # personal, commercial
    allow_in_automation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    default_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    default_speed: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    emotion_presets_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    character_mapping_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    pronunciation_overrides_json: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    preview_wav_paths_json: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 35. voice_samples
class VoiceSample(Base):
    __tablename__ = "voice_samples"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(ForeignKey("voice_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(96), nullable=False, default="primary")
    emotion_tag: Mapped[str] = mapped_column(String(48), nullable=False, default="dogal_anlatici")
    wav_path: Mapped[str] = mapped_column(String(500), nullable=False)
    wav_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False, default=24000)
    snr_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    clipped_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="microphone")  # microphone, file_import, test_fixture
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 36. trend_sources
class TrendSource(Base):
    __tablename__ = "trend_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    adapter_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False, default="discovery")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    requires_api_key: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    health_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    quota_status_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    ttl_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 37. trend_snapshots
class TrendSnapshot(Base):
    __tablename__ = "trend_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    observed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    published_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    title: Mapped[str] = mapped_column(String(320), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    region: Mapped[str] = mapped_column(String(16), nullable=False, default="TR")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr")
    query_text: Mapped[str | None] = mapped_column(String(160), nullable=True)
    metric_name: Mapped[str] = mapped_column(String(48), nullable=False, default="relative_interest")
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    available_metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    license_or_terms: Mapped[str] = mapped_column(String(120), nullable=False, default="public_feed")
    freshness_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.65)
    raw_snippet_sanitized: Mapped[str | None] = mapped_column(Text, nullable=True)


# 38. topic_candidates
class TopicCandidate(Base):
    __tablename__ = "topic_candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    cluster_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(260), nullable=False)
    region: Mapped[str] = mapped_column(String(16), nullable=False, default="TR")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr")
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="science_mystery")
    is_evergreen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recommended_format: Mapped[str] = mapped_column(String(32), nullable=False, default="SINGLE")
    why_trending: Mapped[str] = mapped_column(Text, nullable=False)
    momentum_status: Mapped[str] = mapped_column(String(32), nullable=False, default="first_observation_only")
    momentum_delta_per_hour: Mapped[float | None] = mapped_column(Float, nullable=True)
    snapshot_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    opportunity_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    score_breakdown_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    angles_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    source_urls_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    risk_flags_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    estimated_cost_label: Mapped[str] = mapped_column(String(64), nullable=False, default="Yerel GPU · Ücretsiz")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="candidate")
    dismiss_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 39. automation_rules
class AutomationRule(Base):
    __tablename__ = "automation_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    mode: Mapped[str] = mapped_column(String(40), nullable=False, default="MANUAL")
    scheduler_backend: Mapped[str] = mapped_column(String(24), nullable=False, default="native")
    schedule_type: Mapped[str] = mapped_column(String(32), nullable=False, default="daily")
    schedule_spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    timezone_iana: Mapped[str] = mapped_column(String(64), nullable=False, default="Europe/Istanbul")
    next_run_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_run_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    account_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channel_profiles.id", ondelete="SET NULL"), nullable=True)
    content_type_mix_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=lambda: {"SINGLE": 1, "STORY_EPISODE": 1})
    trend_sources_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    topic_policy_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr-TR")
    voice_profile_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    duration_range_json: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False, default=lambda: {"min": 40, "max": 85})
    visual_style: Mapped[str] = mapped_column(String(48), nullable=False, default="stylized_3d_cinematic")
    qc_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=88.0)
    trend_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=70.0)
    trend_confidence_min: Mapped[float] = mapped_column(Float, nullable=False, default=0.6)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    quiet_hours_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=lambda: {"start": "23:30", "end": "07:30"})
    blackout_dates_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    max_per_day: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    missed_run_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="skip")
    start_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 40. automation_runs
class AutomationRun(Base):
    __tablename__ = "automation_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    rule_id: Mapped[str] = mapped_column(ForeignKey("automation_rules.id", ondelete="CASCADE"), nullable=False, index=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    scheduled_for_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
    is_simulation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dispatched_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("rule_id", "scheduled_for_utc", "rule_version", name="uq_automation_rule_slot_version"),)


# 44. queue_capacity_leases — Machine-wide DB capacity lock + monotonic fence_token + global queue pause
class QueueCapacityLease(Base):
    __tablename__ = "queue_capacity_leases"

    slot_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    owner_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    fence_token: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    child_pids_json: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    acquired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queue_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    queue_pause_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 45. oauth_pending_states — Durable, single-use, session-bound OAuth PKCE state (survives restart/multi-process)
class OAuthPendingState(Base):
    __tablename__ = "oauth_pending_states"

    state: Mapped[str] = mapped_column(String(128), primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    login_method: Mapped[str] = mapped_column(String(48), nullable=False, default="oauth2_pkce")
    redirect_uri: Mapped[str] = mapped_column(String(500), nullable=False)
    session_actor: Mapped[str] = mapped_column(String(128), nullable=False, default="local_studio_user")
    session_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    verifier_secret_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# 46. library_delete_journals — Recoverable audit & compensation log for permanent deletes
class LibraryDeleteJournal(Base):
    __tablename__ = "library_delete_journals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    bundle_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="local_studio_user")
    phase: Mapped[str] = mapped_column(String(32), nullable=False, default="planned")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    reclaimed_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    planned_files_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    deleted_files_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    skipped_files_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    failed_files_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# 47. video_drafts — Guided Manual/Assisted/Auto Wizard drafts & reusable presets (never auto-starts render!)
class VideoDraft(Base):
    __tablename__ = "video_drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    title: Mapped[str] = mapped_column(String(240), nullable=False, default="Yeni Video Taslağı")
    control_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="manual")  # manual, assisted, auto
    channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    step_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_preset: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    locked_fields_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 41. publish_bundles
class PublishBundle(Base):
    __tablename__ = "publish_bundles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    content_type: Mapped[str] = mapped_column(String(32), nullable=False, default="SINGLE")
    source_entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="tr-TR")
    video_path: Mapped[str] = mapped_column(String(500), nullable=False)
    video_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    resolution: Mapped[str] = mapped_column(String(32), nullable=False, default="1080x1920")
    cover_candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    selected_cover_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    selected_cover_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    banner_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    platform_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    ai_disclosure_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    rights_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    qc_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    export_zip_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # ONARIM.md Section 5: Independent archive / favorite / trash / collection / file-integrity states
    project_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_favorite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_trashed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trash_origin_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    collection_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tags_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    missing_file: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 42. dependency_manifests
class DependencyManifestEntry(Base):
    __tablename__ = "dependency_manifests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    component_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(140), nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    detected_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detected_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    required_min_version: Mapped[str | None] = mapped_column(String(48), nullable=True)
    license_name: Mapped[str] = mapped_column(String(120), nullable=False, default="Unknown")
    download_size_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expected_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    smoke_test_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remediation_tr: Mapped[str | None] = mapped_column(Text, nullable=True)


# 43. install_jobs
class InstallJob(Base):
    __tablename__ = "install_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    component_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, default="install")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    progress_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    user_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    log_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
