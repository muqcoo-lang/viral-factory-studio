"""Unified Previewable Voice Catalog (v7.0) — Local VoxCPM2 + Cloned/Designed + Cloud ElevenLabs / OpenAI TTS.

Provides:
- Curated VoxCPM2 48 kHz Turkish/English narrator catalog
- User-designed & consented cloned profiles from SQLAlchemy `VoiceProfile`
- Live ElevenLabs voice catalog (with cached preview audio) & OpenAI TTS voices
- Instant cached `.wav` previews under `<data_root>/voice_catalog_previews/`
- Safe deterministic cache keys (no path traversal) & Orchestrator-safe local preview synthesis
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from services.ai_providers.router_v7 import (
    get_provider_api_key,
    get_router_config,
    synthesize_cloud_tts,
)
from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from vf_core.config import get_settings
from vf_core.models import VoiceProfile
from vf_core.security import safe_resolve_under, validate_outbound_url

_LOCK = threading.RLock()
_SAFE_KEY_RE = re.compile(r"^[a-zA-Z0-9_\-:]{2,120}$")

LOCAL_VOXCPM2_CATALOG: list[dict[str, Any]] = [
    {
        "voice_key": "local:tr_voxcpm2_belgesel_erkek",
        "voice_id": "tr_voxcpm2_belgesel_erkek",
        "provider": "voxcpm2_local",
        "source": "builtin_local",
        "name": "Kaan Belgesel",
        "subtitle_tr": "Derin, tok erkek belgesel anlatıcısı (48 kHz)",
        "gender": "male",
        "language": "tr",
        "tags": ["belgesel", "tarih", "bilim", "realistik"],
        "default_emotion": "dogal_anlatici",
        "sample_text": "Derin okyanusun dört bin metre altında bilim insanları beklenmedik bir ışık keşfetti.",
        "voice_prompt": "A deep, warm, articulate Turkish male documentary narrator, calm cinematic studio microphone presence",
    },
    {
        "voice_key": "local:tr_voxcpm2_hikaye_kadin",
        "voice_id": "tr_voxcpm2_hikaye_kadin",
        "provider": "voxcpm2_local",
        "source": "builtin_local",
        "name": "Selin Hikâye",
        "subtitle_tr": "Duygulu, akıcı kadın hikâye & dizi anlatıcısı (48 kHz)",
        "gender": "female",
        "language": "tr",
        "tags": ["dizi", "interaktif", "hikaye", "2d", "3d"],
        "default_emotion": "merak",
        "sample_text": "Kapının eşiğinde durdum; o gece hiçbir şey eskisi gibi olmayacaktı.",
        "voice_prompt": "A warm, expressive, charismatic Turkish female storyteller, crisp cinematic studio presence",
    },
    {
        "voice_key": "local:tr_voxcpm2_sinema_gerilim",
        "voice_id": "tr_voxcpm2_sinema_gerilim",
        "provider": "voxcpm2_local",
        "source": "builtin_local",
        "name": "Demir Gerilim",
        "subtitle_tr": "Koyu, dramatik sinema & gizem anlatıcısı (48 kHz)",
        "gender": "male",
        "language": "tr",
        "tags": ["gerilim", "korku", "dizi", "interaktif"],
        "default_emotion": "gerilim",
        "sample_text": "Koridorun sonundaki ışık aniden söndü ve fısıltı gibi gelen ses adını tekrarladı.",
        "voice_prompt": "A dramatic, tense, low-pitched Turkish thriller storyteller, hushed cinematic suspense",
    },
    {
        "voice_key": "local:tr_voxcpm2_podcast_samimi",
        "voice_id": "tr_voxcpm2_podcast_samimi",
        "provider": "voxcpm2_local",
        "source": "builtin_local",
        "name": "Ece Samimi",
        "subtitle_tr": "Sıcak, dinamik sosyal medya & magazin sunucusu (48 kHz)",
        "gender": "female",
        "language": "tr",
        "tags": ["trend", "magazin", "shorts", "podcast"],
        "default_emotion": "sicak_samimi",
        "sample_text": "Şimdi biraz yaklaş ve bu ayrıntıya dikkat et; çünkü hikâyenin bütün sırrı burada.",
        "voice_prompt": "A warm, clear, charismatic young Turkish female narrator, natural intimate studio microphone presence",
    },
    {
        "voice_key": "local:tr_voxcpm2_spor_enerjik",
        "voice_id": "tr_voxcpm2_belgesel_erkek",
        "provider": "voxcpm2_local",
        "source": "builtin_local",
        "name": "Spor Anlatımı",
        "subtitle_tr": "Yüksek tempolu spor & maç analizi spikeri (48 kHz)",
        "gender": "male",
        "language": "tr",
        "tags": ["spor", "trend", "enerjik"],
        "default_emotion": "heyecan",
        "sample_text": "Son dakikada gelen bu taktik hamle bütün maçın dengesini tek anda değiştirdi!",
        "voice_prompt": "An energetic, crisp, dynamic young Turkish male sports commentator, clear broadcast microphone",
    },
    {
        "voice_key": "local:tr_voxcpm2_haber_spiker",
        "voice_id": "tr_voxcpm2_hikaye_kadin",
        "provider": "voxcpm2_local",
        "source": "builtin_local",
        "name": "Haber Anlatımı",
        "subtitle_tr": "Net, tarafsız haber & gündem bülteni sunucusu (48 kHz)",
        "gender": "female",
        "language": "tr",
        "tags": ["haber", "belgesel", "gundem"],
        "default_emotion": "kararli",
        "sample_text": "Günün öne çıkan gelişmesinde uzmanlar üç temel veriye dikkat çekiyor.",
        "voice_prompt": "A clear, composed, authoritative Turkish female news anchor, clean broadcast studio tone",
    },
]

OPENAI_TTS_CATALOG: list[dict[str, Any]] = [
    {"voice_id": "coral", "name": "Coral (OpenAI TTS)", "gender": "female", "subtitle_tr": "Doğal, akıcı ve dengeli bulut anlatıcı", "tags": ["trend", "belgesel", "haber"]},
    {"voice_id": "onyx", "name": "Onyx (OpenAI TTS)", "gender": "male", "subtitle_tr": "Derin ve güçlü sinematik erkek ses", "tags": ["belgesel", "gerilim", "dizi"]},
    {"voice_id": "nova", "name": "Nova (OpenAI TTS)", "gender": "female", "subtitle_tr": "Enerjik sosyal medya & hikâye anlatıcısı", "tags": ["magazin", "interaktif", "shorts"]},
    {"voice_id": "ash", "name": "Ash (OpenAI TTS)", "gender": "male", "subtitle_tr": "Dinamik spor & gündem anlatıcısı", "tags": ["spor", "trend"]},
    {"voice_id": "verse", "name": "Verse (OpenAI TTS)", "gender": "male", "subtitle_tr": "Sıcak ve ifade gücü yüksek hikâye sesi", "tags": ["dizi", "interaktif"]},
    {"voice_id": "sage", "name": "Sage (OpenAI TTS)", "gender": "female", "subtitle_tr": "Sakin ve güven veren belgesel/eğitim sesi", "tags": ["belgesel", "haber"]},
]


def _previews_dir() -> Path:
    d = get_settings().data_root / "voice_catalog_previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _selection_file() -> Path:
    return get_settings().data_root / "voice_catalog_selection.json"


def _safe_filename_for_key(voice_key: str) -> str:
    if not _SAFE_KEY_RE.match(voice_key):
        raise ValueError(f"Geçersiz ses anahtarı: {voice_key}")
    return voice_key.replace(":", "__") + ".wav"


def get_preview_cache_path(voice_key: str) -> Path:
    fname = _safe_filename_for_key(voice_key)
    return safe_resolve_under(_previews_dir(), fname)


def resolve_local_catalog_voice_prompt(voice_key: str | None) -> str | None:
    """Resolve distinctive VoxCPM2 voice_prompt for curated local catalog keys (e.g. Spor Anlatımı, Haber Anlatımı)."""
    if not voice_key:
        return None
    for item in LOCAL_VOXCPM2_CATALOG:
        if item["voice_key"] == voice_key:
            vp = str(item.get("voice_prompt") or "").strip()
            return vp or None
    return None


def get_selected_default_voice() -> dict[str, Any]:
    p = _selection_file()
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("voice_key"):
                return d
        except Exception:
            pass
    return {
        "voice_key": "local:tr_voxcpm2_belgesel_erkek",
        "provider": "voxcpm2_local",
        "voice_id": "tr_voxcpm2_belgesel_erkek",
        "voice_profile_id": None,
        "name": "Kaan Belgesel",
    }


def set_selected_default_voice(selection: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        p = _selection_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "voice_key": str(selection.get("voice_key") or "local:tr_voxcpm2_belgesel_erkek"),
            "provider": str(selection.get("provider") or "voxcpm2_local"),
            "voice_id": str(selection.get("voice_id") or "tr_voxcpm2_belgesel_erkek"),
            "voice_profile_id": selection.get("voice_profile_id"),
            "name": str(selection.get("name") or "Seçili Ses"),
            "updated_at_utc": datetime.now(UTC).isoformat(),
        }
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return payload


def _fetch_elevenlabs_live_voices(http_client: httpx.Client | None = None) -> tuple[list[dict[str, Any]], str | None]:
    api_key = get_provider_api_key("elevenlabs", kind="api_key")
    if not api_key:
        return [], None
    url = "https://api.elevenlabs.io/v1/voices"
    try:
        validate_outbound_url(url, allow_local_service=False, allowed_hosts={"api.elevenlabs.io"})
        c = http_client if http_client is not None else httpx.Client(timeout=10.0)
        try:
            r = c.get(url, headers={"xi-api-key": api_key})
        finally:
            if http_client is None:
                c.close()
        if r.status_code != 200:
            return [], f"ElevenLabs ses kataloğu alınamadı (HTTP {r.status_code})."
        out: list[dict[str, Any]] = []
        for v in (r.json().get("voices") or [])[:40]:
            vid = str(v.get("voice_id") or "").strip()
            if not vid:
                continue
            labels = v.get("labels") or {}
            vkey = f"elevenlabs:{vid}"
            cached = get_preview_cache_path(vkey).is_file()
            out.append(
                {
                    "voice_key": vkey,
                    "voice_id": vid,
                    "provider": "elevenlabs",
                    "source": "cloud_elevenlabs",
                    "name": str(v.get("name") or vid),
                    "subtitle_tr": ", ".join(str(x) for x in [labels.get("accent"), labels.get("gender"), labels.get("description")] if x) or "ElevenLabs Canlı Ses",
                    "gender": str(labels.get("gender") or "neutral"),
                    "language": "multilingual",
                    "tags": [str(labels.get("use_case") or "elevenlabs"), "bulut"],
                    "remote_preview_url": str(v.get("preview_url") or ""),
                    "preview_ready": cached or bool(v.get("preview_url")),
                    "preview_url": f"/api/v1/v7/voices/preview/{vkey}",
                    "sample_text": "Merhaba! ElevenLabs canlı ses kataloğundan örnek dinliyorsunuz.",
                }
            )
        return out, None
    except Exception as exc:
        return [], f"ElevenLabs katalog hatası: {str(exc)[:140]}"


def list_unified_voice_catalog(
    db: Session | None = None,
    *,
    include_cloud_live: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Return full voice catalog across local VoxCPM2, user custom voices, ElevenLabs & OpenAI TTS."""
    voices: list[dict[str, Any]] = []

    # 1. Local built-in VoxCPM2 voices
    for item in LOCAL_VOXCPM2_CATALOG:
        cp = get_preview_cache_path(item["voice_key"])
        voices.append(
            {
                **item,
                "voice_profile_id": None,
                "preview_ready": cp.is_file() and cp.stat().st_size > 1000,
                "preview_url": f"/api/v1/v7/voices/preview/{item['voice_key']}",
            }
        )

    # 2. User custom voices from DB (VoxCPM2 voice_design & consented clones)
    if db is not None:
        try:
            rows = (
                db.execute(
                    select(VoiceProfile).where(
                        VoiceProfile.revoked_at.is_(None),
                        VoiceProfile.consent_confirmed.is_(True),
                    )
                )
                .scalars()
                .all()
            )
            for vp in rows:
                vkey = f"profile:{vp.id}"
                prev_map = vp.preview_wav_paths_json or {}
                existing_prev = next((str(p) for p in prev_map.values() if p and Path(str(p)).is_file()), None)
                cp = get_preview_cache_path(vkey)
                voices.append(
                    {
                        "voice_key": vkey,
                        "voice_id": "tr_voxcpm2_belgesel_erkek",
                        "voice_profile_id": vp.id,
                        "provider": "voxcpm2_local",
                        "source": "user_custom",
                        "name": vp.display_name,
                        "subtitle_tr": "Tasarlanmış Özel Ses (VoxCPM2)" if vp.source_kind == "voice_design" else "Özel Kayıtlı Ses Profili",
                        "gender": "custom",
                        "language": vp.language or "tr",
                        "tags": ["ozel", vp.source_kind or "custom"],
                        "default_emotion": "dogal_anlatici",
                        "preview_ready": bool(existing_prev) or (cp.is_file() and cp.stat().st_size > 1000),
                        "preview_url": f"/api/v1/v7/voices/preview/{vkey}",
                        "existing_preview_path": existing_prev,
                        "sample_text": "Merhaba! Bu özel tasarlanmış ses profilinin canlı önizlemesidir.",
                        "voice_prompt": str((vp.emotion_presets_json or {}).get("voice_prompt") or ""),
                    }
                )
        except Exception:
            pass

    # 3. Cloud ElevenLabs live voices (when API key exists)
    cloud_warnings: list[str] = []
    if include_cloud_live:
        el_voices, el_warn = _fetch_elevenlabs_live_voices(http_client=http_client)
        voices.extend(el_voices)
        if el_warn:
            cloud_warnings.append(el_warn)

    # 4. OpenAI TTS voices (shown when OpenAI key exists)
    if get_provider_api_key("openai_tts", kind="api_key"):
        for item in OPENAI_TTS_CATALOG:
            vkey = f"openai_tts:{item['voice_id']}"
            cp = get_preview_cache_path(vkey)
            voices.append(
                {
                    "voice_key": vkey,
                    "voice_id": item["voice_id"],
                    "voice_profile_id": None,
                    "provider": "openai_tts",
                    "source": "cloud_openai",
                    "name": item["name"],
                    "subtitle_tr": item["subtitle_tr"],
                    "gender": item["gender"],
                    "language": "multilingual",
                    "tags": [*item["tags"], "bulut"],
                    "preview_ready": cp.is_file() and cp.stat().st_size > 1000,
                    "preview_url": f"/api/v1/v7/voices/preview/{vkey}",
                    "sample_text": "Merhaba! OpenAI TTS bulut ses kataloğundan örnek dinliyorsunuz.",
                }
            )

    router_cfg = get_router_config()
    return {
        "voices": voices,
        "active_voice_provider": router_cfg["slots"]["voice"]["provider"],
        "selected_default": get_selected_default_voice(),
        "cloud_warnings": cloud_warnings,
    }


