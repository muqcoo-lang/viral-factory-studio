"""Local Offline TTS Adapter (Non-Verbal default, optional Piper CLI, Windows SAPI5 offline).

Security & Zero-Cost Design:
- Default profile is ``non_verbal`` (cleanly returns ``narration_path=None`` without creating fake audio).
- Zero external/cloud TTS API calls.
- Optional local ``piper`` CLI support if installed locally with an ``.onnx`` voice model.
- Built-in Windows 11 offline SAPI5 (``System.Speech.Synthesis.SpeechSynthesizer``) invoked via a static
  PowerShell script with ``shell=False`` and environment-variable argument passing (zero command injection!).
- Output resampled cleanly to 48 kHz stereo PCM-16 WAV and written atomically.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
import soundfile as sf
from scipy import signal

from vf_core.config import get_settings
from vf_core.security import sha256_file

TARGET_SAMPLE_RATE = 48_000


class TTSError(RuntimeError):
    """Raised when local TTS synthesis fails."""


@dataclass
class TTSResult:
    enabled: bool
    backend: Literal["non_verbal", "piper", "sapi5"]
    narration_path: Path | None
    narration_sha256: str | None
    duration_sec: float | None
    sample_rate: int | None
    voice_used: str | None
    text_length: int
    license_spdx: str
    asset_ids: list[str] = field(default_factory=list)


_SAPI5_LIST_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$out = @(); "
    "foreach ($v in $s.GetInstalledVoices()) { "
    "  if ($v.Enabled) { $out += [pscustomobject]@{ name = $v.VoiceInfo.Name; culture = $v.VoiceInfo.Culture.Name; gender = [string]$v.VoiceInfo.Gender } } "
    "}; "
    "$s.Dispose(); "
    "ConvertTo-Json -InputObject $out -Compress"
)

_SAPI5_SPEAK_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$rate = [int]$env:VF_TTS_RATE; "
    "$vol = [int]$env:VF_TTS_VOL; "
    "$s.Rate = [Math]::Max(-10, [Math]::Min(10, $rate)); "
    "$s.Volume = [Math]::Max(0, [Math]::Min(100, $vol)); "
    "$wanted = $env:VF_TTS_VOICE; "
    "if ($wanted) { "
    "  foreach ($v in $s.GetInstalledVoices()) { "
    "    if ($v.Enabled -and ($v.VoiceInfo.Name -eq $wanted -or $v.VoiceInfo.Name -like \"*$wanted*\" -or $v.VoiceInfo.Culture.Name -ieq $wanted)) { "
    "      $s.SelectVoice($v.VoiceInfo.Name); break "
    "    } "
    "  } "
    "}; "
    "$selected = $s.Voice.Name; "
    "$text = [System.IO.File]::ReadAllText($env:VF_TTS_TEXT_FILE, [System.Text.Encoding]::UTF8); "
    "$s.SetOutputToWaveFile($env:VF_TTS_OUT_WAV); "
    "$s.Speak($text); "
    "$s.SetOutputToNull(); "
    "$s.Dispose(); "
    "Write-Output $selected"
)


def _find_powershell() -> str | None:
    return shutil.which("powershell.exe") or shutil.which("powershell")


def _find_piper_bin() -> Path | None:
    settings = get_settings()
    local_candidate = settings.app_root / "runtime" / "piper" / "piper.exe"
    if local_candidate.is_file():
        return local_candidate
    found = shutil.which("piper")
    return Path(found) if found else None


def list_local_voices() -> dict[str, Any]:
    """Enumerate available local offline TTS backends and voices."""
    piper_bin = _find_piper_bin()
    sapi_voices: list[dict[str, Any]] = []
    sapi_error: str | None = None

    ps = _find_powershell()
    if os.name == "nt" and ps:
        try:
            proc = subprocess.run(
                [ps, "-NoProfile", "-NonInteractive", "-Command", _SAPI5_LIST_SCRIPT],
                capture_output=True,
                text=True,
                timeout=15,
                shell=False,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                if isinstance(parsed, dict):
                    sapi_voices = [parsed]
                elif isinstance(parsed, list):
                    sapi_voices = parsed
            elif proc.stderr.strip():
                sapi_error = proc.stderr.strip()[:240]
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError) as exc:
            sapi_error = str(exc)

    return {
        "non_verbal": {"available": True, "default": True},
        "piper": {"available": piper_bin is not None, "path": str(piper_bin) if piper_bin else None},
        "sapi5": {"available": len(sapi_voices) > 0, "voices": sapi_voices, "error": sapi_error},
    }


def _sanitize_narration_text(text: str, max_chars: int = 1800) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0]
    return cleaned


def _convert_wav_to_48k_stereo(src_wav: Path, dest_wav: Path) -> float:
    data, sr = sf.read(str(src_wav), dtype="float64", always_2d=True)
    if data.size == 0 or sr <= 0:
        raise TTSError("TTS produced empty WAV audio")
    # Convert to mono average first for centered narration, then duplicate to clean 2-ch stereo
    mono = np.mean(data, axis=1)
    if sr != TARGET_SAMPLE_RATE:
        g = math.gcd(int(sr), TARGET_SAMPLE_RATE)
        mono = signal.resample_poly(mono, TARGET_SAMPLE_RATE // g, int(sr) // g)
    peak = float(np.max(np.abs(mono)))
    if peak < 1e-4:
        raise TTSError("TTS output appears completely silent")
    # Normalize speech peak cleanly to -3 dBFS
    mono = mono * (0.7079 / peak)
    stereo = np.stack([mono, mono], axis=1).astype(np.float32)

    tmp_out = dest_wav.with_name(dest_wav.name + ".tmp.wav")
    sf.write(str(tmp_out), stereo, TARGET_SAMPLE_RATE, subtype="PCM_16", format="WAV")
    os.replace(tmp_out, dest_wav)
    return round(len(mono) / float(TARGET_SAMPLE_RATE), 3)


def _run_piper(
    text: str,
    *,
    piper_bin: Path,
    model_path: Path,
    raw_wav: Path,
    timeout_sec: float,
) -> str:
    if not model_path.is_file() or model_path.suffix.lower() != ".onnx":
        raise TTSError(f"Valid local Piper .onnx model required, got: {model_path}")
    proc = subprocess.run(
        [str(piper_bin), "--model", str(model_path), "--output_file", str(raw_wav)],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout_sec,
        shell=False,
        check=False,
    )
    if proc.returncode != 0 or not raw_wav.is_file():
        raise TTSError(f"Piper TTS failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()[:300]}")
    return model_path.stem


def _run_sapi5(
    text: str,
    *,
    work_dir: Path,
    raw_wav: Path,
    voice_name: str | None,
    rate: int,
    volume: int,
    timeout_sec: float,
) -> str:
    ps = _find_powershell()
    if os.name != "nt" or not ps:
        raise TTSError("Windows SAPI5 offline TTS is only available on Windows with PowerShell")

    text_file = work_dir / "_tts_input.txt"
    text_file.write_text(text, encoding="utf-8")

    # Pass parameters strictly via env vars (never interpolated into shell command string!)
    env = os.environ.copy()
    env["VF_TTS_TEXT_FILE"] = str(text_file)
    env["VF_TTS_OUT_WAV"] = str(raw_wav)
    env["VF_TTS_VOICE"] = re.sub(r"[^A-Za-z0-9 _.\-()]", "", voice_name or "").strip()[:80]
    env["VF_TTS_RATE"] = str(max(-5, min(5, int(rate))))
    env["VF_TTS_VOL"] = str(max(10, min(100, int(volume))))

    try:
        proc = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", _SAPI5_SPEAK_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout_sec,
            shell=False,
            check=False,
        )
    finally:
        try:
            text_file.unlink(missing_ok=True)
        except OSError:
            pass

    if proc.returncode != 0 or not raw_wav.is_file():
        raise TTSError(f"Windows SAPI5 TTS failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()[:300]}")
    selected = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout and proc.stdout.strip() else "Windows SAPI5"
    return selected


def synthesize_narration(
    text: str | None,
    out_dir: Path,
    *,
    profile: Literal["non_verbal", "auto", "piper", "sapi5"] = "non_verbal",
    voice_id: str | None = None,
    piper_model_path: Path | None = None,
    rate: int = 0,
    volume: int = 95,
    timeout_sec: float = 60.0,
) -> TTSResult:
    """Synthesize local offline narration WAV or cleanly return None for non-verbal profiles."""
    cleaned = _sanitize_narration_text(text or "")
    if profile == "non_verbal" or not cleaned:
        return TTSResult(
            enabled=False,
            backend="non_verbal",
            narration_path=None,
            narration_sha256=None,
            duration_sec=None,
            sample_rate=None,
            voice_used=None,
            text_length=0,
            license_spdx="CC0-1.0",
            asset_ids=[],
        )

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_wav = out_dir / "_narration_raw.wav"
    final_wav = out_dir / "narration.wav"

    chosen_backend: Literal["piper", "sapi5"]
    if profile == "piper":
        chosen_backend = "piper"
    elif profile == "sapi5":
        chosen_backend = "sapi5"
    else:
        piper_bin = _find_piper_bin()
        if piper_bin is not None and piper_model_path is not None and Path(piper_model_path).is_file():
            chosen_backend = "piper"
        else:
            chosen_backend = "sapi5"

    try:
        if chosen_backend == "piper":
            piper_bin = _find_piper_bin()
            if piper_bin is None:
                raise TTSError("Piper CLI is not installed locally")
            if piper_model_path is None:
                raise TTSError("piper_model_path (.onnx) is required when backend='piper'")
            voice_used = _run_piper(
                cleaned,
                piper_bin=piper_bin,
                model_path=Path(piper_model_path),
                raw_wav=raw_wav,
                timeout_sec=timeout_sec,
            )
            asset_id = f"tts:piper-local:{voice_used}"
            spdx = "MIT"
        else:
            voice_used = _run_sapi5(
                cleaned,
                work_dir=out_dir,
                raw_wav=raw_wav,
                voice_name=voice_id,
                rate=rate,
                volume=volume,
                timeout_sec=timeout_sec,
            )
            safe_v = re.sub(r"[^A-Za-z0-9_.\-]", "_", voice_used)[:48]
            asset_id = f"tts:windows-sapi5-local:{safe_v}"
            spdx = "Windows-System-Speech-Local"

        duration_sec = _convert_wav_to_48k_stereo(raw_wav, final_wav)
    finally:
        try:
            raw_wav.unlink(missing_ok=True)
        except OSError:
            pass

    return TTSResult(
        enabled=True,
        backend=chosen_backend,
        narration_path=final_wav,
        narration_sha256=sha256_file(final_wav),
        duration_sec=duration_sec,
        sample_rate=TARGET_SAMPLE_RATE,
        voice_used=voice_used,
        text_length=len(cleaned),
        license_spdx=spdx,
        asset_ids=[asset_id],
    )
