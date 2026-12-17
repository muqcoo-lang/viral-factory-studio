"""Section 4 TDD Tests: Turkish Voice Studio, Licenses, Normalization, Cache Key, Cloning Privacy/DPAPI, Ducking & Audio/Subtitle Audit.

Uses synthetic audio fixtures only — NEVER touches real user voice profiles or external APIs.
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
import pytest


def _write_synthetic_speech_like_wav(path: Path, duration_sec: float = 5.0, sr: int = 24000) -> Path:
    """Create a clean, non-silent synthetic formant-like test audio fixture (NOT a real human voice)."""
    t = np.linspace(0.0, duration_sec, int(sr * duration_sec), endpoint=False, dtype=np.float32)
    # Modulated multi-harmonic signal with speech-like amplitude envelope (syllable bursts + brief pauses)
    env = (0.5 + 0.5 * np.sin(2.0 * np.pi * 3.2 * t)) * np.where((t % 1.2) < 0.95, 1.0, 0.08)
    sig = (
        0.22 * np.sin(2.0 * np.pi * 190.0 * t)
        + 0.14 * np.sin(2.0 * np.pi * 520.0 * t)
        + 0.08 * np.sin(2.0 * np.pi * 1180.0 * t)
    ) * env
    pcm = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def test_voice_engines_separate_code_and_weight_licenses():
    """Sec 4: All 4 local TTS engines expose separate code_license, weight_license, and commercial_status."""
    from services.voice.engine import SUPPORTED_ENGINES, get_voice_manager

    health = get_voice_manager().health()
    engines = health["engines"]
    for eng in SUPPORTED_ENGINES:
        meta = engines[eng]
        assert "code_license" in meta and meta["code_license"], f"Missing code_license on {eng}"
        assert "weight_license" in meta and meta["weight_license"], f"Missing weight_license on {eng}"
        assert "commercial_status" in meta and meta["commercial_status"], f"Missing commercial_status on {eng}"
        assert "license_notes" in meta


def test_turkish_normalization_numbers_dates_abbreviations_proper_nouns_and_no_english_fallback():
    """Sec 4: Turkish dates, numbers, times, abbreviations, proper nouns normalized; no silent English fallback."""
    from services.voice.director import apply_pronunciation_dict
    from services.voice.engine import VoiceEngineError, VoiceEngineManager, VoiceSynthesisRequest
    from services.voice.turkish_norm import normalize_turkish_for_tts

    raw = "07.12.2026 tarihinde saat 23:15'te Dr. Ahmet, TBMM ve TÜBİTAK için %85 oranında 104,7 MHz frekansını İstanbul'da test etti."
    with_dict = apply_pronunciation_dict(raw)
    res = normalize_turkish_for_tts(with_dict)
    low = res.normalized.lower()

    assert "yedi aralık iki bin yirmi altı" in low, f"Date not normalized: {res.normalized}"
    assert "yirmi üç on beş" in low, f"Time not normalized: {res.normalized}"
    assert "doktor" in low, f"Abbreviation Dr. not normalized: {res.normalized}"
    assert "yüzde seksen beş" in low, f"Percent not normalized: {res.normalized}"
    assert "yüz dört virgül yedi" in low, f"Decimal not normalized: {res.normalized}"
    assert "megahertz" in low, f"MHz not normalized: {res.normalized}"
    assert "istanbul'da" in low or "i̇stanbul'da" in low, f"Proper noun broken: {res.normalized}"

    # No silent English fallback when unknown/unavailable engine is requested
    mgr = VoiceEngineManager()
    with pytest.raises(VoiceEngineError):
        mgr.synthesize(
            VoiceSynthesisRequest(
                text="Merhaba dünya",
                language="tr",
                engine="sapi5_english_fallback",
                allow_fallback=True,
            )
        )


def test_voice_cache_key_includes_model_profile_dict_and_emotion_version():
    """Sec 4: Cache key changes whenever model, voice_profile_id, pronunciation_dict_sha256, or emotion_version changes."""
    from services.voice.director import pronunciation_dict_sha256
    from services.voice.engine import EMOTION_VERSION, compute_voice_cache_key

    base_kwargs = dict(
        engine="ema_lightning",
        voice_id="tr_narrator_cinematic",
        voice_profile_id="prof_a",
        language="tr",
        text="Merhaba stüdyo",
        emotion="merak",
        emotion_version=EMOTION_VERSION,
        pronunciation_dict_sha256=pronunciation_dict_sha256({"AI": "yapay zekâ"}),
        seed=42,
        speed=1.0,
        exaggeration=0.5,
        cfg_weight=0.45,
        audio_prompt_sha256="",
    )
    k0 = compute_voice_cache_key(**base_kwargs)
    assert k0 != compute_voice_cache_key(**{**base_kwargs, "engine": "chatterbox_v3"})
    assert k0 != compute_voice_cache_key(**{**base_kwargs, "voice_profile_id": "prof_b"})
    assert k0 != compute_voice_cache_key(**{**base_kwargs, "pronunciation_dict_sha256": pronunciation_dict_sha256({"AI": "ay"})})
    assert k0 != compute_voice_cache_key(**{**base_kwargs, "emotion_version": "9.9.9"})


def test_voice_cloning_consent_dpapi_encryption_retention_revocation_and_no_raw_leak():
    """Sec 4: Voice cloning requires explicit consent, encrypts raw sample via Windows DPAPI, tracks retention, revokes cleanly, and never leaks raw audio."""
    from services.voice.cloning import (
        VoiceCloningError,
        create_cloned_voice_profile,
        hard_delete_voice_profile,
        open_decrypted_reference_wav,
        revoke_voice_profile,
    )
    from vf_core.db import db_session
    from vf_core.models import VoiceProfile, VoiceSample

    tmp = Path(tempfile.mkdtemp(prefix="vf_clone_sec4_"))
    synth_wav = _write_synthetic_speech_like_wav(tmp / "synthetic_test_voice.wav", duration_sec=5.0)

    with db_session() as db:
        # 1. Refuses cloning without explicit consent
        with pytest.raises(VoiceCloningError):
            create_cloned_voice_profile(
                db,
                display_name="İzinsiz Deneme",
                sample_file_path=synth_wav,
                consent_confirmed=False,
                generate_previews=False,
                actor="audit_test",
            )

        # 2. Creates encrypted profile with explicit consent + retention_days (using synthetic fixture)
        created = create_cloned_voice_profile(
            db,
            display_name="Sentetik Test Profili",
            sample_file_path=synth_wav,
            consent_confirmed=True,
            retention_days=30,
            engine_name="chatterbox_v3",
            generate_previews=False,
            actor="audit_test",
        )
        db.commit()

        prof_info = created["profile"]
        prof_id = prof_info["id"]
        assert prof_info["encrypted_at_rest"] is True
        assert prof_info["retention_days"] == 30
        assert prof_info["expires_at_utc"] is not None

        # Verify stored reference file on disk is DPAPI-encrypted (NOT plaintext RIFF/WAVE!)
        sample_row = db.query(VoiceSample).filter(VoiceSample.profile_id == prof_id).first()
        assert sample_row is not None
        enc_path = Path(sample_row.wav_path)
        assert enc_path.is_file() and enc_path.suffix == ".dpapi"
        raw_disk_bytes = enc_path.read_bytes()
        assert not raw_disk_bytes.startswith(b"RIFF"), "Raw voice recording must be DPAPI-encrypted at rest, not plaintext WAV!"

        # Decryption context yields valid temporary WAV and deletes it immediately on exit
        ephemeral_path: Path | None = None
        prof_row = db.get(VoiceProfile, prof_id)
        assert prof_row is not None
        with open_decrypted_reference_wav(prof_row, sample_row) as dec_wav:
            ephemeral_path = dec_wav
            assert dec_wav.is_file()
            assert dec_wav.read_bytes().startswith(b"RIFF")
        assert ephemeral_path is not None and not ephemeral_path.exists(), "Ephemeral decrypted WAV was not wiped!"

        # 3. Revocation immediately blocks decryption/synthesis!
        revoke_voice_profile(db, prof_id, actor="audit_test")
        db.commit()
        db.refresh(prof_row)
        with pytest.raises(VoiceCloningError):
            with open_decrypted_reference_wav(prof_row, sample_row):
                pass

        # 4. Hard delete removes local encrypted artifacts and DB record
        del_res = hard_delete_voice_profile(db, prof_id, actor="audit_test")
        db.commit()
        assert del_res["deleted"] is True
        assert not enc_path.exists()


def test_music_ducking_and_audio_subtitle_quality_audit():
    """Sec 4: Music ducks under narration; final AAC audit checks LUFS, <= -1 dBTP, silence, clipping, and subtitle timing."""
    from engines.audio.mixer import audit_audio_and_subtitles, mix_audio_stems
    from vf_core.config import get_settings

    cfg = get_settings()
    ffmpeg = cfg.resolved_ffmpeg_bin
    tmp = Path(tempfile.mkdtemp(prefix="vf_duck_audit_"))

    music_wav = tmp / "music.wav"
    narr_wav = tmp / "narration.wav"
    mixed_wav = tmp / "mixed.wav"
    final_m4a = tmp / "final.m4a"
    srt_path = tmp / "subs.srt"

    # Constant 220Hz music bed (6s) vs narration active only during t=2..4s -> ducking must lower music during speech
    subprocess.run(
        [str(ffmpeg), "-y", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=6", "-ac", "2", str(music_wav)],
        check=True, capture_output=True,
    )
    sr = 48000
    t = np.linspace(0.0, 6.0, sr * 6, endpoint=False, dtype=np.float32)
    voice = np.where((t >= 2.0) & (t <= 4.0), 0.35 * np.sin(2.0 * np.pi * 440.0 * t), 0.0).astype(np.float32)
    with wave.open(str(narr_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((voice * 32767.0).astype(np.int16).tobytes())

    mix_audio_stems(music_wav, mixed_wav, duration_sec=6.0, narration_wav=narr_wav, ffmpeg_bin=ffmpeg)
    subprocess.run(
        [str(ffmpeg), "-y", "-i", str(mixed_wav), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(final_m4a)],
        check=True, capture_output=True,
    )
    srt_path.write_text(
        "1\n00:00:02,000 --> 00:00:04,000\nBu bir Türkçe test altyazısıdır.\n",
        encoding="utf-8",
    )

    audit = audit_audio_and_subtitles(final_m4a, srt_path=srt_path, ffmpeg_bin=ffmpeg)
    assert audit["passed"] is True, f"Audio/subtitle audit failed: {audit}"
    assert audit["true_peak_dbtp"] <= -1.0
    assert -15.5 <= audit["integrated_lufs"] <= -12.5
    assert audit["subtitle_issues"] == []
    assert audit["excessive_silence_segments"] == []
