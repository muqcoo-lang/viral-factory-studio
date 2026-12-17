"""Idempotent database bootstrap seeding for Viral Factory AI Studio."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vf_core.config import get_settings
from vf_core.models import (
    AgentDefinition,
    AssetLicense,
    ChannelProfile,
    LocalSetting,
    ModelRegistry,
    PromptVersion,
    StrategyVersion,
)

DEFAULT_SETTINGS: dict[str, tuple[dict[str, Any], str]] = {
    "system.automation_mode": (
        {"mode": "draft_only", "production_paused": False},
        "Genel otomasyon modu: off | draft_only | auto_produce | auto_publish_allowed",
    ),
    "system.publish_kill_switch": (
        {"enabled": True, "reason": "Varsayılan ilk kurulum güvenliği — canlı yayın kapalı"},
        "Acil yayın durdurma anahtarı",
    ),
    "system.schedule": (
        {
            "timezone": "Europe/Istanbul",
            "production_days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            "production_window_start": "09:00",
            "production_window_end": "23:00",
            "quiet_hours_start": "00:00",
            "quiet_hours_end": "07:30",
            "daily_production_cap": 1,
            "missed_job_policy": "move_next_slot",
            "pc_busy_pause": False,
        },
        "Üretim ve yayın takvimi politikası",
    ),
    "system.qc_thresholds": (
        {
            "creative_min": 85.0,
            "viral_heuristic_min": 88.0,
            "confidence_min": 0.60,
            "max_auto_revisions": 3,
            "require_vlm_for_auto_publish": True,
        },
        "Kalite kontrol eşikleri (teknik ve hak/politika engelleri kapatılamaz)",
    ),
    "system.storage": (
        {
            "media_root": str(get_settings().resolved_media_root),
            "temp_retention_days": 7,
            "min_free_disk_gb": 10.0,
            "keep_panel_closed_running": True,
            "keep_awake_during_render": False,
        },
        "Depolama ve sistem davranış ayarları",
    ),
    "system.onboarding": (
        {"completed": False, "current_step": 0},
        "İlk kurulum sihirbazı durumu",
    ),
    "system.ui_preferences": (
        {"theme": "dark", "language": "tr", "offline_mode": False},
        "Kullanıcı arayüz tercihleri",
    ),
}

DEFAULT_ASSET_LICENSES: list[dict[str, Any]] = [
    {
        "asset_id": "procedural-blender-kit-v1",
        "asset_type": "procedural_mesh",
        "name": "Viral Factory Procedural 3D Scene Kit",
        "source_url": "local://engines/blender/scene_builder.py",
        "license_spdx": "CC0-1.0",
        "version": "1.0.0",
        "attribution_required": False,
        "commercial_allowed": True,
        "derivative_allowed": True,
        "license_uncertain": False,
        "notes": "100% original mathematically generated geometry and Principled BSDF materials.",
    },
    {
        "asset_id": "procedural-audio-synth-v1",
        "asset_type": "sfx",
        "name": "Viral Factory Procedural Foley & Ambient Synth",
        "source_url": "local://engines/audio/synth.py",
        "license_spdx": "CC0-1.0",
        "version": "1.0.0",
        "attribution_required": False,
        "commercial_allowed": True,
        "derivative_allowed": True,
        "license_uncertain": False,
        "notes": "Original NumPy/SciPy synthesized ambient drone, mechanical clicks, and swooshes.",
    },
    {
        "asset_id": "procedural-2d-motion-v1",
        "asset_type": "procedural_mesh",
        "name": "Viral Factory 2D Motion Graphics Engine",
        "source_url": "local://engines/animation2d/renderer.py",
        "license_spdx": "CC0-1.0",
        "version": "1.0.0",
        "attribution_required": False,
        "commercial_allowed": True,
        "derivative_allowed": True,
        "license_uncertain": False,
        "notes": "Original Pillow/NumPy programmatic 2D vector-style animation frames.",
    },
    {
        "asset_id": "windows-system-segoe-ui",
        "asset_type": "font",
        "name": "Windows System Font (Segoe UI / Arial Fallback)",
        "source_url": "local://C:/Windows/Fonts",
        "license_spdx": "Proprietary-OS-Included",
        "version": "Windows-11",
        "attribution_required": False,
        "commercial_allowed": True,
        "derivative_allowed": False,
        "license_uncertain": False,
        "notes": "Rendered raster subtitles/overlays created on licensed Windows 11 host.",
    },
    {
        "asset_id": "font:windows-segoe-ui-local",
        "asset_type": "font",
        "name": "Windows Local System Font (Segoe UI)",
        "source_url": "local://C:/Windows/Fonts",
        "license_spdx": "Proprietary-OS-Included",
        "version": "Windows-11",
        "attribution_required": False,
        "commercial_allowed": True,
        "derivative_allowed": False,
        "license_uncertain": False,
        "notes": "Licensed Windows 11 OS font used strictly for local rasterized subtitles/motion graphics.",
    },
    *[
        {
            "asset_id": aid,
            "asset_type": "sfx" if "audio" in aid else "procedural_mesh",
            "name": f"Viral Factory Original Procedural Module ({aid})",
            "source_url": "local://engines/",
            "license_spdx": "CC0-1.0",
            "version": "1.0.0",
            "attribution_required": False,
            "commercial_allowed": True,
            "derivative_allowed": True,
            "license_uncertain": False,
            "notes": "100% original mathematically generated procedural asset with zero third-party copyrighted content.",
        }
        for aid in (
            "procedural:vf-2d-kinetic-engine-v1",
            "procedural:vf-audio-synth-foley-v1",
            "procedural:vf-audio-synth-music-v1",
            "procedural:vf-blender-automaton-rig-v1",
            "procedural:vf-blender-exoplanets-v1",
            "procedural:vf-blender-helical-track-v1",
            "procedural:vf-blender-horology-gears-v1",
            "procedural:vf-blender-lighthouse-diorama-v1",
            "procedural:vf-blender-optical-turbine-v1",
            "procedural:vf-pbr-brushed-metals-v1",
            "procedural:vf-pbr-ceramic-crystal-v1",
            "procedural:vf-pbr-glass-chrome-v1",
            "procedural:vf-pbr-machined-optics-v1",
            "procedural:vf-pbr-planetary-bands-v1",
            "procedural:vf-pbr-stylized-architectural-v1",
        )
    ],
    {
        "asset_id": "tts:windows-sapi5-local",
        "asset_type": "tts_voice",
        "name": "Windows Offline SAPI5 Speech Synthesizer",
        "source_url": "local://windows-sapi5",
        "license_spdx": "Proprietary-OS-Included",
        "version": "Windows-11",
        "attribution_required": False,
        "commercial_allowed": True,
        "derivative_allowed": False,
        "license_uncertain": False,
        "notes": "Built-in local Windows offline speech synthesis; no third-party voice cloning.",
    },
]

AGENT_SPECS: list[dict[str, Any]] = [
    ("trend_analyst", "Trend Analisti", "İzinli trend sinyallerinden kanıtlı kümeler ve içerik boşlukları üretir.", False, 0.25),
    ("strategy_planner", "Strateji Planlayıcı", "Kanal profili, trend ve analitik verisiyle 3-5 özgün aday konu seçer.", False, 0.35),
    ("creative_director", "Yaratıcı Yönetmen", "İlk 1-2 saniye görsel vaadi güçlü 3 ayrı özgün konsept üretip en iyisini seçer.", False, 0.55),
    ("script_writer", "Senarist", "Çakışmayan zaman kodlu anlatım, ekran metni ve olgusal iddia listesi yazar.", False, 0.4),
    ("research_fact_check", "Araştırma ve Doğrulama", "Senaryodaki olgusal iddiaları denetler, kaynaksız iddiaları belirsiz/kurgu işaretler.", False, 0.15),
    ("storyboard_artist", "Storyboard Sanatçısı", "Çekim listesi, kadraj, kamera, ışık, güvenli alan ve asset eşlemesi kurar.", False, 0.35),
    ("technical_director", "Teknik Yönetmen", "Donanım bütçesini kontrol eder ve serbest kod yerine güvenli Scene DSL üretir.", False, 0.2),
    ("motion_3d_designer", "3D / Hareket Tasarımcısı", "Doğrulanmış sahne geometrisi, materyal, animasyon ve 2D/3D parametrelerini detaylandırır.", False, 0.3),
    ("cinematographer", "Görüntü Yönetmeni", "Odak uzaklığı, kamera hareketi, üç nokta ışık ve renk paleti bütünlüğünü optimize eder.", False, 0.3),
    ("sound_designer", "Ses Tasarımcısı", "Konuşmasız foley/synth veya TTS, müzik politikası ve -14 LUFS mix planı hazırlar.", False, 0.3),
    ("editor", "Kurgu Yönetmeni", "FFmpeg timeline, kesme ritmi, 9:16 safe-zone altyazı, kapak karesi ve varyant planı üretir.", False, 0.25),
    ("technical_qc", "Teknik Kalite Denetçisi", "FFprobe/FFmpeg/OpenCV ölçümleri üzerinden deterministik teknik geçiş kararı verir.", False, 0.1),
    ("visual_qc", "Görsel Kalite Denetçisi", "Gerçek örneklenen video karelerini VLM ile denetleyip frame/timecode kanıtlı bulgu üretir.", True, 0.15),
    ("rights_policy_qc", "Hak ve Politika Denetçisi", "Lisans manifesti, AI/sponsor açıklaması, telif ve platform güvenliğini denetler.", False, 0.1),
    ("viral_analyst", "Viral Potansiyel Analisti", "8 ağırlıklı heuristic skor, güven düzeyi ve en fazla 3 yüksek etkili revizyon önerir.", False, 0.2),
    ("publisher_planner", "Yayın Planlayıcı", "Platform kurallarına göre başlık, açıklama, dil, slot ve gerekli kullanıcı onayını hazırlar.", False, 0.25),
    ("learning_analyst", "Öğrenme ve Deney Analisti", "Gerçek performans kohortlarını inceleyip geri alınabilir strateji hipotezleri üretir.", False, 0.2),
    ("supervisor", "Baş Denetçi (Supervisor)", "Tüm kapı kararlarını, hedefli revizyon yönlendirmesini ve insan onayı sınırını yönetir.", False, 0.15),
]


def seed_database(db: Session) -> dict[str, int]:
    settings = get_settings()
    created = {"settings": 0, "channels": 0, "licenses": 0, "agents": 0, "models": 0}

    # 1. Default local settings
    for key, (val, desc) in DEFAULT_SETTINGS.items():
        if db.get(LocalSetting, key) is None:
            db.add(LocalSetting(key=key, value_json=val, description=desc))
            created["settings"] += 1

    # 2. Default recommended channel profile (user can edit or add more anytime)
    existing_ch = db.execute(select(ChannelProfile).limit(1)).scalar_one_or_none()
    if existing_ch is None:
        ch = ChannelProfile(
            brand_name="Kinetic Atelier Shorts",
            locale="en-US",
            audience="Global short-form viewers interested in kinetic 3D craft, physics, and visual explainers",
            niches=["mechanical_loops", "physics_simulations", "science_comparisons", "miniature_dioramas"],
            allowed_topics=[
                "kinetic mechanisms",
                "orbital mechanics & scale comparisons",
                "architectural miniatures",
                "physics marble runs",
                "exploded engineering assemblies",
                "typography & data motion explainers",
            ],
            blocked_topics=[
                "unauthorized celebrity likeness",
                "unverified medical or financial advice",
                "misleading news",
                "copyrighted third-party clips",
            ],
            brand_palette={
                "primary": "#14181F",
                "surface": "#1E2430",
                "accent": "#E8A838",
                "secondary": "#4DA3FF",
                "text": "#F5F7FA",
            },
            typeface="Segoe UI",
            content_format="mechanical_loop_3d",
            duration_min_sec=15,
            duration_max_sec=35,
            voice_id=None,  # Non-verbal by default; optional narration configurable
            music_policy="procedural_royalty_free",
            quality_policy={"creative_min": 85, "viral_min": 88, "max_revisions": 3},
            daily_publish_cap=1,
            publish_mode="LOCAL_DRAFT",
            schedule_json={"timezone": "Europe/Istanbul", "daily_slots": ["19:30"]},
            ai_disclosure_policy="disclose_realistic_and_synthetic",
        )
        db.add(ch)
        db.flush()
        db.add(
            StrategyVersion(
                channel_id=ch.id,
                version_number=1,
                status="active",
                config_json={
                    "hook_style": "immediate_kinetic_reveal",
                    "duration_band": "18-24s",
                    "camera_style": "smooth_orbit_push",
                    "template_rotation": [
                        "mechanical_loop",
                        "marble_physics",
                        "planet_scale",
                        "miniature_diorama",
                        "robot_story",
                        "exploded_assembly",
                    ],
                },
                evidence_summary="Initial baseline strategy (v1) — no live channel metrics yet.",
                approved_by="system_default",
            )
        )
        created["channels"] += 1

    # 3. Default procedural & OS asset licenses
    for lic in DEFAULT_ASSET_LICENSES:
        exists = db.execute(select(AssetLicense).where(AssetLicense.asset_id == lic["asset_id"])).scalar_one_or_none()
        if exists is None:
            db.add(AssetLicense(**lic))
            created["licenses"] += 1

    # 4. Seed discovered Lemonade model
    default_model_id = settings.lemonade_default_model
    if db.get(ModelRegistry, default_model_id) is None:
        db.add(
            ModelRegistry(
                id=default_model_id,
                provider="lemonade",
                recipe="llamacpp",
                checkpoint="unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF:Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf",
                size_gb=17.3,
                context_length=32768,
                supports_json=True,
                supports_vision=False,
                local_only=True,
                downloaded=True,
                license_name="Apache-2.0 (Qwen3)",
                vram_profile_mb=6131,
                last_test_status="verified",
                metadata_json={"labels": ["chat", "coding", "tool-calling", "hot"]},
            )
        )
        created["models"] += 1

    # Register optional VLM candidate as NOT downloaded so UI shows size/license before user approves
    vlm_candidate = "LFM3-VL-2B-GGUF"
    if db.get(ModelRegistry, vlm_candidate) is None:
        db.add(
            ModelRegistry(
                id=vlm_candidate,
                provider="lemonade",
                recipe="llamacpp",
                checkpoint="lemonade-registry/LFM3-VL-2B-GGUF",
                size_gb=1.48,
                context_length=8192,
                supports_json=True,
                supports_vision=True,
                local_only=True,
                downloaded=False,
                license_name="LFM Open License (verify before commercial use)",
                vram_profile_mb=2200,
                last_test_status="not_downloaded",
                metadata_json={"recommended_for_8gb_vram": True, "requires_user_approval_to_pull": True},
            )
        )
        created["models"] += 1

    # 5. Seed all 18 agent definitions + initial prompt versions
    prompts_dir = settings.app_root / "agents" / "prompts"
    for role, display_name, desc, req_vision, temp in AGENT_SPECS:
        if db.get(AgentDefinition, role) is None:
            db.add(
                AgentDefinition(
                    role=role,
                    display_name=display_name,
                    description=desc,
                    default_model_id=default_model_id,
                    requires_vision=req_vision,
                    temperature=temp,
                    max_tokens=2048,
                    timeout_sec=120,
                    max_concurrency=1,
                    schema_path=f"contracts/{role}.schema.json",
                    active_prompt_version="1.0.0",
                    enabled=True,
                )
            )
            created["agents"] += 1

        prompt_file = prompts_dir / f"{role}.md"
        prompt_text = prompt_file.read_text(encoding="utf-8") if prompt_file.exists() else f"# {display_name}\n\n{desc}"
        existing_pv = db.execute(
            select(PromptVersion).where(PromptVersion.agent_role == role, PromptVersion.version == "1.0.0")
        ).scalar_one_or_none()
        if existing_pv is None:
            db.add(
                PromptVersion(
                    agent_role=role,
                    version="1.0.0",
                    content=prompt_text,
                    content_sha256=hashlib.sha256(prompt_text.encode("utf-8")).hexdigest(),
                    approved_by_user=True,
                    notes="Initial production baseline prompt",
                )
            )

    db.commit()
    return created
