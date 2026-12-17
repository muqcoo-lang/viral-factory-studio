"""Shot-by-Shot Story Episode Production Orchestrator (Audio-First -> Blender 2.5D/3D -> Burn-in Turkish Captions -> Master MP4).

Guarantees:
- Audio-First timing: synthesizes each shot's Turkish dialogue via local `VoiceEngineManager` first,
  measures exact WAV duration, and sizes each shot's frame count from real speech duration (never speeds up speech!).
- Single-GPU VRAM discipline: unloads Lemonade LLM & TTS models BEFORE Blender renders.
- Independent per-shot caching (`clip.mp4` + `clip_sha256` + `poster.png`): re-rendering ONE bad shot
  or re-synthesizing ONE bad sentence never re-renders the entire episode!
- Supports `animatic` (360x640 fast preview) and `final` (1080x1920 30fps CFR H.264/AAC faststart) profiles.
- Composites crisp 9:16 safe-zone interactive A/B choice cards on choice shots & high-contrast gold-highlighted ASS burn-in Turkish captions.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont

from engines.audio.asr import ASRSegment, build_safe_subtitle_cues, export_srt_and_vtt, export_styled_ass, transcribe_audio
from engines.audio.mixer import measure_ebur128_loudness, mix_audio_stems
from engines.audio.synth import AudioCueEvent, synthesize_soundtrack
from services.voice.director import synthesize_directed_performance
from services.voice.engine import VoiceSynthesisRequest, get_voice_manager
from vf_core.config import Settings, get_settings
from vf_core.security import sha256_file


@dataclass
class ShotRenderArtifact:
    shot_id: str
    shot_index: int
    environment_key: str
    framing: str
    duration_sec: float
    total_frames: int
    wav_path: Path
    wav_sha256: str
    voice_engine: str
    clip_path: Path
    clip_sha256: str
    poster_path: Path
    cache_hit_audio: bool
    cache_hit_video: bool
    render_sec: float
    word_timings: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class EpisodeRenderResult:
    episode_id: str
    title: str
    profile: str
    source_resolution: str
    output_resolution: str
    fps: int
    total_duration_sec: float
    master_mp4: Path
    master_sha256: str
    poster_png: Path
    ass_path: Path
    srt_path: Path
    vtt_path: Path
    dialogue_wav: Path
    mixed_wav: Path
    loudness_lufs: float | None
    true_peak_dbtp: float | None
    shots: list[ShotRenderArtifact]
    elapsed_sec: float


def _load_tr_font(size_px: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    cands = (
        [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\seguisb.ttf", r"C:\Windows\Fonts\segoeui.ttf"]
    )
    for c in cands:
        if os.path.isfile(c):
            try:
                return ImageFont.truetype(c, size=max(12, size_px))
            except OSError:
                pass
    return ImageFont.load_default()


def _tr_upper(text: str) -> str:
    return (text or "").replace("i", "İ").replace("ı", "I").upper()


def compute_choice_card_bounds(width: int, height: int) -> dict[str, int]:
    """Compute mobile-safe A/B choice card coordinates clear of Shorts/Reels/TikTok right rail, top chrome, face, and bottom captions."""
    scale = width / 1080.0
    safe_l = int(width * 0.055)
    safe_r = int(width * 0.795)  # 858px on 1080px: 100% clear of right-side platform action icons (x >= 870px)!
    card_h = int(height * 0.145)
    card_a_top = int(height * 0.185)
    card_b_top = int(height * 0.365)
    return {
        "safe_l": safe_l,
        "safe_r": safe_r,
        "card_h": card_h,
        "card_a_top": card_a_top,
        "card_a_bottom": card_a_top + card_h,
        "card_b_top": card_b_top,
        "card_b_bottom": card_b_top + card_h,  # ~980px on 1920px: well above bottom captions (y >= 1220px)!
        "head_font_px": max(20, int(48 * scale)),
        "sub_font_px": max(14, int(33 * scale)),
        "badge_font_px": max(20, int(46 * scale)),
    }


def _sanitize_overlay_label(text: str, max_len: int = 26) -> str:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return ""
    if len(raw) > max_len:
        raw = raw[:max_len].rsplit(" ", 1)[0].strip() or raw[:max_len]
    if raw.count("(") > raw.count(")"):
        raw = re.sub(r"\([^)]*$", "", raw).strip()
    return raw.rstrip(":-–,;(").strip()


def _create_story_overlay_png(
    out_png: Path,
    *,
    width: int,
    height: int,
    diegetic_label: str = "",
    choice_a: dict[str, Any] | None = None,
    choice_b: dict[str, Any] | None = None,
    is_choice_shot: bool = False,
    bottom_caption_scrim: bool = False,
) -> Path | None:
    """Create a transparent RGBA overlay PNG for subtle diegetic context pill, bottom legibility scrim, or A/B cards."""
    if not diegetic_label and not is_choice_shot and not bottom_caption_scrim:
        return None
    scale = width / 1080.0
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")

    if bottom_caption_scrim:
        y_start = int(height * 0.64)
        scrim_h = max(1, height - y_start)
        strip = Image.new("RGBA", (1, scrim_h), (0, 0, 0, 0))
        spix = strip.load()
        for row_i in range(scrim_h):
            t = row_i / float(max(1, scrim_h - 1))
            alpha = int(round(160 * (t ** 1.35)))
            spix[0, row_i] = (6, 8, 14, alpha)
        scrim_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        scrim_layer.paste(strip.resize((width, scrim_h), Image.Resampling.BILINEAR), (0, y_start))
        img = Image.alpha_composite(img, scrim_layer)
        draw = ImageDraw.Draw(img, "RGBA")

    # Top subtle diegetic context badge strictly inside top safe zone (y = 7.2% — never overlaps subjects!)
    clean_lbl = _sanitize_overlay_label(diegetic_label, max_len=28)
    if clean_lbl:
        f_pill = _load_tr_font(int(28 * scale), bold=True)
        txt = _tr_upper(clean_lbl)
        bb = draw.textbbox((0, 0), txt, font=f_pill)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        pad_x, pad_y = int(28 * scale), int(12 * scale)
        cx = width // 2
        y0 = int(height * 0.072)
        x0 = int(cx - tw / 2 - pad_x)
        x1 = int(cx + tw / 2 + pad_x)
        y1 = int(y0 + th + pad_y * 2)
        draw.rounded_rectangle([x0, y0, x1, y1], radius=int(18 * scale), fill=(10, 16, 28, 232), outline=(245, 158, 11, 245), width=max(2, int(3 * scale)))
        draw.text((cx - tw / 2 - bb[0], y0 + pad_y - bb[1]), txt, font=f_pill, fill=(248, 250, 252, 255))

    # Crisp mobile-safe Interactive Choice A & Choice B cards (clear of right-side Shorts/Reels/TikTok UI & bottom captions!)
    if is_choice_shot and choice_a and choice_b:
        b = compute_choice_card_bounds(width, height)
        safe_l, safe_r, ch = b["safe_l"], b["safe_r"], b["card_h"]
        f_head = _load_tr_font(b["head_font_px"], bold=True)
        f_sub = _load_tr_font(b["sub_font_px"], bold=False)
        f_badge = _load_tr_font(b["badge_font_px"], bold=True)

        cards = [
            ("A", str(choice_a.get("short_label", "Seçim A")), str(choice_a.get("description", "")), (220, 38, 38), b["card_a_top"]),
            ("B", str(choice_b.get("short_label", "Seçim B")), str(choice_b.get("description", "")), (14, 165, 233), b["card_b_top"]),
        ]
        for letter, label, desc, accent_rgb, cy0 in cards:
            draw.rounded_rectangle(
                [safe_l, cy0, safe_r, cy0 + ch],
                radius=int(24 * scale),
                fill=(8, 12, 24, 242),
                outline=(*accent_rgb, 255),
                width=max(3, int(5 * scale)),
            )
            mr = int(46 * scale)
            mx = safe_l + int(24 * scale) + mr
            my = cy0 + ch // 2
            draw.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=(*accent_rgb, 255))
            lb = draw.textbbox((0, 0), letter, font=f_badge)
            draw.text(
                (mx - (lb[2] - lb[0]) / 2 - lb[0], my - (lb[3] - lb[1]) / 2 - lb[1]),
                letter,
                font=f_badge,
                fill=(255, 255, 255, 255),
            )
            tx = mx + mr + int(24 * scale)
            max_tw = safe_r - tx - int(22 * scale)
            draw.text((tx, cy0 + int(34 * scale)), _tr_upper(label)[:28], font=f_head, fill=(255, 255, 255, 255))
            words = desc.split()
            lines: list[str] = []
            cur = ""
            for w in words:
                cand = f"{cur} {w}".strip()
                if draw.textbbox((0, 0), cand, font=f_sub)[2] <= max_tw:
                    cur = cand
                else:
                    if cur:
                        lines.append(cur)
                    cur = w
            if cur:
                lines.append(cur)
            for li, ln in enumerate(lines[:2]):
                draw.text((tx, cy0 + int((112 + li * 42) * scale)), ln, font=f_sub, fill=(226, 234, 246, 255))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_png.with_suffix(".tmp.png")
    img.save(tmp, format="PNG")
    os.replace(tmp, out_png)
    return out_png


def _resample_wav_to_48k_mono(wav_path: Path, target_wav: Path, ffmpeg_bin: Path) -> Path:
    cmd = [
        str(ffmpeg_bin),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(wav_path),
        "-ar",
        "48000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(target_wav),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise RuntimeError(f"FFmpeg audio resample failed: {p.stderr[-300:]}")
    return target_wav


def _ff_escape_filter_path(path: Path) -> str:
    # Escape Windows drive colon and backslashes for FFmpeg subtitles/ass filter
    s = str(path.resolve()).replace("\\", "/")
    return s.replace(":", "\\:").replace("'", "\\'")


def render_story_episode(
    episode_spec: dict[str, Any],
    work_dir: Path,
    *,
    episode_id: str = "pilot_kayip_frekans_ep1",
    profile: str = "final",  # "animatic" (360x640, 15fps) or "final" (1080x1920, 30fps)
    voice_engine_default: str = "voxcpm2",
    voice_variant: str = "dramatik",
    use_voice_director: bool = True,
    audio_prompt_path: str | None = None,
    character_voices: dict[str, dict[str, Any]] | None = None,
    only_shot_ids: set[str] | None = None,
    force_rerender_shots: set[str] | None = None,
    unload_lemonade_first: bool = True,
    music_mood: str = "cosmic_ambient",
    settings: Settings | None = None,
    progress_cb: Callable[[str, float, str], None] | None = None,
) -> EpisodeRenderResult:
    """Produce a complete stylized 2.5D/3D Turkish interactive story episode with shot-level cache & burn-in captions."""
    t_start = time.perf_counter()
    cfg = settings or get_settings()
    ffmpeg = cfg.resolved_ffmpeg_bin
    blender = cfg.resolved_blender_bin
    scene_builder = Path(__file__).resolve().parent / "story_scene_builder.py"

    work_dir = Path(work_dir).resolve()
    shots_root = work_dir / "shots"
    audio_root = work_dir / "audio"
    export_root = work_dir / "export"
    for d in (shots_root, audio_root, export_root):
        d.mkdir(parents=True, exist_ok=True)

    if profile == "animatic":
        render_w, render_h, out_w, out_h, fps, samples = 360, 640, 360, 640, 15, 6
    else:
        # Native 1080x1920 30fps stylized EEVEE Next on RTX 3060 Ti (silky smooth 12 samples, zero shadow speckle)
        render_w, render_h, out_w, out_h, fps, samples = 1080, 1920, 1080, 1920, 30, 12

    # 1. Release Lemonade LLM VRAM if running before GPU TTS & rendering
    if unload_lemonade_first:
        try:
            from services.model_router.lemonade_client import LemonadeClient

            LemonadeClient(settings=cfg).unload_models()
        except Exception:
            pass

    voice_mgr = get_voice_manager()
    char_map = character_voices or {
        "narrator_tr": {"engine": "voxcpm2", "voice_id": "tr_voxcpm2_belgesel_erkek", "seed": 42, "speed": 1.13},
        "ece_karahan": {"engine": "voxcpm2", "voice_id": "tr_voxcpm2_hikaye_kadin", "seed": 108, "speed": 1.05},
        "deniz_kaya": {"engine": "voxcpm2", "voice_id": "tr_voxcpm2_sinema_gerilim", "seed": 307, "speed": 1.03, "voice_prompt": "gergin ve acil telsiz anonsu tonu"},
    }

    raw_shots = list(episode_spec.get("shots") or [])
    if not raw_shots:
        raise ValueError("Episode spec contains zero shots")

    # --- STAGE A: AUDIO-FIRST SYNTHESIS GROUPED BY ENGINE TO PREVENT VRAM PING-PONG ---
    shot_audio_records: list[dict[str, Any]] = []
    timeline_cursor = 0.0
    all_word_timings: list[dict[str, Any]] = []
    dialogue_segments_48k: list[np.ndarray] = []
    sfx_events: list[AudioCueEvent] = []

    prepared_audio: dict[str, dict[str, Any]] = {}
    shots_by_engine: dict[str, list[dict[str, Any]]] = {}
    for s in raw_shots:
        speaker_k = str(s.get("speaker") or "narrator_tr")
        v_cfg_k = char_map.get(speaker_k, char_map["narrator_tr"])
        eng_k = str(v_cfg_k.get("engine", voice_engine_default))
        shots_by_engine.setdefault(eng_k, []).append(s)

    # Render pure VoxCPM2 batch cleanly on single GPU
    engine_order = sorted(shots_by_engine.keys(), key=lambda e: (0 if e == "voxcpm2" else 1, e))
    synth_done = 0
    for eng_idx, batch_eng in enumerate(engine_order):
        if eng_idx > 0:
            voice_mgr.unload()
        for s in shots_by_engine[batch_eng]:
            sid = str(s["shot_id"])
            synth_done += 1
            if progress_cb:
                pct = 15.0 + (synth_done / max(1, len(raw_shots))) * 20.0
                progress_cb("Seslendirme", round(pct, 1), f"Sahne {synth_done}/{len(raw_shots)} seslendiriliyor ({sid})")
            sdir = shots_root / sid
            sdir.mkdir(parents=True, exist_ok=True)
            speaker = str(s.get("speaker") or "narrator_tr")
            emotion = str(s.get("emotion") or "calm_mystery")
            text = str(s.get("dialogue_text") or "").strip()
            v_cfg = char_map.get(speaker, char_map["narrator_tr"])

            raw_wav = sdir / "dialogue_raw.wav"
            norm_wav = sdir / "dialogue_48k.wav"

            eff_engine = str(v_cfg.get("engine", voice_engine_default))
            eff_prompt = str(v_cfg.get("audio_prompt_path") or audio_prompt_path or "") or None
            eff_prompt_text = str(v_cfg.get("prompt_text") or "") or None
            eff_voice_prompt = str(v_cfg.get("voice_prompt") or "") or None
            if use_voice_director:
                dres = synthesize_directed_performance(
                    text,
                    raw_wav,
                    engine=eff_engine,
                    voice_id=str(v_cfg.get("voice_id", "tr_narrator_cinematic")),
                    base_emotion=emotion,
                    variant=voice_variant,
                    genre=str(episode_spec.get("genre") or "mystery_thriller"),
                    seed=int(v_cfg.get("seed", 42)),
                    audio_prompt_path=eff_prompt,
                    prompt_text=eff_prompt_text,
                    voice_prompt=eff_voice_prompt,
                    voice_mgr=voice_mgr,
                )
                wav_sha = sha256_file(raw_wav)
                used_engine = str(dres.get("engine") or eff_engine)
                cache_hit_a = False
                words_local = list(dres.get("word_timings") or [])
                dur_raw = float(dres.get("duration_sec") or 1.0)
                text_norm_display = str(dres.get("text_normalized") or text)
            else:
                vres = voice_mgr.synthesize(
                    VoiceSynthesisRequest(
                        text=text,
                        language="tr",
                        engine=eff_engine,
                        voice_id=str(v_cfg.get("voice_id", "tr_narrator_cinematic")),
                        emotion=emotion,
                        seed=int(v_cfg.get("seed", 42)),
                        speed=float(v_cfg.get("speed", 1.0)) if v_cfg.get("speed") is not None else None,
                        audio_prompt_path=eff_prompt,
                        episode_id=episode_id,
                        scene_id=str(s.get("scene_id") or ""),
                        character_id=speaker,
                        allow_cache=True,
                        allow_fallback=(eff_prompt is None),
                    ),
                    output_wav=raw_wav,
                )
                wav_sha = vres.wav_sha256
                used_engine = vres.engine
                cache_hit_a = vres.cache_hit
                words_local = list(vres.word_timings or [])
                dur_raw = vres.duration_sec
                text_norm_display = vres.text_normalized

            _resample_wav_to_48k_mono(raw_wav, norm_wav, ffmpeg)
            prepared_audio[sid] = {
                "raw_wav": raw_wav,
                "norm_wav": norm_wav,
                "wav_sha": wav_sha,
                "used_engine": used_engine,
                "cache_hit_a": cache_hit_a,
                "words_local": words_local,
                "dur_raw": dur_raw,
                "text_norm_display": text_norm_display,
            }

    for i, s in enumerate(raw_shots, start=1):
        sid = str(s["shot_id"])
        sdir = shots_root / sid
        speaker = str(s.get("speaker") or "narrator_tr")
        emotion = str(s.get("emotion") or "calm_mystery")
        text = str(s.get("dialogue_text") or "").strip()
        pa = prepared_audio[sid]
        norm_wav = pa["norm_wav"]
        wav_sha = pa["wav_sha"]
        used_engine = pa["used_engine"]
        cache_hit_a = pa["cache_hit_a"]
        words_local = pa["words_local"]
        dur_raw = pa["dur_raw"]
        text_norm_display = pa["text_norm_display"]

        arr48, _ = sf.read(str(norm_wav), dtype="float32")
        if arr48.ndim > 1:
            arr48 = arr48.mean(axis=1)

        # Expressive breathing & cinematic beat pacing (preserves natural pauses & dynamic LRA!)
        pre_pad_sec = 0.03
        is_choice_hold = (
            str(s.get("framing")) == "interactive_choice_hold"
            or str(s.get("environment_key")) == "choice_split_ab"
            or "choice" in str(s.get("framing", ""))
        )
        post_pad_sec = 1.35 if is_choice_hold else (0.12 if emotion in ("gerilim", "gizem", "fısıltı", "shock", "twist") else 0.07)
        pre_pad = np.zeros(int(pre_pad_sec * 48000), dtype=np.float32)
        post_pad = np.zeros(int(post_pad_sec * 48000), dtype=np.float32)
        padded = np.concatenate([pre_pad, arr48, post_pad])
        shot_dur = round(len(padded) / 48000.0, 3)
        total_frames = max(int(fps * 1.5), round(shot_dur * fps))
        # Exact frame-aligned audio length so audio and video NEVER drift across cuts!
        exact_samples = int(round((total_frames / float(fps)) * 48000))
        if len(padded) < exact_samples:
            padded = np.concatenate([padded, np.zeros(exact_samples - len(padded), dtype=np.float32)])
        else:
            padded = padded[:exact_samples]
        exact_dur = round(total_frames / float(fps), 3)
        dialogue_segments_48k.append(padded)

        # Obtain exact word timings (native from EMA Lightning, or real Whisper word alignment if Chatterbox/Freya!)
        if not words_local:
            try:
                asr_shot = transcribe_audio(
                    norm_wav,
                    sdir / "asr_align",
                    reference_script=text,
                    language="tr",
                    device="cpu",
                    compute_type="int8",
                    word_timestamps=True,
                    allow_download=False,
                )
                for seg in asr_shot.segments:
                    if seg.words:
                        for w in seg.words:
                            words_local.append({"start": w.start, "end": w.end, "text": w.word.strip()})
            except Exception:
                pass
        if not words_local:
            toks = text_norm_display.split()
            span = max(0.3, dur_raw)
            step_w = span / max(1, len(toks))
            for wi, tok in enumerate(toks):
                words_local.append({"start": round(wi * step_w, 3), "end": round((wi + 1) * step_w, 3), "text": tok})

        # Align display caption tokens back to original Turkish orthography (e.g. prevent G2P "B" -> "BE")
        orig_toks = text.split()
        has_b_choice = any(t.strip(".,!?:;") in ("B", "b") for t in orig_toks) and not any(t.lower().strip(".,!?:;") == "be" for t in orig_toks)
        shot_words_global: list[dict[str, Any]] = []
        for idx_w, w in enumerate(words_local):
            tok_txt = str(w["text"]).strip()
            if len(words_local) == len(orig_toks):
                tok_txt = orig_toks[idx_w]
            elif has_b_choice and tok_txt.lower().strip(".,!?:;") == "be":
                tok_txt = tok_txt.replace("be", "B").replace("Be", "B").replace("BE", "B")
            gw = {
                "start": round(timeline_cursor + pre_pad_sec + float(w["start"]), 3),
                "end": round(timeline_cursor + pre_pad_sec + float(w["end"]), 3),
                "text": tok_txt,
            }
            if gw["text"]:
                shot_words_global.append(gw)
                all_word_timings.append(gw)

        # Map shot SFX cues into timeline
        cue_map = {
            "radio_click_static": "tick",
            "heartbeat_sub": "impact",
            "button_lock_beep": "tick",
            "clock_tick_heavy": "tick",
            "tension_riser": "whoosh",
            "metal_door_creak": "whoosh",
            "reveal_chime_dark": "chime",
            "dual_signal_lock": "chime",
            "sub_impact": "impact",
            "choice_chime_a": "chime",
            "choice_chime_b": "chime",
            "outro_lock_chord": "lock",
        }
        for sfx_item in (s.get("sfx") or []):
            mapped = cue_map.get(str(sfx_item.get("cue", "")), "none")
            if mapped != "none":
                sfx_events.append(
                    AudioCueEvent(
                        time_sec=round(timeline_cursor + float(sfx_item.get("at_sec", 0.2)), 3),
                        cue_type=mapped,  # type: ignore[arg-type]
                        intensity=0.68,
                        pan=0.0,
                    )
                )

        shot_audio_records.append(
            {
                "shot": s,
                "shot_dir": sdir,
                "wav_path": norm_wav,
                "wav_sha256": wav_sha,
                "voice_engine": used_engine,
                "cache_hit_audio": cache_hit_a,
                "duration_sec": exact_dur,
                "total_frames": total_frames,
                "word_timings": shot_words_global,
            }
        )
        timeline_cursor = round(timeline_cursor + exact_dur, 3)

    # CRITICAL VRAM DISCIPLINE: Unload all TTS GPU models BEFORE starting Blender EEVEE Next!
    voice_mgr.unload()

    # Write stitched full dialogue WAV
    full_dialogue = np.concatenate(dialogue_segments_48k)
    dialogue_wav = audio_root / "dialogue_master_48k.wav"
    sf.write(str(dialogue_wav), full_dialogue, 48000, subtype="PCM_16")
    total_duration_sec = round(len(full_dialogue) / 48000.0, 3)

    # --- STAGE B: INDEPENDENT PER-SHOT AI 2.5D PARALLAX OR BLENDER 3D RENDERING + SHOT CACHE ---
    rendered_artifacts: list[ShotRenderArtifact] = []
    force_set = set(force_rerender_shots or set())
    only_set = set(only_shot_ids) if only_shot_ids else None
    warmed_sdxl = False
    needs_ai_visuals = any(
        str(rec["shot"].get("render_mode") or "") == "ai_2_5d" or bool(str(rec["shot"].get("visual_prompt") or "").strip())
        for rec in shot_audio_records
    )
    if needs_ai_visuals:
        try:
            from services.model_router.lemonade_client import LemonadeClient

            LemonadeClient(settings=cfg).ensure_server_running()
        except Exception:
            pass
    _cam_to_parallax = {
        "slow_push_in": "dolly_in",
        "dolly_in": "dolly_in",
        "dolly_zoom": "dolly_zoom",
        "orbit_pan": "orbit_pan",
        "handheld_subtle": "handheld_cinematic",
        "handheld_cinematic": "handheld_cinematic",
        "crane_up": "crane_up",
        "ken_burns_parallax": "ken_burns_parallax",
    }

    for idx_ren, rec in enumerate(shot_audio_records, start=1):
        s = rec["shot"]
        sid = str(s["shot_id"])
        visual_prompt = str(s.get("visual_prompt") or "").strip()
        is_ai_2_5d = str(s.get("render_mode") or "") == "ai_2_5d" or bool(visual_prompt)
        if progress_cb:
            pct = 38.0 + ((idx_ren - 1) / max(1, len(shot_audio_records))) * 46.0
            mode_lbl = "AI 2.5D görsel üretiliyor" if is_ai_2_5d else f"3B render ediliyor ({s.get('environment_key', sid)})"
            progress_cb("Görsel üretimi", round(pct, 1), f"Sahne {idx_ren}/{len(shot_audio_records)} {mode_lbl}")
        sdir: Path = rec["shot_dir"]
        frames_dir = sdir / f"frames_{profile}"
        clip_path = sdir / f"clip_{profile}.mp4"
        poster_path = sdir / f"poster_{profile}.png"
        spec_file = sdir / f"shot_spec_{profile}.json"
        hash_file = sdir / f"shot_spec_{profile}.sha256"

        is_choice_shot_cfg = str(s.get("environment_key")) == "choice_split_ab" or "choice" in str(s.get("framing", ""))
        shot_payload = {
            "shot_id": sid,
            "environment_key": s.get("environment_key", "radio_room"),
            "framing": s.get("framing", "medium_character"),
            "camera_motion": s.get("camera_motion", "slow_push_in"),
            "lighting_preset": s.get("lighting_preset", "mountain_night_amber"),
            "emotion": s.get("emotion", "calm_mystery"),
            "speaker": s.get("speaker", "narrator_tr"),
            "clock_display": s.get("clock_display", "23:10"),
            "diegetic_label": str(s.get("diegetic_label") or ""),
            "diegetic_metric": s.get("diegetic_metric", ""),
            "overlay_version": "3.1_mobile_safe",
            "choice_sig": (
                {"a": episode_spec.get("choice_a"), "b": episode_spec.get("choice_b")}
                if is_choice_shot_cfg
                else None
            ),
            "width": render_w,
            "height": render_h,
            "fps": fps,
            "samples": samples,
            "total_frames": rec["total_frames"],
            "frames_dir": str(frames_dir),
            "resume": sid not in force_set,
        }
        if is_ai_2_5d:
            shot_payload["render_mode"] = "ai_2_5d"
            shot_payload["visual_prompt"] = visual_prompt
        spec_text = json.dumps(shot_payload, indent=2, sort_keys=True, ensure_ascii=False)
        spec_hash = hashlib.sha256(spec_text.encode("utf-8")).hexdigest()

        cache_hit_video = False
        need_render = True
        if (
            sid not in force_set
            and (only_set is None or sid not in only_set)
            and clip_path.is_file()
            and poster_path.is_file()
            and hash_file.is_file()
            and hash_file.read_text(encoding="utf-8").strip() == spec_hash
        ):
            cache_hit_video = True
            need_render = False

        t_shot0 = time.perf_counter()
        if need_render:
            rendered_via_ai_25d = False
            if is_ai_2_5d and visual_prompt:
                from engines.comfyui.hybrid_visuals import generate_lemonade_scene_image, render_2_5d_parallax_clip
                from services.model_router.lemonade_client import LemonadeClient

                ar_tag = "9:16" if out_h >= out_w else "16:9"
                ai_still = sdir / f"ai_still_{profile}.png"
                last_img_exc: Exception | None = None
                for img_try in range(2):
                    try:
                        if img_try > 0:
                            time.sleep(2.0)
                            LemonadeClient(settings=cfg).ensure_server_running()
                        generate_lemonade_scene_image(
                            visual_prompt,
                            aspect_ratio=ar_tag,
                            out_path=ai_still,
                            steps=6,
                            unload_llm_first=not warmed_sdxl,
                            settings=cfg,
                        )
                        last_img_exc = None
                        break
                    except Exception as exc:
                        last_img_exc = exc
                if last_img_exc is not None or not ai_still.is_file():
                    raise RuntimeError(
                        f"AI görsel üretimi başarısız ({sid}): {last_img_exc}. "
                        "Lemonade / SDXL-Turbo servisini kontrol edin (plastik yedek sahneye düşülmedi)."
                    )
                warmed_sdxl = True
                parallax_motion = _cam_to_parallax.get(str(s.get("camera_motion") or "").lower(), "dolly_zoom" if idx_ren == 1 else "dolly_in")
                raw_25d_mp4 = sdir / f"raw_2_5d_{profile}.mp4"
                render_2_5d_parallax_clip(
                    ai_still,
                    raw_25d_mp4,
                    duration_sec=rec["duration_sec"],
                    fps=fps,
                    motion=parallax_motion,
                    aspect_ratio=ar_tag,
                    light_sweep=True,
                    vignette=True,
                    add_grain=True,
                    ffmpeg_bin=ffmpeg,
                )
                overlay_png = _create_story_overlay_png(
                    sdir / f"overlay_{profile}.png",
                    width=out_w,
                    height=out_h,
                    diegetic_label=str(s.get("diegetic_label") or ""),
                    choice_a=episode_spec.get("choice_a"),
                    choice_b=episode_spec.get("choice_b"),
                    is_choice_shot=is_choice_shot_cfg,
                    bottom_caption_scrim=True,
                )
                tmp_clip = clip_path.with_suffix(".tmp.mp4")
                if overlay_png and overlay_png.is_file():
                    ff_cmd = [
                        str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(raw_25d_mp4), "-i", str(overlay_png),
                        "-filter_complex", (
                            f"[0:v]scale={out_w}:{out_h}:flags=lanczos,"
                            f"eq=contrast=1.07:saturation=1.13:brightness=-0.01,"
                            f"unsharp=5:5:0.4,fade=t=in:st=0:d=0.12[bg];"
                            f"[bg][1:v]overlay=0:0:format=auto,format=yuv420p[vout]"
                        ),
                        "-map", "[vout]", "-r", str(fps),
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                        str(tmp_clip),
                    ]
                    p_enc = subprocess.run(ff_cmd, capture_output=True, text=True, check=False)
                    if p_enc.returncode != 0 or not tmp_clip.is_file():
                        raise RuntimeError(f"AI 2.5D overlay encode failed for {sid}: {p_enc.stderr[-400:]}")
                    os.replace(tmp_clip, clip_path)
                else:
                    os.replace(raw_25d_mp4, clip_path)

                mid_t = round(rec["duration_sec"] * 0.5, 2)
                subprocess.run(
                    [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-ss", str(mid_t), "-i", str(clip_path), "-frames:v", "1", str(poster_path)],
                    check=False,
                )
                spec_file.write_text(spec_text, encoding="utf-8")
                hash_file.write_text(spec_hash, encoding="utf-8")
                rendered_via_ai_25d = True

            if not rendered_via_ai_25d:
                if sid in force_set and frames_dir.exists():
                    for old_f in frames_dir.glob("frame_*.png"):
                        old_f.unlink(missing_ok=True)
                spec_file.write_text(spec_text, encoding="utf-8")
                cmd_bl = [
                    str(blender),
                    "--background",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python",
                    str(scene_builder),
                    "--",
                    str(spec_file),
                ]
                p_bl = subprocess.run(cmd_bl, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
                if p_bl.returncode != 0:
                    raise RuntimeError(f"Blender render failed for shot {sid}: {p_bl.stderr[-600:] or p_bl.stdout[-600:]}")

                # Build diegetic / interactive choice RGBA overlay if needed for this shot
                is_choice_shot = str(s.get("environment_key")) == "choice_split_ab" or "choice" in str(s.get("framing", ""))
                overlay_png = _create_story_overlay_png(
                    sdir / f"overlay_{profile}.png",
                    width=out_w,
                    height=out_h,
                    diegetic_label=str(s.get("diegetic_label") or ""),
                    choice_a=episode_spec.get("choice_a"),
                    choice_b=episode_spec.get("choice_b"),
                    is_choice_shot=is_choice_shot,
                )

                # Encode independent shot MP4 (with optional Lanczos upscale & overlay compositing)
                tmp_clip = clip_path.with_suffix(".tmp.mp4")
                ff_inputs = ["-framerate", str(fps), "-i", str(frames_dir / "frame_%04d.png")]
                if overlay_png and overlay_png.is_file():
                    ff_inputs.extend(["-i", str(overlay_png)])
                    vf = f"[0:v]scale={out_w}:{out_h}:flags=lanczos[bg];[bg][1:v]overlay=0:0:format=auto,format=yuv420p[vout]"
                    ff_cmd = [
                        str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                        *ff_inputs,
                        "-filter_complex", vf,
                        "-map", "[vout]",
                        "-r", str(fps),
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                        "-pix_fmt", "yuv420p",
                        str(tmp_clip),
                    ]
                else:
                    ff_cmd = [
                        str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                        *ff_inputs,
                        "-vf", f"scale={out_w}:{out_h}:flags=lanczos,format=yuv420p",
                        "-r", str(fps),
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                        "-pix_fmt", "yuv420p",
                        str(tmp_clip),
                    ]
                p_enc = subprocess.run(ff_cmd, capture_output=True, text=True, check=False)
                if p_enc.returncode != 0 or not tmp_clip.is_file():
                    raise RuntimeError(f"Shot MP4 encode failed for {sid}: {p_enc.stderr[-400:]}")
                os.replace(tmp_clip, clip_path)

                # Extract crisp midpoint poster PNG from the composited clip
                mid_t = round(rec["duration_sec"] * 0.5, 2)
                subprocess.run(
                    [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-ss", str(mid_t), "-i", str(clip_path), "-frames:v", "1", str(poster_path)],
                    check=False,
                )
                hash_file.write_text(spec_hash, encoding="utf-8")

        render_sec = round(time.perf_counter() - t_shot0, 2)
        rendered_artifacts.append(
            ShotRenderArtifact(
                shot_id=sid,
                shot_index=int(s.get("shot_index", 0)),
                environment_key=str(s.get("environment_key", "")),
                framing=str(s.get("framing", "")),
                duration_sec=rec["duration_sec"],
                total_frames=rec["total_frames"],
                wav_path=rec["wav_path"],
                wav_sha256=rec["wav_sha256"],
                voice_engine=rec["voice_engine"],
                clip_path=clip_path,
                clip_sha256=sha256_file(clip_path),
                poster_path=poster_path,
                cache_hit_audio=rec["cache_hit_audio"],
                cache_hit_video=cache_hit_video,
                render_sec=render_sec,
                word_timings=rec["word_timings"],
            )
        )

    # Free Lemonade SDXL-Turbo VRAM cleanly before ASR/VLM QC stage
    if warmed_sdxl:
        try:
            from services.model_router.lemonade_client import LemonadeClient

            LemonadeClient(settings=cfg).unload_models()
        except Exception:
            pass

    # --- STAGE C: UNDERSCORE + FOLEY + SIDECHAIN DUCKING EBU R128 MIX ---
    if progress_cb:
        progress_cb("Kurgu ve final", 88.0, "Ses miksajı, altyazı gömme ve final H.264/AAC kodlama yapılıyor")
    stems = synthesize_soundtrack(
        audio_root / "stems",
        duration_sec=total_duration_sec,
        seed=709,
        mood=music_mood or "cosmic_ambient",
        cue_events=sfx_events,
    )
    mixed_wav = audio_root / "mixed_master_48k.wav"
    mix_res = mix_audio_stems(
        stems.music_path,
        mixed_wav,
        duration_sec=total_duration_sec,
        narration_wav=dialogue_wav,
        sfx_wav=stems.sfx_path,
        target_i_lufs=-14.5,
        target_tp_db=-1.8,
        target_lra_lu=7.0,
        ffmpeg_bin=ffmpeg,
    )

    # --- STAGE D: TURKISH ASS BURN-IN CAPTIONS + SRT/VTT ---
    ass_path = export_root / "captions_tr.ass"
    export_styled_ass(
        all_word_timings,
        ass_path,
        play_res_x=out_w,
        play_res_y=out_h,
        font_size=int(68 * (out_w / 1080.0)),
        max_words_per_cue=3,
        margin_v=int(430 * (out_h / 1920.0)),
        margin_l=int(90 * (out_w / 1080.0)),
        margin_r=int(148 * (out_w / 1080.0)),
    )
    # Build standard SRT & VTT from shot dialogue segments too
    asr_segs: list[ASRSegment] = []
    cur_t = 0.0
    for idx_s, rec in enumerate(shot_audio_records, start=1):
        asr_segs.append(
            ASRSegment(
                id=idx_s,
                start=round(cur_t + 0.15, 3),
                end=round(cur_t + rec["duration_sec"] - 0.15, 3),
                text=str(rec["shot"].get("dialogue_text", "")),
            )
        )
        cur_t += rec["duration_sec"]
    cues = build_safe_subtitle_cues(asr_segs, max_chars_per_line=34, max_lines=2)
    srt_path, vtt_path = export_srt_and_vtt(cues, export_root, stem="subtitles_tr")

    # --- STAGE E: CONCATENATE ALL SHOT CLIPS + BURN IN TURKISH CAPTIONS + MUX FINAL MASTER MP4 ---
    concat_list = export_root / f"concat_{profile}.txt"
    concat_lines = [f"file '{str(a.clip_path.resolve()).replace(chr(92), '/')}'" for a in rendered_artifacts]
    concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    stitched_silent = export_root / f"stitched_silent_{profile}.mp4"
    p_cat = subprocess.run(
        [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(stitched_silent)],
        capture_output=True,
        text=True,
        check=False,
    )
    if p_cat.returncode != 0 or not stitched_silent.is_file():
        raise RuntimeError(f"Shot concat failed: {p_cat.stderr[-400:]}")

    master_mp4 = export_root / ("animatic.mp4" if profile == "animatic" else "master.mp4")
    tmp_master = master_mp4.with_suffix(".tmp.mp4")
    escaped_ass = _ff_escape_filter_path(ass_path)
    final_cmd = [
        str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(stitched_silent),
        "-i", str(mixed_wav),
        "-vf", f"ass='{escaped_ass}',format=yuv420p",
        "-map", "0:v:0", "-map", "1:a:0",
        "-r", str(fps), "-fps_mode", "cfr",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-profile:v", "high", "-level:v", "4.2",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        "-shortest",
        str(tmp_master),
    ]
    p_fin = subprocess.run(final_cmd, capture_output=True, text=True, check=False)
    if p_fin.returncode != 0 or not tmp_master.is_file():
        raise RuntimeError(f"Final story master encode failed: {p_fin.stderr[-500:]}")
    os.replace(tmp_master, master_mp4)

    # Measure FINAL AAC loudness & true peak directly on master.mp4 (never trust pre-AAC WAV alone!)
    final_aac_loudness = measure_ebur128_loudness(master_mp4, ffmpeg_bin=ffmpeg)
    final_lufs = final_aac_loudness.integrated_lufs if final_aac_loudness.integrated_lufs is not None else mix_res.loudness.integrated_lufs
    final_tp = final_aac_loudness.true_peak_dbfs if final_aac_loudness.true_peak_dbfs is not None else mix_res.loudness.true_peak_dbfs

    # Extract hero cover poster from shot 5 (Ece ECU) or shot 1 (Radio Room)
    poster_png = export_root / "poster.png"
    hero_t = min(max(1.5, total_duration_sec * 0.25), max(1.5, total_duration_sec - 2.0))
    subprocess.run(
        [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-ss", str(round(hero_t, 2)), "-i", str(master_mp4), "-frames:v", "1", str(poster_png)],
        check=False,
    )

    elapsed_sec = round(time.perf_counter() - t_start, 2)
    summary_manifest = {
        "episode_id": episode_id,
        "title": str(episode_spec.get("title", "")),
        "profile": profile,
        "source_resolution": f"{render_w}x{render_h}",
        "output_resolution": f"{out_w}x{out_h}",
        "fps": fps,
        "total_duration_sec": total_duration_sec,
        "master_mp4": str(master_mp4),
        "master_sha256": sha256_file(master_mp4),
        "loudness_lufs": final_lufs,
        "true_peak_dbtp": final_tp,
        "lra_lu": final_aac_loudness.loudness_range_lu,
        "wav_pre_aac_lufs": mix_res.loudness.integrated_lufs,
        "wav_pre_aac_true_peak_dbtp": mix_res.loudness.true_peak_dbfs,
        "elapsed_sec": elapsed_sec,
        "shots": [
            {
                **{k: (str(v) if isinstance(v, Path) else v) for k, v in asdict(a).items() if k != "word_timings"},
                "words_count": len(a.word_timings),
            }
            for a in rendered_artifacts
        ],
    }
    (export_root / f"episode_manifest_{profile}.json").write_text(
        json.dumps(summary_manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    return EpisodeRenderResult(
        episode_id=episode_id,
        title=str(episode_spec.get("title", "")),
        profile=profile,
        source_resolution=f"{render_w}x{render_h}",
        output_resolution=f"{out_w}x{out_h}",
        fps=fps,
        total_duration_sec=total_duration_sec,
        master_mp4=master_mp4,
        master_sha256=sha256_file(master_mp4),
        poster_png=poster_png,
        ass_path=ass_path,
        srt_path=srt_path,
        vtt_path=vtt_path,
        dialogue_wav=dialogue_wav,
        mixed_wav=mixed_wav,
        loudness_lufs=final_lufs,
        true_peak_dbtp=final_tp,
        shots=rendered_artifacts,
        elapsed_sec=elapsed_sec,
    )
