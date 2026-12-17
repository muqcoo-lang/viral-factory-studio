"""Comprehensive Unit & FFmpeg Integration Tests for v7.1 Fixes, Uncapped Scanner & Cartoon Studio."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from vf_core import config as cfg_mod
from vf_core import db as db_mod


@pytest.fixture()
def isolated_v71_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate VF_APP_ROOT, SQLite test DB, and FFmpeg/FFprobe binaries per test."""
    app_root = tmp_path / "vf71_root"
    app_root.mkdir(parents=True, exist_ok=True)
    db_file = app_root / "test_v71.db"

    real_ffmpeg = Path(os.environ.get("LOCALAPPDATA", "")) / "ViralFactoryAI" / "runtime" / "ffmpeg" / "bin" / "ffmpeg.exe"
    real_ffprobe = Path(os.environ.get("LOCALAPPDATA", "")) / "ViralFactoryAI" / "runtime" / "ffmpeg" / "bin" / "ffprobe.exe"

    monkeypatch.setenv("VF_APP_ROOT", str(app_root))
    monkeypatch.setenv("VF_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("VF_LOCAL_API_TOKEN", "test-v71-local-token-xyz")
    if real_ffmpeg.is_file():
        monkeypatch.setenv("VF_FFMPEG_BIN", str(real_ffmpeg))
    if real_ffprobe.is_file():
        monkeypatch.setenv("VF_FFPROBE_BIN", str(real_ffprobe))
    cfg_mod.reload_settings()

    eng = db_mod.init_engine(f"sqlite:///{db_file.as_posix()}")
    db_mod.ensure_schema_columns(eng)

    yield app_root

    monkeypatch.undo()
    cfg_mod.reload_settings()


def _make_synth_mp4(ffmpeg: str, out_mp4: Path, *, duration_sec: float = 2.0, color: str = "blue") -> None:
    """Create a tiny real motion MP4 test clip (animated crop so motion delta > 0)."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi",
            "-i", f"testsrc2=size=640x480:rate=24:duration={duration_sec:.2f}",
            "-vf", "crop=480:360:(iw-480)*abs(sin(t)):(ih-360)/2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )


def _make_synth_wav(ffmpeg: str, out_wav: Path, *, duration_sec: float = 4.0, freq: int = 330) -> None:
    """Create a non-silent real mono 48 kHz WAV test audio file."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi",
            "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration_sec:.2f}",
            "-af", "volume=0.35",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )


