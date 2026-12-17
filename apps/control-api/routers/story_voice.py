"""Control Plane API routes for Turkish Voice Studio, Story Engine, Shot Timeline, Story QC, and Audience Voting."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from uuid import uuid4

from auth import APIException, require_auth, require_local_user
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from engines.blender.story_renderer import render_story_episode
from services.agents.story_qc import evaluate_story_mp4_qc
from services.story.engine import StoryEngineService
from services.voice.cloning import (
    VoiceCloningError,
    create_cloned_voice_profile,
    create_designed_voice_profile,
    hard_delete_voice_profile,
    open_decrypted_reference_wav,
    revoke_voice_profile,
    serialize_voice_profile,
)
from services.voice.director import (
    CREATOR_EMOTIONS,
    VARIANT_PROFILES,
    apply_pronunciation_dict,
    load_pronunciation_dict,
    pronunciation_dict_sha256,
    save_pronunciation_dict,
    synthesize_directed_performance,
    synthesize_multi_speaker_dialogue,
)
from services.voice.engine import EMOTION_VERSION, VoiceEngineError, VoiceSynthesisRequest, get_voice_manager
from vf_core.config import get_settings
from vf_core.db import get_db
from vf_core.models import (
    AudienceVote,
    PublishBundle,
    StoryCharacter,
    StoryEpisode,
    StorySeries,
    StoryShot,
    VoiceJob,
    VoiceProfile,
    VoiceSample,
)
from vf_core.security import SecurityError, safe_resolve_under

router = APIRouter(prefix="/api/v1", tags=["story_and_voice"])

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_SLUG_RE = re.compile(r"^[a-zA-Z0-9_\-]+$")


_ENGINE_RE = r"^(auto_best_tr|voxcpm2_ahenk|voxcpm2|edge_tts|ema_lightning|chatterbox_v3|moss_nano|freya_small)$"


class VoiceSynthAPIRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2500)
    language: str = Field(default="tr", pattern=r"^(tr|tr-TR|en|en-US)$")
    engine: str = Field(default="voxcpm2", pattern=_ENGINE_RE)
    voice_id: str = Field(default="tr_voxcpm2_belgesel_erkek", min_length=2, max_length=120)
    voice_profile_id: str | None = None
    voice_prompt: str | None = Field(default=None, max_length=400)
    broadcast_master: bool = True
    master_preset: str = Field(default="broadcast_doc", pattern=r"^(broadcast_doc|intimate_story|raw)$")
    emotion: str = Field(default="dogal_anlatici", max_length=48)
    variant: str = Field(default="normal", pattern=r"^(normal|dramatik|yuksek_enerji)$")
    use_director: bool = True
    genre: str = Field(default="mystery_thriller", max_length=64)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    speed: float | None = Field(default=None, ge=0.75, le=1.35)
    pause_before_ms: int | None = Field(default=None, ge=0, le=3000)
    pause_after_ms: int | None = Field(default=None, ge=0, le=3000)
    emphasis_words: list[str] = Field(default_factory=list, max_length=12)
    exaggeration: float | None = Field(default=None, ge=0.15, le=1.2)
    cfg_weight: float | None = Field(default=None, ge=0.15, le=0.9)
    episode_id: str | None = None
    scene_id: str | None = None
    character_id: str | None = None
    allow_cache: bool = True


class VoiceDesignRequest(BaseModel):
    display_name: str = Field(..., min_length=2, max_length=120)
    voice_prompt: str = Field(..., min_length=6, max_length=400)
    sample_text: str = Field(
        default="Merhaba! Bu ses yalnızca yazılı tariften sıfırdan tasarlanmış yerel 48 kilohertz Türkçe anlatıcıdır.",
        min_length=4,
        max_length=500,
    )
    emotion: str = Field(default="dogal_anlatici", max_length=48)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)


class VoiceDesignPreviewRequest(BaseModel):
    voice_prompt: str = Field(..., min_length=6, max_length=400)
    sample_text: str = Field(
        default="Gece yarısı stüdyoda mikrofon açıldı ve anlatım tek seferde netleşti.",
        min_length=4,
        max_length=500,
    )
    emotion: str = Field(default="dogal_anlatici", max_length=48)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    broadcast_master: bool = Field(default=True)


class DialogueLineItem(BaseModel):
    speaker: str = Field(default="Anlatıcı", max_length=64)
    text: str = Field(..., min_length=1, max_length=600)
    engine: str = Field(default="voxcpm2", pattern=_ENGINE_RE)
    voice_id: str = Field(default="tr_voxcpm2_belgesel_erkek", max_length=120)
    voice_profile_id: str | None = None
    voice_prompt: str | None = Field(default=None, max_length=400)
    emotion: str = Field(default="dogal_anlatici", max_length=48)
    pause_after_ms: int = Field(default=240, ge=60, le=1500)


class MultiSpeakerDialogueRequest(BaseModel):
    lines: list[DialogueLineItem] = Field(..., min_length=1, max_length=20)
    broadcast_master: bool = True


class VoiceABCompareRequest(BaseModel):
    text: str = Field(..., min_length=2, max_length=500)
    engine_a: str = Field(default="voxcpm2", pattern=_ENGINE_RE)
    emotion_a: str = Field(default="merak", max_length=48)
    variant_a: str = Field(default="normal", pattern=r"^(normal|dramatik|yuksek_enerji)$")
    engine_b: str = Field(default="voxcpm2", pattern=_ENGINE_RE)
    emotion_b: str = Field(default="enerjik_belgesel", max_length=48)
    variant_b: str = Field(default="dramatik", pattern=r"^(normal|dramatik|yuksek_enerji)$")
    voice_profile_id: str | None = None
    seed: int = Field(default=42, ge=0, le=2_147_483_647)


class EpisodeRenderRequest(BaseModel):
    profile: str = Field(default="final", pattern=r"^(animatic|final)$")
    voice_engine: str = Field(default="voxcpm2", pattern=_ENGINE_RE)
    voice_profile_id: str | None = None
    force_shot_ids: list[str] = Field(default_factory=list, max_length=32)


class StoryGenerateRequest(BaseModel):
    topic_or_premise: str = Field(..., min_length=4, max_length=1200)
    genre: str = Field(default="mystery_thriller", max_length=48)
    language: str = Field(default="tr-TR", max_length=16)
    episode_title: str | None = Field(default=None, max_length=200)
    target_duration_sec: int = Field(default=35, ge=20, le=120)
    character_count: int = Field(default=2, ge=1, le=4)


class NextEpisodeGenerateRequest(BaseModel):
    winning_branch: str | None = Field(default=None, pattern=r"^[AB]$")
    choice_hint: str | None = Field(default=None, max_length=500)
    target_duration_sec: int = Field(default=35, ge=20, le=120)


class PronunciationUpdateRequest(BaseModel):
    entries: dict[str, str] = Field(default_factory=dict)


class VoiceCloneRevokeRequest(BaseModel):
    reason: str = Field(default="Kullanıcı tarafından iptal edildi", max_length=240)


class ShotUpdateRequest(BaseModel):
    dialogue_text: str | None = Field(default=None, min_length=2, max_length=600)
    emotion: str | None = Field(default=None, max_length=48)
    speaker: str | None = Field(default=None, max_length=64)
    camera_motion: str | None = Field(default=None, max_length=48)
    diegetic_label: str | None = Field(default=None, max_length=80)
    visual_prompt: str | None = Field(default=None, max_length=500)
    speed: float | None = Field(default=None, ge=0.75, le=1.35)
    pause_ms: int | None = Field(default=None, ge=0, le=3000)
    emphasis: str | None = Field(default=None, max_length=120)


class ShotRerenderRequest(BaseModel):
    profile: str = Field(default="final", pattern=r"^(animatic|final)$")
    voice_engine: str = Field(default="voxcpm2", pattern=_ENGINE_RE)
    voice_profile_id: str | None = None


class VoteSubmitRequest(BaseModel):
    platform: str = Field(default="manual", pattern=r"^(youtube|instagram|tiktok|manual|simulation)$")
    voter_external_id: str = Field(..., min_length=1, max_length=120)
    raw_comment: str = Field(..., min_length=1, max_length=400)
    is_simulation: bool = False


class VotingCloseRequest(BaseModel):
    include_simulation: bool = False
    override_winner: str | None = Field(default=None, pattern=r"^[AB]$")


def _episode_work_dir(episode_id: str) -> Path:
    if not _SAFE_SLUG_RE.match(episode_id):
        raise APIException(400, "INVALID_EPISODE_ID", "Geçersiz bölüm kimliği")
    base = get_settings().app_root / "media" / "stories"
    base.mkdir(parents=True, exist_ok=True)
    return safe_resolve_under(base, episode_id)


# --- TURKISH VOICE STUDIO ENDPOINTS ---


@router.get("/voice/health")
def api_voice_health(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_voice_manager().health()


@router.get("/voice/voices")
def api_voice_list(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"voices": get_voice_manager().list_voices()}


@router.get("/voice/benchmarks")
def api_voice_benchmarks(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    app_root = get_settings().app_root
    bench_file = app_root / "data" / "voice_benchmarks" / "ab_eval" / "voice_benchmark_results.json"
    v3_file = app_root / "data" / "voice_benchmarks" / "creator_studio_3_0" / "voice_3_0_benchmark.json"
    data = json.loads(bench_file.read_text(encoding="utf-8")) if bench_file.is_file() else {}
    v3_data = json.loads(v3_file.read_text(encoding="utf-8")) if v3_file.is_file() else {}
    blind_samples = [
        {"blind_id": "Ses A", "engine": "ema_lightning", "clip": "passage_60s", "url": "/api/v1/voice/benchmark-audio/ema_lightning/passage_60s"},
        {"blind_id": "Ses B", "engine": "chatterbox_v3", "clip": "passage_60s", "url": "/api/v1/voice/benchmark-audio/chatterbox_v3/passage_60s"},
        {"blind_id": "Ses C", "engine": "freya_small", "clip": "passage_60s", "url": "/api/v1/voice/benchmark-audio/freya_small/passage_60s"},
    ]
    if (app_root / "data" / "voice_benchmarks" / "creator_studio_3_0" / "vd_ema_story_dramatik.wav").is_file():
        blind_samples.append(
            {"blind_id": "Ses D (3.0 Yönetmen)", "engine": "creator_studio_3_0", "clip": "vd_ema_story_dramatik", "url": "/api/v1/voice/benchmark-audio/creator_studio_3_0/vd_ema_story_dramatik"}
        )
    if (app_root / "data" / "voice_benchmarks" / "creator_studio_3_0" / "moss_nano_story_tr.wav").is_file():
        blind_samples.append(
            {"blind_id": "Ses E (MOSS-Nano CPU)", "engine": "creator_studio_3_0", "clip": "moss_nano_story_tr", "url": "/api/v1/voice/benchmark-audio/creator_studio_3_0/moss_nano_story_tr"}
        )
    return {"available": bool(data or v3_data), "engines": data, "creator_studio_3_0": v3_data, "blind_samples": blind_samples}


@router.get("/voice/benchmark-audio/{engine}/{clip}")
def api_voice_benchmark_audio(
    engine: str,
    clip: str,
    _actor: str = Depends(require_auth),
):
    if engine not in ("ema_lightning", "freya_small", "chatterbox_v3", "creator_studio_3_0"):
        raise APIException(400, "INVALID_ENGINE", "Geçersiz TTS motoru")
    if not _SAFE_SLUG_RE.match(clip):
        raise APIException(400, "INVALID_CLIP", "Geçersiz ses klibi adı")
    base = (
        get_settings().app_root / "data" / "voice_benchmarks"
        if engine == "creator_studio_3_0"
        else get_settings().app_root / "data" / "voice_benchmarks" / "ab_eval"
    )
    try:
        target = safe_resolve_under(base, f"{engine}/{clip}.wav")
    except SecurityError as exc:
        raise APIException(403, "PATH_DENIED", str(exc)) from exc
    if not target.is_file():
        raise APIException(404, "AUDIO_NOT_FOUND", "Örnek ses dosyası bulunamadı")
    return FileResponse(str(target), media_type="audio/wav", filename=f"{engine}_{clip}.wav")


@router.get("/voice/director/emotions")
def api_voice_director_emotions(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {
        "emotions": CREATOR_EMOTIONS,
        "variants": VARIANT_PROFILES,
    }


@router.get("/voice/pronunciation")
def api_get_pronunciation(_actor: str = Depends(require_auth)) -> dict[str, Any]:
    return {"entries": load_pronunciation_dict()}


@router.put("/voice/pronunciation")
def api_update_pronunciation(
    body: PronunciationUpdateRequest,
    _actor: str = Depends(require_local_user),
) -> dict[str, Any]:
    saved = save_pronunciation_dict(body.entries)
    return {"entries": saved, "count": len(saved)}


@router.post("/voice/director/synthesize")
@router.post("/voice/director/resynthesize-sentence")
def api_voice_director_synthesize(
    body: VoiceSynthAPIRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Expressive multi-segment or single-sentence Voice Director synthesis with DPAPI-decrypted clone profile & versioned cache key."""
    import hashlib
    from contextlib import nullcontext

    vp_row: VoiceProfile | None = None
    sample_row: VoiceSample | None = None
    engine = body.engine
    eff_voice_id = body.voice_id
    eff_voice_prompt = body.voice_prompt
    eff_prompt_text: str | None = None
    design_wav: str | None = None
    if body.voice_profile_id and body.voice_profile_id.startswith("builtin:"):
        cand_vid = body.voice_profile_id.split(":", 1)[1].strip()
        allowed_builtin = {
            "tr_voxcpm2_belgesel_erkek",
            "tr_voxcpm2_hikaye_kadin",
            "tr_voxcpm2_sinema_gerilim",
            "tr_voxcpm2_podcast_samimi",
        }
        if cand_vid not in allowed_builtin:
            raise APIException(404, "VOICE_PROFILE_NOT_FOUND", f"Bilinmeyen yerleşik ses profili: {cand_vid}")
        eff_voice_id = cand_vid
        engine = "voxcpm2"
    elif body.voice_profile_id:
        vp_row = db.get(VoiceProfile, body.voice_profile_id)
        if not vp_row:
            raise APIException(404, "VOICE_PROFILE_NOT_FOUND", "Ses profili bulunamadı")
        if not vp_row.consent_confirmed or vp_row.revoked_at is not None:
            raise APIException(403, "VOICE_PROFILE_REVOKED", "Bu ses profili iptal edilmiş veya aktif değil")
        ep_meta = vp_row.emotion_presets_json or {}
        if vp_row.source_kind == "voice_design":
            eff_voice_prompt = eff_voice_prompt or str(ep_meta.get("voice_prompt") or "").strip() or None
            if engine == "auto_best_tr":
                engine = "voxcpm2"
            for cand_p in (vp_row.preview_wav_paths_json or {}).values():
                if cand_p and Path(str(cand_p)).is_file():
                    design_wav = str(cand_p)
                    break
        else:
            sample_row = db.execute(select(VoiceSample).where(VoiceSample.profile_id == vp_row.id).order_by(VoiceSample.created_at.asc())).scalars().first()
            if not sample_row:
                raise APIException(404, "VOICE_SAMPLE_NOT_FOUND", "Klon ses referans örneği bulunamadı")
            if body.genre != "selected_delivery":
                eff_prompt_text = str(ep_meta.get("reference_transcript") or "").strip() or None
            if engine == "auto_best_tr":
                engine = vp_row.engine_name or "voxcpm2"

    dict_hash = pronunciation_dict_sha256()
    cache_key = hashlib.sha256(
        json.dumps(
            {
                "mode": "director_4_1",
                "text": body.text,
                "engine": engine,
                "voice_id": eff_voice_id,
                "voice_profile_id": body.voice_profile_id or "",
                "voice_prompt": eff_voice_prompt or "",
                "broadcast_master": body.broadcast_master,
                "pronunciation_dict_sha256": dict_hash,
                "emotion_version": EMOTION_VERSION,
                "emotion": body.emotion,
                "variant": body.variant,
                "genre": body.genre,
                "speed": body.speed,
                "pause_before_ms": body.pause_before_ms,
                "pause_after_ms": body.pause_after_ms,
                "emphasis_words": body.emphasis_words,
                "seed": body.seed,
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    out_wav = get_settings().app_root / "data" / "voice_cache" / f"{cache_key}.wav"
    ref_ctx = open_decrypted_reference_wav(vp_row, sample_row) if (vp_row and sample_row) else nullcontext(None)
    try:
        with ref_ctx as dec_prompt:
            res = synthesize_directed_performance(
                body.text,
                out_wav,
                engine=engine,
                voice_id=eff_voice_id,
                voice_profile_id=body.voice_profile_id,
                base_emotion=body.emotion,
                variant=body.variant,
                genre=body.genre,
                seed=body.seed,
                speed_override=body.speed,
                pause_before_ms=body.pause_before_ms,
                pause_after_ms=body.pause_after_ms,
                emphasis_words=body.emphasis_words or None,
                audio_prompt_path=str(dec_prompt) if dec_prompt is not None else design_wav,
                prompt_text=eff_prompt_text,
                voice_prompt=eff_voice_prompt,
                broadcast_master=body.broadcast_master,
                voice_mgr=get_voice_manager(),
            )
    except (VoiceEngineError, VoiceCloningError, ValueError) as exc:
        raise APIException(422, "VOICE_DIRECTOR_FAILED", str(exc)) from exc

    res["cache_key"] = cache_key
    res["pronunciation_dict_sha256"] = dict_hash
    res["emotion_version"] = EMOTION_VERSION
    res["audio_url"] = f"/api/v1/voice/audio/{cache_key}"
    return res


@router.post("/voice/director/ab-compare")
def api_voice_director_ab_compare(
    body: VoiceABCompareRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Synthesize the exact same short Turkish passage under two configurations (A vs B) for instant side-by-side listening."""
    res_a = api_voice_director_synthesize(
        VoiceSynthAPIRequest(
            text=body.text,
            engine=body.engine_a,
            emotion=body.emotion_a,
            variant=body.variant_a,
            voice_profile_id=body.voice_profile_id,
            seed=body.seed,
        ),
        _actor=_actor,
        db=db,
    )
    res_b = api_voice_director_synthesize(
        VoiceSynthAPIRequest(
            text=body.text,
            engine=body.engine_b,
            emotion=body.emotion_b,
            variant=body.variant_b,
            voice_profile_id=body.voice_profile_id,
            seed=body.seed,
        ),
        _actor=_actor,
        db=db,
    )
    return {
        "text": body.text,
        "sample_a": {
            "label": f"A · {body.engine_a} ({body.emotion_a}/{body.variant_a})",
            "audio_url": res_a["audio_url"],
            "cache_key": res_a["cache_key"],
            "duration_sec": res_a["duration_sec"],
        },
        "sample_b": {
            "label": f"B · {body.engine_b} ({body.emotion_b}/{body.variant_b})",
            "audio_url": res_b["audio_url"],
            "cache_key": res_b["cache_key"],
            "duration_sec": res_b["duration_sec"],
        },
    }


@router.get("/voice/clones")
@router.get("/voice/profiles")
def api_list_voice_clones(
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    profs = db.execute(select(VoiceProfile).order_by(desc(VoiceProfile.created_at))).scalars().all()
    items = []
    for p in profs:
        samples = db.execute(select(VoiceSample).where(VoiceSample.profile_id == p.id)).scalars().all()
        items.append(serialize_voice_profile(p, list(samples)))
    return {"profiles": items}


@router.post("/voice/clones", status_code=201)
@router.post("/voice/profiles", status_code=201)
async def api_create_voice_clone(
    display_name: str = Form(..., min_length=2, max_length=120),
    consent_confirmed: bool = Form(...),
    consent_text: str = Form(default="Bu ses kaydının bana ait olduğunu veya açık kullanım iznine sahip olduğumu, yalnızca bu bilgisayarda yerel olarak işleneceğini onaylıyorum."),
    permission_scope: str = Form(default="personal"),
    retention_days: int = Form(default=90, ge=1, le=365),
    source_type: str = Form(default="upload"),
    engine: str = Form(default="voxcpm2"),
    allow_in_automation: bool = Form(default=False),
    generate_previews: bool = Form(default=True),
    audio_file: UploadFile = File(...),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    import tempfile
    raw_bytes = await audio_file.read()
    if len(raw_bytes) > 50 * 1024 * 1024:
        raise APIException(413, "AUDIO_TOO_LARGE", "Ses dosyası 50 MB sınırını aşıyor.")
    suffix = Path(audio_file.filename or "recording.wav").suffix.lower() or ".wav"
    if suffix not in (".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac"):
        raise APIException(400, "UNSUPPORTED_AUDIO_FORMAT", "Desteklenen formatlar: WAV, MP3, M4A, WEBM, OGG, FLAC")
    tmp_dir = get_settings().app_root / "data" / "voice_clones" / "_staging"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=tmp_dir, suffix=suffix, delete=False) as tf:
        tf.write(raw_bytes)
        tmp_path = Path(tf.name)
    try:
        result = create_cloned_voice_profile(
            db,
            display_name=display_name,
            sample_file_path=tmp_path,
            consent_confirmed=consent_confirmed,
            consent_statement=consent_text,
            permission_scope=permission_scope,
            retention_days=retention_days,
            engine_name=engine,
            source_origin=source_type,
            allow_in_automation=allow_in_automation,
            generate_previews=generate_previews,
            actor=actor,
        )
        db.commit()
    except VoiceCloningError as exc:
        db.rollback()
        raise APIException(422, "VOICE_CLONE_FAILED", str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)
    return result


@router.get("/voice/clones/{profile_id}/preview/{emotion}")
@router.get("/voice/profiles/{profile_id}/preview/{emotion}")
def api_voice_clone_preview(
    profile_id: str,
    emotion: str,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
):
    if not _SAFE_SLUG_RE.match(profile_id) or not _SAFE_SLUG_RE.match(emotion):
        raise APIException(400, "INVALID_PARAM", "Geçersiz profil veya duygu parametresi")
    vp = db.get(VoiceProfile, profile_id)
    if not vp:
        raise APIException(404, "VOICE_PROFILE_NOT_FOUND", "Klon ses profili bulunamadı")
    base = get_settings().app_root / "data" / "voice_clones"
    try:
        target = safe_resolve_under(base, f"{vp.slug}/preview_{emotion}.wav")
    except SecurityError as exc:
        raise APIException(403, "PATH_DENIED", str(exc)) from exc
    if not target.is_file():
        raise APIException(404, "PREVIEW_NOT_FOUND", "Önizleme dosyası bulunamadı")
    return FileResponse(str(target), media_type="audio/wav", filename=f"{vp.slug}_{emotion}.wav")


@router.post("/voice/clones/{profile_id}/default")
@router.post("/voice/profiles/{profile_id}/default")
def api_voice_clone_set_default(
    profile_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    vp = db.get(VoiceProfile, profile_id)
    if not vp:
        raise APIException(404, "VOICE_PROFILE_NOT_FOUND", "Ses profili bulunamadı")
    if vp.revoked_at is not None or not vp.consent_confirmed:
        raise APIException(400, "VOICE_PROFILE_REVOKED", "İptal edilmiş profil varsayılan yapılamaz")
    for other in db.execute(select(VoiceProfile).where(VoiceProfile.is_default.is_(True))).scalars().all():
        other.is_default = False
    vp.is_default = True
    db.commit()
    return {"ok": True, "default_profile_id": vp.id, "display_name": vp.display_name}


@router.post("/voice/clones/{profile_id}/revoke")
@router.post("/voice/profiles/{profile_id}/revoke")
def api_voice_clone_revoke(
    profile_id: str,
    body: VoiceCloneRevokeRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = revoke_voice_profile(db, profile_id, actor=actor)
        db.commit()
        return res
    except VoiceCloningError as exc:
        raise APIException(404, "VOICE_PROFILE_NOT_FOUND", str(exc)) from exc


@router.delete("/voice/clones/{profile_id}")
@router.delete("/voice/profiles/{profile_id}")
def api_voice_clone_delete(
    profile_id: str,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = hard_delete_voice_profile(db, profile_id, actor=actor)
        db.commit()
        return res
    except VoiceCloningError as exc:
        raise APIException(404, "VOICE_PROFILE_NOT_FOUND", str(exc)) from exc


@router.post("/voice/design", status_code=201)
def api_create_designed_voice(
    body: VoiceDesignRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a reusable VoxCPM2 48kHz Voice Design character purely from text description."""
    try:
        result = create_designed_voice_profile(
            db,
            display_name=body.display_name,
            voice_prompt=body.voice_prompt,
            sample_text=body.sample_text,
            emotion=body.emotion,
            seed=body.seed,
            actor=actor,
        )
        db.commit()
        return result
    except VoiceCloningError as exc:
        db.rollback()
        raise APIException(422, "VOICE_DESIGN_FAILED", str(exc)) from exc


@router.post("/voice/design/preview")
def api_preview_designed_voice(
    body: VoiceDesignPreviewRequest,
    _actor: str = Depends(require_auth),
) -> dict[str, Any]:
    """Synthesize a live 48 kHz pure VoxCPM2 Voice Design preview without saving to DB."""
    from services.voice.director import apply_pronunciation_dict, pronunciation_dict_sha256

    mgr = get_voice_manager()
    processed_text = apply_pronunciation_dict(body.sample_text.strip())
    dict_hash = pronunciation_dict_sha256()
    try:
        res = mgr.synthesize(
            VoiceSynthesisRequest(
                text=processed_text,
                language="tr",
                engine="voxcpm2",
                voice_id="design:live_preview",
                emotion=body.emotion,
                voice_prompt=body.voice_prompt.strip(),
                seed=body.seed,
                broadcast_master=body.broadcast_master,
                master_preset="broadcast_doc" if body.broadcast_master else "raw",
                pronunciation_dict_sha256=dict_hash,
                allow_cache=True,
                allow_fallback=False,
            )
        )
    except VoiceEngineError as exc:
        raise APIException(422, "VOICE_DESIGN_PREVIEW_FAILED", str(exc)) from exc
    return {
        "ok": True,
        "engine": "voxcpm2",
        "audio_url": f"/api/v1/voice/audio/{res.cache_key}",
        "duration_sec": res.duration_sec,
        "sample_rate": res.sample_rate,
        "applied_params": res.applied_params,
    }


@router.post("/voice/dialogue")
def api_voice_dialogue_synthesize(
    body: MultiSpeakerDialogueRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Synthesize a multi-speaker Turkish dialogue track with distinct voices/emotions and broadcast mastering."""
    import hashlib
    from contextlib import ExitStack

    line_dicts = [ln.model_dump() for ln in body.lines]
    cache_key = hashlib.sha256(
        json.dumps({"mode": "dialogue_4_1", "lines": line_dicts, "master": body.broadcast_master}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    out_wav = get_settings().app_root / "data" / "voice_cache" / f"{cache_key}.wav"

    try:
        with ExitStack() as stack:
            prepared: list[dict[str, Any]] = []
            for ld in line_dicts:
                vp_id = ld.get("voice_profile_id")
                if vp_id:
                    vp_row = db.get(VoiceProfile, vp_id)
                    if vp_row and vp_row.consent_confirmed and vp_row.revoked_at is None:
                        ep_meta = vp_row.emotion_presets_json or {}
                        if vp_row.source_kind == "voice_design":
                            ld["engine"] = "voxcpm2"
                            ld["voice_prompt"] = ld.get("voice_prompt") or ep_meta.get("voice_prompt")
                        else:
                            sample_row = db.execute(select(VoiceSample).where(VoiceSample.profile_id == vp_row.id)).scalars().first()
                            if sample_row:
                                dec_wav = stack.enter_context(open_decrypted_reference_wav(vp_row, sample_row))
                                ld["engine"] = vp_row.engine_name or "voxcpm2"
                                ld["audio_prompt_path"] = str(dec_wav)
                                ld["prompt_text"] = ep_meta.get("reference_transcript") or None
                prepared.append(ld)
            res = synthesize_multi_speaker_dialogue(
                prepared,
                out_wav,
                broadcast_master=body.broadcast_master,
                voice_mgr=get_voice_manager(),
            )
    except (VoiceEngineError, VoiceCloningError, ValueError) as exc:
        raise APIException(422, "VOICE_DIALOGUE_FAILED", str(exc)) from exc

    res["cache_key"] = cache_key
    res["audio_url"] = f"/api/v1/voice/audio/{cache_key}"
    return res


@router.post("/voice/synthesize")
def api_voice_synthesize(
    body: VoiceSynthAPIRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    mgr = get_voice_manager()
    try:
        res = mgr.synthesize(
            VoiceSynthesisRequest(
                text=body.text,
                language=body.language,
                engine=body.engine,
                voice_id=body.voice_id,
                voice_prompt=body.voice_prompt,
                broadcast_master=body.broadcast_master,
                master_preset=body.master_preset,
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
    except VoiceEngineError as exc:
        raise APIException(422, "VOICE_SYNTH_FAILED", str(exc)) from exc

    vj = VoiceJob(
        episode_id=body.episode_id,
        scene_id=body.scene_id,
        character_id=body.character_id,
        engine_name=res.engine,
        voice_id=res.voice_id,
        language=res.language,
        text_original=res.text_original,
        text_normalized=res.text_normalized,
        emotion=res.emotion,
        seed=res.seed,
        speed=float(body.speed or 1.0),
        applied_params_json=res.applied_params,
        cache_key=res.cache_key,
        status="completed",
        wav_path=str(res.wav_path),
        wav_sha256=res.wav_sha256,
        duration_sec=res.duration_sec,
        sample_rate=res.sample_rate,
        word_timings_json=res.word_timings,
    )
    db.add(vj)
    db.commit()
    out = res.to_dict()
    out["audio_url"] = f"/api/v1/voice/audio/{res.cache_key}"
    out["voice_job_id"] = vj.id
    return out


@router.get("/voice/audio/{cache_key}")
def api_voice_audio_stream(cache_key: str, _actor: str = Depends(require_auth)):
    if not _HEX64_RE.match(cache_key):
        raise APIException(400, "INVALID_CACHE_KEY", "Geçersiz ses önbellek anahtarı")
    cache_dir = get_settings().app_root / "data" / "voice_cache"
    target = safe_resolve_under(cache_dir, f"{cache_key}.wav")
    if not target.is_file():
        raise APIException(404, "AUDIO_NOT_FOUND", "Ses dosyası bulunamadı")
    return FileResponse(str(target), media_type="audio/wav", filename=f"{cache_key[:12]}.wav")


@router.post("/voice/unload")
def api_voice_unload(engine: str | None = None, _actor: str = Depends(require_auth)) -> dict[str, Any]:
    return get_voice_manager().unload(engine=engine)


# --- STORY ENGINE, STORYBOARD, SHOT TIMELINE & VOTING ENDPOINTS ---


@router.get("/story/series")
def api_list_series(_actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    svc = StoryEngineService()
    rows = db.execute(select(StorySeries).order_by(desc(StorySeries.created_at))).scalars().all()
    if not rows:
        svc.ensure_pilot_kayip_frekans(db)
        db.commit()
        rows = db.execute(select(StorySeries).order_by(desc(StorySeries.created_at))).scalars().all()

    out: list[dict[str, Any]] = []
    for s in rows:
        chars = db.execute(select(StoryCharacter).where(StoryCharacter.series_id == s.id)).scalars().all()
        eps = db.execute(
            select(StoryEpisode).where(StoryEpisode.series_id == s.id).order_by(StoryEpisode.episode_number.asc(), StoryEpisode.branch_key.asc())
        ).scalars().all()
        out.append(
            {
                "id": s.id,
                "slug": s.slug,
                "title": s.title,
                "genre": s.genre,
                "language": s.language,
                "premise": s.premise,
                "canonical_branch": s.canonical_branch,
                "current_season": s.current_season,
                "current_episode": s.current_episode,
                "world_rules": s.world_rules_json,
                "inventory": s.inventory_json,
                "unresolved_questions": s.unresolved_questions_json,
                "revealed_facts": s.revealed_facts_json,
                "vote_policy": s.vote_policy_json,
                "characters": [
                    {
                        "id": c.id,
                        "character_key": c.character_key,
                        "name": c.name,
                        "role": c.role,
                        "age_range": c.age_range,
                        "appearance": c.appearance_json,
                        "voice_engine": c.voice_engine,
                        "voice_id": c.voice_id,
                        "voice_seed": c.voice_seed,
                        "goals": c.goals_json,
                        "state": c.state_json,
                    }
                    for c in chars
                ],
                "episodes": [
                    {
                        "id": e.id,
                        "season_number": e.season_number,
                        "episode_number": e.episode_number,
                        "branch_key": e.branch_key,
                        "title": e.title,
                        "voting_status": e.voting_status,
                        "winning_branch": e.winning_branch,
                        "target_duration_sec": e.target_duration_sec,
                    }
                    for e in eps
                ],
            }
        )
    return {"data": out}


@router.post("/story/series/generate", status_code=201)
def api_generate_story_series(
    body: StoryGenerateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = StoryEngineService().generate_ai_story_series(
            db,
            topic_or_premise=body.topic_or_premise,
            genre=body.genre,
            language=body.language,
            episode_title=body.episode_title,
            target_duration_sec=body.target_duration_sec,
            character_count=body.character_count,
            actor=actor,
        )
    except ValueError as exc:
        raise APIException(422, "STORY_INVALID_INPUT", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "AI_SCRIPT_UNAVAILABLE", str(exc)) from exc
    db.commit()
    return res


@router.post("/story/series/{series_id}/episodes/generate", status_code=201)
def api_generate_next_episode(
    series_id: str,
    body: NextEpisodeGenerateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        res = StoryEngineService().generate_next_ai_episode(
            db,
            series_id,
            winning_branch=body.winning_branch,
            choice_hint=body.choice_hint,
            target_duration_sec=body.target_duration_sec,
            actor=actor,
        )
    except ValueError as exc:
        raise APIException(404, "SERIES_NOT_FOUND", str(exc)) from exc
    except RuntimeError as exc:
        raise APIException(503, "AI_SCRIPT_UNAVAILABLE", str(exc)) from exc
    db.commit()
    return res


@router.get("/story/episodes/{episode_id}")
def api_get_episode(episode_id: str, _actor: str = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    ep = db.get(StoryEpisode, episode_id)
    if ep is None:
        raise APIException(404, "EPISODE_NOT_FOUND", "Bölüm bulunamadı")
    svc = StoryEngineService()
    shots = db.execute(select(StoryShot).where(StoryShot.episode_id == ep.id).order_by(StoryShot.shot_index.asc())).scalars().all()
    cont = svc.check_episode_continuity(db, ep.id)
    tally_live = svc.tally_votes(db, ep.id, include_simulation=False)
    tally_sim = svc.tally_votes(db, ep.id, include_simulation=True)

    work_dir = _episode_work_dir(ep.id)
    export_dir = work_dir / "export"
    master_mp4 = export_dir / "master.mp4"
    animatic_mp4 = export_dir / "animatic.mp4"
    qc_json_path = export_dir / "QC_REPORT.json"
    qc_report = json.loads(qc_json_path.read_text(encoding="utf-8")) if qc_json_path.is_file() else None

    bundle_row = (
        db.execute(
            select(PublishBundle)
            .where(PublishBundle.source_entity_id == ep.id)
            .order_by(desc(PublishBundle.created_at))
            .limit(1)
        )
        .scalars()
        .first()
    )

    return {
        "id": ep.id,
        "bundle_id": bundle_row.id if bundle_row is not None else None,
        "series_id": ep.series_id,
        "season_number": ep.season_number,
        "episode_number": ep.episode_number,
        "branch_key": ep.branch_key,
        "title": ep.title,
        "genre": ep.genre,
        "language": ep.language,
        "target_duration_sec": ep.target_duration_sec,
        "hook_text": ep.hook_text,
        "recap_text": ep.recap_text,
        "choice_a": ep.choice_a_json,
        "choice_b": ep.choice_b_json,
        "choice_a_continuation": ep.choice_a_continuation,
        "choice_b_continuation": ep.choice_b_continuation,
        "voting_status": ep.voting_status,
        "winning_branch": ep.winning_branch,
        "continuity": asdict(cont),
        "votes_live": tally_live,
        "votes_with_simulation": tally_sim,
        "media": {
            "has_master": master_mp4.is_file(),
            "master_url": f"/api/v1/story/episodes/{ep.id}/media/master" if master_mp4.is_file() else None,
            "has_animatic": animatic_mp4.is_file(),
            "animatic_url": f"/api/v1/story/episodes/{ep.id}/media/animatic" if animatic_mp4.is_file() else None,
            "poster_url": f"/api/v1/story/episodes/{ep.id}/media/poster" if (export_dir / "poster.png").is_file() else None,
            "qc_contact_sheet_url": f"/api/v1/story/episodes/{ep.id}/media/qc_sheet" if (export_dir / "qc_contact_sheet.jpg").is_file() else None,
        },
        "qc_report": qc_report,
        "shots": [
            {
                "id": sh.id,
                "shot_id": sh.shot_id,
                "scene_id": sh.scene_id,
                "shot_index": sh.shot_index,
                "environment_key": sh.environment_key,
                "framing": sh.framing,
                "camera_motion": sh.camera_motion,
                "lighting_preset": sh.lighting_preset,
                "duration_sec": sh.duration_sec,
                "action_text": sh.action_text,
                "character_ids": sh.character_ids_json,
                "render_status": sh.render_status,
                "clip_sha256": sh.clip_sha256,
                "dialogue_text": (sh.render_settings_json or {}).get("dialogue_text", ""),
                "speaker": (sh.render_settings_json or {}).get("speaker", "narrator_tr"),
                "emotion": (sh.render_settings_json or {}).get("emotion", "calm_mystery"),
                "diegetic_label": (sh.render_settings_json or {}).get("diegetic_label", ""),
                "visual_prompt": (sh.render_settings_json or {}).get("visual_prompt", ""),
                "render_mode": (sh.render_settings_json or {}).get("render_mode", "ai_2_5d" if (sh.render_settings_json or {}).get("visual_prompt") else "blender"),
                "speed": (sh.render_settings_json or {}).get("speed"),
                "pause_ms": (sh.render_settings_json or {}).get("pause_ms"),
                "emphasis": (sh.render_settings_json or {}).get("emphasis"),
                "version": int((sh.render_settings_json or {}).get("version", 1)),
                "version_history": list((sh.render_settings_json or {}).get("version_history") or []),
                "poster_url": f"/api/v1/story/episodes/{ep.id}/shots/{sh.shot_id}/poster"
                if (work_dir / "shots" / sh.shot_id / "poster_final.png").is_file()
                or (work_dir / "shots" / sh.shot_id / "poster_animatic.png").is_file()
                else None,
                "audio_url": f"/api/v1/story/episodes/{ep.id}/shots/{sh.shot_id}/audio"
                if (work_dir / "shots" / sh.shot_id / "dialogue_48k.wav").is_file()
                else None,
            }
            for sh in shots
        ],
    }


@router.patch("/story/episodes/{episode_id}/shots/{shot_id}")
def api_update_shot(
    episode_id: str,
    shot_id: str,
    body: ShotUpdateRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sh = db.execute(select(StoryShot).where(StoryShot.episode_id == episode_id, StoryShot.shot_id == shot_id)).scalar_one_or_none()
    if sh is None:
        raise APIException(404, "SHOT_NOT_FOUND", "Shot bulunamadı")
    rs = dict(sh.render_settings_json or {})
    diff: dict[str, dict[str, Any]] = {}
    updates = {
        "dialogue_text": body.dialogue_text,
        "emotion": body.emotion,
        "speaker": body.speaker,
        "diegetic_label": body.diegetic_label,
        "visual_prompt": body.visual_prompt,
        "speed": body.speed,
        "pause_ms": body.pause_ms,
        "emphasis": body.emphasis,
    }
    for key, new_val in updates.items():
        if new_val is not None and rs.get(key) != new_val:
            diff[key] = {"before": rs.get(key), "after": new_val}
            rs[key] = new_val
    if body.camera_motion is not None and sh.camera_motion != body.camera_motion:
        diff["camera_motion"] = {"before": sh.camera_motion, "after": body.camera_motion}
        sh.camera_motion = body.camera_motion

    history = list(rs.get("version_history") or [])
    new_version = int(rs.get("version", 1)) + (1 if diff else 0)
    if diff:
        history.append(
            {
                "version": new_version,
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "actor": actor,
                "changes": diff,
            }
        )
        rs["version"] = new_version
        rs["version_history"] = history[-30:]
        sh.render_status = "pending"

    sh.render_settings_json = rs
    db.commit()
    return {
        "updated": bool(diff),
        "shot_id": sh.shot_id,
        "version": new_version,
        "diff": diff,
        "version_history": list(rs.get("version_history") or []),
        "render_settings": rs,
    }


@router.post("/story/episodes/{episode_id}/shots/{shot_id}/rerender", status_code=202)
def api_rerender_single_shot(
    episode_id: str,
    shot_id: str,
    body: ShotRerenderRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """ONARIM P0: Enqueue single-shot rerender into the unified single-slot queue (HTTP 202)."""
    sh = db.execute(select(StoryShot).where(StoryShot.episode_id == episode_id, StoryShot.shot_id == shot_id)).scalar_one_or_none()
    if sh is None:
        raise APIException(404, "SHOT_NOT_FOUND", "Shot bulunamadı")
    enq = api_enqueue_episode_render(
        episode_id=episode_id,
        body=EpisodeRenderRequest(
            profile=body.profile,
            voice_engine=body.voice_engine,
            voice_profile_id=body.voice_profile_id,
            force_shot_ids=[shot_id],
        ),
        actor=actor,
        db=db,
    )
    return {"rerendered_shot_id": shot_id, **enq}


@router.post("/story/episodes/{episode_id}/enqueue", status_code=202)
def api_enqueue_episode_render(
    episode_id: str,
    body: EpisodeRenderRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """P0-1: Enqueue Story Episode render into the unified persistent single-GPU queue (HTTP 202)."""
    from services.automation.scheduler import AutomationSchedulerService
    from services.production.queue_worker import compute_queue_positions, enqueue_unified_job, serialize_unified_job

    stops = AutomationSchedulerService().get_emergency_stops(db)
    if stops.get("production_stopped"):
        raise APIException(423, "PRODUCTION_STOPPED", "Acil Üretim Durdurma aktif olduğu için hikâye üretimi duraklatıldı.")

    ep = db.get(StoryEpisode, episode_id)
    if ep is None:
        raise APIException(404, "EPISODE_NOT_FOUND", "Bölüm bulunamadı")
    job, created = enqueue_unified_job(
        db,
        job_type="story_episode",
        title=f"{ep.title} (Bölüm {ep.episode_number})",
        payload={
            "episode_id": ep.id,
            "project_id": ep.id,
            "title": ep.title,
            "category": ep.genre or "hikaye",
            "profile": body.profile,
            "voice_engine": body.voice_engine,
            "voice_profile_id": body.voice_profile_id,
            "force_shot_ids": list(body.force_shot_ids),
        },
        priority=60,
        requires_gpu=True,
        source_trigger="story_studio",
        actor=actor,
    )
    positions = compute_queue_positions(db)
    return {
        "accepted": True,
        "duplicate": not created,
        "job_id": job.id,
        "episode_id": ep.id,
        "status": job.status,
        "queue_position": positions.get(job.id),
        "track_url": f"/api/v1/jobs/{job.id}",
        "message_tr": "Hikâye bölümü sıraya alındı · İşi aç",
        "job": serialize_unified_job(db, job, queue_position=positions.get(job.id)),
    }


def execute_episode_render_internal(
    db: Session,
    *,
    episode_id: str,
    body: EpisodeRenderRequest,
) -> dict[str, Any]:
    """Internal episode render invoked ONLY by UnifiedQueueWorker while holding the single-slot DB capacity lease."""
    from services.media.cover_studio import generate_cover_banner_and_bundle

    ep = db.get(StoryEpisode, episode_id)
    if ep is None:
        raise APIException(404, "EPISODE_NOT_FOUND", "Bölüm bulunamadı")
    series = db.get(StorySeries, ep.series_id)
    shots = db.execute(select(StoryShot).where(StoryShot.episode_id == ep.id).order_by(StoryShot.shot_index.asc())).scalars().all()
    chars = db.execute(select(StoryCharacter).where(StoryCharacter.series_id == ep.series_id)).scalars().all()

    eff_engine = "voxcpm2"
    char_voices: dict[str, dict[str, Any]] = {
        "narrator_tr": {
            "engine": eff_engine,
            "voice_id": "tr_voxcpm2_belgesel_erkek",
            "seed": 42,
            "speed": 1.08,
        }
    }
    for ch in chars:
        ch_eng = "voxcpm2"
        vp_txt = str((ch.voice_params_json or {}).get("voice_prompt") or "").strip()
        char_voices[ch.character_key] = {
            "engine": ch_eng,
            "voice_id": ch.voice_id or "tr_voxcpm2_hikaye_kadin",
            "seed": int(ch.voice_seed or 108),
            "speed": 1.05,
            **({"voice_prompt": vp_txt} if vp_txt else {}),
        }

    ep_spec = {
        "title": ep.title,
        "choice_a": ep.choice_a_json,
        "choice_b": ep.choice_b_json,
        "choice_a_continuation": ep.choice_a_continuation,
        "choice_b_continuation": ep.choice_b_continuation,
        "shots": [
            {
                "shot_id": s.shot_id,
                "scene_id": s.scene_id,
                "shot_index": s.shot_index,
                "environment_key": s.environment_key,
                "framing": s.framing,
                "camera_motion": s.camera_motion,
                "lighting_preset": s.lighting_preset,
                "sfx": s.sfx_json,
                "render_mode": (s.render_settings_json or {}).get(
                    "render_mode",
                    "ai_2_5d" if (s.render_settings_json or {}).get("visual_prompt") else "blender",
                ),
                "visual_prompt": (s.render_settings_json or {}).get("visual_prompt", ""),
                "diegetic_label": (s.render_settings_json or {}).get("diegetic_label", ""),
                "clock_display": (s.render_settings_json or {}).get("clock_display", "23:10"),
                "speaker": (s.render_settings_json or {}).get("speaker", "narrator_tr"),
                "emotion": (s.render_settings_json or {}).get("emotion", "calm_mystery"),
                "dialogue_text": (s.render_settings_json or {}).get("dialogue_text", ""),
            }
            for s in shots
        ],
    }
    eff_audio_prompt: str | None = None
    if body.voice_profile_id:
        vp_row = db.get(VoiceProfile, str(body.voice_profile_id))
        if vp_row and vp_row.consent_confirmed and vp_row.revoked_at is None and vp_row.source_kind == "voice_design":
            for cand_p in (vp_row.preview_wav_paths_json or {}).values():
                if cand_p and Path(str(cand_p)).is_file():
                    eff_audio_prompt = str(cand_p)
                    break

    work_dir = _episode_work_dir(ep.id)
    res = render_story_episode(
        ep_spec,
        work_dir,
        episode_id=ep.id,
        profile=body.profile,
        voice_engine_default=eff_engine,
        audio_prompt_path=eff_audio_prompt,
        character_voices=char_voices,
        force_rerender_shots=set(body.force_shot_ids),
    )

    art_by_id = {a.shot_id: a for a in res.shots}
    clean_posters: list[Path] = []
    for s in shots:
        a = art_by_id.get(s.shot_id)
        if a:
            s.duration_sec = a.duration_sec
            s.render_status = "rendered" if body.profile == "final" else "animatic"
            s.clip_path = str(a.clip_path)
            s.clip_sha256 = a.clip_sha256
            s.poster_path = str(a.poster_path)
            if Path(a.poster_path).is_file():
                clean_posters.append(Path(a.poster_path))

    qc = evaluate_story_mp4_qc(
        res.master_mp4,
        episode_id=ep.id,
        episode_spec=ep_spec,
        out_dir=work_dir / "export",
        expected_language=ep.language[:2],
        is_legacy_hud_engine=False,
        ass_path=res.ass_path,
        srt_path=res.srt_path,
        rights_all_verified=True,
        vlm_available=None,
    )

    bundle_id: str | None = None
    zip_url: str | None = None
    if body.profile == "final" and res.master_mp4.is_file():
        try:
            bundle = generate_cover_banner_and_bundle(
                db,
                video_path=res.master_mp4,
                out_dir=work_dir / "export" / "bundle",
                title=f"{series.title if series else 'Hikâye'} · {ep.title}",
                subtitle=ep.hook_text or ep.title,
                content_type="STORY_EPISODE",
                source_entity_id=ep.id,
                badge_text="ETKİLEŞİMLİ HİKÂYE",
                srt_path=res.srt_path,
                clean_frame_paths=clean_posters,
                qc_summary=qc.to_dict(),
                voice_engine=eff_engine,
                actor="story_render_worker",
            )
            bundle_id = str(bundle.get("id") or "") or None
            if bundle_id:
                zip_url = f"/api/v1/bundles/{bundle_id}/export.zip"
        except Exception:
            bundle_id = None

    db.commit()
    return {
        "episode_id": ep.id,
        "bundle_id": bundle_id,
        "zip_url": zip_url,
        "output_dir": str((work_dir / "export").resolve()),
        "cover_url": f"/api/v1/story/episodes/{ep.id}/media/poster",
        "video_url": f"/api/v1/story/episodes/{ep.id}/media/master",
        "profile": res.profile,
        "duration_sec": res.total_duration_sec,
        "master_mp4": str(res.master_mp4),
        "master_sha256": res.master_sha256,
        "loudness_lufs": res.loudness_lufs,
        "true_peak_dbtp": res.true_peak_dbtp,
        "shot_cache_hits": {a.shot_id: a.cache_hit_video for a in res.shots},
        "elapsed_sec": res.elapsed_sec,
        "qc": qc.to_dict(),
    }


@router.post("/story/episodes/{episode_id}/render", status_code=202)
def api_render_episode(
    episode_id: str,
    body: EpisodeRenderRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """ONARIM P0: Routes /render cleanly through the unified single-slot queue (HTTP 202 — never bypasses queue!)."""
    return api_enqueue_episode_render(episode_id=episode_id, body=body, actor=actor, db=db)


@router.get("/story/episodes/{episode_id}/media/{kind}")
def api_episode_media(episode_id: str, kind: str, _actor: str = Depends(require_auth)):
    work_dir = _episode_work_dir(episode_id)
    exp = work_dir / "export"
    mapping = {
        "master": (exp / "master.mp4", "video/mp4"),
        "animatic": (exp / "animatic.mp4", "video/mp4"),
        "poster": (exp / "poster.png", "image/png"),
        "qc_sheet": (exp / "qc_contact_sheet.jpg", "image/jpeg"),
        "captions_ass": (exp / "captions_tr.ass", "text/plain; charset=utf-8"),
        "subtitles_srt": (exp / "subtitles_tr.srt", "text/plain; charset=utf-8"),
    }
    if kind not in mapping:
        raise APIException(400, "INVALID_MEDIA_KIND", f"Desteklenmeyen medya türü: {kind}")
    target, mime = mapping[kind]
    if not target.is_file():
        raise APIException(404, "MEDIA_NOT_FOUND", "Medya dosyası henüz üretilmedi")
    return FileResponse(str(target), media_type=mime)


@router.get("/story/episodes/{episode_id}/shots/{shot_id}/{asset_kind}")
def api_shot_asset(episode_id: str, shot_id: str, asset_kind: str, _actor: str = Depends(require_auth)):
    if not _SAFE_SLUG_RE.match(shot_id):
        raise APIException(400, "INVALID_SHOT_ID", "Geçersiz shot kimliği")
    work_dir = _episode_work_dir(episode_id)
    sdir = safe_resolve_under(work_dir / "shots", shot_id)
    if asset_kind == "poster":
        for name in ("poster_final.png", "poster_animatic.png"):
            p = sdir / name
            if p.is_file():
                return FileResponse(str(p), media_type="image/png")
    elif asset_kind == "audio":
        p = sdir / "dialogue_48k.wav"
        if p.is_file():
            return FileResponse(str(p), media_type="audio/wav")
    elif asset_kind == "clip":
        for name in ("clip_final.mp4", "clip_animatic.mp4"):
            p = sdir / name
            if p.is_file():
                return FileResponse(str(p), media_type="video/mp4")
    raise APIException(404, "SHOT_ASSET_NOT_FOUND", "Shot varlığı bulunamadı")


@router.post("/story/episodes/{episode_id}/voting/open")
def api_open_voting(
    episode_id: str,
    window_hours: int = Query(24, ge=1, le=168),
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    svc = StoryEngineService()
    ep = svc.open_voting(db, episode_id, window_hours=window_hours, actor=actor)
    db.commit()
    return {"episode_id": ep.id, "voting_status": ep.voting_status, "voting_deadline": ep.voting_deadline.isoformat() if ep.voting_deadline else None}


@router.post("/story/episodes/{episode_id}/votes", status_code=201)
def api_record_vote(
    episode_id: str,
    body: VoteSubmitRequest,
    _actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    svc = StoryEngineService()
    try:
        v = svc.record_vote(
            db,
            episode_id=episode_id,
            platform=body.platform,
            voter_external_id=body.voter_external_id,
            raw_comment=body.raw_comment,
            is_simulation=body.is_simulation,
        )
        tally = svc.tally_votes(db, episode_id, include_simulation=body.is_simulation)
        db.commit()
        return {
            "vote_id": v.id,
            "parsed_choice": v.parsed_choice,
            "is_valid": v.is_valid,
            "rejection_reason": v.rejection_reason,
            "is_simulation": v.is_simulation,
            "tally": tally,
        }
    except ValueError as exc:
        raise APIException(400, "VOTE_ERROR", str(exc)) from exc


@router.post("/story/episodes/{episode_id}/voting/close")
def api_close_voting(
    episode_id: str,
    body: VotingCloseRequest,
    actor: str = Depends(require_local_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    svc = StoryEngineService()
    ep, next_ep, created = svc.close_voting_and_lock_branch(
        db,
        episode_id,
        include_simulation=body.include_simulation,
        override_winner=body.override_winner,
        actor=actor,
    )
    db.commit()
    return {
        "episode_id": ep.id,
        "winning_branch": ep.winning_branch,
        "voting_status": ep.voting_status,
        "next_episode_id": next_ep.id,
        "next_episode_title": next_ep.title,
        "next_branch_key": next_ep.branch_key,
        "created": created,
    }


class VoiceMixPreviewRequest(BaseModel):
    text: str = Field(
        default="Derin okyanusun zifiri karanlığında canlılar kendi mavi ışığını üretiyor.",
        min_length=3,
        max_length=600,
    )
    voice_id: str = Field(default="tr_voxcpm2_belgesel_erkek", max_length=120)
    engine: str = Field(default="voxcpm2", max_length=64)
    voice_profile_id: str | None = None
    emotion: str = Field(default="dogal_anlatici", max_length=48)
    master_preset: str = Field(default="broadcast_doc", pattern=r"^(broadcast_doc|intimate_story|raw)$")
    target_lufs: float = Field(default=-14.0, ge=-18.0, le=-11.0)
    true_peak_dbtp: float = Field(default=-1.5, ge=-3.0, le=-0.5)
    speech_gain: float = Field(default=1.0, ge=0.0, le=1.5)
    music_gain: float = Field(default=0.18, ge=0.0, le=0.8)
    sfx_gain: float = Field(default=0.42, ge=0.0, le=1.0)
    auto_ducking: bool = Field(default=True)


@router.post("/voice/mix-preview")
def api_voice_mix_preview(
    body: VoiceMixPreviewRequest,
    _actor: str = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Synthesize a pure VoxCPM2 48 kHz mix & master preview (Speech + Music + SFX + sidechain ducking + ebur128)."""
    import hashlib
    import subprocess
    import wave
    import numpy as np

    from services.voice.mastering import apply_broadcast_voice_chain, measure_audio_loudness

    cfg = get_settings()
    cache_dir = cfg.app_root / "data" / "voice_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    processed_text = apply_pronunciation_dict(body.text.strip())

    from contextlib import nullcontext
    sample_row = None
    eff_voice_prompt: str | None = None
    eff_audio_prompt_path: str | None = None
    eff_seed = 42
    eff_voice_id = (body.voice_id or "tr_voxcpm2_belgesel_erkek").strip()
    if body.voice_profile_id:
        vp_row = db.get(VoiceProfile, body.voice_profile_id)
        if vp_row is None or vp_row.revoked_at is not None:
            raise APIException(404, "VOICE_PROFILE_NOT_FOUND", "Seçili ses profili bulunamadı veya iptal edilmiş.")
        if not vp_row.consent_confirmed:
            raise APIException(403, "VOICE_CONSENT", "Ses izni doğrulanamadı.")
        if vp_row.source_kind != "voice_design":
            sample_row = db.execute(select(VoiceSample).where(
                VoiceSample.profile_id == vp_row.id
            ).order_by(VoiceSample.created_at.asc())).scalars().first()
            if sample_row is None:
                raise APIException(404, "VOICE_SAMPLE_NOT_FOUND", "Referans ses bulunamadı.")
        ep_meta = vp_row.emotion_presets_json or {}
        eff_voice_prompt = str(ep_meta.get("voice_prompt") or "").strip() or None
        eff_seed = int(vp_row.default_seed or 42)
        eff_voice_id = f"design:{vp_row.slug}"
        for cand_p in (vp_row.preview_wav_paths_json or {}).values():
            if cand_p and Path(str(cand_p)).is_file():
                eff_audio_prompt_path = str(cand_p)
                break

    sig = hashlib.sha256(
        json.dumps(
            {
                "mode": "v5_2_voxcpm2_mix_master",
                "text": processed_text,
                "voice_id": eff_voice_id,
                "voice_profile_id": body.voice_profile_id or "",
                "voice_prompt": eff_voice_prompt or "",
                "engine": "voxcpm2",
                "emotion": body.emotion,
                "master_preset": body.master_preset,
                "target_lufs": round(body.target_lufs, 2),
                "true_peak_dbtp": round(body.true_peak_dbtp, 2),
                "speech_gain": round(body.speech_gain, 2),
                "music_gain": round(body.music_gain, 2),
                "sfx_gain": round(body.sfx_gain, 2),
                "auto_ducking": body.auto_ducking,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    out_wav = cache_dir / f"{sig}.wav"
    if sample_row is not None or not out_wav.is_file():
        mgr = get_voice_manager()
        try:
            context = open_decrypted_reference_wav(vp_row, sample_row) if sample_row is not None else nullcontext(None)
            with context as reference:
                speech_res = mgr.synthesize(
                    VoiceSynthesisRequest(
                        text=processed_text,
                        language="tr",
                        engine="voxcpm2",
                        voice_id=eff_voice_id,
                        voice_profile_id=body.voice_profile_id,
                        voice_prompt=eff_voice_prompt,
                        audio_prompt_path=str(reference) if reference else eff_audio_prompt_path,
                        prompt_text=ep_meta.get("reference_transcript") if reference else None,
                        emotion=body.emotion,
                        seed=eff_seed,
                        broadcast_master=False,
                        allow_cache=True,
                        allow_fallback=False,
                    )
                )
        except (VoiceEngineError, VoiceCloningError) as exc:
            raise APIException(422, "VOICE_SYNTH_FAILED", str(exc)) from exc
        speech_path = Path(str(speech_res.wav_path or ""))
        if not speech_path.is_file():
            raise APIException(500, "VOICE_SYNTH_FAILED", "Konuşma önizlemesi üretilemedi.")

        speech_dur = float(speech_res.duration_sec or 4.5)
        mix_dur = max(3.5, min(15.0, speech_dur + 0.6))

        mastered_speech = cache_dir / f"tmp_mspeech_{sig[:12]}.wav"
        music_wav = cache_dir / f"tmp_music_{sig[:12]}.wav"
        sfx_wav = cache_dir / f"tmp_sfx_{sig[:12]}.wav"
        try:
            # 1) Pre-shape speech track with selected master_preset EQ + compression
            m_chain = apply_broadcast_voice_chain(
                speech_path,
                mastered_speech,
                preset=body.master_preset,
                sample_rate=48000,
                target_lufs=body.target_lufs,
                true_peak_dbtp=body.true_peak_dbtp,
                settings=cfg,
            )
            sp_input = mastered_speech if (m_chain.get("applied") and mastered_speech.is_file()) else speech_path

            # 2) Synthesize ambient studio pad & intro whoosh SFX matched to actual speech length
            sr = 48000
            t = np.linspace(0, mix_dur, int(sr * mix_dur), endpoint=False, dtype=np.float32)
            pad = 0.25 * (
                np.sin(2 * np.pi * 110.0 * t)
                + 0.6 * np.sin(2 * np.pi * 164.81 * t)
                + 0.4 * np.sin(2 * np.pi * 220.0 * t)
            )
            pad *= np.minimum(1.0, t / 0.4) * np.minimum(1.0, (mix_dur - t) / 0.4)
            sfx_env = np.exp(-t * 5.0)
            sfx = 0.35 * sfx_env * (np.sin(2 * np.pi * (440.0 + 260.0 * np.exp(-t * 8.0)) * t))
            for arr, p in ((pad, music_wav), (sfx, sfx_wav)):
                pcm = np.clip(arr * 32767.0, -32767, 32767).astype("<i2")
                with wave.open(str(p), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    wf.writeframes(pcm.tobytes())

            ffmpeg_bin = str(cfg.resolved_ffmpeg_bin)
            if body.auto_ducking and body.music_gain > 0:
                filter_complex = (
                    f"[0:a]volume={body.speech_gain:.2f},asplit=2[sp][sc];"
                    f"[1:a]volume={body.music_gain:.2f}[mu];"
                    f"[mu][sc]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=260[muduck];"
                    f"[2:a]volume={body.sfx_gain:.2f}[sx];"
                    f"[sp][muduck][sx]amix=inputs=3:duration=first:dropout_transition=0,"
                    f"loudnorm=I={body.target_lufs:.1f}:TP={body.true_peak_dbtp:.1f}:LRA=7[out]"
                )
            else:
                filter_complex = (
                    f"[0:a]volume={body.speech_gain:.2f}[sp];"
                    f"[1:a]volume={body.music_gain:.2f}[mu];"
                    f"[2:a]volume={body.sfx_gain:.2f}[sx];"
                    f"[sp][mu][sx]amix=inputs=3:duration=first:dropout_transition=0,"
                    f"loudnorm=I={body.target_lufs:.1f}:TP={body.true_peak_dbtp:.1f}:LRA=7[out]"
                )
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(sp_input),
                    "-i",
                    str(music_wav),
                    "-i",
                    str(sfx_wav),
                    "-t",
                    f"{mix_dur:.2f}",
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[out]",
                    "-ar",
                    "48000",
                    "-ac",
                    "1",
                    str(out_wav),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0 or not out_wav.is_file():
                raise APIException(500, "MIX_PREVIEW_FAILED", f"FFmpeg miks hatası: {(proc.stderr or '')[-240:]}")
        finally:
            mastered_speech.unlink(missing_ok=True)
            music_wav.unlink(missing_ok=True)
            sfx_wav.unlink(missing_ok=True)

    loudness = measure_audio_loudness(out_wav, settings=cfg)
    measured_dur = 0.0
    try:
        with wave.open(str(out_wav), "rb") as wf:
            fr = wf.getframerate() or 48000
            measured_dur = round(wf.getnframes() / float(fr), 2)
    except Exception:
        measured_dur = 0.0

    return {
        "ok": True,
        "engine": "voxcpm2",
        "processed_text": processed_text,
        "audio_url": f"/api/v1/voice/audio/{sig}",
        "master_preset": body.master_preset,
        "lufs_target": body.target_lufs,
        "true_peak_dbtp": body.true_peak_dbtp,
        "measured_lufs": loudness.get("integrated_lufs"),
        "measured_true_peak_dbtp": loudness.get("true_peak_dbtp"),
        "measured_lra_lu": loudness.get("lra_lu"),
        "duration_sec": measured_dur,
        "auto_ducking": body.auto_ducking,
    }
