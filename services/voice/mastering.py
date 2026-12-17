"""Broadcast-Grade Audio Mastering, Mic Reference Cleaning, Sidechain Ducking & Audio QC Repair.

Provides:
- `apply_broadcast_voice_chain()`: FFmpeg studio broadcast polish for TTS narration
  (80 Hz highpass, subtle vocal warmth/presence EQ, soft documentary compression, gentle de-ess,
  and strict ITU-R BS.1770 loudness normalization to -14 LUFS / -1.5 dBTP true-peak safety).
- `clean_microphone_reference()`: Cleans user microphone samples (LEWITT / condenser / USB)
  for zero-shot & ultimate voice cloning using FFmpeg `highpass` + `afftdn` noise reduction.
- `mix_narration_with_sidechain_music()`: Smooth dynamic sidechain ducking of background music
  under Turkish narration with configurable ducking depth, attack/release, and strict -14 LUFS / -1.5 dBTP output.
- `measure_audio_loudness()`: Measures integrated LUFS, LRA, and true-peak dBTP via FFmpeg `ebur128`.
- `repair_video_audio_limiter()`: One-click true-peak (-1.5 dBTP) & loudness (-14 LUFS) audio repair
  for rendered MP4 bundles without re-encoding video frames (`-c:v copy`).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from vf_core.config import Settings, get_settings


def _ffmpeg(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    return str(cfg.resolved_ffmpeg_bin)


def measure_audio_loudness(media_path: Path, *, settings: Settings | None = None) -> dict[str, Any]:
    """Measure integrated LUFS, loudness range (LRA), and true peak (dBTP) using FFmpeg ebur128."""
    media_path = Path(media_path).resolve()
    if not media_path.is_file():
        return {"ok": False, "error": "Dosya bulunamadı"}

    cmd = [
        _ffmpeg(settings),
        "-hide_banner",
        "-nostats",
        "-i",
        str(media_path),
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "NUL" if os.name == "nt" else "/dev/null",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    stderr = proc.stderr or ""

    i_matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", stderr)
    lra_matches = re.findall(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU", stderr)
    tp_matches = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", stderr)

    lufs = float(i_matches[-1]) if i_matches else None
    lra = float(lra_matches[-1]) if lra_matches else None
    true_peak = float(tp_matches[-1]) if tp_matches else None
    return {
        "ok": lufs is not None,
        "integrated_lufs": lufs,
        "lra_lu": lra,
        "true_peak_dbtp": true_peak,
        "needs_limiter_repair": (true_peak is not None and true_peak > -1.35)
        or (lufs is not None and (lufs < -18.5 or lufs > -11.5)),
    }


def apply_broadcast_voice_chain(
    input_wav: Path,
    output_wav: Path,
    *,
    preset: str = "broadcast_doc",
    sample_rate: int = 48000,
    target_lufs: float = -14.0,
    true_peak_dbtp: float = -1.5,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Apply clean studio broadcast voice mastering to a synthesized WAV file."""
    input_wav = Path(input_wav).resolve()
    output_wav = Path(output_wav).resolve()
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".master_tmp.wav")

    # Gentle broadcast chain: clean sub-bass rumble, subtle warmth/presence, smooth leveling, true-peak safe loudnorm
    if preset == "raw":
        af = f"alimiter=limit={round(10 ** (true_peak_dbtp / 20.0), 4)}:attack=3:release=40"
    elif preset == "intimate_story":
        af = (
            "highpass=f=75:poles=2,"
            "equalizer=f=180:t=q:w=1.2:g=1.4,"
            "equalizer=f=3200:t=q:w=1.4:g=1.2,"
            "equalizer=f=7200:t=q:w=2.0:g=-1.5,"
            "acompressor=threshold=-20dB:ratio=2.4:attack=8:release=110:makeup=2,"
            f"loudnorm=I={target_lufs}:TP={true_peak_dbtp}:LRA=10:linear=true"
        )
    else:  # broadcast_doc (default YouTube Shorts / Reels narrator studio chain)
        af = (
            "highpass=f=80:poles=2,"
            "equalizer=f=160:t=q:w=1.2:g=1.2,"
            "equalizer=f=3400:t=q:w=1.3:g=1.6,"
            "equalizer=f=7500:t=q:w=2.2:g=-1.8,"
            "acompressor=threshold=-16dB:ratio=2.2:attack=8:release=110:makeup=1.5,"
            f"loudnorm=I={target_lufs}:TP={true_peak_dbtp}:LRA=9:linear=true"
        )

    cmd = [
        _ffmpeg(settings),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_wav),
        "-af",
        af,
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(tmp_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0 or not tmp_wav.is_file():
        tmp_wav.unlink(missing_ok=True)
        return {"applied": False, "error": (proc.stderr or "")[-300:]}

    os.replace(tmp_wav, output_wav)
    return {
        "applied": True,
        "preset": preset,
        "target_lufs": target_lufs,
        "true_peak_dbtp": true_peak_dbtp,
        "sample_rate": sample_rate,
    }


def clean_microphone_reference(
    input_wav: Path,
    output_wav: Path,
    *,
    denoise: bool = True,
    sample_rate: int = 24000,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Clean studio/USB mic voice reference clip (remove rumble + subtle stationary room noise, preserve natural timbre)."""
    input_wav = Path(input_wav).resolve()
    output_wav = Path(output_wav).resolve()
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".clean_tmp.wav")

    filters = ["highpass=f=75:poles=2"]
    if denoise:
        # Gentle FFT stationary noise reduction (nf=-28 keeps natural studio air and avoids underwater artifacts)
        filters.append("afftdn=nr=10:nf=-28:tn=1")
    filters.append("alimiter=limit=0.94:attack=3:release=40")

    cmd = [
        _ffmpeg(settings),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_wav),
        "-af",
        ",".join(filters),
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(tmp_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0 or not tmp_wav.is_file():
        tmp_wav.unlink(missing_ok=True)
        return {"cleaned": False, "error": (proc.stderr or "")[-250:]}

    os.replace(tmp_wav, output_wav)
    return {"cleaned": True, "denoise": denoise, "sample_rate": sample_rate}


def mix_narration_with_sidechain_music(
    narration_wav: Path,
    music_path: Path,
    output_wav: Path,
    *,
    music_base_db: float = -18.0,
    duck_ratio: float = 6.0,
    duck_threshold: float = 0.035,
    attack_ms: float = 25.0,
    release_ms: float = 420.0,
    sample_rate: int = 48000,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Mix voice narration + background music using true FFmpeg sidechain compression so music ducks smoothly during speech."""
    narration_wav = Path(narration_wav).resolve()
    music_path = Path(music_path).resolve()
    output_wav = Path(output_wav).resolve()
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = output_wav.with_suffix(".mix_tmp.wav")

    filter_complex = (
        f"[0:a]aformat=sample_rates={sample_rate}:channel_layouts=stereo,asplit=2[voice_main][voice_sc];"
        f"[1:a]aformat=sample_rates={sample_rate}:channel_layouts=stereo,volume={music_base_db}dB[music_lvl];"
        f"[music_lvl][voice_sc]sidechaincompress="
        f"threshold={duck_threshold}:ratio={duck_ratio}:attack={attack_ms}:release={release_ms}:knee=2.8[music_ducked];"
        f"[voice_main][music_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
        f"loudnorm=I=-14.0:TP=-1.5:LRA=9:linear=true[out]"
    )
    cmd = [
        _ffmpeg(settings),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(narration_wav),
        "-stream_loop",
        "-1",
        "-i",
        str(music_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "[out]",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(tmp_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0 or not tmp_wav.is_file():
        tmp_wav.unlink(missing_ok=True)
        return {"ok": False, "error": (proc.stderr or "")[-300:]}

    os.replace(tmp_wav, output_wav)
    return {"ok": True, "output_wav": str(output_wav), "music_base_db": music_base_db, "duck_ratio": duck_ratio}


def repair_video_audio_limiter(
    video_path: Path,
    *,
    target_lufs: float = -14.0,
    true_peak_dbtp: float = -1.5,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Repair MP4 audio true-peak/loudness in-place (`-c:v copy` — lossless video, instant broadcast audio fix)."""
    video_path = Path(video_path).resolve()
    if not video_path.is_file():
        return {"ok": False, "error": "Video dosyası bulunamadı"}

    before = measure_audio_loudness(video_path, settings=settings)
    tmp_mp4 = video_path.with_suffix(".audiofix_tmp.mp4")

    af = (
        f"loudnorm=I={target_lufs}:TP={true_peak_dbtp}:LRA=9:linear=true,"
        f"alimiter=limit={round(10 ** (true_peak_dbtp / 20.0), 4)}:attack=3:release=40"
    )
    cmd = [
        _ffmpeg(settings),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-c:v",
        "copy",
        "-af",
        af,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0 or not tmp_mp4.is_file():
        tmp_mp4.unlink(missing_ok=True)
        return {"ok": False, "error": (proc.stderr or "")[-300:], "before": before}

    os.replace(tmp_mp4, video_path)
    after = measure_audio_loudness(video_path, settings=settings)
    return {"ok": True, "video_path": str(video_path), "before": before, "after": after}
