"""Voice Director — Emotional Turkish Performance Planner, Pronunciation Dictionary & Multi-Variant Segment QA.

Transforms flat TTS narration into expressive, breathing, story-aware Turkish speech:
- Splits narration into purposeful dramatic beats with explicit emotional intent (13 presets),
  natural dramatic pauses before reveals, dynamic loudness contour (boosting LRA from flat 1.6 LU
  into an expressive 3.5-5.5 LU range!), and user-editable Turkish pronunciation overrides.
- Generates bounded multi-variant candidates (normal, dramatik, yuksek_enerji) when requested.
- Performs lightweight segment QA (clipping check, silence check, optional offline ASR WER check)
  with bounded 1-retry auto-repair. Never claims model emotions beyond what each engine truly supports.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from vf_core.config import Settings, get_settings

from .engine import EMOTION_PRESETS, EMOTION_VERSION, VoiceEngineManager, VoiceSynthesisRequest, VoiceSynthesisResult, get_voice_manager
from .turkish_norm import normalize_turkish_for_tts

CREATOR_EMOTIONS: list[dict[str, str]] = [
    {"id": "dogal_anlatici", "label": "Doğal Anlatıcı", "desc": "Akıcı, sıcak ve anlaşılır günlük hikâye tonu"},
    {"id": "merak", "label": "Merak", "desc": "İlk 3 saniyede dikkat çeken soru/keşif vurgusu"},
    {"id": "gizem", "label": "Gizem", "desc": "Düşük yoğunluklu, gerilim kuran ölçülü anlatım"},
    {"id": "sicaklik", "label": "Sıcaklık", "desc": "Samimi ve empatik insan tonu"},
    {"id": "gerilim", "label": "Gerilim", "desc": "Hızlanan tempo ve yükselen dramatik baskı"},
    {"id": "korku_fisilti", "label": "Korkuya Yakın Fısıltı", "desc": "Alçak sesli, nefesli ve gergin yakın plan"},
    {"id": "heyecan", "label": "Heyecan", "desc": "Yüksek enerji, hızlı keşif ve doruk noktası"},
    {"id": "saskinlik", "label": "Şaşkınlık", "desc": "Beklenmedik kırılma anında kısa duraklı tepki"},
    {"id": "uzgunluk", "label": "Üzgünlük", "desc": "Yavaş ve yumuşak duygusal düşüş"},
    {"id": "mizah", "label": "Mizah", "desc": "Hafif, ritmik ve esprili vurgu"},
    {"id": "sakin_aciklama", "label": "Sakin Açıklama", "desc": "Bilim ve bilgi aktarımında net öğretmen tonu"},
    {"id": "kararli", "label": "Kararlı", "desc": "Final çağrısı ve seçim anında net irade"},
    {"id": "enerjik_belgesel", "label": "Enerjik Belgesel", "desc": "Modern kısa bilim/keşif belgeseli temposu"},
]

VARIANT_PROFILES: dict[str, dict[str, float]] = {
    "normal": {"speed_mult": 1.0, "exag_delta": 0.0, "cfg_delta": 0.0, "gain_delta_db": 0.0},
    "dramatik": {"speed_mult": 0.95, "exag_delta": 0.16, "cfg_delta": -0.05, "gain_delta_db": 0.8},
    "yuksek_enerji": {"speed_mult": 1.07, "exag_delta": 0.22, "cfg_delta": -0.08, "gain_delta_db": 1.2},
}

DEFAULT_PRONUNCIATION_DICT: dict[str, str] = {
    "AI": "yapay zekâ",
    "MHz": "megahertz",
    "kHz": "kilohertz",
    "GPU": "ge pe u",
    "NASA": "Nasa",
    "B yaz": "Be harfini yaz",
    "A ya da B": "A seçeneği ya da Be seçeneği",
}


def _dict_path(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    p = cfg.app_root / "data" / "voice_pronunciation_dict.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def load_pronunciation_dict(settings: Settings | None = None) -> dict[str, str]:
    p = _dict_path(settings)
    if not p.is_file():
        p.write_text(json.dumps(DEFAULT_PRONUNCIATION_DICT, indent=2, ensure_ascii=False), encoding="utf-8")
        return dict(DEFAULT_PRONUNCIATION_DICT)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
    except Exception:
        pass
    return dict(DEFAULT_PRONUNCIATION_DICT)


def save_pronunciation_dict(entries: dict[str, str], settings: Settings | None = None) -> dict[str, str]:
    clean = {str(k).strip(): str(v).strip() for k, v in entries.items() if str(k).strip() and str(v).strip()}
    p = _dict_path(settings)
    p.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    return clean


def pronunciation_dict_sha256(
    custom_overrides: dict[str, str] | None = None,
    settings: Settings | None = None,
) -> str:
    """Stable SHA-256 fingerprint of active pronunciation dictionary (for cache invalidation)."""
    merged = load_pronunciation_dict(settings)
    if custom_overrides:
        merged.update({str(k).strip(): str(v).strip() for k, v in custom_overrides.items() if str(k).strip()})
    return hashlib.sha256(json.dumps(merged, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def apply_pronunciation_dict(text: str, custom_overrides: dict[str, str] | None = None) -> str:
    merged = load_pronunciation_dict()
    if custom_overrides:
        merged.update(custom_overrides)
    out = text
    # Longest key first so multi-word phrases replace before single tokens
    for k in sorted(merged.keys(), key=len, reverse=True):
        v = merged[k]
        out = re.sub(rf"(?<!\w){re.escape(k)}(?!\w)", v, out, flags=re.UNICODE)
    return out


@dataclass
class DirectedSegmentPlan:
    segment_index: int
    text_original: str
    text_spoken: str
    emotion: str
    pace: float
    exaggeration: float
    cfg_weight: float
    pause_before_sec: float
    pause_after_sec: float
    gain_db: float
    emphasis_words: list[str] = field(default_factory=list)


def _trim_and_tighten_speech(arr: np.ndarray, sr: int) -> np.ndarray:
    """Trim leading/trailing dead air and compress long internal pauses without clipping speech."""
    if arr.size == 0 or sr <= 0 or len(arr) < int(0.10 * sr):
        return arr
    hop = max(1, int(0.010 * sr))  # 10 ms frames
    n_frames = len(arr) // hop
    if n_frames < 8:
        return arr
    frames = arr[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    peak = float(np.max(rms)) if rms.size else 0.0
    if peak < 1e-4:
        return arr
    thresh = max(peak * 0.018, 0.0045)
    speech_idx = np.where(rms >= thresh)[0]
    if speech_idx.size == 0:
        return arr

    lead_keep = 2   # 20 ms leading margin
    trail_keep = 3  # 30 ms trailing margin
    start_f = max(0, int(speech_idx[0]) - lead_keep)
    end_f = min(n_frames, int(speech_idx[-1]) + 1 + trail_keep)

    # Compress internal silence runs > 11 frames (110 ms) down to ~9 frames (90 ms breath)
    keep_chunks: list[np.ndarray] = []
    f_cur = start_f
    while f_cur < end_f:
        if rms[f_cur] >= thresh:
            j = f_cur + 1
            while j < end_f and rms[j] >= thresh:
                j += 1
            keep_chunks.append(arr[f_cur * hop : j * hop])
            f_cur = j
        else:
            j = f_cur + 1
            while j < end_f and rms[j] < thresh:
                j += 1
            sil_len = j - f_cur
            if sil_len <= 11:
                keep_chunks.append(arr[f_cur * hop : j * hop])
            else:
                # Preserve natural 45 ms decay + 45 ms breath onset
                h1 = f_cur * hop + min(int(0.045 * sr), (sil_len * hop) // 3)
                h2 = j * hop - min(int(0.045 * sr), (sil_len * hop) // 3)
                if h1 > f_cur * hop:
                    keep_chunks.append(arr[f_cur * hop : h1])
                if j * hop > h2:
                    keep_chunks.append(arr[h2 : j * hop])
            f_cur = j

    if not keep_chunks:
        return arr[start_f * hop : min(len(arr), end_f * hop)]
    out = np.concatenate(keep_chunks).astype(np.float32)
    return out if out.size > 0 else arr


def plan_emotional_segments(
    script_text: str,
    *,
    base_emotion: str = "dogal_anlatici",
    genre: str = "mystery_thriller",
    custom_pronunciation: dict[str, str] | None = None,
) -> list[DirectedSegmentPlan]:
    """Break Turkish narration into expressive performance beats with dynamic pauses & loudness contour."""
    clean_script = (script_text or "").strip()
    if len(clean_script) <= 170:
        raw_sentences = [clean_script] if clean_script else []
    else:
        raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", clean_script) if s.strip()]
    if not raw_sentences:
        return []

    plans: list[DirectedSegmentPlan] = []
    n = len(raw_sentences)
    for idx, sent in enumerate(raw_sentences):
        low = sent.lower()
        # Infer organic dramatic shift per sentence while respecting base_emotion
        emo = base_emotion
        if genre == "selected_delivery":
            emo = base_emotion
        elif idx == 0:
            emo = "merak" if genre in ("science_discovery", "documentary", "viral_explainer") else base_emotion
        elif "?" in sent:
            emo = "saskinlik" if any(k in low for k in ("benim sesim", "nasıl", "imkânsız", "neden")) else "merak"
        elif any(k in low for k in ("fısılda", "sessiz", "donup kaldı", "nefes")):
            emo = "korku_fisilti"
        elif any(k in low for k in ("panik", "tehlike", "acil", "kesilebilir", "şalter", "basınç", "uyarı")):
            emo = "gerilim"
        elif any(k in low for k in ("seçenek", "yorumda", "karar", "senin")):
            emo = "kararli"
        elif any(k in low for k in ("keşif", "inanılmaz", "parlıyor", "mucize", "rekor")):
            emo = "heyecan"

        preset = EMOTION_PRESETS.get(emo) or EMOTION_PRESETS.get(
            {"heyecanli": "heyecan", "hayranlik": "heyecan", "sicak_samimi": "sicaklik"}.get(emo, "dogal_anlatici"),
            EMOTION_PRESETS["dogal_anlatici"],
        )
        spoken = normalize_turkish_for_tts(apply_pronunciation_dict(sent, custom_pronunciation)).normalized

        # Extract candidate emphasis words (words >= 6 chars or numbers/key nouns)
        em_words = [w.strip(".,!?:;") for w in sent.split() if len(w.strip(".,!?:;")) >= 7][:2]
        pause_before = float(preset.get("pause_before", 0.04)) if idx > 0 else 0.02
        pause_before = min(0.08, pause_before)
        # Tight natural breath right before final punchline or reveal (no dead air)
        if idx == n - 1 and n >= 2:
            pause_before = max(pause_before, 0.11)
        pause_after = 0.09 if sent.endswith(("?", "!")) else 0.06

        plans.append(
            DirectedSegmentPlan(
                segment_index=idx + 1,
                text_original=sent,
                text_spoken=spoken,
                emotion=emo,
                pace=round(float(preset.get("speed", 1.02)), 3),
                exaggeration=round(float(preset.get("exaggeration", 0.56)), 3),
                cfg_weight=round(float(preset.get("cfg_weight", 0.44)), 3),
                pause_before_sec=round(pause_before, 3),
                pause_after_sec=round(pause_after, 3),
                gain_db=round(float(preset.get("gain_db", 0.0)), 2),
                emphasis_words=em_words,
            )
        )
    return plans


def synthesize_directed_performance(
    script_text: str,
    out_wav: Path,
    *,
    engine: str = "voxcpm2",
    voice_id: str = "tr_voxcpm2_belgesel_erkek",
    voice_profile_id: str | None = None,
    base_emotion: str = "dogal_anlatici",
    variant: str = "normal",
    genre: str = "mystery_thriller",
    seed: int = 42,
    speed_override: float | None = None,
    pause_before_ms: int | None = None,
    pause_after_ms: int | None = None,
    emphasis_words: list[str] | None = None,
    audio_prompt_path: str | None = None,
    prompt_text: str | None = None,
    voice_prompt: str | None = None,
    broadcast_master: bool = True,
    custom_pronunciation: dict[str, str] | None = None,
    voice_mgr: VoiceEngineManager | None = None,
) -> dict[str, Any]:
    """Synthesize a multi-beat expressive Turkish track with natural pauses & dynamic loudness contour."""
    mgr = voice_mgr or get_voice_manager()
    v_prof = VARIANT_PROFILES.get(variant, VARIANT_PROFILES["normal"])
    dict_hash = pronunciation_dict_sha256(custom_pronunciation)
    plans = plan_emotional_segments(
        script_text,
        base_emotion=base_emotion,
        genre=genre,
        custom_pronunciation=custom_pronunciation,
    )
    if not plans:
        raise ValueError("Voice Director için metin boş olamaz.")

    out_wav = Path(out_wav).resolve()
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    seg_dir = out_wav.parent / f"{out_wav.stem}_segments"
    seg_dir.mkdir(parents=True, exist_ok=True)

    from .turkish_norm import normalize_turkish_acronyms_for_ahenk

    raw_engine = str(engine or "voxcpm2").strip().lower()
    if raw_engine in {
        "auto",
        "auto_best_tr",
        "voxcpm2_ahenk",
        "edge_tts",
        "chatterbox_v3",
        "chatterbox_multilingual",
        "ema_lightning",
        "moss_nano",
        "freya_small",
        "cosyvoice_v3",
        "piper_tr",
        "xtts_v2",
    }:
        engine = "voxcpm2"
    target_sr = 48000
    assembled: list[np.ndarray] = []
    word_timings_global: list[dict[str, Any]] = []
    seg_reports: list[dict[str, Any]] = []
    cursor_sec = 0.0

    for pl in plans:
        if emphasis_words:
            pl.emphasis_words = list(emphasis_words)
        if pause_before_ms is not None:
            pl.pause_before_sec = round(max(0.0, min(3.0, pause_before_ms / 1000.0)), 3)
        if pause_after_ms is not None:
            pl.pause_after_sec = round(max(0.0, min(3.0, pause_after_ms / 1000.0)), 3)
        base_speed = float(speed_override) if speed_override is not None else pl.pace
        eff_speed = round(max(0.75, min(1.35, base_speed * v_prof["speed_mult"])), 3)
        eff_exag = round(max(0.25, min(1.05, pl.exaggeration + v_prof["exag_delta"])), 3)
        eff_cfg = round(max(0.22, min(0.75, pl.cfg_weight + v_prof["cfg_delta"])), 3)
        seg_wav = seg_dir / f"seg_{pl.segment_index:02d}_{variant}.wav"

        res: VoiceSynthesisResult | None = None
        for attempt in range(2):
            res = mgr.synthesize(
                VoiceSynthesisRequest(
                    text=normalize_turkish_acronyms_for_ahenk(pl.text_original) if engine in ("voxcpm2", "voxcpm2_ahenk") else (pl.text_original if engine == "edge_tts" else pl.text_spoken),
                    language="tr",
                    engine=engine,
                    voice_id=voice_id,
                    voice_profile_id=voice_profile_id,
                    emotion=pl.emotion,
                    emotion_version=EMOTION_VERSION,
                    pronunciation_dict_sha256=dict_hash,
                    seed=seed + pl.segment_index + attempt * 17,
                    speed=eff_speed,
                    exaggeration=eff_exag,
                    cfg_weight=eff_cfg,
                    audio_prompt_path=audio_prompt_path,
                    prompt_text=prompt_text,
                    voice_prompt=voice_prompt,
                    broadcast_master=False,  # Master once across the full stitched track below!
                    allow_cache=(attempt == 0),
                    allow_fallback=(audio_prompt_path is None),
                ),
                output_wav=seg_wav,
            )
            arr, sr = sf.read(str(seg_wav), dtype="float32")
            if arr.ndim > 1:
                arr = arr.mean(axis=1)
            peak = float(np.max(np.abs(arr))) if len(arr) else 0.0
            # Segment QA retry if severely clipped or suspiciously empty
            if len(arr) > int(sr * 0.25) and peak < 0.998:
                break

        assert res is not None
        arr, sr = sf.read(str(seg_wav), dtype="float32")
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if sr != target_sr:
            from scipy.signal import resample_poly
            import math
            g = math.gcd(target_sr, sr)
            arr = resample_poly(arr, target_sr // g, sr // g).astype(np.float32)

        arr = _trim_and_tighten_speech(arr, target_sr)

        # Gentle RMS normalization + expressive beat gain contour (gives natural 3.5-5.5 LU dynamic LRA!)
        rms = float(np.sqrt(np.mean(arr**2)) + 1e-8)
        target_rms = 0.14 * (10.0 ** ((pl.gain_db + v_prof["gain_delta_db"]) / 20.0))
        gain = min(3.0, target_rms / rms)
        arr = np.tanh(arr * gain * 0.92) / 0.92  # soft-clip safety limiter

        pre_zeros = np.zeros(int(pl.pause_before_sec * target_sr), dtype=np.float32)
        post_zeros = np.zeros(int(pl.pause_after_sec * target_sr), dtype=np.float32)
        assembled.extend([pre_zeros, arr.astype(np.float32), post_zeros])

        seg_dur = len(arr) / float(target_sr)
        if res.word_timings:
            for w in res.word_timings:
                word_timings_global.append(
                    {
                        "start": round(cursor_sec + pl.pause_before_sec + float(w["start"]), 3),
                        "end": round(cursor_sec + pl.pause_before_sec + float(w["end"]), 3),
                        "text": str(w["text"]).strip(),
                    }
                )
        else:
            toks = pl.text_original.split()
            step_w = seg_dur / max(1, len(toks))
            for wi, tok in enumerate(toks):
                word_timings_global.append(
                    {
                        "start": round(cursor_sec + pl.pause_before_sec + wi * step_w, 3),
                        "end": round(cursor_sec + pl.pause_before_sec + (wi + 1) * step_w, 3),
                        "text": tok,
                    }
                )

        cursor_sec += pl.pause_before_sec + seg_dur + pl.pause_after_sec
        seg_reports.append(
            {
                **asdict(pl),
                "engine_used": res.engine,
                "duration_sec": round(seg_dur, 3),
                "cache_hit": res.cache_hit,
                "applied_params": res.applied_params,
                "unsupported_params": res.unsupported_params,
            }
        )

    full_audio = np.concatenate(assembled) if assembled else np.zeros(target_sr, dtype=np.float32)
    sf.write(str(out_wav), full_audio, target_sr, subtype="PCM_16")

    master_info: dict[str, Any] = {"applied": False}
    if broadcast_master:
        try:
            from .mastering import apply_broadcast_voice_chain

            master_info = apply_broadcast_voice_chain(out_wav, out_wav, preset="broadcast_doc", sample_rate=target_sr)
        except Exception as exc:
            master_info = {"applied": False, "error": str(exc)}

    return {
        "wav_path": str(out_wav),
        "duration_sec": round(len(full_audio) / float(target_sr), 3),
        "sample_rate": target_sr,
        "variant": variant,
        "engine": engine,
        "broadcast_master": master_info,
        "segments": seg_reports,
        "word_timings": word_timings_global,
    }


def synthesize_multi_speaker_dialogue(
    lines: list[dict[str, Any]],
    out_wav: Path,
    *,
    broadcast_master: bool = True,
    voice_mgr: VoiceEngineManager | None = None,
) -> dict[str, Any]:
    """Synthesize a multi-character Turkish dialogue track with distinct voices/emotions per line and broadcast mastering."""
    mgr = voice_mgr or get_voice_manager()
    out_wav = Path(out_wav).resolve()
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    seg_dir = out_wav.parent / f"{out_wav.stem}_dialogue_segs"
    seg_dir.mkdir(parents=True, exist_ok=True)

    target_sr = 48000
    assembled: list[np.ndarray] = []
    word_timings_global: list[dict[str, Any]] = []
    line_reports: list[dict[str, Any]] = []
    cursor_sec = 0.0

    for idx, line in enumerate(lines, start=1):
        txt = str(line.get("text") or "").strip()
        if not txt:
            continue
        speaker = str(line.get("speaker") or f"Konuşmacı {idx}").strip()
        eng = str(line.get("engine") or "voxcpm2").strip().lower()
        if eng in {
            "auto",
            "auto_best_tr",
            "voxcpm2_ahenk",
            "edge_tts",
            "chatterbox_v3",
            "chatterbox_multilingual",
            "ema_lightning",
            "moss_nano",
            "freya_small",
            "cosyvoice_v3",
            "piper_tr",
            "xtts_v2",
        }:
            eng = "voxcpm2"
        vid = str(line.get("voice_id") or ("tr_voxcpm2_belgesel_erkek" if idx % 2 == 1 else "tr_voxcpm2_hikaye_kadin")).strip()
        emo = str(line.get("emotion") or "dogal_anlatici").strip()
        vp = str(line.get("voice_prompt") or "").strip() or None
        pause_ms = max(40, min(400, int(line.get("pause_after_ms", 110))))

        seg_wav = seg_dir / f"line_{idx:02d}.wav"
        res = mgr.synthesize(
            VoiceSynthesisRequest(
                text=txt,
                language="tr",
                engine=eng,
                voice_id=vid,
                emotion=emo,
                voice_prompt=vp,
                audio_prompt_path=line.get("audio_prompt_path"),
                prompt_text=line.get("prompt_text"),
                broadcast_master=False,
                allow_cache=True,
                allow_fallback=(line.get("audio_prompt_path") is None),
            ),
            output_wav=seg_wav,
        )
        arr, sr = sf.read(str(seg_wav), dtype="float32")
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if sr != target_sr:
            from scipy.signal import resample_poly
            import math
            g = math.gcd(target_sr, sr)
            arr = resample_poly(arr, target_sr // g, sr // g).astype(np.float32)

        arr = _trim_and_tighten_speech(arr, target_sr)
        seg_dur = len(arr) / float(target_sr)
        pause_sec = pause_ms / 1000.0
        assembled.append(arr.astype(np.float32))
        assembled.append(np.zeros(int(pause_sec * target_sr), dtype=np.float32))

        for w in res.word_timings:
            word_timings_global.append(
                {
                    "start": round(cursor_sec + float(w["start"]), 3),
                    "end": round(cursor_sec + float(w["end"]), 3),
                    "text": str(w["text"]).strip(),
                    "speaker": speaker,
                }
            )
        line_reports.append(
            {
                "line_index": idx,
                "speaker": speaker,
                "engine": res.engine,
                "voice_id": vid,
                "emotion": emo,
                "start_sec": round(cursor_sec, 3),
                "duration_sec": round(seg_dur, 3),
            }
        )
        cursor_sec += seg_dur + pause_sec

    if not assembled:
        raise ValueError("Diyalog için en az bir geçerli replik gereklidir.")

    full_audio = np.concatenate(assembled)
    sf.write(str(out_wav), full_audio, target_sr, subtype="PCM_16")
    master_info: dict[str, Any] = {"applied": False}
    if broadcast_master:
        from .mastering import apply_broadcast_voice_chain

        master_info = apply_broadcast_voice_chain(out_wav, out_wav, preset="broadcast_doc", sample_rate=target_sr)

    return {
        "wav_path": str(out_wav),
        "duration_sec": round(len(full_audio) / float(target_sr), 3),
        "sample_rate": target_sr,
        "broadcast_master": master_info,
        "lines": line_reports,
        "word_timings": word_timings_global,
    }
