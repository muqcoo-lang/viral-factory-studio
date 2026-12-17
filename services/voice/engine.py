"""Unified Local Turkish VoiceEngine Manager.

Provides:
- `health()`, `list_voices()`, `estimate()`, `synthesize()`, `unload()`, `cancel()`
- Persistent isolated-venv subprocesses for EMA Lightning (Apache-2.0), Chatterbox Multilingual V3 (MIT),
  and FreyaTTS-small (Apache-2.0) — zero dependency conflict with core venv or Lemonade.
- Deterministic SHA-256 sentence-level audio cache (`data/voice_cache/`).
- Strict Turkish fail-closed policy (NEVER falls back to English/SAPI5 for Turkish profiles!).
- Explicit `applied_params` and `unsupported_params` reporting; automatic GPU unload & safe Turkish fallback on OOM.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from vf_core.config import Settings, get_settings
from vf_core.security import SecurityError, safe_resolve_under, sha256_file

from .turkish_norm import normalize_turkish_for_tts

SUPPORTED_ENGINES = (
    "voxcpm2_ahenk",
    "voxcpm2",
    "edge_tts",
    "ema_lightning",
    "chatterbox_v3",
    "moss_nano",
    "freya_small",
)
ACTIVE_UI_ENGINES = ("voxcpm2",)
_REMOVED_LEGACY_TO_SINGLE_STACK = {"voxcpm2_ahenk", "edge_tts", "ema_lightning", "chatterbox_v3", "moss_nano", "freya_small"}
EMOTION_VERSION = "4.1.0"

_ENGINE_VENV_MAP = {
    "voxcpm2_ahenk": "voxcpm2",
    "voxcpm2": "voxcpm2",
    "edge_tts": "",
    "ema_lightning": "ema",
    "chatterbox_v3": "chatterbox",
    "moss_nano": "moss_nano",
    "freya_small": "freya",
}

_ENGINE_METADATA: dict[str, dict[str, Any]] = {
    "voxcpm2_ahenk": {
        "name": "VoxCPM2 + Ahenk TR LoRA (48kHz · Yerel GPU)",
        "license": "Apache-2.0 (VoxCPM2) + CC-BY-4.0 (Ahenk TR) — Ticari Serbest (Atıf ile)",
        "code_license": "Apache-2.0",
        "weight_license": "Apache-2.0 (openbmb/VoxCPM2) + CC-BY-4.0 (ozgurguler/ahenk-tts-tr)",
        "commercial_status": "VERIFIED_COMMERCIAL_OK",
        "license_notes": "2B parametreli 48kHz Türkçe optimize LoRA; doğal mı/mi soru tonlaması, 6 duygu + gülme ve trnorm sayı/tarih doğruluğu.",
        "repo": "https://huggingface.co/ozgurguler/ahenk-tts-tr",
        "languages": ["tr"],
        "sample_rate": 48000,
        "native_word_timings": False,
        "supports_exaggeration": True,
        "supports_speed": False,
        "supports_audio_prompt": False,
        "supports_cloning": False,
        "supports_voice_design": False,
        "requires_internet": False,
    },
    "voxcpm2": {
        "name": "VoxCPM2 48kHz (Ses Klonlama & Ses Tasarımı · Yerel GPU)",
        "license": "Apache-2.0 (Code & Weights — Ticari Serbest)",
        "code_license": "Apache-2.0",
        "weight_license": "Apache-2.0 (openbmb/VoxCPM2)",
        "commercial_status": "VERIFIED_COMMERCIAL_OK",
        "license_notes": "OpenBMB 2B 48kHz çok dilli (Türkçe dahil) model; metinle yeni ses tasarımı (Voice Design) ve Whisper transkript destekli Ultimate Ses Klonlama.",
        "repo": "https://huggingface.co/openbmb/VoxCPM2",
        "languages": ["tr", "en", "de", "fr", "es", "ar"],
        "sample_rate": 48000,
        "native_word_timings": False,
        "supports_exaggeration": True,
        "supports_speed": False,
        "supports_audio_prompt": True,
        "supports_cloning": True,
        "supports_voice_design": True,
        "requires_internet": False,
    },
    "edge_tts": {
        "name": "Edge-TTS Neural TR (Ahmet & Emel · 0 VRAM · Anında)",
        "license": "Ücretsiz Microsoft Edge Neural Uç Noktası (İnternet Gerekir)",
        "code_license": "LGPL-3.0 (edge-tts)",
        "weight_license": "Microsoft Edge Online Neural Endpoint",
        "commercial_status": "ONLINE_FREE_ENDPOINT",
        "license_notes": "0 MB VRAM ile < 1 sn'de temiz Türkçe nöral seslendirme ve kelime-kelime zaman damgası üretir; internet bağlantısı gerektirir.",
        "repo": "https://github.com/rany2/edge-tts",
        "languages": ["tr", "en"],
        "sample_rate": 48000,
        "native_word_timings": True,
        "supports_exaggeration": False,
        "supports_speed": True,
        "supports_audio_prompt": False,
        "supports_cloning": False,
        "supports_voice_design": False,
        "requires_internet": True,
    },
    "ema_lightning": {
        "name": "EMA Lightning (1.1.2)",
        "license": "Apache-2.0 (Code & Weights — Commercial OK)",
        "code_license": "Apache-2.0",
        "weight_license": "Apache-2.0 (canberkkkkkk/ema-lightning + normalizer-tr)",
        "commercial_status": "VERIFIED_COMMERCIAL_OK",
        "license_notes": "Kod (LICENSE) ve model ağırlıkları (README.md:318) açıkça Apache-2.0 ticari kullanıma izin verir.",
        "repo": "https://github.com/canberk7/ema-lightning",
        "languages": ["tr"],
        "sample_rate": 48000,
        "native_word_timings": True,
        "supports_exaggeration": False,
        "supports_speed": True,
        "supports_audio_prompt": False,
        "supports_cloning": False,
    },
    "chatterbox_v3": {
        "name": "Chatterbox Multilingual V3 (0.1.7)",
        "license": "MIT (Code & Weights — Commercial OK; Archived)",
        "code_license": "MIT",
        "weight_license": "MIT (ResembleAI/chatterbox)",
        "commercial_status": "VERIFIED_COMMERCIAL_OK_ARCHIVED",
        "license_notes": "Kod ve ağırlıklar MIT lisanslıdır (ticari kullanım serbest). Not: Resemble AI repoyu arşivlemiştir ve gömülü PerTh ses filigranı içerir.",
        "repo": "https://github.com/resemble-ai/chatterbox",
        "languages": ["tr", "en", "de", "fr", "es", "ar"],
        "sample_rate": 24000,
        "native_word_timings": False,
        "supports_exaggeration": True,
        "supports_speed": False,
        "supports_audio_prompt": True,
        "supports_cloning": True,
    },
    "moss_nano": {
        "name": "MOSS-TTS-Nano 100M ONNX (CPU/48kHz)",
        "license": "Apache-2.0 (Code, Weights & Audio Tokenizer — Commercial OK)",
        "code_license": "Apache-2.0",
        "weight_license": "Apache-2.0 (OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX + Audio-Tokenizer-Nano-ONNX)",
        "commercial_status": "VERIFIED_COMMERCIAL_OK",
        "license_notes": "Kod, ONNX ağırlıkları ve ses tokenizer bileşenleri Apache-2.0 lisanslıdır.",
        "repo": "https://github.com/OpenMOSS/MOSS-TTS-Nano",
        "languages": ["tr", "en", "de", "fr", "es", "ar", "zh", "ja", "ko"],
        "sample_rate": 48000,
        "native_word_timings": False,
        "supports_exaggeration": True,
        "supports_speed": False,
        "supports_audio_prompt": True,
        "supports_cloning": True,
    },
    "freya_small": {
        "name": "FreyaTTS-small (183M)",
        "license": "Apache-2.0 (Code, Weights & AudioVAE2 — Commercial OK)",
        "code_license": "Apache-2.0",
        "weight_license": "Apache-2.0 (freyavoice/freya-tts + openbmb/VoxCPM2 AudioVAE2)",
        "commercial_status": "VERIFIED_COMMERCIAL_OK",
        "license_notes": "Yalnızca açık ağırlıklı FreyaTTS-small (Apache-2.0) kullanılır; ticari/kapalı FreyaTTS-large kullanılmaz.",
        "repo": "https://github.com/freyavoiceai/FreyaTTS",
        "languages": ["tr"],
        "sample_rate": 48000,
        "native_word_timings": False,
        "supports_exaggeration": False,
        "supports_speed": False,
        "supports_audio_prompt": False,
        "supports_cloning": False,
    },
}

# Curated emotion presets mapped honestly onto real supported parameters per engine (13 Creator Studio 3.0 emotions + legacy keys)
EMOTION_PRESETS: dict[str, dict[str, float]] = {
    "dogal_anlatici": {"speed": 1.04, "exaggeration": 0.56, "cfg_weight": 0.48, "gain_db": 0.0, "pause_before": 0.05},
    "merak": {"speed": 1.07, "exaggeration": 0.66, "cfg_weight": 0.44, "gain_db": 0.6, "pause_before": 0.06},
    "gizem": {"speed": 0.97, "exaggeration": 0.55, "cfg_weight": 0.48, "gain_db": -1.0, "pause_before": 0.09},
    "sicaklik": {"speed": 1.00, "exaggeration": 0.58, "cfg_weight": 0.50, "gain_db": 0.2, "pause_before": 0.06},
    "sicak_samimi": {"speed": 1.01, "exaggeration": 0.60, "cfg_weight": 0.48, "gain_db": 0.3, "pause_before": 0.06},
    "gerilim": {"speed": 1.09, "exaggeration": 0.76, "cfg_weight": 0.38, "gain_db": 1.2, "pause_before": 0.08},
    "korku_fisilti": {"speed": 0.93, "exaggeration": 0.50, "cfg_weight": 0.52, "gain_db": -2.0, "pause_before": 0.11},
    "heyecan": {"speed": 1.12, "exaggeration": 0.80, "cfg_weight": 0.36, "gain_db": 1.6, "pause_before": 0.05},
    "heyecanli": {"speed": 1.12, "exaggeration": 0.80, "cfg_weight": 0.36, "gain_db": 1.6, "pause_before": 0.05},
    "hayranlik": {"speed": 1.06, "exaggeration": 0.72, "cfg_weight": 0.40, "gain_db": 1.1, "pause_before": 0.06},
    "saskinlik": {"speed": 1.08, "exaggeration": 0.82, "cfg_weight": 0.35, "gain_db": 1.5, "pause_before": 0.09},
    "uzgunluk": {"speed": 0.92, "exaggeration": 0.50, "cfg_weight": 0.52, "gain_db": -1.6, "pause_before": 0.10},
    "mizah": {"speed": 1.10, "exaggeration": 0.70, "cfg_weight": 0.42, "gain_db": 0.8, "pause_before": 0.05},
    "sakin_aciklama": {"speed": 1.02, "exaggeration": 0.50, "cfg_weight": 0.50, "gain_db": -0.2, "pause_before": 0.06},
    "kararli": {"speed": 1.05, "exaggeration": 0.70, "cfg_weight": 0.42, "gain_db": 1.0, "pause_before": 0.07},
    "enerjik_belgesel": {"speed": 1.13, "exaggeration": 0.74, "cfg_weight": 0.40, "gain_db": 1.3, "pause_before": 0.05},
    # Backward-compatible v2.0 emotion keys
    "calm_mystery": {"speed": 0.98, "exaggeration": 0.56, "cfg_weight": 0.48, "gain_db": -0.8, "pause_before": 0.08},
    "curiosity": {"speed": 1.06, "exaggeration": 0.66, "cfg_weight": 0.44, "gain_db": 0.5, "pause_before": 0.06},
    "rising_tension": {"speed": 1.09, "exaggeration": 0.76, "cfg_weight": 0.38, "gain_db": 1.2, "pause_before": 0.08},
    "anxious_whisper": {"speed": 0.94, "exaggeration": 0.50, "cfg_weight": 0.52, "gain_db": -1.8, "pause_before": 0.10},
    "urgent_whisper": {"speed": 1.07, "exaggeration": 0.72, "cfg_weight": 0.38, "gain_db": 0.6, "pause_before": 0.07},
    "shock": {"speed": 1.08, "exaggeration": 0.82, "cfg_weight": 0.35, "gain_db": 1.6, "pause_before": 0.09},
    "determination": {"speed": 1.05, "exaggeration": 0.70, "cfg_weight": 0.42, "gain_db": 1.0, "pause_before": 0.07},
    "urgency": {"speed": 1.11, "exaggeration": 0.76, "cfg_weight": 0.37, "gain_db": 1.4, "pause_before": 0.06},
    "urgent_radio": {"speed": 1.06, "exaggeration": 0.72, "cfg_weight": 0.40, "gain_db": 0.8, "pause_before": 0.07},
}

# Verified Turkish Voice Profiles (Pure VoxCPM2 48kHz Studio + legacy backward compatibility)
VOICE_PROFILES: list[dict[str, Any]] = [
    {
        "voice_id": "tr_voxcpm2_belgesel_erkek",
        "label": "Kaan Belgesel — Derin Erkek Anlatıcı (VoxCPM2 48 kHz)",
        "engine": "voxcpm2",
        "language": "tr",
        "gender_hint": "male_documentary",
        "default_seed": 42,
        "default_speed": 1.0,
        "voice_prompt": "A deep, warm, articulate Turkish male documentary narrator, calm cinematic studio microphone presence",
        "anchor_text": "Gece sessizliğinde sokak lambaları birer birer yanarken, şehrin asıl hikâyesi henüz yeni başlıyordu.",
        "notes": "VoxCPM2 48 kHz yerel ses tasarımı ile tok, akıcı belgesel anlatıcısı.",
    },
    {
        "voice_id": "tr_voxcpm2_hikaye_kadin",
        "label": "Selin Hikâye — Duygulu Kadın Anlatıcı (VoxCPM2 48 kHz)",
        "engine": "voxcpm2",
        "language": "tr",
        "gender_hint": "female_storyteller",
        "default_seed": 108,
        "default_speed": 1.02,
        "voice_prompt": "A warm, expressive, charismatic Turkish female storyteller, crisp cinematic studio presence",
        "anchor_text": "Kapının eşiğinde durdum ve elindeki saate baktım; o gece hiçbir şey eskisi gibi olmayacaktı.",
        "notes": "Hikâye serileri ve belgesel diyalogları için duygulu kadın karakter/anlatıcı sesi.",
    },
    {
        "voice_id": "tr_voxcpm2_sinema_gerilim",
        "label": "Sinematik Gerilim — Koyu Dramatik Ses (VoxCPM2 48 kHz)",
        "engine": "voxcpm2",
        "language": "tr",
        "gender_hint": "male_thriller",
        "default_seed": 108,
        "default_speed": 1.0,
        "voice_prompt": "A dramatic, tense, low-pitched Turkish thriller storyteller, hushed cinematic suspense",
        "anchor_text": "Koridorun sonundaki ışık aniden söndü ve fısıltı gibi gelen ses adını tekrarladı.",
        "notes": "Gizem, gerilim ve hikâye serileri için VoxCPM2 48 kHz sinematik ses.",
    },
    {
        "voice_id": "tr_voxcpm2_podcast_samimi",
        "label": "Ece Samimi — Sıcak Podcast & Sosyal Medya (VoxCPM2 48 kHz)",
        "engine": "voxcpm2",
        "language": "tr",
        "gender_hint": "female_podcast",
        "default_seed": 77,
        "default_speed": 1.02,
        "voice_prompt": "A warm, clear, charismatic young Turkish female narrator, natural intimate studio microphone presence",
        "anchor_text": "Şimdi biraz yaklaş ve bu ayrıntıya dikkat et; çünkü hikâyenin bütün sırrı burada gizli.",
        "notes": "Kısa video, podcast ve hikâye anlatımı için sıcak, doğal kadın stüdyo sesi.",
    },
    {
        "voice_id": "tr_voxcpm2_ahenk",
        "label": "Stüdyo Anlatıcı — Eski Profil (VoxCPM2 48 kHz)",
        "engine": "voxcpm2_ahenk",
        "language": "tr",
        "gender_hint": "female_studio",
        "default_seed": 42,
        "default_speed": 1.0,
        "voice_prompt": "A clear, expressive, balanced Turkish female studio narrator, crisp microphone clarity",
        "notes": "Eski profil uyumluluğu; çalışma anında saf VoxCPM2 48 kHz motoruna yönlendirilir.",
    },
    {
        "voice_id": "tr_edge_ahmet",
        "label": "Ahmet Neural — Hızlı Stüdyo Erkek (Edge-TTS · 0 VRAM)",
        "engine": "edge_tts",
        "language": "tr",
        "gender_hint": "male_neural",
        "default_seed": 42,
        "default_speed": 1.02,
        "notes": "0 MB VRAM, < 1 sn hızında temiz Türkçe nöral anlatıcı + doğal kelime zamanlaması (internet gerekir).",
    },
    {
        "voice_id": "tr_edge_emel",
        "label": "Emel Neural — Hızlı Stüdyo Kadın (Edge-TTS · 0 VRAM)",
        "engine": "edge_tts",
        "language": "tr",
        "gender_hint": "female_neural",
        "default_seed": 42,
        "default_speed": 1.0,
        "notes": "0 MB VRAM, < 1 sn hızında temiz Türkçe kadın nöral anlatıcı + doğal kelime zamanlaması (internet gerekir).",
    },
    {
        "voice_id": "tr_narrator_cinematic",
        "label": "Türkçe Anlatıcı — Klasik Hafif (EMA Lightning 48kHz)",
        "engine": "ema_lightning",
        "language": "tr",
        "gender_hint": "neutral_narrator",
        "default_seed": 42,
        "default_speed": 1.01,
        "notes": "Benchmark birincisi: norm. WER %6.37, CER %1.03, 0.027 RTF, 97 MB VRAM, 48kHz + doğal kelime zamanlaması.",
    },
    {
        "voice_id": "tr_ece_protagonist",
        "label": "Ece Karahan — Karakter Profili (EMA Lightning 48kHz · Seed 108)",
        "engine": "ema_lightning",
        "language": "tr",
        "gender_hint": "character_calm",
        "default_seed": 108,
        "default_speed": 0.96,
        "notes": "En temiz Türkçe telaffuz için EMA Lightning (yavaşlatılmış gerilim temposu, 48kHz).",
    },
    {
        "voice_id": "tr_deniz_radio",
        "label": "Deniz Kaya — İkincil Dramatik Telsiz (Chatterbox V3 TR)",
        "engine": "chatterbox_v3",
        "language": "tr",
        "gender_hint": "dramatic_expressive",
        "default_seed": 307,
        "default_speed": 1.0,
        "notes": "Benchmark ikincisi (MIT): duygu abartı (exaggeration) kontrollü dramatik Türkçe karakter/telsiz sesi.",
    },
    {
        "voice_id": "tr_moss_nano_clone",
        "label": "MOSS-TTS-Nano (48kHz CPU · Zero-Shot Klonlama Hazır)",
        "engine": "moss_nano",
        "language": "tr",
        "gender_hint": "multilingual_clone",
        "default_seed": 42,
        "default_speed": 1.0,
        "notes": "Apache-2.0 100M ONNX CPU modeli (0 MB VRAM); referans ses ile yerel zero-shot klonlama destekler.",
    },
    {
        "voice_id": "tr_freya_leyla",
        "label": "Leyla — Deneysel Kadın Sesi (FreyaTTS-small 48kHz)",
        "engine": "freya_small",
        "language": "tr",
        "gender_hint": "female",
        "default_seed": 42,
        "default_speed": 1.0,
        "notes": "Apache-2.0 183M yerel kadın Türkçe modeli; ölçümde uzun cümlelerde WER daha yüksek (%25.5), kısa replik ve A/B test için hazır.",
    },
]


class VoiceEngineError(RuntimeError):
    """Raised when local Turkish TTS fails (strict fail-closed, no English fallback)."""


@dataclass
class VoiceSynthesisRequest:
    text: str
    language: str = "tr"
    engine: str = "auto_best_tr"
    voice_id: str = "tr_narrator_cinematic"
    voice_profile_id: str | None = None
    emotion: str = "calm_mystery"
    emotion_version: str = EMOTION_VERSION
    pronunciation_dict_sha256: str = ""
    seed: int = 42
    speed: float | None = None
    exaggeration: float | None = None
    cfg_weight: float | None = None
    episode_id: str | None = None
    scene_id: str | None = None
    character_id: str | None = None
    audio_prompt_path: str | None = None
    prompt_text: str | None = None
    voice_prompt: str | None = None
    broadcast_master: bool = True
    master_preset: str = "broadcast_doc"
    allow_cache: bool = True
    allow_fallback: bool = True


def compute_voice_cache_key(
    *,
    engine: str,
    voice_id: str,
    voice_profile_id: str | None,
    language: str,
    text: str,
    emotion: str,
    emotion_version: str,
    pronunciation_dict_sha256: str,
    seed: int,
    speed: float,
    exaggeration: float,
    cfg_weight: float,
    audio_prompt_sha256: str = "",
    voice_prompt: str = "",
    prompt_text: str = "",
    broadcast_master: bool = True,
    master_preset: str = "broadcast_doc",
) -> str:
    """Deterministic SHA-256 cache key parameterized by model, voice profile, pronunciation dict, and emotion version."""
    payload = {
        "v": 3,
        "engine": engine,
        "voice_id": voice_id,
        "voice_profile_id": voice_profile_id or "",
        "language": language,
        "text": text,
        "emotion": emotion,
        "emotion_version": emotion_version or EMOTION_VERSION,
        "pronunciation_dict_sha256": pronunciation_dict_sha256 or "",
        "seed": int(seed),
        "speed": round(float(speed), 3),
        "exaggeration": round(float(exaggeration), 3),
        "cfg_weight": round(float(cfg_weight), 3),
        "audio_prompt_sha256": audio_prompt_sha256 or "",
        "voice_prompt": voice_prompt or "",
        "prompt_text": prompt_text or "",
        "broadcast_master": bool(broadcast_master),
        "master_preset": master_preset or "broadcast_doc",
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass
class VoiceSynthesisResult:
    job_id: str
    engine: str
    voice_id: str
    language: str
    text_original: str
    text_normalized: str
    emotion: str
    seed: int
    wav_path: Path
    wav_sha256: str
    duration_sec: float
    sample_rate: int
    cache_key: str
    cache_hit: bool
    synth_sec: float
    word_timings: list[dict[str, Any]] = field(default_factory=list)
    applied_params: dict[str, Any] = field(default_factory=dict)
    unsupported_params: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["wav_path"] = str(self.wav_path)
        return d


class _PersistentWorkerHandle:
    def __init__(self, engine: str, python_exe: Path, bridge_script: Path, app_root: Path) -> None:
        self.engine = engine
        self.python_exe = python_exe
        self.bridge_script = bridge_script
        self.app_root = app_root
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._stderr_tail: list[str] = []

    def _drain_stderr(self, pipe: Any) -> None:
        try:
            for line in iter(pipe.readline, ""):
                self._stderr_tail.append(line.rstrip())
                if len(self._stderr_tail) > 40:
                    del self._stderr_tail[:-40]
        except Exception:
            pass

    def _start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._stderr_tail.clear()
        if self.engine in ("voxcpm2", "voxcpm2_ahenk"):
            e_hf = Path("E:/AI_Models/huggingface")
            vox_hf_override = os.environ.get("VF_VOXCPM_HF_HOME", "").strip()
            hf_cache = Path(vox_hf_override) if vox_hf_override else (e_hf if e_hf.is_dir() else (Path.home() / ".cache" / "huggingface"))
            hf_cache.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            from services.models.model_manager import get_storage_root
            weights = get_storage_root() / "VoxCPM2"
            if (weights / "model.safetensors").is_file() and (weights / "config.json").is_file():
                env["VF_VOX_LOCAL_PATH"] = str(weights)
            env["HF_HOME"] = str(hf_cache)
            env["HUGGINGFACE_HUB_CACHE"] = str(hf_cache / "hub")
            env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
            env["TQDM_DISABLE"] = "1"
            # Only force offline mode if both VoxCPM2 and Ahenk repos are already cached locally
            hub_dir = hf_cache / "hub"
            vox_cached = (hub_dir / "models--openbmb--VoxCPM2").is_dir()
            ahenk_cached = (hub_dir / "models--ozgurguler--ahenk-tts-tr").is_dir()
            if vox_cached and (self.engine == "voxcpm2" or ahenk_cached):
                env["HF_HUB_OFFLINE"] = "1"
                env["TRANSFORMERS_OFFLINE"] = "1"
            else:
                env.pop("HF_HUB_OFFLINE", None)
                env.pop("TRANSFORMERS_OFFLINE", None)
        else:
            hf_override = os.environ.get("VF_HF_CACHE_DIR", "").strip()
            hf_cache = Path(hf_override) if hf_override else (self.app_root / "data" / "models" / "hf_cache")
            if not hf_override:
                hf_cache.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env["HF_HOME"] = str(hf_cache)
            env["HUGGINGFACE_HUB_CACHE"] = str(hf_cache / "hub")
            env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
            env["TQDM_DISABLE"] = "1"
            # Use offline cache automatically if model hub already populated
            if (hf_cache / "hub").exists() and any((hf_cache / "hub").iterdir()):
                env.setdefault("HF_HUB_OFFLINE", "1")
                env.setdefault("TRANSFORMERS_OFFLINE", "1")
        env["PYTHONIOENCODING"] = "utf-8"

        self._proc = subprocess.Popen(
            [str(self.python_exe), str(self.bridge_script), self.engine, str(self.app_root)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=str(self.app_root),
            shell=False,
        )
        if self._proc.stderr is not None:
            threading.Thread(target=self._drain_stderr, args=(self._proc.stderr,), daemon=True).start()
        # Wait for ready banner
        assert self._proc.stdout is not None
        ready_line = self._proc.stdout.readline()
        if not ready_line:
            err = "\n".join(self._stderr_tail[-12:])
            raise VoiceEngineError(f"TTS worker '{self.engine}' exited during startup: {err[-400:]}")
        info = json.loads(ready_line)
        if not info.get("ok"):
            raise VoiceEngineError(f"TTS worker '{self.engine}' init error: {info}")

    def send(self, payload: dict[str, Any], *, timeout_sec: float = 180.0) -> dict[str, Any]:
        with self._lock:
            self._start()
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()

            result_holder: list[str] = []
            def _read():
                assert self._proc is not None and self._proc.stdout is not None
                result_holder.append(self._proc.stdout.readline())

            t = threading.Thread(target=_read, daemon=True)
            t.start()
            t.join(timeout=timeout_sec)
            if t.is_alive():
                self.kill()
                raise VoiceEngineError(f"TTS worker '{self.engine}' timed out after {timeout_sec}s")
            raw = result_holder[0] if result_holder else ""
            if not raw:
                self.kill()
                raise VoiceEngineError(f"TTS worker '{self.engine}' closed stdout unexpectedly")
            return json.loads(raw)

    def kill(self) -> None:
        if self._proc is not None:
            pid = self._proc.pid
            try:
                if os.name == "nt" and pid:
                    # Kill entire Windows process tree so uv/venv Python stubs never leak GPU VRAM!
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        capture_output=True,
                        timeout=5,
                        check=False,
                    )
                else:
                    self._proc.terminate()
                    self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None


class VoiceEngineManager:
    """Thread-safe coordinator for all local Turkish TTS engines, caching, GPU unloading, and cancellation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.app_root = self.settings.app_root
        self.cache_dir = self.app_root / "data" / "voice_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.anchors_dir = self.app_root / "data" / "voice_anchors"
        self.anchors_dir.mkdir(parents=True, exist_ok=True)
        self.bridge_script = Path(__file__).resolve().parent / "worker_bridge.py"
        self._handles: dict[str, _PersistentWorkerHandle] = {}
        self._workers = self._handles  # Alias for gpu_orchestrator
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancelled: set[str] = set()
        self._gpu_lock = threading.RLock()
        self._active_gpu_engine: str | None = None

    def _is_engine_installed(self, engine: str) -> bool:
        if engine == "edge_tts":
            from .edge_tts_engine import is_edge_tts_installed
            return is_edge_tts_installed()
        return self._venv_python(engine).is_file()

    def _venv_python(self, engine: str) -> Path:
        if engine == "edge_tts":
            return Path(os.sys.executable)
        folder = _ENGINE_VENV_MAP.get(engine)
        if not folder:
            raise VoiceEngineError(f"Unknown TTS engine: {engine}")
        # Check extra storage (e.g. E:\AI_Models\tts_envs) first for heavy new models, then app_root
        candidates: list[Path] = []
        extra_dir = os.environ.get("VF_EXTRA_TTS_ENVS_DIR", "").strip()
        if extra_dir:
            candidates.append(Path(extra_dir) / folder / "Scripts" / "python.exe")
        if folder == "voxcpm2":
            candidates.append(Path("E:/AI_Models/tts_envs") / folder / "Scripts" / "python.exe")
        override_dir = os.environ.get("VF_TTS_ENVS_DIR", "").strip()
        base = Path(override_dir) if override_dir else (self.app_root / "runtime" / "tts_envs")
        candidates.append(base / folder / "Scripts" / "python.exe")
        for cand in candidates:
            if cand.is_file():
                return cand
        return candidates[0]

    def _get_handle(self, engine: str) -> _PersistentWorkerHandle:
        if engine not in self._handles:
            py = self._venv_python(engine)
            if not py.is_file():
                raise VoiceEngineError(f"Isolated venv for TTS engine '{engine}' is not installed at {py}")
            self._handles[engine] = _PersistentWorkerHandle(engine, py, self.bridge_script, self.app_root)
        return self._handles[engine]

    def _resolve_engine_and_profile(self, req: VoiceSynthesisRequest) -> tuple[str, dict[str, Any] | None]:
        profile = next((p for p in VOICE_PROFILES if p["voice_id"] == req.voice_id), None)
        eng_req = (req.engine or "auto_best_tr").strip()
        if eng_req in SUPPORTED_ENGINES:
            if eng_req in _REMOVED_LEGACY_TO_SINGLE_STACK and self._is_engine_installed("voxcpm2"):
                return "voxcpm2", profile
            return eng_req, profile
        if eng_req != "auto_best_tr":
            # Strict fail-closed: NEVER silently fall back on an explicit unsupported/unknown engine!
            raise VoiceEngineError(f"Desteklenmeyen veya kurulu olmayan TTS motoru: '{eng_req}'")
        if self._is_engine_installed("voxcpm2"):
            return "voxcpm2", profile
        raise VoiceEngineError("VoxCPM2 Türkçe TTS motoru kurulu değil.")

    def health(self) -> dict[str, Any]:
        engines_status: dict[str, Any] = {}
        hf_override = os.environ.get("VF_HF_CACHE_DIR", "").strip()
        hf_hub = (Path(hf_override) / "hub") if hf_override else (self.app_root / "data" / "models" / "hf_cache" / "hub")
        for eng in SUPPORTED_ENGINES:
            py = self._venv_python(eng)
            installed = self._is_engine_installed(eng)
            engines_status[eng] = {
                **_ENGINE_METADATA[eng],
                "installed": installed,
                "active_in_ui": eng in ACTIVE_UI_ENGINES,
                "venv_python": str(py),
                "loaded_in_memory": eng in self._handles and self._handles[eng]._proc is not None,
            }
        any_ready = any(v["installed"] for v in engines_status.values())
        return {
            "status": "healthy" if any_ready else "degraded",
            "active_ui_engines": list(ACTIVE_UI_ENGINES),
            "offline_cache_dir": str(hf_hub),
            "offline_cache_populated": hf_hub.is_dir() and any(hf_hub.iterdir()),
            "active_gpu_engine": self._active_gpu_engine,
            "engines": engines_status,
        }

    def list_voices(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in VOICE_PROFILES:
            eng = p["engine"]
            out.append(
                {
                    **p,
                    "installed": self._is_engine_installed(eng),
                    "active_in_ui": eng in ACTIVE_UI_ENGINES,
                    "engine_meta": _ENGINE_METADATA[eng],
                }
            )
        return out

    def estimate(self, text: str, engine: str = "ema_lightning", speed: float = 1.0) -> dict[str, Any]:
        norm = normalize_turkish_for_tts(text)
        words = len(norm.normalized.split())
        est_dur = round(max(0.8, (words / max(0.5, 2.35 * speed))), 2)
        rtf = {"ema_lightning": 0.03, "freya_small": 0.18, "chatterbox_v3": 0.65}.get(engine, 0.3)
        return {
            "word_count": words,
            "normalized_text": norm.normalized,
            "estimated_audio_sec": est_dur,
            "estimated_synth_sec": round(est_dur * rtf, 2),
            "warnings": norm.warnings,
        }

    def _ensure_voice_anchor(
        self,
        voice_id: str,
        profile: dict[str, Any] | None,
        voice_prompt: str,
        seed: int,
    ) -> Path | None:
        """Maintain a persistent 48 kHz reference anchor WAV per built-in VoxCPM2 persona so speaker identity stays locked across shots."""
        vid = (voice_id or "").strip()
        if not vid or vid.startswith("design:") or not self._is_engine_installed("voxcpm2"):
            return None
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", vid).strip("_") or "tr_voxcpm2_belgesel_erkek"
        anchor_wav = self.anchors_dir / f"{safe_id}_v1.wav"
        try:
            if anchor_wav.is_file() and anchor_wav.stat().st_size > 16384:
                return anchor_wav
        except OSError:
            return None

        anchor_text = (profile.get("anchor_text") if profile else "") or (
            "Gece sessizliğinde sokak lambaları birer birer yanarken, bu hikâye tam da burada başlıyordu."
        )
        anchor_prompt = (profile.get("voice_prompt") if profile else "") or voice_prompt
        anchor_seed = int(profile.get("default_seed", seed)) if profile else seed
        tmp_raw = self.anchors_dir / f"{safe_id}_v1.raw.wav"
        tmp_clean = self.anchors_dir / f"{safe_id}_v1.clean.wav"

        with self._gpu_lock:
            if anchor_wav.is_file() and anchor_wav.stat().st_size > 16384:
                return anchor_wav
            try:
                if self._active_gpu_engine and self._active_gpu_engine != "voxcpm2":
                    prev_h = self._handles.get(self._active_gpu_engine)
                    if prev_h and prev_h._proc and prev_h._proc.poll() is None:
                        prev_h.kill()
                    self._active_gpu_engine = None
                try:
                    from services.gpu_orchestrator import prepare_gpu_for_tts

                    prepare_gpu_for_tts("voxcpm2", min_free_mb=5500)
                except Exception:
                    pass
                handle = self._get_handle("voxcpm2")
                self._active_gpu_engine = "voxcpm2"
                resp = handle.send(
                    {
                        "cmd": "synthesize",
                        "text": anchor_text,
                        "out_path": str(tmp_raw),
                        "language": "tr",
                        "seed": anchor_seed,
                        "speed": 1.0,
                        "steps": 20,
                        "emotion": "dogal_anlatici",
                        "voice_prompt": anchor_prompt,
                        "audio_prompt_path": None,
                        "prompt_text": "",
                    },
                    timeout_sec=240.0,
                )
                if not resp.get("ok") or not tmp_raw.is_file():
                    tmp_raw.unlink(missing_ok=True)
                    return None
                try:
                    ffmpeg_bin = str(self.settings.resolved_ffmpeg_bin)
                    proc = subprocess.run(
                        [
                            ffmpeg_bin,
                            "-y",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-i",
                            str(tmp_raw),
                            "-af",
                            "highpass=f=75:poles=2,loudnorm=I=-16:TP=-1.5:LRA=9",
                            "-ar",
                            "48000",
                            "-ac",
                            "1",
                            "-c:a",
                            "pcm_s16le",
                            str(tmp_clean),
                        ],
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    if proc.returncode == 0 and tmp_clean.is_file() and tmp_clean.stat().st_size > 16384:
                        os.replace(tmp_clean, anchor_wav)
                    else:
                        os.replace(tmp_raw, anchor_wav)
                except Exception:
                    if tmp_raw.is_file():
                        os.replace(tmp_raw, anchor_wav)
            except Exception:
                return None
            finally:
                tmp_raw.unlink(missing_ok=True)
                tmp_clean.unlink(missing_ok=True)
        return anchor_wav if anchor_wav.is_file() else None

    def unload(self, engine: str | None = None) -> dict[str, Any]:
        targets = [engine] if engine else list(self._handles.keys())
        unloaded: list[str] = []
        with self._gpu_lock:
            for eng in targets:
                h = self._handles.pop(eng, None)
                if h is not None:
                    h.kill()
                    unloaded.append(eng)
            if engine is None or engine == self._active_gpu_engine:
                self._active_gpu_engine = None
        return {"unloaded": unloaded}

    def cancel(self, job_id: str) -> dict[str, Any]:
        self._cancelled.add(job_id)
        if job_id in self._jobs:
            self._jobs[job_id]["status"] = "cancelled"
        return {"job_id": job_id, "cancelled": True}

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self._jobs.get(job_id)

    def synthesize(self, req: VoiceSynthesisRequest, *, output_wav: Path | None = None) -> VoiceSynthesisResult:
        job_id = str(uuid.uuid4())
        self._jobs[job_id] = {"job_id": job_id, "status": "running", "created_at": time.time()}

        lang = (req.language or "tr").strip().lower()
        norm = normalize_turkish_for_tts(req.text) if lang.startswith("tr") else None
        text_to_speak = norm.normalized if norm else req.text.strip()
        warnings = list(norm.warnings) if norm else []

        if not text_to_speak:
            raise VoiceEngineError("Sentezlenecek metin boş olamaz.")
        if len(text_to_speak) > 2500:
            raise VoiceEngineError("Tek sentez isteği 2500 karakter sınırını aşıyor; cümlelere bölün.")

        # Validate optional audio prompt strictly under app_root (zero arbitrary file reads!)
        safe_prompt: str | None = None
        if req.audio_prompt_path:
            try:
                p = safe_resolve_under(self.app_root, req.audio_prompt_path)
                if p.is_file():
                    safe_prompt = str(p)
            except SecurityError as exc:
                raise VoiceEngineError(f"Geçersiz ses referans yolu: {exc}") from exc

        engine, profile = self._resolve_engine_and_profile(req)
        preset = EMOTION_PRESETS.get(req.emotion, EMOTION_PRESETS["calm_mystery"])
        eff_speed = float(req.speed if req.speed is not None else (profile.get("default_speed", 1.0) if profile else preset["speed"]))
        eff_exag = float(req.exaggeration if req.exaggeration is not None else preset["exaggeration"])
        eff_cfg = float(req.cfg_weight if req.cfg_weight is not None else preset["cfg_weight"])
        eff_seed = int(req.seed if req.seed is not None else (profile.get("default_seed", 42) if profile else 42))
        eff_voice_prompt = (req.voice_prompt or (profile.get("voice_prompt") if profile else "") or "").strip()
        eff_prompt_text = (req.prompt_text or "").strip()

        if engine == "voxcpm2" and not safe_prompt and not str(req.voice_id or "").startswith("design:"):
            anchor_p = self._ensure_voice_anchor(req.voice_id, profile, eff_voice_prompt, eff_seed)
            if anchor_p is not None and anchor_p.is_file():
                safe_prompt = str(anchor_p)

        audio_prompt_sha = sha256_file(Path(safe_prompt)) if safe_prompt else ""
        cache_key = compute_voice_cache_key(
            engine=engine,
            voice_id=req.voice_id,
            voice_profile_id=req.voice_profile_id,
            language=lang,
            text=text_to_speak,
            emotion=req.emotion,
            emotion_version=req.emotion_version or EMOTION_VERSION,
            pronunciation_dict_sha256=req.pronunciation_dict_sha256 or "",
            seed=eff_seed,
            speed=eff_speed,
            exaggeration=eff_exag,
            cfg_weight=eff_cfg,
            audio_prompt_sha256=audio_prompt_sha,
            voice_prompt=eff_voice_prompt,
            prompt_text=eff_prompt_text,
            broadcast_master=req.broadcast_master,
            master_preset=req.master_preset,
        )
        cached_wav = self.cache_dir / f"{cache_key}.wav"
        cached_meta = self.cache_dir / f"{cache_key}.json"

        if req.allow_cache and cached_wav.is_file() and cached_meta.is_file():
            meta = json.loads(cached_meta.read_text(encoding="utf-8"))
            final_wav = cached_wav
            if output_wav is not None:
                output_wav = Path(output_wav).resolve()
                output_wav.parent.mkdir(parents=True, exist_ok=True)
                import shutil
                shutil.copy2(cached_wav, output_wav)
                final_wav = output_wav
            res = VoiceSynthesisResult(
                job_id=job_id,
                engine=meta["engine"],
                voice_id=req.voice_id,
                language=lang,
                text_original=req.text,
                text_normalized=text_to_speak,
                emotion=req.emotion,
                seed=eff_seed,
                wav_path=final_wav,
                wav_sha256=sha256_file(final_wav),
                duration_sec=float(meta["duration_sec"]),
                sample_rate=int(meta["sample_rate"]),
                cache_key=cache_key,
                cache_hit=True,
                synth_sec=0.0,
                word_timings=list(meta.get("word_timings") or []),
                applied_params=dict(meta.get("applied_params") or {}),
                unsupported_params=list(meta.get("unsupported_params") or []),
                warnings=warnings,
            )
            self._jobs[job_id] = {"job_id": job_id, "status": "completed", "result": res.to_dict()}
            return res

        # Single-GPU mutual exclusion: pure VoxCPM2 48 kHz single-stack
        candidate_engines = [engine]
        if req.allow_fallback and lang.startswith("tr") and engine != "voxcpm2" and self._is_engine_installed("voxcpm2"):
            candidate_engines.append("voxcpm2")

        last_err: str = ""
        for cand_eng in candidate_engines:
            if job_id in self._cancelled:
                raise VoiceEngineError(f"Voice job {job_id} cancelled")
            # Never silently change speaker identity when an audio_prompt_path (cloned voice) is requested!
            if safe_prompt and not _ENGINE_METADATA[cand_eng].get("supports_cloning"):
                continue

            if cand_eng == "edge_tts":
                from .edge_tts_engine import synthesize_edge_tts

                try:
                    resp = synthesize_edge_tts(
                        text=req.text.strip(),
                        out_wav=cached_wav,
                        voice_id=req.voice_id,
                        emotion=req.emotion,
                        speed=eff_speed,
                        settings=self.settings,
                    )
                except Exception as exc:
                    resp = {"ok": False, "error": str(exc)}
            else:
                with self._gpu_lock:
                    # Hard-kill any DIFFERENT active GPU TTS worker BEFORE probing VRAM so Windows frees CUDA context immediately!
                    if self._active_gpu_engine and self._active_gpu_engine != cand_eng and cand_eng != "moss_nano":
                        prev_h = self._handles.get(self._active_gpu_engine)
                        if prev_h and prev_h._proc and prev_h._proc.poll() is None:
                            prev_h.kill()
                        self._active_gpu_engine = None
                    # Automatically free Lemonade LLM VRAM & any other GPU TTS worker before heavy 2B models on 8 GB cards
                    if cand_eng in ("voxcpm2", "voxcpm2_ahenk", "chatterbox_v3", "freya_small"):
                        try:
                            from services.gpu_orchestrator import prepare_gpu_for_tts, query_gpu_vram_mb

                            prepare_gpu_for_tts(cand_eng, min_free_mb=5500 if cand_eng.startswith("voxcpm2") else 3200)
                            # Guard against NVIDIA shared-RAM PCIe spillover (e.g. when a 3D game is open on 8 GB GPU!)
                            if cand_eng in ("voxcpm2", "voxcpm2_ahenk") and self._active_gpu_engine != cand_eng:
                                v_now = query_gpu_vram_mb()
                                if v_now.get("available") and int(v_now.get("free_mb") or 0) < 5350:
                                    free_gb = round(int(v_now.get("free_mb") or 0) / 1024.0, 2)
                                    last_err = (
                                        f"VoxCPM2 48 kHz için en az ~5.4 GB boş GPU VRAM gerekir (şu an {free_gb} GB boş; "
                                        "açık bir oyun veya 3B uygulama ekran kartını kullanıyor olabilir). "
                                        "Diğer GPU uygulamalarını kapatıp tekrar deneyin."
                                    )
                                    continue
                        except Exception:
                            pass

                    handle = self._get_handle(cand_eng)
                    if cand_eng != "moss_nano":
                        self._active_gpu_engine = cand_eng
                    # Pass original text to VoxCPM2/Ahenk because they run their own superior trnorm frontend
                    send_text = req.text.strip() if cand_eng in ("voxcpm2", "voxcpm2_ahenk") else text_to_speak
                    resp = handle.send(
                        {
                            "cmd": "synthesize",
                            "text": send_text,
                            "out_path": str(cached_wav),
                            "language": lang,
                            "seed": eff_seed,
                            "speed": eff_speed,
                            "exaggeration": eff_exag,
                            "cfg_weight": eff_cfg,
                            "emotion": req.emotion,
                            "voice_prompt": eff_voice_prompt,
                            "audio_prompt_path": safe_prompt,
                            "prompt_text": eff_prompt_text,
                        },
                        timeout_sec=240.0,
                    )
            if resp.get("ok"):
                if req.broadcast_master:
                    try:
                        from .mastering import apply_broadcast_voice_chain

                        m_res = apply_broadcast_voice_chain(
                            cached_wav,
                            cached_wav,
                            preset=req.master_preset or "broadcast_doc",
                            sample_rate=int(resp.get("sample_rate") or 48000),
                            settings=self.settings,
                        )
                        if m_res.get("applied"):
                            resp.setdefault("applied_params", {})["broadcast_master"] = m_res.get("preset")
                    except Exception:
                        pass
                if cand_eng != engine:
                    warnings.append(f"Birincil motor '{engine}' yerine doğrulanmış Türkçe yedek '{cand_eng}' kullanıldı.")
                meta_out = {
                    "engine": cand_eng,
                    "duration_sec": resp["duration_sec"],
                    "sample_rate": resp["sample_rate"],
                    "word_timings": resp.get("word_timings") or [],
                    "applied_params": resp.get("applied_params") or {},
                    "unsupported_params": resp.get("unsupported_params") or [],
                    "cache_key": cache_key,
                }
                cached_meta.write_text(json.dumps(meta_out, indent=2, ensure_ascii=False), encoding="utf-8")

                final_wav = cached_wav
                if output_wav is not None:
                    output_wav = Path(output_wav).resolve()
                    output_wav.parent.mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.copy2(cached_wav, output_wav)
                    final_wav = output_wav

                res = VoiceSynthesisResult(
                    job_id=job_id,
                    engine=cand_eng,
                    voice_id=req.voice_id,
                    language=lang,
                    text_original=req.text,
                    text_normalized=text_to_speak,
                    emotion=req.emotion,
                    seed=eff_seed,
                    wav_path=final_wav,
                    wav_sha256=sha256_file(final_wav),
                    duration_sec=float(resp["duration_sec"]),
                    sample_rate=int(resp["sample_rate"]),
                    cache_key=cache_key,
                    cache_hit=False,
                    synth_sec=float(resp.get("synth_sec", 0.0)),
                    word_timings=list(resp.get("word_timings") or []),
                    applied_params=dict(resp.get("applied_params") or {}),
                    unsupported_params=list(resp.get("unsupported_params") or []),
                    warnings=warnings,
                )
                self._jobs[job_id] = {"job_id": job_id, "status": "completed", "result": res.to_dict()}
                return res

            last_err = str(resp.get("error") or resp)
            if resp.get("error_code") == "CUDA_OOM":
                self.unload(cand_eng)

        self._jobs[job_id] = {"job_id": job_id, "status": "failed", "error": last_err}
        # Strict fail-closed: NEVER fall back to English or SAPI5!
        raise VoiceEngineError(f"Türkçe TTS sentezi tüm doğrulanmış yerel motorlarda başarısız oldu (İngilizceye düşülmez): {last_err}")


_GLOBAL_VOICE_MANAGER: VoiceEngineManager | None = None


def get_voice_manager() -> VoiceEngineManager:
    global _GLOBAL_VOICE_MANAGER
    if _GLOBAL_VOICE_MANAGER is None:
        _GLOBAL_VOICE_MANAGER = VoiceEngineManager()
    return _GLOBAL_VOICE_MANAGER
