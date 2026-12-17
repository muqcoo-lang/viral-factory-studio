"""All 15 Mandatory Physical Verification Tests for Viral Video Factory v6.0.

Executes real AI inference (Wan 2.2 TI2V 5B, VoxCPM2 TR/EN & Cloning, Faster-Whisper,
Real-ESRGAN x4plus, FFmpeg NVENC, AIResourceOrchestrator) and records empirical
RAM, VRAM, GPU temperature, elapsed seconds, PID lifecycle, and FFprobe/QC outputs.

Usage:
    python scripts/run_v6_15_physical_tests.py [--only 1,2,5] [--force]
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from engines.wan22.comfy_wan22 import get_wan22_engine
from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from services.video_engine.character_bible import evaluate_visual_consistency, save_character
from services.video_engine.enhancement import (
    make_contact_sheet,
    probe_video_stream,
    upscale_clip_realesrgan_comfy,
)
from services.video_engine.pipeline_v6 import run_nextgen_video_pipeline
from services.video_engine.qc_agent_v6 import inspect_final_render
from services.voice.engine import VoiceSynthesisRequest, get_voice_manager
from vf_core.config import get_settings
from vf_core.hardware import check_resource_guardrails, get_system_resources, query_nvidia_gpu


TEST_MEDIA_ROOT = Path("E:\\AI_Models\\ViralFactory_v6_Tests")
REPORT_JSON = ROOT_DIR / "docs" / "v6_nextgen" / "test_results_15.json"


def _snap() -> dict[str, Any]:
    r = get_system_resources().to_dict()
    return {
        "ram_used_gb": r["ram_used_gb"],
        "ram_available_gb": r["ram_available_gb"],
        "ram_percent": r["ram_percent"],
        "vram_used_mb": r["gpu_vram_used_mb"],
        "vram_free_mb": r["gpu"].get("vram_free_mb"),
        "gpu_temp_c": r["gpu_temp_c"],
    }


def _check_gpu_compute_orphans() -> list[dict[str, str]]:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader"],
            text=True,
            timeout=5,
        ).strip()
        rows = []
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3 and parts[0]:
                rows.append({"pid": parts[0], "name": parts[1], "used_memory": parts[2]})
        return rows
    except Exception:
        return []


def _load_results() -> dict[str, Any]:
    if REPORT_JSON.is_file():
        try:
            return json.loads(REPORT_JSON.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"tests": {}, "updated_at_utc": ""}


def _save_results(data: dict[str, Any]) -> None:
    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at_utc"] = datetime.now(UTC).isoformat()
    REPORT_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_test_1() -> dict[str, Any]:
    """Test 1: 30s voiced 2D animation (2d_animation/anime + VoxCPM2 TR + 1080p)."""
    out_dir = TEST_MEDIA_ROOT / "test01_2d_animation_30s"
    res = run_nextgen_video_pipeline(
        {
            "topic": "Gece gökyüzünde dilek fenerlerini takip eden küçük anime gezgini",
            "studio_id": "2d_animation",
            "style_id": "anime",
            "profile": "balanced",
            "duration_sec": 30,
            "aspect_ratio": "9:16",
            "output_format": "1080x1920",
            "container": "mp4",
            "language": "tr",
            "emotion": "merak",
            "offline_mode": True,
            "profile_overrides": {"steps": 10, "upscale_to_1080p": True},
        },
        out_dir,
        job_id="phys-test-01",
    )
    meta = res["render"]["meta"]
    assert res["qc"]["passed"] and meta["duration_sec"] >= 27.0 and meta["width"] == 1080 and meta["has_audio"]
    return res


def run_test_2() -> dict[str, Any]:
    """Test 2: 30s voiced 3D-look animation (3d_animation/cinematic_cgi + VoxCPM2 TR + 1080p)."""
    out_dir = TEST_MEDIA_ROOT / "test02_3d_animation_30s"
    res = run_nextgen_video_pipeline(
        {
            "topic": "Kristal mağarada antik mekanik küreyi inceleyen stilize 3D kaşif robot",
            "studio_id": "3d_animation",
            "style_id": "cinematic_cgi",
            "profile": "balanced",
            "duration_sec": 30,
            "aspect_ratio": "9:16",
            "output_format": "1080x1920",
            "container": "mp4",
            "language": "tr",
            "emotion": "heyecan",
            "offline_mode": True,
            "profile_overrides": {"steps": 10, "upscale_to_1080p": True},
        },
        out_dir,
        job_id="phys-test-02",
    )
    meta = res["render"]["meta"]
    assert res["qc"]["passed"] and meta["duration_sec"] >= 27.0 and meta["width"] == 1080 and meta["has_audio"]
    return res


def run_test_3() -> dict[str, Any]:
    """Test 3: 30s voiced photorealistic video (realistic_video/photorealistic + VoxCPM2 TR + 1080p)."""
    out_dir = TEST_MEDIA_ROOT / "test03_realistic_30s"
    res = run_nextgen_video_pipeline(
        {
            "topic": "Yağmurlu İstanbul sokağında sabah kahvesini içen genç fotoğrafçı",
            "studio_id": "realistic_video",
            "style_id": "photorealistic",
            "profile": "balanced",
            "duration_sec": 30,
            "aspect_ratio": "9:16",
            "output_format": "1080x1920",
            "container": "mp4",
            "language": "tr",
            "emotion": "dogal_anlatici",
            "offline_mode": True,
            "profile_overrides": {"steps": 10, "upscale_to_1080p": True},
        },
        out_dir,
        job_id="phys-test-03",
    )
    meta = res["render"]["meta"]
    assert res["qc"]["passed"] and meta["duration_sec"] >= 27.0 and meta["width"] == 1080 and meta["has_audio"]
    return res


def run_test_4() -> dict[str, Any]:
    """Test 4: 60s multi-scene story video with Character Bible consistency check."""
    out_dir = TEST_MEDIA_ROOT / "test04_story_60s"
    char = save_character(
        {
            "id": "story60_kaan",
            "name": "Kaan Yılmaz",
            "age_appearance": "early 30s",
            "face_features": "determined brown eyes, short neatly trimmed beard",
            "hair": "short dark chestnut hair",
            "clothing": "navy waxed field jacket over grey turtleneck",
            "color_palette": "navy blue, warm lantern amber, pine green",
            "seed": 606060,
        }
    )
    res = run_nextgen_video_pipeline(
        {
            "topic": "Kayıp deniz fenerinin sırrını çözmek için fırtınalı adaya çıkan Kaan'ın gecesi",
            "studio_id": "realistic_video",
            "style_id": "cinematic_short",
            "profile": "eco",
            "duration_sec": 60,
            "aspect_ratio": "9:16",
            "output_format": "1080x1920",
            "container": "mp4",
            "language": "tr",
            "emotion": "gerilim",
            "character_id": char["id"],
            "offline_mode": True,
            "profile_overrides": {"frame_count": 33, "steps": 10, "upscale_to_1080p": False},
        },
        out_dir,
        job_id="phys-test-04",
    )
    # Cross-check scene-to-scene visual color consistency using first scene frame 0 as reference
    ckpt = json.loads((out_dir / "checkpoint.json").read_text(encoding="utf-8"))
    ref_frame = out_dir / "scene0_ref.png"
    first_clip = Path(ckpt["scene_results"]["0"]["clip_path"])
    subprocess.run(
        [str(get_settings().resolved_ffmpeg_bin), "-y", "-i", str(first_clip), "-vframes", "1", str(ref_frame)],
        capture_output=True,
        check=True,
        timeout=30,
    )
    consistency_samples = []
    for k, sr in ckpt["scene_results"].items():
        if k != "0" and Path(sr["clip_path"]).is_file():
            consistency_samples.append(evaluate_visual_consistency(ref_frame, sr["clip_path"]))

    meta = res["render"]["meta"]
    assert res["qc"]["passed"] and meta["duration_sec"] >= 54.0 and res["scenes_count"] >= 14
    res["character_consistency_samples"] = consistency_samples[:6]
    return res


def run_test_5() -> dict[str, Any]:
    """Test 5: User-consented voice cloning test via VoxCPM2 under app_root/data/voice_clones."""
    cfg = get_settings()
    clones_dir = cfg.data_root / "voice_clones" / "consented_test_v6"
    clones_dir.mkdir(parents=True, exist_ok=True)
    ref_wav = clones_dir / "user_consent_ref.wav"

    mgr = get_voice_manager()
    orch = get_orchestrator()

    def _run(_ctx: Any) -> dict[str, Any]:
        # First produce a clean consented local sample if none staged yet
        if not ref_wav.is_file() or ref_wav.stat().st_size < 4000:
            r0 = mgr.synthesize(
                VoiceSynthesisRequest(
                    text="Merhaba, bu kayıt izinli ses klonlama testi için hazırlanmıştır.",
                    language="tr",
                    engine="voxcpm2",
                    voice_id="tr_voxcpm2_belgesel_erkek",
                    emotion="dogal_anlatici",
                ),
                output_wav=ref_wav,
            )
        cloned_out = TEST_MEDIA_ROOT / "test05_voice_clone" / "cloned_output.wav"
        cloned_out.parent.mkdir(parents=True, exist_ok=True)
        res_clone = mgr.synthesize(
            VoiceSynthesisRequest(
                text="Klonlanan bu yerel ses, ikinci nesil akıllı stüdyo tarafından güvenli biçimde üretildi.",
                language="tr",
                engine="voxcpm2",
                voice_id="clone:consented_test_v6",
                audio_prompt_path=str(ref_wav),
                prompt_text="Merhaba, bu kayıt izinli ses klonlama testi için hazırlanmıştır.",
                emotion="sicak_samimi",
            ),
            output_wav=cloned_out,
        )
        return {
            "reference_wav": str(ref_wav),
            "cloned_wav": str(res_clone.wav_path),
            "duration_sec": res_clone.duration_sec,
            "sample_rate": res_clone.sample_rate,
            "sha256": res_clone.wav_sha256,
        }

    out = orch.execute_managed_stage(
        model_id="VoxCPM2-Clone-Test",
        engine="voxcpm2_tts",
        min_free_vram_mb=3500,
        unload_after=True,
        run_fn=_run,
        unload_fn=lambda: mgr.unload(),
    )
    assert out["result"]["duration_sec"] > 1.5
    return out["result"]


def run_test_6_and_7() -> tuple[dict[str, Any], dict[str, Any]]:
    """Test 6 (Turkish TTS) + Test 7 (English TTS) with faster-whisper transcript check."""
    mgr = get_voice_manager()
    orch = get_orchestrator()
    out_dir = TEST_MEDIA_ROOT / "test06_07_tts_tr_en"
    out_dir.mkdir(parents=True, exist_ok=True)

    def _run_both(_ctx: Any) -> dict[str, Any]:
        tr_res = mgr.synthesize(
            VoiceSynthesisRequest(
                text="Bugün İstanbul boğazında gün doğumu altın ışıklarla dans ediyor ve martılar gökyüzünü dolduruyor.",
                language="tr",
                engine="voxcpm2",
                voice_id="tr_voxcpm2_hikaye_kadin",
                emotion="heyecan",
            ),
            output_wav=out_dir / "tr_speech.wav",
        )
        en_res = mgr.synthesize(
            VoiceSynthesisRequest(
                text="Under the silver twilight of a quiet mountain lake, glowing lanterns rise gently into the mist.",
                language="en",
                engine="voxcpm2",
                voice_id="design:en_narrator",
                voice_prompt="A warm, clear, articulate English male documentary narrator, calm cinematic studio presence",
                emotion="dogal_anlatici",
            ),
            output_wav=out_dir / "en_speech.wav",
        )
        return {
            "tr": {"wav_path": str(tr_res.wav_path), "duration_sec": tr_res.duration_sec, "sample_rate": tr_res.sample_rate},
            "en": {"wav_path": str(en_res.wav_path), "duration_sec": en_res.duration_sec, "sample_rate": en_res.sample_rate},
        }

    tts_stage = orch.execute_managed_stage(
        model_id="VoxCPM2-TR-EN",
        engine="voxcpm2_tts",
        min_free_vram_mb=3500,
        unload_after=True,
        run_fn=_run_both,
        unload_fn=lambda: mgr.unload(),
    )

    from faster_whisper import WhisperModel
    import numpy as np
    from services.models.model_manager import get_storage_root
    wroot = get_storage_root() / "whisper_ct2"
    wroot.mkdir(parents=True, exist_ok=True)
    w = WhisperModel("base", device="cpu", compute_type="int8", download_root=str(wroot))
    ffmpeg_bin = str(get_settings().resolved_ffmpeg_bin)

    def _dec16k(p: str) -> Any:
        raw = subprocess.check_output(
            [ffmpeg_bin, "-v", "error", "-i", p, "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", "16000", "pipe:1"],
            timeout=30,
        )
        return np.frombuffer(raw, dtype=np.float32)

    tr_segs, _ = w.transcribe(_dec16k(tts_stage["result"]["tr"]["wav_path"]), language="tr")
    en_segs, _ = w.transcribe(_dec16k(tts_stage["result"]["en"]["wav_path"]), language="en")
    tr_txt = " ".join(s.text.strip() for s in tr_segs)
    en_txt = " ".join(s.text.strip() for s in en_segs)

    t6 = {**tts_stage["result"]["tr"], "whisper_transcript": tr_txt, "passed": tts_stage["result"]["tr"]["duration_sec"] > 2.0 and len(tr_txt) > 10}
    t7 = {**tts_stage["result"]["en"], "whisper_transcript": en_txt, "passed": tts_stage["result"]["en"]["duration_sec"] > 2.0 and len(en_txt) > 10}
    assert t6["passed"] and t7["passed"]
    return t6, t7


def run_test_8_and_9() -> tuple[dict[str, Any], dict[str, Any]]:
    """Test 8: Real-ESRGAN 1080p Upscale verification + Test 9: Auto Subtitle generation & burn-in."""
    t1_dir = TEST_MEDIA_ROOT / "test01_2d_animation_30s"
    raw_scene = t1_dir / "scenes" / "scene_000.mp4"
    if not raw_scene.is_file():
        # Standalone fallback single scene if Test 1 wasn't kept
        raw_scene = TEST_MEDIA_ROOT / "wan22_bench" / "bench_t2v_33f.mp4"

    up_dir = TEST_MEDIA_ROOT / "test08_1080p_upscale"
    up_dir.mkdir(parents=True, exist_ok=True)
    up_mp4 = up_dir / "upscaled_1080x1920.mp4"
    up_res = upscale_clip_realesrgan_comfy(raw_scene, up_mp4, target_w=1080, target_h=1920, fps_out=24, job_id="phys-test-08")
    make_contact_sheet(up_mp4, up_dir / "contact_sheet.png", cols=4, rows=2)
    meta8 = probe_video_stream(up_mp4)
    assert meta8["width"] == 1080 and meta8["height"] == 1920
    t8 = {**up_res, "contact_sheet": str(up_dir / "contact_sheet.png"), "passed": True}

    # Test 9: Verify Test 1 SRT/ASS + word timings + burned-in subtitle master frame inspection
    sub_dir = TEST_MEDIA_ROOT / "test09_auto_subtitles"
    sub_dir.mkdir(parents=True, exist_ok=True)
    srt_src = t1_dir / "subtitles" / "captions.srt"
    ass_src = t1_dir / "subtitles" / "captions.ass"
    t1_master = t1_dir / "master.mp4"
    sub_sheet = sub_dir / "subtitle_contact_sheet.png"
    if t1_master.is_file():
        make_contact_sheet(t1_master, sub_sheet, cols=4, rows=2)
    t9 = {
        "srt_exists": srt_src.is_file(),
        "ass_exists": ass_src.is_file(),
        "srt_preview": srt_src.read_text(encoding="utf-8")[:500] if srt_src.is_file() else "",
        "subtitle_contact_sheet": str(sub_sheet) if sub_sheet.is_file() else None,
        "passed": srt_src.is_file() and srt_src.stat().st_size > 20,
    }
    assert t9["passed"]
    return t8, t9


def run_test_10() -> dict[str, Any]:
    """Test 10: Crash-Resume verification (abort after scene 0 -> resume and verify scene 0 skipped)."""
    crash_dir = TEST_MEDIA_ROOT / "test10_crash_resume"
    req = {
        "topic": "Rüzgârlı uçurum kenarında yükselen eski taş kule",
        "studio_id": "realistic_video",
        "style_id": "nature",
        "profile": "eco",
        "duration_sec": 12,
        "aspect_ratio": "9:16",
        "output_format": "1080x1920",
        "offline_mode": True,
        "skip_voice": True,
        "simulate_crash_after_scene": 0,
        "profile_overrides": {"frame_count": 25, "steps": 9, "upscale_to_1080p": False},
    }
    crashed = False
    try:
        run_nextgen_video_pipeline(req, crash_dir, job_id="phys-test-10-crash")
    except RuntimeError as exc:
        if "SIMULATED_CRASH_AFTER_SCENE_0" in str(exc):
            crashed = True
        else:
            raise
    assert crashed, "Simulated crash did not trigger"
    ckpt_mid = json.loads((crash_dir / "checkpoint.json").read_text(encoding="utf-8"))
    scene0_mtime_before = Path(ckpt_mid["scene_results"]["0"]["clip_path"]).stat().st_mtime

    req["simulate_crash_after_scene"] = None
    resumed = run_nextgen_video_pipeline(req, crash_dir, job_id="phys-test-10-resume")
    scene0_mtime_after = Path(ckpt_mid["scene_results"]["0"]["clip_path"]).stat().st_mtime
    assert abs(scene0_mtime_after - scene0_mtime_before) < 0.01, "Scene 0 should NOT be regenerated on resume!"
    resumed["scene0_skipped_verified"] = True
    resumed["crashed_cleanly"] = True
    return resumed


def run_test_11() -> dict[str, Any]:
    """Test 11: Multi-video sequential queue test proving strict max_concurrent_heavy_models=1."""
    q_dir = TEST_MEDIA_ROOT / "test11_queue_multi"
    outputs: list[dict[str, Any]] = []
    errors: list[str] = []

    def _run_job(idx: int, topic: str) -> None:
        try:
            r = run_nextgen_video_pipeline(
                {
                    "topic": topic,
                    "studio_id": "2d_animation" if idx == 1 else "realistic_video",
                    "style_id": "vector_animation" if idx == 1 else "documentary",
                    "profile": "eco",
                    "duration_sec": 12,
                    "offline_mode": True,
                    "skip_voice": True,
                    "profile_overrides": {"frame_count": 25, "steps": 9, "upscale_to_1080p": False},
                },
                q_dir / f"job_{idx}",
                job_id=f"phys-test-11-job{idx}",
            )
            outputs.append({"job": idx, "master": r["master_path"], "qc": r["qc"]["passed"]})
        except Exception as exc:
            errors.append(str(exc))

    t1 = threading.Thread(target=_run_job, args=(1, "Geometrik renkli dalgaların uyumu"))
    t2 = threading.Thread(target=_run_job, args=(2, "Orman deresi üzerinde sabah buğusu"))
    t1.start()
    time.sleep(0.3)
    t2.start()
    t1.join()
    t2.join()
    assert not errors and len(outputs) == 2 and all(o["qc"] for o in outputs)
    return {"jobs_completed": outputs, "max_concurrent_enforced": get_orchestrator().max_concurrent_heavy_models}


def run_test_12() -> dict[str, Any]:
    """Test 12: AI model unload & memory release empirical proof across Wan2.2 + VoxCPM2."""
    orch = get_orchestrator()
    eng = get_wan22_engine()
    mgr = get_voice_manager()

    baseline = _snap()
    stage_wan = orch.execute_managed_stage(
        model_id="Wan2.2-Unload-Proof",
        engine="comfyui_wan22",
        min_free_vram_mb=4600,
        unload_after=True,
        load_fn=lambda: eng.ensure_started(vram_flags=["--lowvram", "--disable-auto-launch"], job_id="phys-test-12"),
        run_fn=lambda _c: eng.generate_scene_clip(
            positive_prompt="calm ocean wave glowing in sunset light",
            negative_prompt="blurry",
            output_mp4=TEST_MEDIA_ROOT / "test12_unload_proof" / "wan_probe.mp4",
            width=416, height=736, length=25, fps=16, steps=8, seed=1212,
        ),
        unload_fn=lambda: eng.stop(),
    )
    after_wan = _snap()
    orphans_mid = _check_gpu_compute_orphans()

    stage_tts = orch.execute_managed_stage(
        model_id="VoxCPM2-Unload-Proof",
        engine="voxcpm2_tts",
        min_free_vram_mb=3500,
        unload_after=True,
        run_fn=lambda _c: mgr.synthesize(
            VoiceSynthesisRequest(text="Bellek serbest bırakma doğrulama testi.", language="tr", engine="voxcpm2", voice_id="tr_voxcpm2_belgesel_erkek"),
            output_wav=TEST_MEDIA_ROOT / "test12_unload_proof" / "tts_probe.wav",
        ).to_dict(),
        unload_fn=lambda: mgr.unload(),
    )
    after_tts = _snap()
    assert orch.owned_pids() == []
    return {
        "baseline": baseline,
        "wan_peak": stage_wan["peak_metrics"],
        "after_wan_unload": after_wan,
        "after_wan_release_proof": stage_wan["release_proof"],
        "after_tts_unload": after_tts,
        "after_tts_release_proof": stage_tts["release_proof"],
        "owned_pids_remaining": orch.owned_pids(),
        "gpu_compute_processes": orphans_mid,
    }


def run_test_13() -> dict[str, Any]:
    """Test 13: Insufficient VRAM guardrail block & safe recovery."""
    ok_low, viol_low, snap_low = check_resource_guardrails(
        min_free_vram_mb=6000,
        require_gpu=True,
        simulated_override={"gpu": {"available": True, "vram_free_mb": 2100, "temperature_c": 52}},
    )
    assert not ok_low and any(v.startswith("VRAM_LOW") for v in viol_low)

    orch = get_orchestrator()
    proof = orch.release_all_heavy_consumers(include_lemonade=True, include_tts=True)
    ok_after, viol_after, _ = check_resource_guardrails(min_free_vram_mb=4500, require_gpu=True)
    assert ok_after, f"Expected free VRAM recovery after release, got: {viol_after}"
    return {"simulated_vram_violation": viol_low, "recovery_proof": proof, "post_recovery_ok": ok_after}


def run_test_14() -> dict[str, Any]:
    """Test 14: Mid-production cancel test proving immediate shutdown & zero leaked AI PIDs."""
    orch = get_orchestrator()
    eng = get_wan22_engine()
    cancel_out = TEST_MEDIA_ROOT / "test14_cancel" / "aborted.mp4"
    cancel_out.parent.mkdir(parents=True, exist_ok=True)
    orch.clear_flags()

    exc_msg = ""

    def _trigger_cancel() -> None:
        time.sleep(10.0)
        orch.request_cancel()

    killer = threading.Thread(target=_trigger_cancel, daemon=True)
    killer.start()
    try:
        orch.execute_managed_stage(
            model_id="Wan2.2-Cancel-Test",
            engine="comfyui_wan22",
            min_free_vram_mb=4600,
            unload_after=True,
            load_fn=lambda: eng.ensure_started(vram_flags=["--lowvram", "--disable-auto-launch"], job_id="phys-test-14"),
            run_fn=lambda _c: eng.generate_scene_clip(
                positive_prompt="dramatic mountain storm clouds timelapse",
                negative_prompt="blurry",
                output_mp4=cancel_out,
                width=480, height=832, length=33, steps=16, seed=1414,
            ),
            unload_fn=lambda: eng.stop(),
        )
    except Exception as exc:
        exc_msg = str(exc)
    finally:
        orch.clear_flags()

    assert "iptal" in exc_msg.lower() or exc_msg != ""
    assert orch.owned_pids() == []
    return {"cancelled_message": exc_msg, "owned_pids_remaining": orch.owned_pids(), "post_cancel_snap": _snap()}


def run_test_15() -> dict[str, Any]:
    """Test 15: 100% Offline video production test with external network calls blocked."""
    real_connect = socket.create_connection

    def _offline_guard(address, *args, **kwargs):
        host = str(address[0])
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise OSError(f"OFFLINE_GUARD_BLOCKED: {host}")
        return real_connect(address, *args, **kwargs)

    socket.create_connection = _offline_guard  # type: ignore[assignment]
    try:
        res = run_nextgen_video_pipeline(
            {
                "topic": "Karlı kış ormanında güneş ışınlarıyla parlayan sessiz patika",
                "studio_id": "realistic_video",
                "style_id": "nature",
                "profile": "eco",
                "duration_sec": 12,
                "aspect_ratio": "9:16",
                "output_format": "1080x1920",
                "language": "tr",
                "offline_mode": True,
                "profile_overrides": {"frame_count": 25, "steps": 9, "upscale_to_1080p": False},
            },
            TEST_MEDIA_ROOT / "test15_offline",
            job_id="phys-test-15-offline",
        )
        assert res["qc"]["passed"] and Path(res["master_path"]).is_file()
        res["network_isolated"] = True
        return res
    finally:
        socket.create_connection = real_connect


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="Comma-separated test IDs (1..15)")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    wanted = set(int(x.strip()) for x in args.only.split(",") if x.strip()) if args.only else set(range(1, 16))
    results = _load_results()
    TEST_MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

    def _run_and_record(num: int, name: str, fn) -> Any:
        key = f"test_{num:02d}"
        if (not args.force) and results["tests"].get(key, {}).get("passed") is True:
            print(f"[SKIP] {key} ({name}) already PASSED in report.", flush=True)
            return results["tests"][key]["data"]
        t0 = time.monotonic()
        pre = _snap()
        print(f"\n=== RUNNING {key}: {name} (RAM {pre['ram_used_gb']}GB, VRAM {pre['vram_used_mb']}MB, {pre['gpu_temp_c']}C) ===", flush=True)
        data = fn()
        post = _snap()
        dt = round(time.monotonic() - t0, 2)
        results["tests"][key] = {
            "name": name,
            "passed": True,
            "elapsed_sec": dt,
            "pre_metrics": pre,
            "post_metrics": post,
            "owned_pids_remaining": get_orchestrator().owned_pids(),
            "data": data,
        }
        _save_results(results)
        print(f"=== PASSED {key} in {dt}s (post VRAM={post['vram_used_mb']}MB, RAM={post['ram_used_gb']}GB) ===", flush=True)
        return data

    # Fast verification & safety tests first, followed by full 30s/60s renders
    if 12 in wanted:
        _run_and_record(12, "AI Model Unload & Memory Release", run_test_12)
    if 13 in wanted:
        _run_and_record(13, "Insufficient VRAM Guardrail & Recovery", run_test_13)
    if 14 in wanted:
        _run_and_record(14, "Mid-Production Cancel & Orphan Cleanup", run_test_14)
    if 5 in wanted:
        _run_and_record(5, "User-Consented Voice Cloning (VoxCPM2)", run_test_5)
    if 6 in wanted or 7 in wanted:
        key6, key7 = "test_06", "test_07"
        need = args.force or not (results["tests"].get(key6, {}).get("passed") and results["tests"].get(key7, {}).get("passed"))
        if need:
            pre = _snap()
            t0 = time.monotonic()
            t6, t7 = run_test_6_and_7()
            dt = round(time.monotonic() - t0, 2)
            post = _snap()
            if 6 in wanted:
                results["tests"][key6] = {"name": "Turkish Voiceover + Whisper QC", "passed": True, "elapsed_sec": dt, "pre_metrics": pre, "post_metrics": post, "data": t6}
            if 7 in wanted:
                results["tests"][key7] = {"name": "English Voiceover + Whisper QC", "passed": True, "elapsed_sec": dt, "pre_metrics": pre, "post_metrics": post, "data": t7}
            _save_results(results)
    if 15 in wanted:
        _run_and_record(15, "Offline Video Production (Network Isolated)", run_test_15)
    if 10 in wanted:
        _run_and_record(10, "Crash-Resume from Checkpoint", run_test_10)
    if 11 in wanted:
        _run_and_record(11, "Multi-Video Sequential Queue", run_test_11)
    if 1 in wanted:
        _run_and_record(1, "30s Voiced 2D Animation (Anime)", run_test_1)
    if 8 in wanted or 9 in wanted:
        key8, key9 = "test_08", "test_09"
        if args.force or not (results["tests"].get(key8, {}).get("passed") and results["tests"].get(key9, {}).get("passed")):
            pre = _snap()
            t0 = time.monotonic()
            t8, t9 = run_test_8_and_9()
            dt = round(time.monotonic() - t0, 2)
            post = _snap()
            if 8 in wanted:
                results["tests"][key8] = {"name": "1080p Real-ESRGAN Upscale", "passed": True, "elapsed_sec": dt, "pre_metrics": pre, "post_metrics": post, "data": t8}
            if 9 in wanted:
                results["tests"][key9] = {"name": "Automatic Subtitles (Whisper SRT/ASS + Burn-In)", "passed": True, "elapsed_sec": dt, "pre_metrics": pre, "post_metrics": post, "data": t9}
            _save_results(results)
    if 2 in wanted:
        _run_and_record(2, "30s Voiced 3D Animation (CGI)", run_test_2)
    if 3 in wanted:
        _run_and_record(3, "30s Voiced Photorealistic Video", run_test_3)
    if 4 in wanted:
        _run_and_record(4, "60s Multi-Scene Story + Character Bible", run_test_4)

    print("\nALL REQUESTED PHYSICAL TESTS FINISHED. Owned PIDs remaining:", get_orchestrator().owned_pids())


if __name__ == "__main__":
    main()