def ensure_voice_preview_wav(
    voice_key: str,
    *,
    db: Session | None = None,
    sample_text_override: str | None = None,
    http_client: httpx.Client | None = None,
) -> Path:
    """Return a cached `.wav` preview for any catalog voice, generating/fetching it once on first play."""
    cache_path = get_preview_cache_path(voice_key)
    if cache_path.is_file() and cache_path.stat().st_size > 1000 and not sample_text_override:
        return cache_path

    cat = list_unified_voice_catalog(db, include_cloud_live=voice_key.startswith("elevenlabs:"), http_client=http_client)
    entry = next((v for v in cat["voices"] if v["voice_key"] == voice_key), None)
    if entry is None:
        raise ValueError(f"Katalogda ses bulunamadı: {voice_key}")

    # User profile already has generated preview WAV
    if entry.get("existing_preview_path") and not sample_text_override:
        ep = Path(str(entry["existing_preview_path"]))
        if ep.is_file() and ep.stat().st_size > 1000:
            return ep

    # ElevenLabs official free preview_url download -> convert to cached WAV (0 TTS characters spent!)
    if entry["provider"] == "elevenlabs" and entry.get("remote_preview_url") and not sample_text_override:
        rem_url = str(entry["remote_preview_url"])
        validate_outbound_url(rem_url, allow_local_service=False)
        c = http_client if http_client is not None else httpx.Client(timeout=20.0, follow_redirects=True)
        try:
            r = c.get(rem_url)
        finally:
            if http_client is None:
                c.close()
        if r.status_code == 200 and len(r.content) > 1000:
            raw_mp3 = cache_path.with_suffix(".mp3")
            raw_mp3.write_bytes(r.content)
            ffmpeg = str(get_settings().resolved_ffmpeg_bin)
            if Path(ffmpeg).is_file():
                p = subprocess.run(
                    [ffmpeg, "-y", "-i", str(raw_mp3), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(cache_path)],
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                raw_mp3.unlink(missing_ok=True)
                if p.returncode == 0 and cache_path.is_file():
                    return cache_path
            return raw_mp3

    text = (sample_text_override or entry.get("sample_text") or "Merhaba! Bu ses kataloğu önizlemesidir.").strip()

    if entry["provider"] in ("elevenlabs", "openai_tts"):
        synthesize_cloud_tts(
            provider_id=entry["provider"],
            text=text[:240],
            voice_id=entry["voice_id"],
            output_wav=cache_path,
            http_client=http_client,
        )
        return cache_path

    # Local VoxCPM2 synthesis inside AIResourceOrchestrator slot
    from services.voice.engine import VoiceSynthesisRequest, get_voice_manager

    mgr = get_voice_manager()
    orch = get_orchestrator()

    def _run_preview(_ctx: Any) -> Path:
        req = VoiceSynthesisRequest(
            text=text[:240],
            language=str(entry.get("language") or "tr")[:2],
            engine="voxcpm2",
            voice_id=str(entry["voice_id"]),
            voice_profile_id=entry.get("voice_profile_id"),
            voice_prompt=entry.get("voice_prompt") or None,
            emotion=str(entry.get("default_emotion") or "dogal_anlatici"),
            seed=42,
        )
        res = mgr.synthesize(req, output_wav=cache_path)
        return Path(res.wav_path)

    res = orch.execute_managed_stage(
        model_id="VoxCPM2-48kHz-Preview",
        engine="voxcpm2_tts",
        min_free_vram_mb=3200,
        unload_after=True,
        run_fn=_run_preview,
        unload_fn=lambda: mgr.unload(),
    )
    return Path(res["result"])