def test_uncapped_installed_model_scanner_and_auto_heal(isolated_v71_env: Path, monkeypatch: pytest.MonkeyPatch):
    from services.ai_providers import hardware_advisor as ha
    from services.ai_providers import router_v7 as rv7

    comfy_unet = isolated_v71_env / "ComfyUI" / "models" / "unet"
    comfy_unet.mkdir(parents=True, exist_ok=True)
    custom_gguf = comfy_unet / "Custom-Wan2.2-Test-Q6.gguf"
    # Truncated sparse-style file of 450 MB so size threshold passes without real disk bloat
    with open(custom_gguf, "wb") as f:
        f.seek(450 * 1024 * 1024 - 1)
        f.write(b"\0")

    fake_lem = {
        "installed": True,
        "running": True,
        "models": ["Gemma-4-12B-it-GGUF", "Qwen4-35B-A3B-Uncensored-GGUF", "UD-Q8_K_XL"],
        "model_details": [
            {"id": "Gemma-4-12B-it-GGUF", "labels": ["chat", "vision"], "size_gb": 6.8, "checkpoint": ""},
            {"id": "Qwen4-35B-A3B-Uncensored-GGUF", "labels": ["chat"], "size_gb": 34.4, "checkpoint": ""},
            {"id": "UD-Q8_K_XL", "labels": ["chat"], "size_gb": 58.0, "checkpoint": ""},
        ],
    }
    monkeypatch.setattr(ha, "probe_lemonade_status", lambda: fake_lem)
    monkeypatch.setattr(ha, "probe_ollama_status", lambda: {"installed": False, "running": False, "models": [], "model_details": []})
    monkeypatch.setattr(ha, "resolve_comfy_root", lambda _root=None: isolated_v71_env / "ComfyUI")
    monkeypatch.setattr(ha, "_detect_any_gpu_windows", lambda: {"available": True, "vram_total_mb": 8192, "name": "RTX 3060 Ti"})

    scan = ha.scan_installed_local_models(storage_root=isolated_v71_env, vram_mb_hint=8192)
    lem_ids = {m["id"]: m for m in scan["by_provider"]["lemonade"]}
    # ALL 3 models MUST be listed despite 8 GB VRAM!
    assert "Gemma-4-12B-it-GGUF" in lem_ids
    assert "Qwen4-35B-A3B-Uncensored-GGUF" in lem_ids
    assert "UD-Q8_K_XL" in lem_ids
    assert lem_ids["Qwen4-35B-A3B-Uncensored-GGUF"]["selectable"] is True
    assert lem_ids["UD-Q8_K_XL"]["selectable"] is True
    assert lem_ids["UD-Q8_K_XL"]["hardware_fit"] == "heavy"

    wan_ids = {m["id"] for m in scan["by_provider"]["wan22_local"]}
    assert any("Custom-Wan2.2-Test-Q6" in wid for wid in wan_ids)

    # Simulate legacy saved router state pointing at nonexistent "Qwen3-14B-GGUF"
    cfg_file = cfg_mod.get_settings().data_root / "ai_router_v7.json"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(
        json.dumps(
            {
                "version": "7.0.0",
                "onboarding_completed": True,
                "slots": {
                    "director": {"provider": "lemonade", "model": "Qwen3-14B-GGUF", "endpoint_override": ""},
                    "video": {"provider": "wan22_local", "model": "wan22_ti2v_5b_q5", "endpoint_override": ""},
                    "voice": {"provider": "voxcpm2_local", "model": "VoxCPM2-48kHz", "endpoint_override": ""},
                },
            }
        ),
        encoding="utf-8",
    )

    rv7.invalidate_model_scan_cache()
    monkeypatch.setattr(rv7, "scan_installed_local_models", lambda custom_dirs=None: scan)
    cfg = rv7.get_router_config(force_rescan=True)
    assert cfg["slots"]["director"]["model"] == "Gemma-4-12B-it-GGUF"
    assert "UD-Q8_K_XL" in cfg["providers"]["lemonade"]["models"]
    assert "Qwen4-35B-A3B-Uncensored-GGUF" in cfg["providers"]["lemonade"]["models"]


def test_no_silent_offline_template_fallback_when_ai_fails(isolated_v71_env: Path, monkeypatch: pytest.MonkeyPatch):
    from services.research_rooms import room_engine as re_mod

    def _boom(**_kwargs):
        raise RuntimeError("Lemonade 404 model not found")

    monkeypatch.setattr(re_mod, "director_chat", _boom)

    with pytest.raises(RuntimeError, match="Yönetmen AI"):
        re_mod.generate_trend_script(topic="Mars Yeraltı Su Keşfi", use_ai=True)

    # Explicit manual/offline mode is allowed ONLY when user turns off use_ai
    manual_res = re_mod.generate_trend_script(topic="Mars Yeraltı Su Keşfi", use_ai=False)
    assert manual_res["ai_provider_used"] == "manual_skeleton"


def test_characterless_science_prompt_purity(isolated_v71_env: Path):
    from services.video_engine.pipeline_v7 import _build_plan_from_draft_or_director
    from services.video_engine.studios import build_studio_prompt

    plan = _build_plan_from_draft_or_director(
        {"topic": "Mars Yeraltı Su Keşfi", "duration_sec": 30, "language": "tr", "offline_mode": True},
        studio_id="realistic_video",
        style_id="sci_fi_live",
        character=None,
        work_dir=isolated_v71_env / "mars_work",
        job_id="job_mars_test",
    )
    assert plan["character_bible"] is None
    for sc in plan["scenes"]:
        pos = sc["positive_prompt"]
        low = pos.lower()
        assert "dark wool coat" not in low
        assert "olive knit sweater" not in low
        assert "kahraman (" not in low
        assert "industrial corridors" not in low
        assert "merak" not in low
        assert "dogal_anlatici" not in low

    built = build_studio_prompt(
        studio_id="realistic_video",
        style_id="sci_fi_live",
        scene_description="underground Martian basalt cavern glowing blue liquid reservoir rover floodlights",
        camera_override="slow cinematic push-in",
        emotion="merak",
        character_prompt_token="explorer helmet",
    )
    pos = built["positive_prompt"]
    assert "underground Martian basalt cavern" in pos
    assert pos.index("underground Martian basalt cavern") < pos.index("explorer helmet")
    assert "curious intrigued atmosphere" in pos
    assert "merak" not in pos.lower()


