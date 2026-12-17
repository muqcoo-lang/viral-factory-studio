"""AI Video Editor & SFX Post-Production Engine (v7.0).

Responsibilities:
- Plans an explicit, inspectable Edit Decision List (`edit_plan.json`) tailored to genre/pacing/mood
- Places timed broadcast SFX cues (`whoosh`, `riser`, `impact`, `pop`, `paper_flip`, `sub_drop`, `camera_shutter`)
  via `services/audio/sfx_engine.py:build_sfx_track()`
- Applies cinematic FFmpeg color grading (`filmic_warm`, `noir_contrast`, `vibrant_social`, `documentary_neutral`, `anime_pop`)
- Mixes Voiceover (-16 LUFS loudnorm) + Sidechain-Ducked Ambient BGM + Timed SFX Stem cleanly without clipping
- Burns crisp bottom-third ASS subtitles (3-5 words per cue, zero center-screen clutter)
- Supports fast `EDIT_ONLY` re-editing when Surgical QC or Telegram feedback requests edit/audio/color/SFX changes!
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from services.audio.sfx_engine import build_sfx_track
from services.video_engine.enhancement import probe_video_stream
from vf_core.config import get_settings

COLOR_GRADE_FILTERS: dict[str, str] = {
    "filmic_warm": "eq=contrast=1.06:saturation=1.08:brightness=0.01,colorbalance=rs=0.03:gs=0.01:bs=-0.03,unsharp=5:5:0.45:5:5:0.0",
    "noir_contrast": "eq=contrast=1.14:saturation=0.82:brightness=-0.02,colorbalance=bs=0.04:rs=-0.02,unsharp=5:5:0.5:5:5:0.0",
    "vibrant_social": "eq=contrast=1.08:saturation=1.18:brightness=0.02,unsharp=5:5:0.55:5:5:0.0",
    "documentary_neutral": "eq=contrast=1.04:saturation=1.02,unsharp=5:5:0.35:5:5:0.0",
    "anime_pop": "eq=contrast=1.09:saturation=1.22:brightness=0.01,unsharp=5:5:0.6:5:5:0.0",
}

PACING_PROFILES: dict[str, dict[str, Any]] = {
    "fast_viral": {"label_tr": "Hızlı Viral Kurgu", "sfx_gain_db": -9.0, "bgm_volume": 0.20, "trim_tail_sec": 0.08},
    "cinematic_drama": {"label_tr": "Sinematik Dramatik Kurgu", "sfx_gain_db": -10.5, "bgm_volume": 0.24, "trim_tail_sec": 0.0},
    "broadcast_clean": {"label_tr": "Temiz Yayın / Haber / Belgesel", "sfx_gain_db": -12.0, "bgm_volume": 0.16, "trim_tail_sec": 0.0},
}


def build_ai_edit_plan(
    *,
    scenes: list[dict[str, Any]],
    studio_id: str = "realistic_video",
    room_type: str = "trend_research",
    sub_genre: str = "",
    color_grade: str | None = None,
    pacing_profile: str | None = None,
    enable_sfx: bool = True,
    scene_durations: list[float] | None = None,
    feedback_adjustments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build deterministic, editable AI Edit Decision List with timed SFX cues & color grade."""
    adj = dict(feedback_adjustments or {})
    # Surgical QC / Telegram feedback overrides take PRIORITY over initial presets!
    if adj.get("color_grade") in COLOR_GRADE_FILTERS:
        grade = str(adj["color_grade"])
    elif color_grade and color_grade in COLOR_GRADE_FILTERS:
        grade = color_grade
    elif studio_id == "2d_animation":
        grade = "anime_pop"
    elif sub_genre in ("haber", "belgesel"):
        grade = "documentary_neutral"
    elif room_type in ("series_studio", "interactive_story"):
        grade = "noir_contrast" if "gerilim" in sub_genre.lower() else "filmic_warm"
    else:
        grade = "vibrant_social"

    if adj.get("pacing_profile") in PACING_PROFILES:
        pacing = str(adj["pacing_profile"])
    elif pacing_profile and pacing_profile in PACING_PROFILES:
        pacing = pacing_profile
    elif room_type in ("series_studio", "interactive_story"):
        pacing = "cinematic_drama"
    elif sub_genre in ("haber", "belgesel"):
        pacing = "broadcast_clean"
    else:
        pacing = "fast_viral"

    p_cfg = PACING_PROFILES[pacing]
    sfx_gain_db = float(adj.get("sfx_gain_db", p_cfg["sfx_gain_db"]))
    bgm_volume = float(adj.get("bgm_volume", p_cfg["bgm_volume"]))
    loudnorm_i = float(adj.get("loudnorm_lufs", -16.0))
    enable_subtitles = bool(adj.get("enable_subtitles", True))

    sfx_events: list[dict[str, Any]] = []
    t_cursor = 0.0
    for idx, sc in enumerate(scenes):
        if scene_durations and idx < len(scene_durations) and float(scene_durations[idx]) > 0.2:
            dur = float(scene_durations[idx])
        else:
            dur = max(1.5, float(sc.get("duration_sec") or 3.5))
        if enable_sfx:
            cue = str(sc.get("sfx_cue") or "").strip().lower()
            if not cue:
                if idx == 0:
                    cue = "impact"
                elif idx == len(scenes) - 1:
                    cue = "sub_drop"
                elif sub_genre in ("haber", "belgesel") and idx == 1:
                    cue = "paper_flip"
                elif idx == len(scenes) - 2:
                    cue = "riser"
                else:
                    cue = "whoosh"
            sfx_events.append(
                {
                    "sfx": cue,
                    "at_sec": round(t_cursor + (0.08 if idx == 0 else 0.0), 3),
                    "gain_db": sfx_gain_db + (1.0 if idx == 0 else 0.0),
                    "pan": 0.0,
                    "scene_index": idx,
                }
            )
        t_cursor += dur

    return {
        "version": "7.0",
        "pacing_profile": pacing,
        "pacing_label_tr": p_cfg["label_tr"],
        "color_grade": grade,
        "color_filter": COLOR_GRADE_FILTERS[grade],
        "enable_sfx": bool(enable_sfx),
        "sfx_events": sfx_events,
        "bgm_volume": round(max(0.05, min(0.45, bgm_volume)), 3),
        "loudnorm_lufs": loudnorm_i,
        "enable_subtitles": enable_subtitles,
        "total_planned_duration_sec": round(t_cursor, 2),
        "adjustments_applied": adj,
    }


