from types import SimpleNamespace
from pathlib import Path
import json
import asyncio
import numpy as np
import soundfile as sf
import pytest
from fastapi.testclient import TestClient

def test_dialogue_silent_fixture(tmp_path):
    from services.voice.director import synthesize_multi_speaker_dialogue
    class Stub:
        def synthesize(self, req, output_wav):
            sf.write(output_wav, np.zeros(4800, dtype=np.float32), 24000)
            return SimpleNamespace(engine="stub", word_timings=[dict(start=0, end=.1, text=req.text)])
    data = synthesize_multi_speaker_dialogue(
        [dict(text="Merhaba", speaker="A", pause_after_ms=100),
         dict(text="Selam", speaker="B", pause_after_ms=100)],
        tmp_path / "silence.wav", broadcast_master=False, voice_mgr=Stub())
    assert data["sample_rate"] == 48000
    assert data["duration_sec"] == pytest.approx(.6)
    assert [r["speaker"] for r in data["lines"]] == ["A", "B"]
    assert data["word_timings"][1]["start"] == pytest.approx(.3)
    with pytest.raises(ValueError):
        synthesize_multi_speaker_dialogue([], tmp_path / "empty.wav", voice_mgr=Stub())

def test_api_errors_omit_input():
    from main import validation_exception_handler
    from fastapi.exceptions import RequestValidationError
    request = SimpleNamespace(state=SimpleNamespace(request_id="demo"))
    ex = RequestValidationError([dict(type="missing", loc=["body","private-field"], input="private-input")])
    response = asyncio.run(validation_exception_handler(request, ex))
    assert response.status_code == 422 and b"private" not in response.body

def test_runtime_imports_and_compatibility():
    from services.production.queue_worker import enqueue_unified_job, get_queue_worker
    from services.factory.role_router import call_role_llm, resolve_model_for_role
    from services.video_engine.pipeline_v7 import run_v7_production_pipeline, run_surgical_revision_v7
    assert all(map(callable, (enqueue_unified_job, get_queue_worker, call_role_llm, resolve_model_for_role,
                             run_v7_production_pipeline, run_surgical_revision_v7)))

def test_release_inputs():
    root = Path(__file__).resolve().parents[2]
    from vf_core import __version__
    assert json.loads((root / "apps/studio/package.json").read_text())["version"] == __version__
    for name in ("assets/studio_icon.ico", "apps/desktop-win/assets/app.ico", "THIRD_PARTY_NOTICES.txt",
                 "scripts/init_env_and_db.ps1", "scripts/backup.ps1"):
        assert (root / name).stat().st_size > 0
    for p in (root / "workflows/n8n").glob("*.json"):
        assert json.loads(p.read_bytes())["active"] is False

def test_loopback_catalog_and_session(tmp_path, monkeypatch):
    import main
    from vf_core import config, db
    monkeypatch.setenv("VF_APP_ROOT", str(tmp_path))
    monkeypatch.setenv("VF_DATABASE_URL", "sqlite:///" + (tmp_path / "trial.db").as_posix())
    monkeypatch.setenv("VF_PUBLISH_TRANSPORT", "fake")
    monkeypatch.setenv("VF_BLOCK_OUTBOUND_PUBLISH_NETWORK", "true")
    monkeypatch.setenv("VF_GLOBAL_PUBLISH_KILL_SWITCH", "true")
    monkeypatch.setenv("VF_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "_session_factory", None)
    config.reload_settings()
    try:
        with TestClient(main.app) as client:
            assert client.get("/api/v1/health").json()["ready"] is True
            assert client.post("/api/v1/auth/session").status_code == 200
            assert client.get("/api/v1/v6/studios").status_code == 200
            assert client.get("/api/v1/v7/rooms/cartoon/presets").status_code == 200
    finally:
        if db._engine is not None:
            db._engine.dispose()
        config.get_settings.cache_clear()

def test_role_resolution_offline_and_installed(monkeypatch):
    from services.factory import role_router as rr
    monkeypatch.setattr(rr, "_load_persisted_overrides", lambda **_: ({}, "test"))
    state = {"online": False, "models": []}
    monkeypatch.setattr(rr, "fetch_downloaded_lemonade_models", lambda **_: state)
    assert rr.resolve_model_for_role("fast_hooks")["available"] is False
    state.update(online=True, models=[{"id":"demo-chat", "labels":["chat"], "supports_vision":False}])
    assert rr.resolve_model_for_role("fast_hooks")["model_id"] == "demo-chat"