def test_av_sync_qc_gate_edit_priority_and_hero_cover(isolated_v71_env: Path):
    from services.video_engine.ai_editor_v7 import apply_ai_edit, build_ai_edit_plan
    from services.video_engine.enhancement import extract_hero_cover_frame, probe_video_stream
    from services.video_engine.qc_agent_v6 import inspect_final_render

    ffmpeg = str(cfg_mod.get_settings().resolved_ffmpeg_bin)
    if not Path(ffmpeg).is_file():
        pytest.skip("FFmpeg binary not installed on runner")

    wdir = isolated_v71_env / "av_test"
    clip0 = wdir / "c0.mp4"
    clip1 = wdir / "c1.mp4"
    voice_wav = wdir / "voice.wav"
    _make_synth_mp4(ffmpeg, clip0, duration_sec=2.0)
    _make_synth_mp4(ffmpeg, clip1, duration_sec=2.0)
    _make_synth_wav(ffmpeg, voice_wav, duration_sec=8.0)

    # Feedback color_grade MUST beat initial color_grade
    edit_plan = build_ai_edit_plan(
        scenes=[{"scene_index": 0, "duration_sec": 4.0}, {"scene_index": 1, "duration_sec": 4.0}],
        studio_id="realistic_video",
        color_grade="filmic_warm",
        enable_sfx=True,
        scene_durations=[4.0, 4.0],
        feedback_adjustments={"color_grade": "noir_contrast"},
    )
    assert edit_plan["color_grade"] == "noir_contrast"

    master_ok = wdir / "master_synced.mp4"
    apply_ai_edit(
        scene_clips=[clip0, clip1],
        edit_plan=edit_plan,
        output_path=master_ok,
        target_w=640,
        target_h=480,
        fps_out=24,
        voice_audio_path=voice_wav,
        bgm_audio_path=None,
        subtitle_path=None,
        target_duration_sec=8.0,
        scene_target_durations=[4.0, 4.0],
    )
    meta_ok = probe_video_stream(master_ok)
    assert meta_ok["ok"] is True
    assert float(meta_ok.get("av_duration_diff_sec") or 0.0) <= 0.45

    cover_png = wdir / "cover.png"
    out_cover = extract_hero_cover_frame(master_ok, cover_png)
    assert out_cover is not None and out_cover.is_file() and out_cover.stat().st_size > 1000

    # Create mismatched 2s video + 8s audio -> QC MUST FAIL (never 100/100!)
    mismatched_mp4 = wdir / "mismatched.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-i", str(clip0),
            "-i", str(voice_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            str(mismatched_mp4),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    qc_bad = inspect_final_render(mismatched_mp4, expect_audio=True, expect_min_width=480)
    assert qc_bad["passed"] is False
    assert any("uyumsuz" in f.lower() for f in qc_bad["failures"])


def test_surgical_qc_rejects_coherent_but_offtopic_video(isolated_v71_env: Path, monkeypatch: pytest.MonkeyPatch):
    from services.video_engine import surgical_qc_v7 as sqc
    from services.video_engine.surgical_qc_v7 import SurgicalRevisionLayer

    monkeypatch.setattr(
        sqc,
        "inspect_final_render",
        lambda *_args, **_kw: {
            "passed": True,
            "technical_score": 100.0,
            "failures": [],
            "meta": {"has_audio": True, "av_duration_diff_sec": 0.1},
            "audio": {"measured": True, "clipping_free": True, "loudness_ok": True},
            "black_and_freeze": {"black_pass": True, "freeze_pass": True},
            "visual": {"has_real_motion": True},
            "subtitle_verified": True,
        },
    )
    monkeypatch.setattr(
        sqc,
        "inspect_contact_sheet_vlm",
        lambda **_kw: {
            "vlm_checked": True,
            "visual_coherence": 90,
            "prompt_adherence": 25,
            "artifact_severity": "none",
            "bad_scene_indices": [],
            "recommended_layer": "FULL_SCRIPT_REWRITE",
            "notes_tr": "Mars yerine alakasız paltolu adam gösterilmiş.",
        },
    )

    out = sqc.evaluate_surgical_qc(
        video_path=isolated_v71_env / "dummy.mp4",
        contact_sheet_path=None,
        topic="Mars Yeraltı Su Keşfi",
        studio_id="realistic_video",
        scenes_meta=[{"scene_index": 0}],
        expected_scenes=["Martian canyon sub-surface blue ice discovery"],
        run_vlm=True,
    )
    assert out["passed"] is False
    assert out["recommended_layer"] == SurgicalRevisionLayer.FULL_SCRIPT_REWRITE.value


def test_cartoon_studio_dialogues_multivoice_and_script_aligned_ass(isolated_v71_env: Path, monkeypatch: pytest.MonkeyPatch):
    from services.research_rooms.draft_vault import update_script_draft
    from services.research_rooms.room_engine import generate_cartoon_script
    from services.video_engine import pipeline_v7 as pv7
    from services.video_engine.pipeline_v6 import _run_stage5_subtitles_and_bgm

    ffmpeg = str(cfg_mod.get_settings().resolved_ffmpeg_bin)
    if not Path(ffmpeg).is_file():
        pytest.skip("FFmpeg binary not installed on runner")

    res = generate_cartoon_script(
        premise="Mars Yeraltı Su Keşfi çizgi film macerası",
        cartoon_style="cartoon",
        duration_sec=30,
        use_ai=False,
    )
    draft = res["draft"]
    assert draft["room_type"] == "cartoon_studio"
    assert len(draft["characters"]) >= 2
    assert draft["characters"][0]["voice_key"] != draft["characters"][1]["voice_key"]
    assert all(len(sc.get("dialogues") or []) >= 2 for sc in draft["scenes"])

    # Inline edit dialogue -> narration_segment updates cleanly
    edited_scenes = list(draft["scenes"])
    edited_scenes[0]["dialogues"][0]["text"] = "Mars Yeraltı Su Keşfi bugün başlıyor!"
    updated = update_script_draft(draft["id"], {"scenes": edited_scenes})
    assert updated is not None
    assert "Mars Yeraltı Su Keşfi bugün başlıyor!" in updated["scenes"][0]["narration_segment"]

    # Fake VoxCPM2 VoiceManager so we verify per-speaker voice_id routing cleanly
    captured_voices: list[tuple[str, str]] = []

    class _FakeVoiceMgr:
        def synthesize(self, req, output_wav):
            captured_voices.append((req.voice_id, req.text))
            _make_synth_wav(ffmpeg, Path(output_wav), duration_sec=1.6, freq=300 + len(captured_voices) * 40)
            return SimpleNamespace(wav_path=str(output_wav))

        def unload(self):
            return None

    import services.voice.engine as ve_mod

    monkeypatch.setattr(ve_mod, "get_voice_manager", lambda: _FakeVoiceMgr())

    plan = {
        "title": updated["title"],
        "language": "tr",
        "characters": updated["characters"],
        "scenes": updated["scenes"][:2],
    }
    wdir = isolated_v71_env / "cartoon_work"
    voice_wav, _spent, scene_durs, dialogue_timings = pv7._run_slot3_voice(
        plan=plan,
        work_dir=wdir,
        request={"language": "tr"},
        voice_provider="voxcpm2_local",
        voice_model="VoxCPM2-48kHz",
        emotion_override=None,
        job_id="job_cartoon_1",
        job_spent_usd=0.0,
        force_resynth=True,
    )
    assert voice_wav.is_file()
    assert len(scene_durs) == 2
    assert len({vid for vid, _ in captured_voices}) >= 2
    assert len(dialogue_timings) >= 4

    # Script-aligned subtitles preserve exact Turkish words (NO ASR typos!) and speaker labels
    sub_meta = _run_stage5_subtitles_and_bgm(
        voice_wav=voice_wav,
        plan=plan,
        work_dir=wdir,
        language="tr",
        offline_mode=True,
        dialogue_timings=dialogue_timings,
    )
    ass_text = Path(sub_meta["ass_path"]).read_text(encoding="utf-8")
    assert "Mars Yeraltı Su Keşfi" in ass_text
    assert "bugün başlıyor!" in ass_text
    assert f"{updated['characters'][0]['name']}:" in ass_text
