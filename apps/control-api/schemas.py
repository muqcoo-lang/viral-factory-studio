"""Strict Pydantic v2 request/response contracts for Viral Factory AI Control API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class PaginationMeta(BaseModel):
    page: int
    page_size: int
    total_items: int
    total_pages: int


class ChannelCreate(BaseModel):
    brand_name: str = Field(..., min_length=2, max_length=120)
    locale: str = Field(default="en-US", max_length=16)
    audience: str = Field(default="Global curious short-form viewers", max_length=240)
    niches: list[str] = Field(default_factory=list, max_length=15)
    allowed_topics: list[str] = Field(default_factory=list, max_length=30)
    blocked_topics: list[str] = Field(default_factory=list, max_length=30)
    brand_palette: dict[str, str] = Field(default_factory=dict)
    typeface: str = Field(default="Segoe UI", max_length=120)
    content_format: str = Field(default="mechanical_loop_3d", max_length=64)
    duration_min_sec: int = Field(default=15, ge=5, le=60)
    duration_max_sec: int = Field(default=35, ge=10, le=90)
    voice_id: str | None = Field(default=None, max_length=120)
    music_policy: str = Field(default="procedural_royalty_free", max_length=64)
    quality_policy: dict[str, Any] = Field(default_factory=lambda: {"creative_min": 85, "viral_min": 88, "max_revisions": 3})
    daily_publish_cap: int = Field(default=1, ge=0, le=20)
    publish_mode: str = Field(default="LOCAL_DRAFT", pattern=r"^(LOCAL_DRAFT|APPROVAL_REQUIRED|AUTO_WHERE_ALLOWED)$")
    schedule_json: dict[str, Any] = Field(default_factory=lambda: {"timezone": "Europe/Istanbul", "daily_slots": ["19:30"]})
    ai_disclosure_policy: str = Field(default="disclose_realistic_and_synthetic", max_length=64)


class ChannelUpdate(BaseModel):
    brand_name: str | None = Field(default=None, min_length=2, max_length=120)
    locale: str | None = Field(default=None, max_length=16)
    audience: str | None = Field(default=None, max_length=240)
    niches: list[str] | None = None
    allowed_topics: list[str] | None = None
    blocked_topics: list[str] | None = None
    brand_palette: dict[str, str] | None = None
    typeface: str | None = None
    content_format: str | None = None
    duration_min_sec: int | None = Field(default=None, ge=5, le=60)
    duration_max_sec: int | None = Field(default=None, ge=10, le=90)
    voice_id: str | None = None
    music_policy: str | None = None
    quality_policy: dict[str, Any] | None = None
    daily_publish_cap: int | None = Field(default=None, ge=0, le=20)
    publish_mode: str | None = Field(default=None, pattern=r"^(LOCAL_DRAFT|APPROVAL_REQUIRED|AUTO_WHERE_ALLOWED)$")
    schedule_json: dict[str, Any] | None = None
    ai_disclosure_policy: str | None = None
    is_active: bool | None = None
    confirm_critical_change: bool = False


class ProductionCreate(BaseModel):
    channel_id: str | None = None
    title: str = Field(..., min_length=3, max_length=240)
    brief_text: str = Field(..., min_length=5, max_length=4000)
    category: str = Field(default="mechanical_loop_3d", max_length=64)
    language: str = Field(default="en-US", max_length=16)
    target_duration_sec: int = Field(default=20, ge=5, le=60)
    render_profile: str = Field(default="balanced", pattern=r"^(preview|balanced|premium)$")
    engine_type: str = Field(default="blender_3d", pattern=r"^(blender_3d|animation_2d|hybrid)$")
    template_name: str = Field(
        default="mechanical_loop",
        pattern=r"^(mechanical_loop|marble_physics|planet_scale|miniature_diorama|robot_story|exploded_assembly|kinetic_typography|science_explainer)$",
    )
    seed: int = Field(default=42, ge=1, le=2147483647)
    use_llm: bool = True
    voice_mode: str = Field(default="non_verbal", pattern=r"^(non_verbal|local_tts)$")
    priority: int = Field(default=50, ge=1, le=100)
    idempotency_key: str | None = Field(default=None, max_length=128)


class BatchProductionCreate(BaseModel):
    items: list[ProductionCreate] = Field(..., min_length=1, max_length=20)


class ProductionUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=240)
    brief_text: str | None = Field(default=None, min_length=5, max_length=4000)
    script_json: dict[str, Any] | None = None
    storyboard_json: dict[str, Any] | None = None


class ProductionReviseRequest(BaseModel):
    target_stage: str = Field(default="scene", pattern=r"^(full|script|storyboard|scene|audio|editing|encode)$")
    reason: str = Field(..., min_length=3, max_length=1000)
    seed_offset: int = Field(default=1, ge=0, le=10000)


class ApprovalCreate(BaseModel):
    entity_type: str = Field(..., pattern=r"^(production|publish_intent|prompt_version|strategy_version)$")
    entity_id: str
    artifact_sha256: str | None = None
    decision: str = Field(..., pattern=r"^(approved|rejected)$")
    notes: str | None = Field(default=None, max_length=1000)


class SettingPatch(BaseModel):
    value_json: dict[str, Any]
    confirm_critical_change: bool = False


class KillSwitchRequest(BaseModel):
    enabled: bool = True
    reason: str = Field(default="Kullanıcı acil yayın durdurma komutu", max_length=500)


class TrendManualCreate(BaseModel):
    topic: str = Field(..., min_length=3, max_length=240)
    source: str = Field(default="user_manual", max_length=120)
    source_url: str | None = Field(default=None, max_length=500)
    region: str = Field(default="GLOBAL", max_length=16)
    language: str = Field(default="en", max_length=16)
    evidence_text: str | None = Field(default=None, max_length=2000)


class TrendPatch(BaseModel):
    status: str = Field(..., pattern=r"^(new|saved|rejected|evergreen)$")


class PromptVersionCreate(BaseModel):
    version: str = Field(..., min_length=3, max_length=32)
    content: str = Field(..., min_length=20, max_length=16000)
    notes: str | None = Field(default=None, max_length=500)
    approved_by_user: bool = False


class AgentPatch(BaseModel):
    default_model_id: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    max_tokens: int | None = Field(default=None, ge=64, le=16384)
    timeout_sec: int | None = Field(default=None, ge=10, le=600)
    enabled: bool | None = None


class PublishIntentCreate(BaseModel):
    production_id: str
    platform: str = Field(..., pattern=r"^(youtube|instagram|tiktok)$")
    account_id: str | None = None
    intended_slot: str = Field(default="manual", max_length=64)
    title: str = Field(..., min_length=3, max_length=240)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=30)
    privacy_status: str = Field(default="private", pattern=r"^(private|unlisted|public)$")
    ai_disclosure: bool = True
    sponsor_disclosure: bool = False
    user_consent_confirmed: bool = False
    scheduled_for: datetime | None = None


class PublishExecuteRequest(BaseModel):
    dry_run: bool = True
    confirm_live_upload: bool = False


class MarkUserPublishedRequest(BaseModel):
    permalink: str | None = Field(default=None, max_length=500)
    remote_video_id: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=500)


class AccountConnectRequest(BaseModel):
    channel_id: str | None = None
    login_method: str = Field(default="oauth2_pkce", max_length=64)
    display_name: str | None = None


class ExperimentCreate(BaseModel):
    channel_id: str
    name: str = Field(..., min_length=3, max_length=180)
    hypothesis: str = Field(..., min_length=10, max_length=1000)
    variable_name: str = Field(..., pattern=r"^(hook_style|duration_band|camera_style|pacing|template_rotation|post_slot)$")
    control_value: str = Field(..., min_length=1, max_length=120)
    variant_value: str = Field(..., min_length=1, max_length=120)
    target_metric: str = Field(default="views_72h", max_length=64)
    min_sample_size: int = Field(default=10, ge=3, le=500)


class BackupCreateRequest(BaseModel):
    include_media: bool = False
    include_encrypted_secrets: bool = False
    confirm_encrypted_secrets: bool = False


class LicenseCreate(BaseModel):
    asset_id: str = Field(..., min_length=3, max_length=128)
    asset_type: str = Field(..., max_length=48)
    name: str = Field(..., min_length=2, max_length=200)
    source_url: str | None = None
    license_spdx: str = Field(..., max_length=80)
    version: str | None = None
    sha256: str | None = None
    attribution_required: bool = False
    attribution_text: str | None = None
    commercial_allowed: bool = False
    derivative_allowed: bool = False
    license_uncertain: bool = True
    notes: str | None = None