def apply_ai_edit(
    *,
    scene_clips: list[Path],
    edit_plan: dict[str, Any],
    output_path: Path,
    target_w: int = 1080,
    target_h: int = 1920,
    fps_out: int = 24,
    voice_audio_path: Path | None = None,
    bgm_audio_path: Path | None = None,
    subtitle_path: Path | None = None,
    container_format: str = "mp4",
    target_duration_sec: float | None = None,
    scene_target_durations: list[float] | None = None,
) -> dict[str, Any]:
    """Execute full AI post-production: color grade + duration-synced cuts + SFX stem + ducked BGM + loudnorm + ASS subtitles."""
    if not scene_clips:
        raise ValueError("AI Editör için sahne klibi bulunamadı.")

    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    ffprobe = str(get_settings().resolved_ffprobe_bin)
    work_dir = output_path.parent / f"_ai_edit_{int(time.time() * 1000) % 1000000}"
    work_dir.mkdir(parents=True, exist_ok=True)

    # Save inspectable edit plan beside output
    plan_file = output_path.parent / "edit_plan.json"
    tmp_p = plan_file.with_suffix(".json.tmp")
    tmp_p.write_text(json.dumps(edit_plan, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_p, plan_file)

    color_expr = str(edit_plan.get("color_filter") or COLOR_GRADE_FILTERS["documentary_neutral"])

    # 1. Normalize, time-align to scene audio duration, & color-grade every scene clip uniformly
    norm_clips: list[Path] = []
    actual_scene_durs: list[float] = []
    for i, clip in enumerate(scene_clips):
        nc = work_dir / f"graded_{i:03d}.mp4"
        raw_meta = probe_video_stream(clip)
        raw_dur = float(raw_meta.get("video_duration_sec") or raw_meta.get("duration_sec") or 0.0)
        tgt = (
            float(scene_target_durations[i])
            if scene_target_durations and i < len(scene_target_durations) and scene_target_durations[i]
            else 0.0
        )

        time_filters: list[str] = []
        trim_args: list[str] = []
        if tgt >= 0.5 and raw_dur > 0.2:
            ratio = tgt / raw_dur
            if ratio < 0.72:
                time_filters.append("setpts=0.78*PTS")
            elif ratio <= 1.45:
                time_filters.append(f"setpts={ratio:.4f}*PTS")
            else:
                slow_dur = raw_dur * 1.40
                pad_sec = max(0.05, tgt - slow_dur + 0.12)
                time_filters.append(f"setpts=1.4000*PTS,tpad=stop_mode=clone:stop_duration={pad_sec:.3f}")
            trim_args = ["-t", f"{tgt:.3f}"]

        tf_prefix = (",".join(time_filters) + ",") if time_filters else ""
        vf = (
            f"{tf_prefix}scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h},setsar=1,fps={fps_out},{color_expr},format=yuv420p"
        )
        ok = False
        last_err = ""
        for cargs in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"], ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]):
            p = subprocess.run(
                [ffmpeg, "-y", "-i", str(clip), "-vf", vf, *trim_args, "-an", *cargs, str(nc)],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            last_err = p.stderr[-400:] if p.stderr else ""
            if p.returncode == 0 and nc.is_file() and nc.stat().st_size > 500:
                ok = True
                break
        if not ok:
            raise RuntimeError(f"AI Editör sahne renk/ölçekleme hatası ({clip.name}): {last_err}")
        norm_clips.append(nc)
        nc_meta = probe_video_stream(nc)
        actual_scene_durs.append(float(nc_meta.get("video_duration_sec") or nc_meta.get("duration_sec") or tgt or 2.0))

    # 2. Concatenate graded video stream
    concat_list = work_dir / "concat.txt"
    concat_list.write_text("\n".join(f"file '{c.resolve().as_posix()}'" for c in norm_clips), encoding="utf-8")
    video_only = work_dir / "edited_video.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(video_only)],
        capture_output=True,
        check=True,
        timeout=180,
    )

    video_dur = float(probe_video_stream(video_only).get("duration_sec") or 0.0)
    voice_dur = 0.0
    if voice_audio_path and voice_audio_path.is_file():
        pr = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(voice_audio_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        try:
            voice_dur = float((pr.stdout or "0").strip())
        except ValueError:
            voice_dur = 0.0

    # STRICT A/V SYNC RULE: master audio duration MUST NEVER exceed video stream duration!
    final_dur = max(1.0, video_dur if video_dur > 0.5 else max(voice_dur, float(target_duration_sec or 1.5)))

    # 3. Synthesize & mix timed SFX stem via services/audio/sfx_engine.py
    sfx_wav: Path | None = None
    sfx_info: dict[str, Any] = {"event_count": 0}
    if edit_plan.get("enable_sfx") and edit_plan.get("sfx_events"):
        sfx_out = work_dir / "sfx_stem.wav"
        sfx_info = build_sfx_track(
            events=list(edit_plan["sfx_events"]),
            total_duration_sec=final_dur,
            out_wav=sfx_out,
            channels=2,
        )
        if sfx_out.is_file() and sfx_out.stat().st_size > 1000:
            sfx_wav = sfx_out

    # 4. Broadcast Audio Mix: Voice (loudnorm) + Ducked BGM + Timed SFX Stem
    mixed_audio = work_dir / "mixed_master.m4a"
    loud_i = float(edit_plan.get("loudnorm_lufs") or -16.0)
    bgm_vol = float(edit_plan.get("bgm_volume") or 0.20)

    has_vox = bool(voice_audio_path and voice_audio_path.is_file())
    has_bgm = bool(bgm_audio_path and bgm_audio_path.is_file())
    has_sfx = bool(sfx_wav and sfx_wav.is_file())

    if has_vox and has_bgm and has_sfx:
        subprocess.run(
            [
                ffmpeg, "-y",
                "-i", str(voice_audio_path),
                "-stream_loop", "-1", "-i", str(bgm_audio_path),
                "-i", str(sfx_wav),
                "-filter_complex",
                f"[0:a]loudnorm=I={loud_i}:TP=-1.5:LRA=10,aformat=channel_layouts=stereo[vox];"
                f"[1:a]volume={bgm_vol},aformat=channel_layouts=stereo[bgm];"
                f"[bgm][vox]sidechaincompress=threshold=0.02:ratio=6:attack=35:release=320[ducked];"
                f"[2:a]aformat=channel_layouts=stereo,volume=0.85[sfx];"
                f"[vox][ducked][sfx]amix=inputs=3:duration=longest:dropout_transition=2:normalize=0,alimiter=limit=0.92[aout]",
                "-map", "[aout]", "-t", f"{final_dur:.2f}",
                "-c:a", "aac", "-b:a", "192k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    elif has_vox and has_sfx:
        subprocess.run(
            [
                ffmpeg, "-y",
                "-i", str(voice_audio_path),
                "-i", str(sfx_wav),
                "-filter_complex",
                f"[0:a]loudnorm=I={loud_i}:TP=-1.5:LRA=10,aformat=channel_layouts=stereo[vox];"
                f"[1:a]aformat=channel_layouts=stereo,volume=0.85[sfx];"
                f"[vox][sfx]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.92[aout]",
                "-map", "[aout]", "-t", f"{final_dur:.2f}",
                "-c:a", "aac", "-b:a", "192k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    elif has_vox and has_bgm:
        subprocess.run(
            [
                ffmpeg, "-y",
                "-i", str(voice_audio_path),
                "-stream_loop", "-1", "-i", str(bgm_audio_path),
                "-filter_complex",
                f"[0:a]loudnorm=I={loud_i}:TP=-1.5:LRA=10[vox];"
                f"[1:a]volume={bgm_vol}[bgm];"
                f"[bgm][vox]sidechaincompress=threshold=0.02:ratio=6:attack=35:release=320[ducked];"
                f"[vox][ducked]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "[aout]", "-t", f"{final_dur:.2f}",
                "-c:a", "aac", "-b:a", "192k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    elif has_vox:
        subprocess.run(
            [
                ffmpeg, "-y", "-i", str(voice_audio_path),
                "-af", f"loudnorm=I={loud_i}:TP=-1.5:LRA=10,apad",
                "-t", f"{final_dur:.3f}",
                "-c:a", "aac", "-b:a", "192k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    elif has_sfx:
        subprocess.run(
            [ffmpeg, "-y", "-i", str(sfx_wav), "-t", f"{final_dur:.2f}", "-c:a", "aac", "-b:a", "192k", str(mixed_audio)],
            capture_output=True,
            check=True,
            timeout=120,
        )
    else:
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", "-t", f"{final_dur:.2f}", "-c:a", "aac", "-b:a", "128k", str(mixed_audio)],
            capture_output=True,
            check=True,
            timeout=60,
        )

    # 5. Subtitle burn-in & final container encode
    vf_final: list[str] = []
    use_subs = bool(edit_plan.get("enable_subtitles", True)) and bool(subtitle_path and subtitle_path.is_file())
    if use_subs and subtitle_path is not None:
        esc = str(subtitle_path.resolve()).replace("\\", "/").replace(":", "\\:")
        vf_final = ["-vf", f"subtitles='{esc}'"]

    fmt = (container_format or "mp4").strip().lower()
    if fmt == "webm":
        vcodec_choices = [["-c:v", "libvpx-vp9", "-crf", "28", "-b:v", "0"]]
        acodec_args = ["-c:a", "libopus", "-b:a", "128k"]
    else:
        vcodec_choices = [
            ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"],
            ["-c:v", "libx264", "-preset", "medium", "-crf", "18"],
        ]
        acodec_args = ["-c:a", "aac", "-b:a", "192k"]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    faststart = ["-movflags", "+faststart"] if fmt in ("mp4", "mov") else []

    last_err = ""
    for cargs in vcodec_choices:
        cmd = [
            ffmpeg, "-y",
            "-i", str(video_only),
            "-i", str(mixed_audio),
            *vf_final,
            "-map", "0:v:0", "-map", "1:a:0",
            *cargs,
            "-pix_fmt", "yuv420p",
            *acodec_args,
            "-t", f"{final_dur:.3f}",
            "-shortest",
            *faststart,
            str(output_path),
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
        last_err = p.stderr[-500:] if p.stderr else ""
        if p.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 2000:
            break
    else:
        raise RuntimeError(f"AI Editör final render başarısız: {last_err}")

    return {
        "ok": True,
        "output_path": str(output_path),
        "edit_plan_path": str(plan_file),
        "color_grade": edit_plan["color_grade"],
        "pacing_profile": edit_plan["pacing_profile"],
        "sfx_event_count": int(sfx_info.get("event_count") or 0),
        "has_subtitles": use_subs,
        "has_voiceover": has_vox,
        "actual_scene_durations": actual_scene_durs,
        "meta": probe_video_stream(output_path),
    }
