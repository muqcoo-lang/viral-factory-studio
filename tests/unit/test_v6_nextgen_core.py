"""Unit & contract verification tests for Viral Video Factory v6.0."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from engines.wan22.wangp_adapter import probe_wangp_installation
from services.models.model_manager import (
    MODEL_CATALOG,
    analyze_system_and_recommend,
    get_catalog_status,
    scan_storage_drives,
    verify_model_file,
)
from services.orchestrator.ai_resource_orchestrator import LIFECYCLE_STATES, AIResourceOrchestrator
from services.video_engine.character_bible import delete_character, get_character, save_character
from services.video_engine.pipeline_v6 import estimate_job_footprint
from services.video_engine.profiles import resolve_performance_profile
from services.video_engine.studios import build_studio_prompt, get_studio_catalog
from vf_core.hardware import check_resource_guardrails, get_guardrail_config, get_system_resources


def test_orchestrator_12_states_and_single_concurrency():
    assert len(LIFECYCLE_STATES) == 12
    assert set(LIFECYCLE_STATES) == {
        "IDLE",
        "PREPARING",
        "LOADING",
        "RUNNING",
        "VALIDATING",
        "SAVING",
        "UNLOADING",
        "RELEASING_RESOURCES",
        "COMPLETED",
        "FAILED",
        "RECOVERING",
        "PAUSED",
    }

    orch = AIResourceOrchestrator()
    assert orch.max_concurrent_heavy_models == 1

    active = 0
    max_active = 0
    lock = threading.Lock()

    def _work(tag: str) -> str:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.15)
        with lock:
            active -= 1
        return tag

    results: list[str] = []

    def _run(tag: str) -> None:
        r = orch.execute_managed_stage(
            model_id=f"mock-{tag}",
            engine="mock",
            require_gpu=False,
            unload_after=True,
            run_fn=lambda _c: _work(tag),
        )
        results.append(r["result"])

    t1 = threading.Thread(target=_run, args=("A",))
    t2 = threading.Thread(target=_run, args=("B",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert max_active == 1
    assert set(results) == {"A", "B"}
    assert orch.snapshot()["state"] == "IDLE"
    assert orch.owned_pids() == []


def test_three_studios_and_all_styles_share_single_wan22_engine():
    cat = get_studio_catalog()
    assert set(cat.keys()) == {"2d_animation", "3d_animation", "realistic_video"}
    assert len(cat["2d_animation"]["styles"]) == 12
    assert len(cat["3d_animation"]["styles"]) == 11
    assert len(cat["realistic_video"]["styles"]) == 12

    p = build_studio_prompt(
        studio_id="3d_animation",
        style_id="cinematic_cgi",
        scene_description="Astronaut floating toward luminous ringworld",
        character_prompt_token="consistent character Kaan, dark blue flight suit",
    )
    assert "Astronaut" in p["positive_prompt"]
    assert "dark blue flight suit" in p["positive_prompt"]
    assert p["supports_editable_blender"] is True


def test_performance_profiles_valid_wan22_latents():
    for prof_name in ("eco", "balanced", "max_quality", "smart_auto"):
        for ratio in ("9:16", "16:9", "1:1"):
            p = resolve_performance_profile(prof_name, aspect_ratio=ratio)
            assert p["width"] % 32 == 0
            assert p["height"] % 32 == 0
            assert (p["frame_count"] - 1) % 4 == 0


def test_model_manager_and_hardware_telemetry():
    drives = scan_storage_drives()
    assert len(drives) >= 1
    analysis = analyze_system_and_recommend()
    assert analysis["storage_root"].startswith("E:")
    assert analysis["offline_ready"] is True
    assert analysis["missing_required"] == []

    snap = get_system_resources().to_dict()
    assert snap["ram_total_gb"] > 10.0
    assert snap["guardrails"]["gpu_temp_warn_c"] == 80
    assert snap["guardrails"]["gpu_temp_protect_c"] == 85

    # Simulated overheat must cleanly trip guardrail without faking recovery
    ok_hot, viol_hot, _ = check_resource_guardrails(
        require_gpu=True,
        simulated_override={"gpu": {"available": True, "vram_free_mb": 6000, "temperature_c": 88}},
    )
    assert ok_hot is False
    assert any(v.startswith("GPU_OVERHEAT") for v in viol_hot)


def test_character_bible_crud_and_footprint():
    saved = save_character(
        {
            "id": "test_char_v6",
            "name": "Test Kahraman",
            "clothing": "lacivert ceket",
            "seed": 77777,
        }
    )
    assert saved["id"] == "test_char_v6"
    assert "lacivert ceket" in saved["prompt_token"]
    got = get_character("test_char_v6")
    assert got is not None and got["seed"] == 77777
    assert delete_character("test_char_v6") is True

    est = estimate_job_footprint(180, "balanced")
    assert est["estimated_scenes"] >= 40
    assert "warning_tr" in est and len(est["warning_tr"]) > 10

    wangp = probe_wangp_installation()
    assert "installed" in wangp
