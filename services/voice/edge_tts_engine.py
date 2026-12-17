"""Microsoft Edge Neural Turkish TTS Engine (`tr-TR-AhmetNeural` & `tr-TR-EmelNeural`).

Zero-VRAM, <1s clean studio Turkish narration with:
- Real Turkish neural voices (`tr-TR-AhmetNeural` male, `tr-TR-EmelNeural` female)
- Authentic emotion-mapped rate & pitch adjustments
- Exact word-level timestamps (`WordBoundary`) for viral word-by-word captions
- Direct FFmpeg transcode to 48 kHz mono PCM_16 WAV + optional broadcast mastering chain
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from vf_core.config import Settings, get_settings

EDGE_TR_VOICES: dict[str, dict[str, str]] = {
    "tr_edge_ahmet": {
        "short_name": "tr-TR-AhmetNeural",
        "label": "Ahmet Neural (Edge-TTS · Erkek Belgesel Anlatıcı · 0 VRAM)",
        "gender": "male",
    },
    "tr_edge_emel": {
        "short_name": "tr-TR-EmelNeural",
        "label": "Emel Neural (Edge-TTS · Kadın Stüdyo Anlatıcı · 0 VRAM)",
        "gender": "female",
    },
}

# Subtle, natural prosody offsets per Creator Studio emotion preset (never distorted!)
_EMOTION_PROSODY: dict[str, tuple[int, int]] = {
    # (rate_pct_delta, pitch_hz_delta)
    "dogal_anlatici": (0, 0),
    "merak": (4, 2),
    "gizem": (-6, -4),
    "sicaklik": (-2, 1),
    "gerilim": (7, -2),
    "korku_fisilti": (-10, -5),
    "heyecan": (10, 4),
    "saskinlik": (5, 5),
    "uzgunluk": (-10, -3),
    "mizah": (6, 3),
    "sakin_aciklama": (-3, -1),
    "kararli": (2, -2),
    "enerjik_belgesel": (9, 2),
    "calm_mystery": (-5, -3),
    "curiosity": (4, 2),
    "rising_tension": (7, -2),
    "shock": (6, 4),
}


def is_edge_tts_installed() -> bool:
    try:
        import edge_tts  # noqa: F401
        return True
    except Exception:
        return False


def _run_coro_sync(coro: Any) -> Any:
    """Safely execute an async coroutine whether or not an event loop is already active in this thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    holder: dict[str, Any] = {}
    err_holder: list[BaseException] = []

    def _runner() -> None:
        try:
            holder["result"] = asyncio.run(coro)
        except BaseException as exc:  # pragma: no cover
            err_holder.append(exc)

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout=60.0)
    if err_holder:
        raise err_holder[0]
    if "result" not in holder:
        raise TimeoutError("Edge-TTS sentezi 60 saniyede tamamlanamadı.")
    return holder["result"]


async def _synth_edge_async(
    text: str,
    voice_short_name: str,
    mp3_path: Path,
    *,
    rate: str,
    pitch: str,
) -> list[dict[str, Any]]:
    import edge_tts

    comm = edge_tts.Communicate(text=text, voice=voice_short_name, rate=rate, pitch=pitch, boundary="WordBoundary")
    timings: list[dict[str, Any]] = []
    with open(mp3_path, "wb") as fh:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                fh.write(chunk["data"])
            elif ctype == "WordBoundary":
                offset_sec = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_sec = float(chunk.get("duration", 0)) / 10_000_000.0
                word_txt = str(chunk.get("text") or "").strip()
                if word_txt:
                    timings.append(
                        {
                            "start": round(offset_sec, 3),
                            "end": round(offset_sec + dur_sec, 3),
                            "text": word_txt,
                        }
                    )
    return timings


def synthesize_edge_tts(
    *,
    text: str,
    out_wav: Path,
    voice_id: str = "tr_edge_ahmet",
    emotion: str = "dogal_anlatici",
    speed: float = 1.0,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Synthesize clean Turkish neural audio via Microsoft Edge-TTS and decode to 48kHz mono PCM_16 WAV."""
    cfg = settings or get_settings()
    out_wav = Path(out_wav).resolve()
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    # Resolve voice short name (accepts voice_id or direct short name)
    if voice_id in EDGE_TR_VOICES:
        short_name = EDGE_TR_VOICES[voice_id]["short_name"]
    elif voice_id in ("tr-TR-AhmetNeural", "tr-TR-EmelNeural"):
        short_name = voice_id
    elif "emel" in (voice_id or "").lower() or "kadin" in (voice_id or "").lower() or "leyla" in (voice_id or "").lower():
        short_name = "tr-TR-EmelNeural"
    else:
        short_name = "tr-TR-AhmetNeural"

    emo_rate, emo_pitch = _EMOTION_PROSODY.get(emotion, (0, 0))
    speed_delta = int(round((max(0.75, min(1.35, float(speed))) - 1.0) * 100))
    total_rate = max(-35, min(40, emo_rate + speed_delta))
    rate_str = f"{total_rate:+d}%"
    pitch_str = f"{emo_pitch:+d}Hz"

    t0 = time.perf_counter()
    with tempfile.NamedTemporaryFile(dir=out_wav.parent, suffix=".edge.mp3", delete=False) as tf:
        tmp_mp3 = Path(tf.name)
    tmp_wav = out_wav.with_suffix(".edge_tmp.wav")

    try:
        word_timings = _run_coro_sync(
            _synth_edge_async(text, short_name, tmp_mp3, rate=rate_str, pitch=pitch_str)
        )
        if not tmp_mp3.is_file() or tmp_mp3.stat().st_size < 256:
            raise RuntimeError("Edge-TTS boş ses çıktısı döndürdü (internet bağlantısını kontrol edin).")

        cmd = [
            str(cfg.resolved_ffmpeg_bin),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(tmp_mp3),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(tmp_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        if proc.returncode != 0 or not tmp_wav.is_file():
            raise RuntimeError(f"Edge-TTS WAV dönüştürme hatası: {(proc.stderr or '')[-250:]}")

        os.replace(tmp_wav, out_wav)
        arr, sr = sf.read(str(out_wav), dtype="float32")
        dur_sec = round(len(arr) / float(sr), 3) if len(arr) else 0.0
        peak_amp = round(float(np.max(np.abs(arr))) if len(arr) else 0.0, 4)
        synth_sec = round(time.perf_counter() - t0, 3)

        return {
            "ok": True,
            "wav_path": str(out_wav),
            "duration_sec": dur_sec,
            "sample_rate": int(sr),
            "load_sec": 0.0,
            "synth_sec": synth_sec,
            "peak_amp": peak_amp,
            "clipped": peak_amp >= 0.995,
            "word_timings": word_timings,
            "applied_params": {
                "engine": "edge_tts",
                "device": "cloud_neural_0vram",
                "voice_short_name": short_name,
                "rate": rate_str,
                "pitch": pitch_str,
                "emotion": emotion,
            },
            "unsupported_params": ["audio_prompt_path"],
        }
    finally:
        tmp_mp3.unlink(missing_ok=True)
        tmp_wav.unlink(missing_ok=True)
