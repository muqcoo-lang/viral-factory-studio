"""FFmpeg Audio Stem Mixer with sidechain ducking, brickwall limiter, two-pass loudnorm, and real ebur128 verification.

Target broadcast/short-form loudness specification:
- Integrated Loudness (I): ``-14.0 LUFS``
- True Peak ceiling (TP):  ``-1.0 dBTP``
- Loudness Range (LRA):    ``11.0 LU``
- Output format:           48 kHz Stereo PCM-16 WAV (``mixed_audio.wav``), written atomically.

Never fabricates loudness numbers: runs an actual post-mix FFmpeg ``ebur128=peak=true`` analysis pass.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vf_core.config import get_settings
from vf_core.security import sha256_file


class AudioMixError(RuntimeError):
    """Raised when FFmpeg audio stem mixing or loudness verification fails."""


@dataclass
class LoudnessMetrics:
    integrated_lufs: float | None
    loudness_range_lu: float | None
    true_peak_dbfs: float | None
    sample_peak_dbfs: float | None
    threshold_lufs: float | None = None
    passed_ceiling: bool = True


@dataclass
class AudioMixResult:
    output_path: Path
    output_sha256: str
    duration_sec: float
    sample_rate: int
    has_narration: bool
    has_sfx: bool
    two_pass_applied: bool
    loudness: LoudnessMetrics
    loudnorm_measured: dict[str, Any]


_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def _resolve_ffmpeg(ffmpeg_bin: Path | None) -> Path:
    exe = Path(ffmpeg_bin) if ffmpeg_bin else get_settings().resolved_ffmpeg_bin
    if not exe.is_file():
        raise AudioMixError(f"FFmpeg binary not found at: {exe}")
    return exe


def _parse_float_match(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text, re.MULTILINE)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return round(val, 2) if not math.isnan(val) else None
    except ValueError:
        return None


def measure_ebur128_loudness(
    audio_path: Path,
    *,
    ffmpeg_bin: Path | None = None,
    timeout_sec: float = 60.0,
) -> LoudnessMetrics:
    """Measure real EBU R128 integrated LUFS, LRA, and True Peak via FFmpeg ebur128 filter."""
    exe = _resolve_ffmpeg(ffmpeg_bin)
    audio_path = Path(audio_path).resolve()
    if not audio_path.is_file():
        raise AudioMixError(f"Audio file not found for ebur128 measurement: {audio_path}")

    cmd = [
        str(exe),
        "-hide_banner",
        "-nostats",
        "-i",
        str(audio_path),
        "-af",
        "ebur128=peak=true:framelog=quiet",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        shell=False,
        check=False,
    )
    if proc.returncode != 0:
        raise AudioMixError(f"FFmpeg ebur128 analysis failed: {proc.stderr[-400:]}")

    stderr = proc.stderr
    # Extract summary section (after 'Summary:')
    summary = stderr.split("Summary:")[-1] if "Summary:" in stderr else stderr
    integrated = _parse_float_match(r"^\s*I:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS", summary)
    threshold = _parse_float_match(r"^\s*Threshold:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS", summary)
    lra = _parse_float_match(r"^\s*LRA:\s*([-+]?\d+(?:\.\d+)?)\s*LU", summary)
    true_peak = _parse_float_match(r"True peak:\s*\n\s*Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dBFS", summary)
    sample_peak = _parse_float_match(r"Sample peak:\s*\n\s*Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dBFS", summary)

    passed_ceiling = True
    if true_peak is not None and true_peak > -1.0:
        passed_ceiling = False
    if sample_peak is not None and sample_peak > -0.5:
        passed_ceiling = False

    return LoudnessMetrics(
        integrated_lufs=integrated,
        loudness_range_lu=lra,
        true_peak_dbfs=true_peak,
        sample_peak_dbfs=sample_peak,
        threshold_lufs=threshold,
        passed_ceiling=passed_ceiling,
    )


def _build_premix_filter(
    *,
    has_narration: bool,
    has_sfx: bool,
    duration_sec: float,
    music_gain_db: float,
    sfx_gain_db: float,
) -> tuple[str, str]:
    """Construct FFmpeg filter_complex graph producing ``[premix]`` stereo 48kHz bus."""
    dur = f"{max(1.0, float(duration_sec)):.3f}"
    parts: list[str] = []

    if has_narration:
        # Input 0: music, Input 1: narration, Input 2 (optional): sfx
        parts.append(
            f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur},atrim=0:{dur},volume={music_gain_db:.1f}dB[mus_base]"
        )
        parts.append(
            f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur},atrim=0:{dur},asplit=2[narr_mix][narr_sc]"
        )
        parts.append(
            "[mus_base][narr_sc]sidechaincompress=threshold=0.025:ratio=4.5:attack=35:release=320:makeup=1[mus_duck]"
        )
        mix_inputs = "[narr_mix][mus_duck]"
        n_mix = 2
        if has_sfx:
            parts.append(
                f"[2:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur},atrim=0:{dur},volume={sfx_gain_db:.1f}dB[sfx_in]"
            )
            mix_inputs += "[sfx_in]"
            n_mix = 3
        parts.append(f"{mix_inputs}amix=inputs={n_mix}:normalize=0:duration=first,alimiter=limit=0.84:level=disabled:attack=5:release=50[premix]")
    else:
        # Input 0: music, Input 1 (optional): sfx
        parts.append(
            f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur},atrim=0:{dur},volume={music_gain_db:.1f}dB[mus_in]"
        )
        if has_sfx:
            parts.append(
                f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur},atrim=0:{dur},volume={sfx_gain_db:.1f}dB[sfx_in]"
            )
            parts.append("[mus_in][sfx_in]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.84:level=disabled:attack=5:release=50[premix]")
        else:
            parts.append("[mus_in]alimiter=limit=0.84:level=disabled:attack=5:release=50[premix]")

    return ";".join(parts), "[premix]"


def mix_audio_stems(
    music_wav: Path,
    out_path: Path,
    *,
    duration_sec: float,
    narration_wav: Path | None = None,
    sfx_wav: Path | None = None,
    target_i_lufs: float = -14.0,
    target_tp_db: float = -1.8,
    target_lra_lu: float = 11.0,
    ffmpeg_bin: Path | None = None,
    timeout_sec: float = 120.0,
) -> AudioMixResult:
    """Mix music, optional narration (with sidechain ducking), and optional SFX into EBU R128 mastered WAV."""
    exe = _resolve_ffmpeg(ffmpeg_bin)
    music_wav = Path(music_wav).resolve()
    if not music_wav.is_file():
        raise AudioMixError(f"Music stem not found: {music_wav}")

    has_narration = narration_wav is not None and Path(narration_wav).is_file()
    has_sfx = sfx_wav is not None and Path(sfx_wav).is_file()

    out_path = Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(out_path.stem + ".tmp.wav")

    input_args: list[str] = ["-i", str(music_wav)]
    if has_narration and narration_wav is not None:
        input_args.extend(["-i", str(Path(narration_wav).resolve())])
    if has_sfx and sfx_wav is not None:
        input_args.extend(["-i", str(Path(sfx_wav).resolve())])

    music_gain = -7.5 if has_narration else -1.5
    sfx_gain = -4.5 if has_narration else -2.5
    premix_graph, premix_pad = _build_premix_filter(
        has_narration=has_narration,
        has_sfx=has_sfx,
        duration_sec=duration_sec,
        music_gain_db=music_gain,
        sfx_gain_db=sfx_gain,
    )

    # Pass 1: Measure exact loudness statistics for two-pass linear loudnorm
    pass1_filter = (
        f"{premix_graph};"
        f"{premix_pad}loudnorm=I={target_i_lufs}:TP={target_tp_db}:LRA={target_lra_lu}:print_format=json[out]"
    )
    cmd_p1 = [
        str(exe),
        "-hide_banner",
        "-y",
        *input_args,
        "-filter_complex",
        pass1_filter,
        "-map",
        "[out]",
        "-f",
        "null",
        "-",
    ]
    p1 = subprocess.run(
        cmd_p1,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        shell=False,
        check=False,
    )
    if p1.returncode != 0:
        raise AudioMixError(f"FFmpeg loudnorm pass-1 failed: {p1.stderr[-500:]}")

    measured: dict[str, Any] = {}
    two_pass_ok = False
    m_json = _LOUDNORM_JSON_RE.search(p1.stderr)
    if m_json:
        try:
            measured = json.loads(m_json.group(0))
            in_i = float(measured.get("input_i", "-99"))
            if -60.0 < in_i < 0.0:
                two_pass_ok = True
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            measured = {}
            two_pass_ok = False

    # Pass 2: Apply exact linear loudnorm (or dynamic fallback if near-silent) + final true-peak limiter
    if two_pass_ok:
        ln_clause = (
            f"loudnorm=I={target_i_lufs}:TP={target_tp_db}:LRA={target_lra_lu}"
            f":measured_I={measured['input_i']}"
            f":measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}"
            f":measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}"
            f":linear=true"
        )
    else:
        ln_clause = f"loudnorm=I={target_i_lufs}:TP={target_tp_db}:LRA={target_lra_lu}"

    # Hard brickwall limiter at 0.77 (-2.27 dBFS) preserves >= 1.0 dBTP headroom AFTER lossy AAC encoding!
    pass2_filter = f"{premix_graph};{premix_pad}{ln_clause},alimiter=limit=0.77:level=disabled:attack=3:release=40[out]"
    cmd_p2 = [
        str(exe),
        "-hide_banner",
        "-y",
        *input_args,
        "-filter_complex",
        pass2_filter,
        "-map",
        "[out]",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(tmp_out),
    ]
    p2 = subprocess.run(
        cmd_p2,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        shell=False,
        check=False,
    )
    if p2.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
        raise AudioMixError(f"FFmpeg audio mix pass-2 failed: {p2.stderr[-500:]}")

    os.replace(tmp_out, out_path)

    # Real post-mix EBU R128 verification pass
    loudness = measure_ebur128_loudness(out_path, ffmpeg_bin=exe, timeout_sec=timeout_sec)

    return AudioMixResult(
        output_path=out_path,
        output_sha256=sha256_file(out_path),
        duration_sec=round(float(duration_sec), 3),
        sample_rate=48_000,
        has_narration=has_narration,
        has_sfx=has_sfx,
        two_pass_applied=two_pass_ok,
        loudness=loudness,
        loudnorm_measured=measured,
    )


_SRT_TIME_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")


def _srt_ts_to_sec(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600.0 + int(m) * 60.0 + int(s) + int(ms) / 1000.0


def audit_audio_and_subtitles(
    media_path: Path,
    *,
    srt_path: Path | None = None,
    ffmpeg_bin: Path | None = None,
    min_lufs: float = -15.5,
    max_lufs: float = -12.5,
    max_true_peak_dbtp: float = -1.0,
    max_silence_sec: float = 2.5,
) -> dict[str, Any]:
    """Comprehensive post-AAC audio & subtitle audit: LUFS, dBTP ceiling, silence gaps, clipping, and SRT timing."""
    exe = _resolve_ffmpeg(ffmpeg_bin)
    media_path = Path(media_path).resolve()
    loud = measure_ebur128_loudness(media_path, ffmpeg_bin=exe)

    # Probe exact duration via ffprobe alongside ffmpeg
    ffprobe = exe.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    audio_duration_sec: float | None = None
    if ffprobe.is_file():
        pp = subprocess.run(
            [str(ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(media_path)],
            capture_output=True, text=True, check=False,
        )
        try:
            audio_duration_sec = round(float(pp.stdout.strip()), 3)
        except ValueError:
            pass

    # Detect dead silence > max_silence_sec
    p_sil = subprocess.run(
        [str(exe), "-hide_banner", "-i", str(media_path), "-af", f"silencedetect=noise=-45dB:d={max_silence_sec}", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    silences: list[dict[str, float]] = []
    cur_start: float | None = None
    for ln in (p_sil.stderr or "").splitlines():
        ms = re.search(r"silence_start:\s*([0-9.]+)", ln)
        me = re.search(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", ln)
        if ms:
            cur_start = float(ms.group(1))
        elif me:
            silences.append({"start": cur_start or 0.0, "end": float(me.group(1)), "duration": float(me.group(2))})
            cur_start = None

    # Measure sample peak / clipping stats via astats
    p_st = subprocess.run(
        [str(exe), "-hide_banner", "-i", str(media_path), "-af", "astats=metadata=0:reset=0", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    peak_level_db = _parse_float_match(r"Peak level dB:\s*(-?\d+(?:\.\d+)?)", p_st.stderr or "")
    flat_factor = _parse_float_match(r"Flat factor:\s*(\d+(?:\.\d+)?)", p_st.stderr or "")
    distortion_flagged = bool(
        (loud.true_peak_dbfs is not None and loud.true_peak_dbfs > max_true_peak_dbtp)
        or (flat_factor is not None and flat_factor >= 5.0 and peak_level_db is not None and peak_level_db > -0.3)
    )

    subtitle_issues: list[str] = []
    subtitle_cues_count = 0
    if srt_path is not None and Path(srt_path).is_file():
        raw_srt = Path(srt_path).read_text(encoding="utf-8", errors="replace")
        prev_end = 0.0
        for idx, m in enumerate(_SRT_TIME_RE.finditer(raw_srt), start=1):
            subtitle_cues_count += 1
            st = _srt_ts_to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
            en = _srt_ts_to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
            if en <= st:
                subtitle_issues.append(f"Cue #{idx}: bitiş başlangıçtan önce ({st:.2f} -> {en:.2f})")
            if st < prev_end - 0.05:
                subtitle_issues.append(f"Cue #{idx}: önceki altyazı ile çakışma ({st:.2f} < {prev_end:.2f})")
            if audio_duration_sec is not None and en > audio_duration_sec + 0.6:
                subtitle_issues.append(f"Cue #{idx}: ses süresini aşıyor ({en:.2f}s > {audio_duration_sec:.2f}s)")
            prev_end = en

    lufs_ok = loud.integrated_lufs is not None and (min_lufs <= loud.integrated_lufs <= max_lufs)
    tp_ok = loud.true_peak_dbfs is not None and (loud.true_peak_dbfs <= max_true_peak_dbtp)
    passed = bool(lufs_ok and tp_ok and not distortion_flagged and not silences and not subtitle_issues)
    return {
        "passed": passed,
        "integrated_lufs": loud.integrated_lufs,
        "loudness_range_lu": loud.loudness_range_lu,
        "true_peak_dbtp": loud.true_peak_dbfs,
        "peak_level_db": peak_level_db,
        "flat_factor": flat_factor,
        "audio_duration_sec": audio_duration_sec,
        "lufs_in_target": lufs_ok,
        "true_peak_within_ceiling": tp_ok,
        "distortion_flagged": distortion_flagged,
        "excessive_silence_segments": silences,
        "subtitle_cues_count": subtitle_cues_count,
        "subtitle_issues": subtitle_issues,
    }
