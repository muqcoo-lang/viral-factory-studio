"""Standalone Local FastAPI Voice Microservice (127.0.0.1:8789).

Endpoints:
- GET  /health
- GET  /voices
- POST /synthesize
- GET  /jobs/{job_id}
- POST /jobs/{job_id}/cancel
- POST /unload

Strictly loopback-bound, token-authenticated, size/length bounded, zero arbitrary file path / shell execution.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field

from vf_core.config import get_settings
from vf_core.security import verify_bearer_token

from .engine import VoiceEngineError, VoiceSynthesisRequest, get_voice_manager

app = FastAPI(title="Viral Factory AI — Local Turkish Voice Service", version="1.0.0")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])


def _require_voice_auth(x_vf_token: str | None = Header(default=None), authorization: str | None = Header(default=None)) -> str:
    settings = get_settings()
    tok = x_vf_token
    if not tok and authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:].strip()
    if not verify_bearer_token(tok, settings.local_api_token):
        raise HTTPException(status_code=401, detail="Unauthorized local voice service request")
    return "local_voice_client"


class SynthesizeBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=2500)
    language: str = Field(default="tr", pattern=r"^(tr|tr-TR|en|en-US)$")
    engine: str = Field(default="auto_best_tr", pattern=r"^(auto_best_tr|ema_lightning|chatterbox_v3|freya_small)$")
    voice_id: str = Field(default="tr_narrator_cinematic", min_length=2, max_length=120)
    emotion: str = Field(default="calm_mystery", max_length=48)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    speed: float | None = Field(default=None, ge=0.7, le=1.35)
    exaggeration: float | None = Field(default=None, ge=0.15, le=1.2)
    cfg_weight: float | None = Field(default=None, ge=0.15, le=0.9)
    episode_id: str | None = Field(default=None, max_length=64)
    scene_id: str | None = Field(default=None, max_length=64)
    character_id: str | None = Field(default=None, max_length=64)
    allow_cache: bool = True


@app.get("/health")
def voice_health() -> dict[str, Any]:
    return get_voice_manager().health()


@app.get("/voices")
def list_voices(_actor: str = Depends(_require_voice_auth)) -> dict[str, Any]:
    return {"voices": get_voice_manager().list_voices()}


@app.post("/synthesize")
def synthesize(body: SynthesizeBody, _actor: str = Depends(_require_voice_auth)) -> dict[str, Any]:
    mgr = get_voice_manager()
    try:
        res = mgr.synthesize(
            VoiceSynthesisRequest(
                text=body.text,
                language=body.language,
                engine=body.engine,
                voice_id=body.voice_id,
                emotion=body.emotion,
                seed=body.seed,
                speed=body.speed,
                exaggeration=body.exaggeration,
                cfg_weight=body.cfg_weight,
                episode_id=body.episode_id,
                scene_id=body.scene_id,
                character_id=body.character_id,
                allow_cache=body.allow_cache,
            )
        )
        return res.to_dict()
    except VoiceEngineError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/jobs/{job_id}")
def get_job(job_id: str, _actor: str = Depends(_require_voice_auth)) -> dict[str, Any]:
    job = get_voice_manager().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Voice job not found")
    return job


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, _actor: str = Depends(_require_voice_auth)) -> dict[str, Any]:
    return get_voice_manager().cancel(job_id)


@app.post("/unload")
def unload_models(engine: str | None = None, _actor: str = Depends(_require_voice_auth)) -> dict[str, Any]:
    return get_voice_manager().unload(engine=engine)
