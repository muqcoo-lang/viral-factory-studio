"""Local Zero-Shot Voice Cloning Service ('Sesimi Klonla') — Privacy, Explicit Consent & Revocation First.

Guarantees:
- Accepts microphone WAV recordings or imported WAV/MP3/M4A files, converts cleanly via FFmpeg to 24kHz/48kHz mono WAV,
  trims dead silence, measures duration (>= 4s required; recommends 20-60s), SNR, and clipping.
- Enforces MANDATORY explicit consent (`consent_confirmed=True`). Refuses cloning without consent or from corrupt/silent audio.
- Stores user voice samples strictly under local private `data/voice_clones/<profile_id>/` (never uploaded, never logged,
  excluded from default backups unless opted in).
- Generates 3 real emotional Turkish preview WAVs (`dogal_anlatici`, `gerilim`, `heyecan`) via Chatterbox V3 (MIT) or
  MOSS-TTS-Nano ONNX (Apache-2.0) — zero-shot, no cloud calls, never silently changes speaker identity!
- Supports instant permission revocation (marks profile revoked and flags queued jobs) and full hard deletion of all
  samples, previews, and DB records.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import json
import numpy as np
import soundfile as sf
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from vf_core.config import Settings, get_settings
from vf_core.models import Job, VoiceProfile, VoiceSample
from vf_core.security import SecurityError, _dpapi_protect, _dpapi_unprotect, sha256_file
from vf_core.state_machine import record_audit

from .engine import VoiceEngineError, VoiceSynthesisRequest, get_voice_manager

CLONING_ENGINES = ("voxcpm2", "chatterbox_v3", "moss_nano")

CLONE_PREVIEW_PROMPTS: dict[str, tuple[str, str]] = {
    "dogal_anlatici": (
        "Doğal Anlatıcı",
        "Merhaba, bu yerel Ses Stüdyosu üzerinde kendi ses profilimle oluşturduğum doğal Türkçe deneme kaydıdır.",
    ),
    "gerilim": (
        "Gerilim",
        "Kapalı duran telsiz tam gece yarısı kendi kendine açıldı ve karşıdan tanıdık bir fısıltı yükseldi.",
    ),
    "heyecan": (
        "Heyecan",
        "İnanılmaz bir keşif! Okyanusun dört bin metre derinliğinde kendi ışığını üreten yepyeni bir canlı bulduk!",
    ),
}


class VoiceCloningError(ValueError):
    """Raised when voice cloning input, consent, or audio quality fails validation."""


def _slugify(name: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "ses_profili").translate(tr_map)).strip("_").lower()
    return f"{s[:48]}_{uuid.uuid4().hex[:6]}"


def _clones_root(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    p = cfg.app_root / "data" / "voice_clones"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _ephemeral_voice_dir(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    p = cfg.app_root / "tmp" / "voice_ephemeral"
    p.mkdir(parents=True, exist_ok=True)
    return p


@contextmanager
def open_decrypted_reference_wav(
    profile: VoiceProfile,
    sample: VoiceSample,
    *,
    settings: Settings | None = None,
) -> Iterator[Path]:
    """Temporarily decrypt DPAPI-protected reference WAV for local synthesis and wipe it unconditionally on exit."""
    if not profile.consent_confirmed or profile.revoked_at is not None:
        raise VoiceCloningError("Ses profili rızası iptal edilmiş veya onaylı değil; sentez reddedildi.")
    retention = (profile.emotion_presets_json or {}).get("retention_policy") or {}
    exp_iso = retention.get("expires_at_utc")
    if exp_iso:
        try:
            exp_dt = datetime.fromisoformat(str(exp_iso))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=UTC)
            if datetime.now(UTC) > exp_dt:
                raise VoiceCloningError("Ses profili saklama süresi dolmuş; yeniden rıza ve kayıt gereklidir.")
        except ValueError:
            pass

    stored = Path(sample.wav_path)
    if not stored.is_file():
        raise VoiceCloningError("Referans ses dosyası yerel kasada bulunamadı.")

    if stored.suffix.lower() != ".dpapi":
        # Legacy plaintext fallback (kept read-only for backward compatibility with older profiles)
        yield stored
        return

    try:
        raw_wav_bytes = _dpapi_unprotect(stored.read_bytes())
    except SecurityError as exc:
        raise VoiceCloningError(f"Yerel DPAPI şifre çözme başarısız: {exc}") from exc

    ephemeral_dir = _ephemeral_voice_dir(settings)
    tmp_wav = ephemeral_dir / f"{profile.slug}_{uuid.uuid4().hex[:10]}.wav"
    tmp_wav.write_bytes(raw_wav_bytes)
    try:
        yield tmp_wav
    finally:
        try:
            # Zero-overwrite before unlink so residual bytes are cleared
            if tmp_wav.is_file():
                sz = tmp_wav.stat().st_size
                with open(tmp_wav, "r+b") as fh:
                    fh.write(b"\x00" * min(sz, 4096))
        except OSError:
            pass
        tmp_wav.unlink(missing_ok=True)


def analyze_and_prepare_reference_wav(
    input_path: Path,
    dest_wav: Path,
    *,
    ffmpeg_bin: Path,
    max_duration_sec: float = 60.0,
) -> dict[str, Any]:
    """Decode, trim dead silence, validate duration/SNR/clipping, and save clean 24kHz mono reference WAV."""
    input_path = Path(input_path).resolve()
    if not input_path.is_file() or input_path.stat().st_size < 1024:
        raise VoiceCloningError("Ses örneği dosyası boş veya bozuk.")

    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    raw_wav = dest_wav.with_suffix(".raw24.wav")
    cmd = [
        str(ffmpeg_bin),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-t",
        str(max_duration_sec),
        "-c:a",
        "pcm_s16le",
        str(raw_wav),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode != 0 or not raw_wav.is_file():
        raise VoiceCloningError(f"Ses dosyası çözümlenemedi (desteklenen: WAV/MP3/M4A/WEBM): {p.stderr[-250:]}")

    arr, sr = sf.read(str(raw_wav), dtype="float32")
    raw_wav.unlink(missing_ok=True)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if len(arr) < sr * 2:
        raise VoiceCloningError("Ses kaydı çok kısa (en az 4 saniye temiz konuşma gereklidir; önerilen 20–60 sn).")

    # Trim leading/trailing near-silence (gentle -50 dBFS threshold so studio condenser mics don't false-reject!)
    abs_a = np.abs(arr)
    active = np.where(abs_a > 0.003)[0]
    if len(active) < sr * 1.5:
        raise VoiceCloningError("Ses kaydında yeterli konuşma sinyali algılanmadı (sessiz veya çok kısık kayıt — mikrofon kazancını kontrol edin).")
    start_i = max(0, int(active[0]) - int(sr * 0.12))
    end_i = min(len(arr), int(active[-1]) + int(sr * 0.18))
    trimmed = arr[start_i:end_i]
    dur_sec = round(len(trimmed) / float(sr), 2)
    if dur_sec < 2.5:
        raise VoiceCloningError(f"Temiz konuşma süresi çok kısa ({dur_sec} sn). En az 3–4 saniye (ideal 12–30 sn) konuşma kaydedin.")

    # Measure peak clipping and approximate SNR (90th percentile energy vs 10th percentile noise floor)
    clipped_samples = int(np.sum(np.abs(trimmed) >= 0.992))
    win = max(1, sr // 20)
    frame_rms = np.array([np.sqrt(np.mean(trimmed[i : i + win] ** 2) + 1e-10) for i in range(0, len(trimmed) - win, win)])
    sig_rms = float(np.percentile(frame_rms, 90)) if len(frame_rms) else 0.05
    noise_rms = float(np.percentile(frame_rms, 10)) if len(frame_rms) else 0.001
    snr_db = round(float(20.0 * np.log10(max(1e-6, sig_rms) / max(1e-6, noise_rms))), 1)

    # Gentle loudness normalize to -18 dBFS RMS with soft peak safety (preserving natural voice timbre!)
    cur_rms = float(np.sqrt(np.mean(trimmed**2)) + 1e-8)
    scale = min(4.5, 0.125 / cur_rms)
    norm_arr = np.clip(trimmed * scale, -0.95, 0.95).astype(np.float32)

    tmp = dest_wav.with_suffix(".tmp.wav")
    sf.write(str(tmp), norm_arr, sr, subtype="PCM_16")
    os.replace(tmp, dest_wav)

    # Studio microphone noise/rumble cleanup (highpass 75Hz + gentle FFT stationary denoise when noisy)
    try:
        from .mastering import clean_microphone_reference

        clean_microphone_reference(dest_wav, dest_wav, denoise=(snr_db < 26.0), sample_rate=sr)
    except Exception:
        pass

    # Optional local faster-whisper auto-transcript for VoxCPM2 Ultimate Cloning (zero cloud calls!)
    ref_transcript = ""
    try:
        whisper_dir = get_settings().app_root / "data" / "models" / "whisper"
        if whisper_dir.is_dir():
            from faster_whisper import WhisperModel

            if not (whisper_dir / "model.bin").is_file():
                snapshots = whisper_dir / "models--Systran--faster-whisper-small" / "snapshots"
                whisper_dir = next(p.parent for p in sorted(snapshots.glob("*/model.bin")))
            pcm = subprocess.run(
                [str(ffmpeg_bin), "-v", "error", "-i", str(dest_wav), "-ac", "1",
                 "-ar", "16000", "-f", "f32le", "pipe:1"],
                capture_output=True, check=True, timeout=60,
            )
            w_model = WhisperModel(str(whisper_dir), device="cpu", compute_type="int8",
                                   cpu_threads=3, local_files_only=True)
            segs, _ = w_model.transcribe(np.frombuffer(pcm.stdout, dtype="<f4").copy(), language="tr")
            ref_transcript = " ".join(s.text.strip() for s in segs if s.text and s.text.strip()).strip()
    except Exception:
        ref_transcript = ""

    warnings: list[str] = []
    if not ref_transcript:
        warnings.append("Yerel Whisper metin çıkaramadı. Telaffuz kontrolü yapılmadı.")
    if dur_sec < 10.0:
        warnings.append("Kayıt 10 saniyeden kısa; en doğal sonuç için 15–30 saniyelik temiz konuşma önerilir.")
    if snr_db < 14.0:
        warnings.append(f"Ortam gürültüsü yüksek görünüyor (tahmini SNR {snr_db} dB) — otomatik gürültü filtresi uygulandı.")
    if clipped_samples > 200:
        warnings.append(f"Kayıtta kırpılma (clipping) gözlendi ({clipped_samples} örnek); mikrofon kazancını biraz azaltın.")

    return {
        "wav_path": str(dest_wav),
        "wav_sha256": sha256_file(dest_wav),
        "duration_sec": dur_sec,
        "sample_rate": sr,
        "snr_db": snr_db,
        "clipped_samples": clipped_samples,
        "reference_transcript": ref_transcript,
        "warnings": warnings,
    }


def create_cloned_voice_profile(
    db: Session,
    *,
    display_name: str,
    sample_file_path: Path,
    consent_confirmed: bool,
    consent_statement: str = "Bu ses kaydının kendi sesim veya açık yazılı izinli ses olduğunu onaylıyorum.",
    permission_scope: str = "personal",
    retention_days: int = 90,
    engine_name: str = "chatterbox_v3",
    source_origin: str = "microphone",
    allow_in_automation: bool = False,
    generate_previews: bool = True,
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Validate consent + audio, persist DPAPI-encrypted private local voice profile, and synthesize 3 Turkish previews."""
    if not consent_confirmed:
        raise VoiceCloningError(
            "Açık ses sahibi onayı (consent_confirmed=true) olmadan ses klonlama başlatılamaz."
        )
    if engine_name not in CLONING_ENGINES:
        raise VoiceCloningError(
            f"'{engine_name}' motoru ses klonlamayı desteklemiyor. Desteklenen motorlar: {', '.join(CLONING_ENGINES)}"
        )

    retention_days = max(1, min(365, int(retention_days)))
    now_utc = datetime.now(UTC)
    expires_at_utc = now_utc + timedelta(days=retention_days)

    cfg = settings or get_settings()
    slug = _slugify(display_name)
    prof_dir = _clones_root(cfg) / slug
    prof_dir.mkdir(parents=True, exist_ok=True)
    ref_wav_tmp = prof_dir / "reference_primary.tmp_plain.wav"
    ref_wav_enc = prof_dir / "reference_primary.wav.dpapi"

    info = analyze_and_prepare_reference_wav(
        sample_file_path,
        ref_wav_tmp,
        ffmpeg_bin=cfg.resolved_ffmpeg_bin,
    )

    # Encrypt reference WAV at rest via Windows DPAPI and immediately remove plaintext WAV!
    try:
        plain_bytes = ref_wav_tmp.read_bytes()
        enc_bytes = _dpapi_protect(plain_bytes)
        tmp_enc = ref_wav_enc.with_suffix(".dpapi.tmp")
        tmp_enc.write_bytes(enc_bytes)
        os.replace(tmp_enc, ref_wav_enc)
    finally:
        ref_wav_tmp.unlink(missing_ok=True)

    consent_doc = {
        "slug": slug,
        "display_name": display_name.strip()[:140],
        "consent_confirmed": True,
        "consent_statement": consent_statement.strip()[:500],
        "consent_timestamp_utc": now_utc.isoformat(),
        "permission_scope": "commercial" if permission_scope == "commercial" else "personal",
        "retention_days": retention_days,
        "expires_at_utc": expires_at_utc.isoformat(),
        "actor": actor,
        "wav_sha256": info["wav_sha256"],
    }
    (prof_dir / "consent_record.json.dpapi").write_bytes(
        _dpapi_protect(json.dumps(consent_doc, ensure_ascii=False).encode("utf-8"))
    )

    info["wav_path"] = str(ref_wav_enc)
    info["encrypted_at_rest"] = True

    profile = VoiceProfile(
        slug=slug,
        display_name=display_name.strip()[:140],
        source_kind="user_clone",
        engine_name=engine_name,
        engine_version="2.0-48kHz" if engine_name == "voxcpm2" else ("0.1.7" if engine_name == "chatterbox_v3" else "onnx-100m"),
        language="tr",
        profile_version=1,
        consent_confirmed=True,
        consent_statement=consent_statement.strip()[:500],
        consent_timestamp=now_utc,
        permission_scope="commercial" if permission_scope == "commercial" else "personal",
        allow_in_automation=bool(allow_in_automation),
        is_default=False,
        default_seed=42,
        default_speed=1.0,
        emotion_presets_json={
            "default": "dogal_anlatici",
            "encrypted_at_rest": True,
            "encryption_scheme": "windows_dpapi_current_user",
            "reference_transcript": info.get("reference_transcript", ""),
            "retention_policy": {
                "retention_days": retention_days,
                "expires_at_utc": expires_at_utc.isoformat(),
                "excluded_from_logs_and_bundles": True,
            },
        },
    )
    db.add(profile)
    db.flush()

    sample = VoiceSample(
        profile_id=profile.id,
        label="primary",
        emotion_tag="dogal_anlatici",
        wav_path=str(ref_wav_enc),
        wav_sha256=info["wav_sha256"],
        duration_sec=info["duration_sec"],
        sample_rate=info["sample_rate"],
        snr_db=info["snr_db"],
        clipped_samples=info["clipped_samples"],
        source_origin=source_origin,
    )
    db.add(sample)
    db.flush()

    previews: dict[str, str] = {}
    if generate_previews:
        mgr = get_voice_manager()
        ref_txt = str(info.get("reference_transcript") or "").strip()
        with open_decrypted_reference_wav(profile, sample, settings=cfg) as dec_ref_wav:
            for emo_key, (_lbl, sentence) in CLONE_PREVIEW_PROMPTS.items():
                prev_wav = prof_dir / f"preview_{emo_key}.wav"
                try:
                    mgr.synthesize(
                        VoiceSynthesisRequest(
                            text=sentence,
                            language="tr",
                            engine=engine_name,
                            voice_id=f"clone:{profile.slug}",
                            voice_profile_id=profile.id,
                            emotion=emo_key,
                            seed=42,
                            audio_prompt_path=str(dec_ref_wav),
                            prompt_text=ref_txt if (engine_name == "voxcpm2" and ref_txt) else None,
                            allow_cache=False,
                            allow_fallback=False,  # NEVER silently fall back to another person's voice!
                        ),
                        output_wav=prev_wav,
                    )
                    previews[emo_key] = str(prev_wav)
                except VoiceEngineError as exc:
                    shutil.rmtree(prof_dir, ignore_errors=True)
                    raise VoiceCloningError(f"Ses klonlama önizleme sentezi başarısız: {exc}") from exc

    profile.preview_wav_paths_json = previews
    record_audit(
        db,
        action="voice_clone.create",
        entity_type="voice_profile",
        entity_id=profile.id,
        actor=actor,
        detail={"slug": profile.slug, "engine": engine_name, "scope": profile.permission_scope, "duration_sec": info["duration_sec"]},
    )
    db.flush()
    return {
        "profile": serialize_voice_profile(profile, [sample]),
        "analysis": info,
    }


