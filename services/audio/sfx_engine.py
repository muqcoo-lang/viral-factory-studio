"""Studio-Grade Procedural Broadcast SFX Library & Timed Stem Mixer (Viral Factory AI Studio 4.1).

Generates deterministic 48 kHz mono PCM-16 WAV sound effects with NumPy + SciPy DSP
and caches them under ``<app_root>/data/sfx_library/``.

Included broadcast SFX assets:
- ``whoosh``         : Bandpass-swept pink/white noise transition swoosh
- ``riser``          : Tension pitch-swept harmonic & air swell
- ``impact``         : Punchy sub-bass thump + crisp transient crack
- ``pop``            : Crisp UI / stat bubble pop
- ``paper_flip``     : Short high-frequency archival paper rustle (ideal for ``doc_highlight``)
- ``sub_drop``       : Cinematic 80 Hz -> 30 Hz bass drop with gentle harmonic warmth
- ``camera_shutter`` : Crisp dual-click mechanical shutter

Also provides ``build_sfx_track(...)`` to mix timed SFX cue events into a 48 kHz WAV stem
ready for ``engines.audio.mixer`` and FCPXML NLE export.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from vf_core.config import get_settings
from vf_core.security import sha256_file

SFX_SAMPLE_RATE: int = 48_000
_SFX_DSP_VERSION: str = "v1"


class SFXEngineError(RuntimeError):
    """Raised when SFX synthesis or stem mixing fails."""


SFX_CATALOG_META: dict[str, dict[str, Any]] = {
    "whoosh": {
        "name": "whoosh",
        "label_tr": "Geçiş Whoosh",
        "category": "transition",
        "duration_sec": 0.56,
        "description_tr": "Bant geçiren filtreli pürüzsüz sinematik sahne geçiş sesi.",
    },
    "riser": {
        "name": "riser",
        "label_tr": "Gerilim Yükselişi (Riser)",
        "category": "tension",
        "duration_sec": 1.80,
        "description_tr": "Perde ve harmonik yükselişli gerilim tırmanış efekti.",
    },
    "impact": {
        "name": "impact",
        "label_tr": "Sinematik Darbe (Impact)",
        "category": "accent",
        "duration_sec": 0.88,
        "description_tr": "Güçlü alt-bas vurumu ve keskin başlangıç darbesi.",
    },
    "pop": {
        "name": "pop",
        "label_tr": "Arayüz / İstatistik Pop",
        "category": "ui",
        "duration_sec": 0.16,
        "description_tr": "Rozet, sayaç ve grafik balonu açılışları için net pop sesi.",
    },
    "paper_flip": {
        "name": "paper_flip",
        "label_tr": "Arşiv Kağıt Çevirme",
        "category": "foley",
        "duration_sec": 0.40,
        "description_tr": "Gazete ve belge sahneleri için yüksek frekanslı kağıt hışırtısı.",
    },
    "sub_drop": {
        "name": "sub_drop",
        "label_tr": "Sinematik Sub Drop",
        "category": "bass",
        "duration_sec": 1.25,
        "description_tr": "80 Hz'den 30 Hz'e inen sinematik bas düşüşü.",
    },
    "camera_shutter": {
        "name": "camera_shutter",
        "label_tr": "Mekanik Deklanşör",
        "category": "foley",
        "duration_sec": 0.24,
        "description_tr": "Çift tıklı net mekanik fotoğraf makinesi deklanşör sesi.",
    },
}

# Convenient cue aliases so storyboard / legacy shot specs map cleanly onto the 7 broadcast assets
_SFX_ALIASES: dict[str, str] = {
    "sub_impact": "impact",
    "slam": "impact",
    "hit": "impact",
    "tension_riser": "riser",
    "swell": "riser",
    "transition": "whoosh",
    "swipe": "whoosh",
    "ui_pop": "pop",
    "bubble_pop": "pop",
    "tick": "pop",
    "chime": "pop",
    "paper": "paper_flip",
    "page_turn": "paper_flip",
    "highlight": "paper_flip",
    "bass_drop": "sub_drop",
    "heartbeat_sub": "sub_drop",
    "drop": "sub_drop",
    "shutter": "camera_shutter",
    "snap": "camera_shutter",
    "lock": "camera_shutter",
    "dual_signal_lock": "camera_shutter",
    "reveal_chime_dark": "riser",
    "outro_lock_chord": "sub_drop",
}


def resolve_sfx_dir(sfx_dir: Path | None = None) -> Path:
    """Return the persistent SFX library directory (``<app_root>/data/sfx_library``)."""
    if sfx_dir is not None:
        return Path(sfx_dir).resolve()
    return (get_settings().data_root / "sfx_library").resolve()


def _pink_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    """Generate smooth 1/f-like pink noise via Voss-McCartney / spectral shaping."""
    white = rng.standard_normal(n)
    freqs = np.fft.rfftfreq(n, d=1.0 / SFX_SAMPLE_RATE)
    scale = np.ones_like(freqs)
    nonzero = freqs > 0.0
    scale[nonzero] = 1.0 / np.sqrt(freqs[nonzero])
    scale[0] = 0.0
    pink = np.fft.irfft(np.fft.rfft(white) * scale, n=n)
    peak = float(np.max(np.abs(pink))) or 1.0
    return (pink / peak).astype(np.float64)


def _butter_bandpass(x: np.ndarray, low_hz: float, high_hz: float, sr: int = SFX_SAMPLE_RATE, order: int = 4) -> np.ndarray:
    nyq = 0.5 * sr
    lo = max(15.0, min(low_hz, nyq * 0.92)) / nyq
    hi = max(lo + 0.002, min(high_hz, nyq * 0.96) / nyq)
    sos = signal.butter(order, [lo, hi], btype="bandpass", output="sos")
    return signal.sosfilt(sos, x)


def _butter_lowpass(x: np.ndarray, cutoff_hz: float, sr: int = SFX_SAMPLE_RATE, order: int = 4) -> np.ndarray:
    nyq = 0.5 * sr
    wn = max(20.0, min(cutoff_hz, nyq * 0.95)) / nyq
    sos = signal.butter(order, wn, btype="lowpass", output="sos")
    return signal.sosfilt(sos, x)


def _butter_highpass(x: np.ndarray, cutoff_hz: float, sr: int = SFX_SAMPLE_RATE, order: int = 4) -> np.ndarray:
    nyq = 0.5 * sr
    wn = max(20.0, min(cutoff_hz, nyq * 0.95)) / nyq
    sos = signal.butter(order, wn, btype="highpass", output="sos")
    return signal.sosfilt(sos, x)


def _finalize_mono(samples: np.ndarray, target_peak_db: float = -3.0, fade_ms: float = 4.0) -> np.ndarray:
    """Remove DC offset, apply smooth anti-click fades, soft-limit, and peak-normalize cleanly."""
    y = np.asarray(samples, dtype=np.float64)
    if y.size == 0:
        return np.zeros(1, dtype=np.float32)
    y = y - float(np.mean(y))

    # Gentle anti-click ramps at start/end
    fade_n = min(y.size // 4, max(16, int(SFX_SAMPLE_RATE * (fade_ms / 1000.0))))
    if fade_n > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade_n)))
        y[:fade_n] *= ramp
        y[-fade_n:] *= ramp[::-1]

    peak = float(np.max(np.abs(y)))
    if peak > 1e-9:
        target_lin = 10.0 ** (target_peak_db / 20.0)
        y = y * (target_lin / peak)
    return np.clip(y, -0.98, 0.98).astype(np.float32)


def _synth_whoosh(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Bandpass-swept pink/white noise broadcast transition swoosh."""
    dur = float(SFX_CATALOG_META["whoosh"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    rng = np.random.default_rng(101)

    pink = _pink_noise(n, rng)
    white = rng.standard_normal(n) * 0.35
    src = pink * 0.8 + white * 0.35

    # Time-varying resonant bandpass via 5 overlapping spectral bands modulated smoothly along the sweep arc
    u = t / dur
    env_main = np.sin(np.pi * np.clip(u, 0.0, 1.0)) ** 1.65
    # Peak swoosh energy around u=0.44
    sweep_curve = np.exp(-0.5 * ((u - 0.44) / 0.19) ** 2)

    bands = [
        (140.0, 420.0, 0.24, 0.22),
        (380.0, 1050.0, 0.38, 0.20),
        (900.0, 2400.0, 0.46, 0.17),
        (2000.0, 4800.0, 0.50, 0.14),
        (3800.0, 8200.0, 0.48, 0.11),
    ]
    out = np.zeros(n, dtype=np.float64)
    for lo, hi, center_u, sigma_u in bands:
        filtered = _butter_bandpass(src, lo, hi, sr=sr, order=3)
        weight = np.exp(-0.5 * ((u - center_u) / sigma_u) ** 2)
        out += filtered * weight

    # Subtle pitched air-body whistle underneath
    freq_sweep = 160.0 + 460.0 * sweep_curve
    phase = 2.0 * np.pi * np.cumsum(freq_sweep) / sr
    body = np.sin(phase) * (0.14 * env_main * sweep_curve)

    y = (out * 0.72 + body) * env_main
    y = _butter_highpass(y, 75.0, sr=sr, order=2)
    return _finalize_mono(y, target_peak_db=-3.0, fade_ms=8.0)


def _synth_riser(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Tension pitch-swept harmonic swell with airy crescendo and tight cutoff."""
    dur = float(SFX_CATALOG_META["riser"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    u = t / dur
    rng = np.random.default_rng(202)

    # Exponential pitch glide 95 Hz -> 620 Hz
    f0 = 95.0 * ((620.0 / 95.0) ** (u ** 1.35))
    ph1 = 2.0 * np.pi * np.cumsum(f0) / sr
    ph2 = 2.0 * np.pi * np.cumsum(f0 * 1.498) / sr  # Perfect fifth harmonic
    ph3 = 2.0 * np.pi * np.cumsum(f0 * 2.008) / sr  # Slightly detuned octave shimmer

    harm = (
        0.55 * np.sin(ph1)
        + 0.30 * np.sin(ph2)
        + 0.18 * np.sin(ph3)
        + 0.10 * np.tanh(1.8 * np.sin(ph1))
    )

    # Rising filtered noise air bed
    noise = _pink_noise(n, rng)
    noise_low = _butter_bandpass(noise, 300.0, 1400.0, sr=sr, order=3)
    noise_hi = _butter_bandpass(noise, 1800.0, 7800.0, sr=sr, order=3)
    air = noise_low * (0.25 + 0.5 * u) + noise_hi * (u ** 2.4) * 0.85

    # Exponential tension envelope with crisp release at the top
    swell = (u ** 2.15) * (1.0 - np.clip((u - 0.94) / 0.06, 0.0, 1.0))
    # Subtle tremolo pulse speeding up near the climax
    pulse_rate = 4.0 + 10.0 * (u ** 1.8)
    trem = 0.88 + 0.12 * np.sin(2.0 * np.pi * np.cumsum(pulse_rate) / sr)

    y = (harm * 0.65 + air * 0.45) * swell * trem
    y = _butter_highpass(y, 55.0, sr=sr, order=2)
    return _finalize_mono(y, target_peak_db=-3.0, fade_ms=10.0)


def _synth_impact(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Punchy sub-bass thump + tight transient crack + dark broadcast body."""
    dur = float(SFX_CATALOG_META["impact"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    rng = np.random.default_rng(303)

    # Sub-bass pitch drop 155 Hz -> 38 Hz
    f_sub = 38.0 + 117.0 * np.exp(-t / 0.042)
    ph_sub = 2.0 * np.pi * np.cumsum(f_sub) / sr
    sub_env = (1.0 - np.exp(-t / 0.0025)) * np.exp(-t / 0.24)
    sub = np.tanh(1.55 * np.sin(ph_sub)) * sub_env

    # Mid punch resonance around 185 Hz
    mid_env = (1.0 - np.exp(-t / 0.0015)) * np.exp(-t / 0.085)
    mid = np.sin(2.0 * np.pi * 185.0 * t) * mid_env * 0.42

    # Crisp transient crack (first 45 ms)
    crack_src = rng.standard_normal(n)
    crack_hi = _butter_bandpass(crack_src, 1100.0, 6800.0, sr=sr, order=3)
    crack_env = (1.0 - np.exp(-t / 0.0008)) * np.exp(-t / 0.022)
    crack = crack_hi * crack_env * 0.85

    # Dark cinematic tail boom
    tail_src = _pink_noise(n, rng)
    tail_lp = _butter_lowpass(tail_src, 420.0, sr=sr, order=3)
    tail_env = (1.0 - np.exp(-t / 0.015)) * np.exp(-t / 0.34)
    tail = tail_lp * tail_env * 0.32

    y = sub * 0.88 + mid + crack + tail
    y = _butter_highpass(y, 28.0, sr=sr, order=2)
    return _finalize_mono(y, target_peak_db=-2.0, fade_ms=2.0)


def _synth_pop(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Crisp editorial UI / stat bubble pop."""
    dur = float(SFX_CATALOG_META["pop"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    rng = np.random.default_rng(404)

    # Upward bubble chirp 340 Hz -> 940 Hz
    f_pop = 340.0 + 600.0 * (1.0 - np.exp(-t / 0.014))
    ph = 2.0 * np.pi * np.cumsum(f_pop) / sr
    env = (1.0 - np.exp(-t / 0.0018)) * np.exp(-t / 0.028)
    tone = (np.sin(ph) + 0.25 * np.sin(2.0 * ph)) * env

    # Subtle crisp air click at 0..8 ms
    click = _butter_bandpass(rng.standard_normal(n), 2200.0, 6200.0, sr=sr, order=3)
    click *= np.exp(-t / 0.0045) * 0.22

    y = tone * 0.90 + click
    return _finalize_mono(y, target_peak_db=-3.5, fade_ms=1.5)


def _synth_paper_flip(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Short high-frequency archival paper rustle & snap for doc_highlight scenes."""
    dur = float(SFX_CATALOG_META["paper_flip"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    rng = np.random.default_rng(505)

    noise = rng.standard_normal(n)
    # Three paper resonance bands: body rustle (900-2200), crisp fiber (2400-5600), air sheen (5500-10500)
    b1 = _butter_bandpass(noise, 900.0, 2200.0, sr=sr, order=3)
    b2 = _butter_bandpass(noise, 2400.0, 5600.0, sr=sr, order=3)
    b3 = _butter_bandpass(noise, 5500.0, 10500.0, sr=sr, order=3)

    # Double-flutter envelope: initial lift (0.04s) + main page flip snap (0.16s) + settle (0.28s)
    e_lift = np.exp(-0.5 * ((t - 0.045) / 0.025) ** 2) * 0.45
    e_flip = np.exp(-0.5 * ((t - 0.155) / 0.045) ** 2) * 1.00
    e_snap = np.exp(-0.5 * ((t - 0.185) / 0.012) ** 2) * 0.65
    e_settle = np.exp(-0.5 * ((t - 0.275) / 0.040) ** 2) * 0.35

    env = e_lift + e_flip + e_snap + e_settle
    # Subtle micro-flutter modulation
    flutter = 0.80 + 0.20 * np.sin(2.0 * np.pi * 42.0 * t)

    y = (b1 * 0.35 + b2 * 0.72 + b3 * 0.42) * env * flutter
    y = _butter_highpass(y, 500.0, sr=sr, order=2)
    return _finalize_mono(y, target_peak_db=-4.0, fade_ms=4.0)


def _synth_sub_drop(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Cinematic 80 Hz -> 30 Hz bass drop with warm low-mid harmonic translation."""
    dur = float(SFX_CATALOG_META["sub_drop"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    u = t / dur

    # Smooth exponential pitch drop 80 Hz -> 30 Hz
    freq = 30.0 + 50.0 * ((1.0 - u) ** 2.3)
    phase = 2.0 * np.pi * np.cumsum(freq) / sr

    # Fundamental + subtle 2nd harmonic so phone speakers feel the drop clearly
    env = (1.0 - np.exp(-t / 0.008)) * np.exp(-t / 0.48)
    raw = 0.85 * np.sin(phase) + 0.22 * np.sin(2.0 * phase)
    y = np.tanh(1.35 * raw) * env
    y = _butter_lowpass(y, 240.0, sr=sr, order=3)
    y = _butter_highpass(y, 24.0, sr=sr, order=2)
    return _finalize_mono(y, target_peak_db=-2.5, fade_ms=6.0)


def _synth_camera_shutter(sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Crisp dual-click mechanical SLR camera shutter."""
    dur = float(SFX_CATALOG_META["camera_shutter"]["duration_sec"])
    n = int(round(dur * sr))
    t = np.linspace(0.0, dur, n, endpoint=False)
    rng = np.random.default_rng(707)

    noise = rng.standard_normal(n)
    mech_mid = _butter_bandpass(noise, 1800.0, 4600.0, sr=sr, order=4)
    mech_hi = _butter_bandpass(noise, 4800.0, 11000.0, sr=sr, order=3)
    mech_body = _butter_bandpass(noise, 320.0, 950.0, sr=sr, order=3)

    # Click 1 at t=0.010s (mirror up + first curtain), Click 2 at t=0.078s (second curtain + mirror return)
    t1 = np.maximum(0.0, t - 0.010)
    m1 = (t >= 0.010).astype(np.float64)
    c1_env = m1 * np.exp(-t1 / 0.0085)

    t2 = np.maximum(0.0, t - 0.078)
    m2 = (t >= 0.078).astype(np.float64)
    c2_env = m2 * np.exp(-t2 / 0.0115) * 0.82

    # Tiny metallic ping resonance
    ping1 = m1 * np.sin(2.0 * np.pi * 3450.0 * t1) * np.exp(-t1 / 0.006) * 0.22
    ping2 = m2 * np.sin(2.0 * np.pi * 2920.0 * t2) * np.exp(-t2 / 0.007) * 0.18

    y = (
        (mech_mid * 0.72 + mech_hi * 0.55 + mech_body * 0.28) * (c1_env + c2_env)
        + ping1
        + ping2
    )
    return _finalize_mono(y, target_peak_db=-3.0, fade_ms=1.5)


_SYNTH_REGISTRY: dict[str, Any] = {
    "whoosh": _synth_whoosh,
    "riser": _synth_riser,
    "impact": _synth_impact,
    "pop": _synth_pop,
    "paper_flip": _synth_paper_flip,
    "sub_drop": _synth_sub_drop,
    "camera_shutter": _synth_camera_shutter,
}


def normalize_sfx_name(name: str) -> str:
    """Resolve an SFX cue or alias to one of the 7 canonical broadcast SFX names."""
    key = (name or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in _SYNTH_REGISTRY:
        return key
    if key in _SFX_ALIASES:
        return _SFX_ALIASES[key]
    raise SFXEngineError(
        f"Bilinmeyen SFX adı: {name!r}. Geçerli değerler: {', '.join(sorted(_SYNTH_REGISTRY))}"
    )


def _is_valid_cached_wav(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    try:
        info = sf.info(str(path))
        return info.samplerate == SFX_SAMPLE_RATE and info.channels == 1 and info.frames > 100
    except Exception:
        return False


def ensure_sfx_library(
    sfx_dir: Path | None = None,
    *,
    force_rebuild: bool = False,
) -> dict[str, Path]:
    """Ensure all 7 procedural 48 kHz mono PCM-16 broadcast SFX WAV files exist on disk."""
    target_dir = resolve_sfx_dir(sfx_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Path] = {}

    for name, synth_fn in _SYNTH_REGISTRY.items():
        wav_path = target_dir / f"{name}.wav"
        if force_rebuild or not _is_valid_cached_wav(wav_path):
            samples = synth_fn(SFX_SAMPLE_RATE)
            tmp_path = target_dir / f"{name}.{os.getpid()}.tmp.wav"
            try:
                sf.write(str(tmp_path), samples, SFX_SAMPLE_RATE, subtype="PCM_16", format="WAV")
                os.replace(tmp_path, wav_path)
            except Exception as exc:
                tmp_path.unlink(missing_ok=True)
                raise SFXEngineError(f"SFX dosyası yazılamadı ({name}): {exc}") from exc
        result[name] = wav_path

    return result


def get_sfx_path(name: str, sfx_dir: Path | None = None) -> Path:
    """Return the cached WAV path for a canonical SFX name or supported alias."""
    canonical = normalize_sfx_name(name)
    paths = ensure_sfx_library(sfx_dir=sfx_dir)
    return paths[canonical]


def list_sfx_catalog(sfx_dir: Path | None = None, *, ensure_files: bool = True) -> list[dict[str, Any]]:
    """Return full metadata for all 7 procedural broadcast SFX assets."""
    paths = ensure_sfx_library(sfx_dir=sfx_dir) if ensure_files else {
        k: resolve_sfx_dir(sfx_dir) / f"{k}.wav" for k in _SYNTH_REGISTRY
    }
    catalog: list[dict[str, Any]] = []
    for name, meta in SFX_CATALOG_META.items():
        p = paths[name]
        exists = p.is_file()
        entry = dict(meta)
        entry.update(
            {
                "sample_rate": SFX_SAMPLE_RATE,
                "channels": 1,
                "subtype": "PCM_16",
                "dsp_version": _SFX_DSP_VERSION,
                "path": str(p),
                "exists": exists,
                "size_bytes": p.stat().st_size if exists else 0,
            }
        )
        catalog.append(entry)
    return catalog


def build_sfx_track(
    events: list[dict[str, Any]],
    total_duration_sec: float,
    out_wav: Path,
    *,
    sample_rate: int = SFX_SAMPLE_RATE,
    channels: int = 2,
    sfx_dir: Path | None = None,
) -> dict[str, Any]:
    """Mix timed SFX events onto a clean 48 kHz PCM-16 WAV stem ready for ``mixer.py`` & FCPXML.

    Each event supports:
        ``{"sfx": "whoosh", "at_sec": 3.2, "gain_db": -10.0, "pan": 0.0}``
    (``"cue"`` is accepted as an alias for ``"sfx"``; ``"pan"`` is optional ``-1.0..1.0``).
    """
    dur = max(0.5, float(total_duration_sec))
    sr = int(sample_rate)
    ch = 1 if int(channels) == 1 else 2
    total_frames = int(round(dur * sr))

    library = ensure_sfx_library(sfx_dir=sfx_dir)
    buf = np.zeros((total_frames, ch), dtype=np.float64)
    cache_samples: dict[str, np.ndarray] = {}
    placed_events: list[dict[str, Any]] = []

    for idx, ev in enumerate(events or []):
        if not isinstance(ev, dict):
            continue
        raw_name = str(ev.get("sfx") or ev.get("cue") or "").strip()
        if not raw_name:
            continue
        try:
            canonical = normalize_sfx_name(raw_name)
        except SFXEngineError:
            continue

        at_sec = float(ev.get("at_sec", 0.0))
        if at_sec < 0.0 or at_sec >= dur:
            continue
        gain_db = float(ev.get("gain_db", -8.0))
        gain_lin = 10.0 ** (max(-48.0, min(12.0, gain_db)) / 20.0)
        pan = max(-1.0, min(1.0, float(ev.get("pan", 0.0))))

        if canonical not in cache_samples:
            data, file_sr = sf.read(str(library[canonical]), dtype="float64")
            if data.ndim > 1:
                data = data.mean(axis=1)
            if file_sr != sr:
                target_len = max(1, int(round(len(data) * (sr / float(file_sr)))))
                data = signal.resample(data, target_len)
            cache_samples[canonical] = data

        clip = cache_samples[canonical] * gain_lin
        start_idx = int(round(at_sec * sr))
        avail = total_frames - start_idx
        if avail <= 0:
            continue
        seg = clip[:avail]
        end_idx = start_idx + len(seg)

        if ch == 1:
            buf[start_idx:end_idx, 0] += seg
        else:
            # Constant-power stereo pan law
            angle = (pan + 1.0) * (math.pi / 4.0)
            l_gain = math.cos(angle)
            r_gain = math.sin(angle)
            buf[start_idx:end_idx, 0] += seg * l_gain
            buf[start_idx:end_idx, 1] += seg * r_gain

        placed_events.append(
            {
                "index": idx,
                "requested": raw_name,
                "sfx": canonical,
                "at_sec": round(at_sec, 3),
                "gain_db": round(gain_db, 2),
                "pan": round(pan, 2),
                "clip_duration_sec": round(len(seg) / float(sr), 3),
            }
        )

    # Gentle soft safety limiter so overlapping impacts never hard-clip
    peak = float(np.max(np.abs(buf)))
    ceiling = 10.0 ** (-1.5 / 20.0)  # -1.5 dBFS headroom
    if peak > ceiling:
        buf = np.tanh(buf / peak * 1.25) * (ceiling / math.tanh(1.25))

    peak_after = float(np.max(np.abs(buf)))
    peak_dbfs = round(20.0 * math.log10(peak_after), 2) if peak_after > 1e-9 else -120.0

    out_path = Path(out_wav).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.wav")
    out_data = buf[:, 0].astype(np.float32) if ch == 1 else buf.astype(np.float32)
    try:
        sf.write(str(tmp_out), out_data, sr, subtype="PCM_16", format="WAV")
        os.replace(tmp_out, out_path)
    except Exception as exc:
        tmp_out.unlink(missing_ok=True)
        raise SFXEngineError(f"SFX stem yazılamadı ({out_path}): {exc}") from exc

    return {
        "output_path": str(out_path),
        "sha256": sha256_file(out_path),
        "duration_sec": round(dur, 3),
        "sample_rate": sr,
        "channels": ch,
        "event_count": len(placed_events),
        "placed_events": placed_events,
        "peak_dbfs": peak_dbfs,
        "size_bytes": out_path.stat().st_size,
    }