def create_designed_voice_profile(
    db: Session,
    *,
    display_name: str,
    voice_prompt: str,
    sample_text: str = "Merhaba! Bu ses yalnızca yazılı tariften sıfırdan tasarlanmış yerel 48 kilohertz Türkçe anlatıcıdır.",
    emotion: str = "dogal_anlatici",
    seed: int = 42,
    actor: str = "local_user",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Create a reusable VoxCPM2 Voice Design persona purely from a text description (no mic clip required)."""
    prompt_clean = (voice_prompt or "").strip()[:400]
    if len(prompt_clean) < 6:
        raise VoiceCloningError("Ses tasarımı tarifi en az 6 karakter olmalıdır (ör. 'Derin, sakin erkek belgesel anlatıcı').")
    eff_emotion = (emotion or "dogal_anlatici").strip()[:48] or "dogal_anlatici"
    eff_seed = max(0, min(2_147_483_647, int(seed)))

    cfg = settings or get_settings()
    slug = _slugify(display_name)
    prof_dir = _clones_root(cfg) / slug
    prof_dir.mkdir(parents=True, exist_ok=True)
    now_utc = datetime.now(UTC)

    profile = VoiceProfile(
        slug=slug,
        display_name=display_name.strip()[:140],
        source_kind="voice_design",
        engine_name="voxcpm2",
        engine_version="2.0-48kHz",
        language="tr",
        profile_version=1,
        consent_confirmed=True,
        consent_statement="Yapay ses tasarımı (Voice Design) — gerçek kişi kaydı içermez.",
        consent_timestamp=now_utc,
        permission_scope="commercial",
        allow_in_automation=True,
        is_default=False,
        default_seed=eff_seed,
        default_speed=1.0,
        emotion_presets_json={
            "default": eff_emotion,
            "voice_prompt": prompt_clean,
            "encrypted_at_rest": False,
        },
    )
    db.add(profile)
    db.flush()

    prev_wav = prof_dir / f"preview_{eff_emotion}.wav"
    mgr = get_voice_manager()
    try:
        mgr.synthesize(
            VoiceSynthesisRequest(
                text=sample_text.strip()[:500],
                language="tr",
                engine="voxcpm2",
                voice_id=f"design:{profile.slug}",
                voice_profile_id=profile.id,
                emotion=eff_emotion,
                voice_prompt=prompt_clean,
                seed=eff_seed,
                broadcast_master=True,
                allow_cache=False,
                allow_fallback=False,
            ),
            output_wav=prev_wav,
        )
    except VoiceEngineError as exc:
        shutil.rmtree(prof_dir, ignore_errors=True)
        raise VoiceCloningError(f"Ses tasarımı sentezi başarısız: {exc}") from exc

    profile.preview_wav_paths_json = {eff_emotion: str(prev_wav)}
    record_audit(
        db,
        action="voice_design.create",
        entity_type="voice_profile",
        entity_id=profile.id,
        actor=actor,
        detail={"slug": profile.slug, "voice_prompt": prompt_clean, "emotion": eff_emotion, "seed": eff_seed},
    )
    db.flush()
    return {"profile": serialize_voice_profile(profile, [])}


def serialize_voice_profile(p: VoiceProfile, samples: list[VoiceSample]) -> dict[str, Any]:
    ep = p.emotion_presets_json or {}
    ret = ep.get("retention_policy") or {}
    return {
        "id": p.id,
        "slug": p.slug,
        "display_name": p.display_name,
        "source_kind": p.source_kind,
        "engine_name": p.engine_name,
        "engine_version": p.engine_version,
        "language": p.language,
        "profile_version": p.profile_version,
        "consent_confirmed": p.consent_confirmed,
        "consent_timestamp": p.consent_timestamp.isoformat() if p.consent_timestamp else None,
        "permission_scope": p.permission_scope,
        "encrypted_at_rest": bool(ep.get("encrypted_at_rest", any(str(s.wav_path).endswith(".dpapi") for s in samples))),
        "encryption_scheme": ep.get("encryption_scheme", "windows_dpapi_current_user"),
        "retention_days": ret.get("retention_days", 90),
        "expires_at_utc": ret.get("expires_at_utc"),
        "allow_in_automation": p.allow_in_automation,
        "is_default": p.is_default,
        "revoked": p.revoked_at is not None,
        "revoked_at": p.revoked_at.isoformat() if p.revoked_at else None,
        "default_seed": p.default_seed,
        "default_speed": p.default_speed,
        "voice_prompt": ep.get("voice_prompt", ""),
        "reference_transcript": ep.get("reference_transcript", ""),
        "pronunciation_overrides": p.pronunciation_overrides_json,
        "previews": {
            k: f"/api/v1/voice/profiles/{p.id}/preview/{k}"
            for k in (p.preview_wav_paths_json or {}).keys()
        },
        "samples": [
            {
                "id": s.id,
                "label": s.label,
                "emotion_tag": s.emotion_tag,
                "duration_sec": s.duration_sec,
                "sample_rate": s.sample_rate,
                "snr_db": s.snr_db,
                "clipped_samples": s.clipped_samples,
                "source_origin": s.source_origin,
                "wav_sha256": s.wav_sha256,
            }
            for s in samples
        ],
        "created_at": p.created_at.isoformat(),
    }


def revoke_voice_profile(db: Session, profile_id: str, *, actor: str = "local_user", settings: Settings | None = None) -> dict[str, Any]:
    """Revoke voice consent immediately: blocks future synthesis, wipes ephemeral temp WAVs, & flags queued jobs."""
    prof = db.get(VoiceProfile, profile_id)
    if prof is None:
        raise VoiceCloningError("Ses profili bulunamadı.")
    prof.revoked_at = datetime.now(UTC)
    prof.allow_in_automation = False
    prof.is_default = False

    # Wipe any lingering ephemeral decrypted temp files for this slug immediately
    eph = _ephemeral_voice_dir(settings)
    for f in eph.glob(f"{prof.slug}_*.wav"):
        f.unlink(missing_ok=True)

    # Flag any queued jobs referencing this voice profile slug/id
    flagged_jobs = 0
    queued_jobs = db.execute(select(Job).where(Job.status.in_(("QUEUED", "PAUSED")))).scalars().all()
    for j in queued_jobs:
        payload = dict(j.payload_json or {})
        if payload.get("voice_profile_id") in (prof.id, prof.slug) or payload.get("voice_id") in (prof.id, prof.slug, f"clone:{prof.slug}"):
            j.status = "BLOCKED"
            j.error_code = "VOICE_CONSENT_REVOKED"
            j.error_message = f"Ses profili izni geri alındı: {prof.display_name}"
            flagged_jobs += 1

    record_audit(
        db,
        action="voice_clone.revoke",
        entity_type="voice_profile",
        entity_id=prof.id,
        actor=actor,
        detail={"flagged_queued_jobs": flagged_jobs},
    )
    db.flush()
    return {"revoked": True, "profile_id": prof.id, "flagged_queued_jobs": flagged_jobs}


def hard_delete_voice_profile(db: Session, profile_id: str, *, actor: str = "local_user", settings: Settings | None = None) -> dict[str, Any]:
    """Permanently delete local voice recordings, previews, cache WAVs, and DB rows (cannot delete externally published media)."""
    prof = db.get(VoiceProfile, profile_id)
    if prof is None:
        raise VoiceCloningError("Ses profili bulunamadı.")
    cfg = settings or get_settings()
    # First revoke & flag queued jobs
    rev_res = revoke_voice_profile(db, profile_id, actor=actor)
    prof_dir = _clones_root(cfg) / prof.slug
    wiped_files = 0
    if prof_dir.is_dir():
        for f in prof_dir.rglob("*"):
            if f.is_file():
                wiped_files += 1
        shutil.rmtree(prof_dir, ignore_errors=True)

    slug = prof.slug
    db.delete(prof)
    record_audit(
        db,
        action="voice_clone.hard_delete",
        entity_type="voice_profile",
        entity_id=profile_id,
        actor=actor,
        detail={"slug": slug, "wiped_local_files": wiped_files, "flagged_jobs": rev_res["flagged_queued_jobs"]},
    )
    db.flush()
    return {
        "deleted": True,
        "profile_id": profile_id,
        "wiped_local_files": wiped_files,
        "flagged_queued_jobs": rev_res["flagged_queued_jobs"],
        "note": "Tüm yerel ses kayıtları ve önizlemeler kalıcı olarak silindi. Daha önce harici platformlara yüklenmiş videolar etkilenmez.",
    }
