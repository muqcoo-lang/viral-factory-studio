"""Multi-engine (2D Motion / 3D Blender / AI 2.5D / Hybrid) Studio Video Producer for pre-approved plans."""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from services.media import comfy_scene
from services.media.editorial import VISUAL_STYLE_MAP, Approved
from services.media.moneyprinter import finish_studio_video
from services.media.uploader import import_manual_video
from services.model_router.lemonade_client import LemonadeClient
from services.voice.engine import get_voice_manager
from vf_core.db import db_session
from vf_core.models import VoiceProfile

_BUILTIN_VOXCPM2_IDS = frozenset(
    {
        "tr_voxcpm2_belgesel_erkek",
        "tr_voxcpm2_hikaye_kadin",
        "tr_voxcpm2_sinema_gerilim",
        "tr_voxcpm2_podcast_samimi",
    }
)

_PARALLAX_MOTIONS: tuple[str, ...] = (
    "dolly_zoom",
    "dolly_in",
    "orbit_pan",
    "crane_up",
    "ken_burns_parallax",
)

_STYLE_LABELS_TR: dict[str, str] = {
    "2d_motion": "2D Hareketli Grafik",
    "3d_blender": "3D Blender Animasyon",
    "ai_2_5d": "AI Sinematik 2.5D",
    "hybrid": "Hibrit 2D/2.5D/3D",
}


def _resolve_scene_engine(scene: dict[str, Any], plan_style: str, idx: int) -> str:
    raw = str(scene.get("render_engine") or "auto").strip()
    if raw in ("2d_motion", "ai_2_5d", "3d_blender"):
        return raw
    base = VISUAL_STYLE_MAP.get(plan_style, "ai_2_5d")
    if base in ("2d_motion", "ai_2_5d", "3d_blender"):
        return base
    return "ai_2_5d" if idx % 2 == 0 else "2d_motion"


def _pick_auto_blender_env(topic: str) -> str:
    try:
        from services.media.unified_cinema import detect_topic_domain

        domain = detect_topic_domain(topic)
    except Exception:
        domain = "tech_editorial"
    return {
        "ocean_mariana": "ocean_abyss_sub",
        "space_eclipse": "space_eclipse_totality",
        "cinema_biography": "cinema_bio_projector",
        "history_drama": "history_period_horizon",
    }.get(domain, "tech_editorial_stage")


def produce(job_id: str, payload: dict[str, Any], settings: Any, progress: Any) -> dict[str, Any]:
    """Render an approved multi-scene editorial plan using user-selected 2D / 3D / AI 2.5D / Hybrid engines."""
    from engines.animation2d.broadcast_2d import render_broadcast_2d_scene
    from engines.comfyui.hybrid_visuals import generate_lemonade_scene_image, render_2_5d_parallax_clip
    from engines.editing.viral_captions import build_viral_word_ass, burn_viral_captions_and_badge
    from routers.story_voice import VoiceSynthAPIRequest, api_voice_director_synthesize
    from services.audio.sfx_engine import build_sfx_track, ensure_sfx_library
    from services.gpu_orchestrator import prepare_gpu_for_tts
    from services.voice.mastering import apply_broadcast_voice_chain

    topic = str(payload["topic_title"]).strip()
    profile_id = str(payload["studio_voice_profile_id"]).strip()

    is_builtin = profile_id.startswith("builtin:")
    if is_builtin:
        vid = profile_id.split(":", 1)[1].strip()
        if vid not in _BUILTIN_VOXCPM2_IDS:
            raise ValueError(f"Geçersiz yerleşik VoxCPM2 ses kimliği: {vid}")
    else:
        with db_session() as db:
            p = db.get(VoiceProfile, profile_id)
            if not p or p.revoked_at or not p.consent_confirmed or p.engine_name != "voxcpm2":
                raise ValueError("Seçilen VoxCPM2 ses profili artık kullanılamıyor.")

    plan = Approved.model_validate(payload.get("approved_plan"))
    scenes = [x.model_dump() for x in plan.scenes]
    if plan.hook.strip():
        first_narr = scenes[0]["narration"].strip()
        hook_clean = plan.hook.strip()
        if hook_clean.lower() not in first_narr.lower():
            scenes[0]["narration"] = f"{hook_clean} {first_narr}"

    eff_style = VISUAL_STYLE_MAP.get(plan.visual_style, "ai_2_5d")
    aspect_ratio = plan.aspect_ratio or "9:16"
    target_w, target_h = (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)
    fps = 30

    work = settings.resolved_media_root / "work" / job_id / "storyboard"
    work.mkdir(parents=True, exist_ok=True)
    staging = settings.app_root / "media" / "uploads" / "_staging"
    staging.mkdir(parents=True, exist_ok=True)

    progress(4.0, "Onaylanan sahne planı ve GPU belleği hazırlanıyor")
    try:
        comfy_scene.request("/free", {"unload_models": True, "free_memory": True})
    except OSError:
        pass
    try:
        LemonadeClient(settings=settings).unload_models()
    except Exception:
        pass
    prepare_gpu_for_tts("voxcpm2")

    ff = str(settings.resolved_ffmpeg_bin)
    resolved_engines = [_resolve_scene_engine(s, eff_style, i) for i, s in enumerate(scenes)]
    for s, eng in zip(scenes, resolved_engines):
        s["resolved_engine"] = eng
        s["voice_profile_id"] = profile_id
        s["engine"] = "voxcpm2"

    (work / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")

    with tempfile.TemporaryDirectory(dir=work) as tmp:
        td = Path(tmp)

        # Stage 1: Synthesize all Turkish narrations with locked VoxCPM2 while GPU is dedicated to TTS
        audio_pcm_chunks: list[bytes] = []
        word_timings: list[dict[str, Any]] = []
        sfx_events: list[dict[str, Any]] = []
        cursor_sec = 0.0

        try:
            emotion_arg = "dogal_anlatici" if plan.delivery == "reference" else plan.delivery
            genre_arg = "educational" if plan.delivery == "reference" else "selected_delivery"

            for idx, s in enumerate(scenes):
                progress(12.0 + idx * (28.0 / max(1, len(scenes))), f"Sahne {idx + 1}/{len(scenes)} · VoxCPM2 seslendirme")
                with db_session() as db:
                    voice_res = api_voice_director_synthesize(
                        VoiceSynthAPIRequest(
                            text=s["narration"],
                            voice_profile_id=profile_id,
                            engine="voxcpm2",
                            genre=genre_arg,
                            emotion=emotion_arg,
                            broadcast_master=False,
                        ),
                        _actor="studio",
                        db=db,
                    )
                raw_pcm = subprocess.check_output(
                    [ff, "-v", "error", "-i", str(voice_res["wav_path"]), "-ar", "48000", "-ac", "1", "-f", "s16le", "-"]
                )
                # 48kHz mono 16-bit @ 30fps = 3200 bytes/frame
                bytes_per_frame = 3200
                pad_tail_frames = 8
                frames = math.ceil(len(raw_pcm) / bytes_per_frame) + pad_tail_frames
                audio_pcm_chunks.append(raw_pcm.ljust(frames * bytes_per_frame, b"\0"))
                s["frames"] = frames
                sc_dur = round(frames / float(fps), 3)
                s["duration_sec"] = sc_dur

                # Build word timings for animated caption highlight
                raw_words = voice_res.get("word_timings") or []
                if raw_words:
                    for wt in raw_words:
                        word_timings.append(
                            {
                                "start": round(cursor_sec + float(wt["start"]), 3),
                                "end": round(cursor_sec + float(wt["end"]), 3),
                                "text": str(wt["text"]).strip(),
                            }
                        )
                else:
                    speech_dur = max(0.6, len(raw_pcm) / 96000.0)
                    toks = s["narration"].split()
                    step = speech_dur / max(1, len(toks))
                    for wi, tok in enumerate(toks):
                        word_timings.append(
                            {
                                "start": round(cursor_sec + wi * step, 3),
                                "end": round(cursor_sec + (wi + 1) * step, 3),
                                "text": tok,
                            }
                        )

                sfx_events.append(
                    {
                        "sfx": "impact" if idx == 0 else "whoosh",
                        "at_sec": round(cursor_sec + (0.04 if idx == 0 else 0.0), 3),
                        "gain_db": -12.0 if idx == 0 else -15.0,
                    }
                )
                cursor_sec += sc_dur
        finally:
            get_voice_manager().unload("voxcpm2")
            try:
                import gc
                import torch

                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

        # Stage 2A: Warm batch generation for all AI 2.5D stills via Lemonade SDXL-Turbo
        warmed_sdxl = False
        try:
            for idx, (s, eng) in enumerate(zip(scenes, resolved_engines)):
                if eng != "ai_2_5d":
                    continue
                progress(42.0 + idx * 4.0, f"Sahne {idx + 1}/{len(scenes)} · AI 2.5D kare üretiliyor")
                still_out = td / f"ai_still_{idx}.png"
                generate_lemonade_scene_image(
                    s["image_prompt"],
                    aspect_ratio=aspect_ratio,
                    out_path=still_out,
                    steps=6,
                    unload_llm_first=not warmed_sdxl,
                    settings=settings,
                )
                warmed_sdxl = True
        finally:
            if warmed_sdxl:
                try:
                    LemonadeClient(settings=settings).unload_models()
                except Exception:
                    pass

        # Stage 2B: Render each scene with its true selected visual engine (2D / 3D Blender / AI 2.5D)
        scene_clips: list[Path] = []
        for idx, (s, eng) in enumerate(zip(scenes, resolved_engines)):
            progress(58.0 + idx * (20.0 / max(1, len(scenes))), f"Sahne {idx + 1}/{len(scenes)} · {_STYLE_LABELS_TR.get(eng, eng)}")
            clip_out = td / f"clip_{idx}.mp4"
            sc_dur = float(s["duration_sec"])
            frames = int(s["frames"])

            if eng == "2d_motion":
                render_broadcast_2d_scene(
                    {
                        "template": s.get("template_2d") or "news_brief",
                        "title": (s.get("on_screen_label") or topic)[:60],
                        "subtitle": s["narration"][:120],
                        "accent_hex": "#F59E0B",
                        "source_badge": "",
                        "visual_data": s.get("visual_data") or {},
                    },
                    clip_out,
                    duration_sec=sc_dur,
                    fps=fps,
                    aspect_ratio=aspect_ratio,
                    brand_kit={"accent_hex": "#F59E0B"},
                    preset="veryfast",
                )
            elif eng == "3d_blender":
                from engines.blender.renderer import render_scene
                from engines.blender.templates import generate_scene_dsl

                if plan.template != "auto_topic":
                    dsl = generate_scene_dsl(
                        plan.template,
                        brief=s["image_prompt"],
                        seed=int(job_id[:7], 16) + idx,
                        title=(s.get("on_screen_label") or topic)[:60],
                        duration_sec=max(3, math.ceil(sc_dur)),
                        fps=24,
                        render_profile="balanced",
                        resolution=(target_w, target_h),
                    )
                    res_bl = render_scene(
                        dsl,
                        td / f"blender_{idx}",
                        blender_bin=settings.resolved_blender_bin,
                        end_frame=math.ceil(sc_dur * 24),
                        resume=False,
                    )
                    first_f = res_bl.frame_files[0]
                    start_num = int(first_f.stem.split("_")[-1])
                    raw_frames_dir = res_bl.frames_dir
                else:
                    env_key = _pick_auto_blender_env(topic)
                    bl_dir = td / f"blender_story_{idx}"
                    bl_dir.mkdir(parents=True, exist_ok=True)
                    frames_dir = bl_dir / "frames"
                    spec_path = bl_dir / "shot_spec.json"
                    spec_path.write_text(
                        json.dumps(
                            {
                                "shot_id": f"sc_{idx + 1:02d}",
                                "environment_key": env_key,
                                "framing": "wide_establishing" if idx == 0 else "medium_character",
                                "camera_motion": "slow_push_in" if idx % 2 == 0 else "crane_up",
                                "lighting_preset": "editorial_ice_amber",
                                "emotion": s.get("emotion") or "merak",
                                "speaker": "narrator_tr",
                                "diegetic_label": (s.get("on_screen_label") or "")[:24],
                                "diegetic_metric": "",
                                "overlay_version": "3.1_mobile_safe",
                                "width": target_w,
                                "height": target_h,
                                "fps": 24,
                                "samples": 12,
                                "total_frames": max(48, math.ceil(sc_dur * 24)),
                                "frames_dir": str(frames_dir),
                                "resume": False,
                            },
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    scene_builder = Path(__file__).resolve().parents[2] / "engines" / "blender" / "story_scene_builder.py"
                    subprocess.run(
                        [
                            str(settings.resolved_blender_bin),
                            "--background",
                            "--factory-startup",
                            "--disable-autoexec",
                            "--python",
                            str(scene_builder),
                            "--",
                            str(spec_path),
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    rendered_pngs = sorted(frames_dir.glob("frame_*.png"))
                    if not rendered_pngs:
                        raise RuntimeError(f"Blender 3D sahne karesi üretmedi (sahne {idx + 1}).")
                    start_num = int(rendered_pngs[0].stem.split("_")[-1])
                    raw_frames_dir = frames_dir

                subprocess.run(
                    [
                        ff, "-y", "-v", "error",
                        "-framerate", "24", "-start_number", str(start_num),
                        "-i", str(raw_frames_dir / "frame_%04d.png"),
                        "-vf", f"fps={fps},scale={target_w}:{target_h}:flags=lanczos,tpad=stop_mode=clone:stop_duration=1,format=yuv420p",
                        "-frames:v", str(frames),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                        str(clip_out),
                    ],
                    check=True,
                )
            else:
                # AI 2.5D Depth Parallax
                still_out = td / f"ai_still_{idx}.png"
                motion_mode = _PARALLAX_MOTIONS[idx % len(_PARALLAX_MOTIONS)]
                render_2_5d_parallax_clip(
                    still_out,
                    clip_out,
                    duration_sec=sc_dur,
                    fps=fps,
                    motion=motion_mode,
                    aspect_ratio=aspect_ratio,
                    light_sweep=True,
                    vignette=True,
                    add_grain=True,
                    ffmpeg_bin=settings.resolved_ffmpeg_bin,
                )
            scene_clips.append(clip_out)

        # Stage 3: Stitch scenes + broadcast master narration + SFX mix + animated word-by-word captions
        progress(80.0, "Sahneler, yayın sesi ve animasyonlu altyazılar birleştiriliyor")
        manifest = td / "concat.txt"
        manifest.write_text("".join(f"file '{c.as_posix()}'\n" for c in scene_clips), encoding="utf-8")

        raw_video = td / "stitched_video.mp4"
        subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(manifest), "-c", "copy", str(raw_video)], check=True)

        voice_wav = td / "voice_raw.wav"
        subprocess.run(
            [ff, "-y", "-v", "error", "-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0", "-ar", "48000", str(voice_wav)],
            input=b"".join(audio_pcm_chunks),
            check=True,
        )
        apply_broadcast_voice_chain(voice_wav, voice_wav, preset="broadcast_doc", sample_rate=48000, settings=settings)

        total_dur = max(1.0, sum(float(s["duration_sec"]) for s in scenes))
        final_audio = td / "audio_mix.wav"
        try:
            ensure_sfx_library()
            sfx_wav = td / "sfx_stem.wav"
            build_sfx_track(sfx_events, total_dur + 0.4, sfx_wav)
            subprocess.run(
                [
                    ff, "-y", "-v", "error", "-i", str(voice_wav), "-i", str(sfx_wav),
                    "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14.0:TP=-1.5:LRA=9:linear=true[out]",
                    "-map", "[out]", "-ar", "48000", "-c:a", "pcm_s16le", str(final_audio),
                ],
                check=True,
            )
        except Exception:
            final_audio = voice_wav

        muxed_mp4 = td / "muxed.mp4"
        subprocess.run(
            [
                ff, "-y", "-v", "error",
                "-i", str(raw_video), "-i", str(final_audio),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
                str(muxed_mp4),
            ],
            check=True,
        )

        ass_path = td / "captions.ass"
        build_viral_word_ass(word_timings, ass_path, style="viral_pop_amber", play_res=(target_w, target_h), source_badge="")
        captioned_mp4 = staging / f"topic_{job_id}_{uuid.uuid4().hex[:6]}.mp4"
        burn_viral_captions_and_badge(
            muxed_mp4,
            captioned_mp4,
            ass_path=ass_path,
            style="viral_pop_amber",
            source_badge="",
            play_res=(target_w, target_h),
            ffmpeg_bin=settings.resolved_ffmpeg_bin,
            crf=20,
            preset="fast",
        )

        master = captioned_mp4
        mpt_master: Path | None = None
        mpt_python = settings.app_root / "runtime" / "mpt" / "Scripts" / "python.exe"
        if plan.use_moneyprinter and mpt_python.is_file():
            progress(90.0, "MoneyPrinterTurbo son montajı tamamlıyor")
            nar_staging = captioned_mp4.with_suffix(".narration.wav")
            subprocess.run([ff, "-y", "-v", "error", "-i", str(final_audio), "-ar", "48000", "-c:a", "pcm_s16le", str(nar_staging)], check=True)
            try:
                mpt_master = finish_studio_video(captioned_mp4, settings)
                master = mpt_master
            finally:
                nar_staging.unlink(missing_ok=True)

        engine_badge = _STYLE_LABELS_TR.get(eff_style, eff_style)
        try:
            with db_session() as db:
                bundle = import_manual_video(
                    db,
                    source_file_path=master,
                    original_filename="studio.mp4",
                    title=topic,
                    subtitle=f"{engine_badge} · VoxCPM2",
                    content_type="SINGLE",
                    settings=settings,
                )["bundle"]
        finally:
            captioned_mp4.unlink(missing_ok=True)
            if mpt_master:
                mpt_master.unlink(missing_ok=True)

    (work / "scenes.json").write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "bundle_id": bundle["id"],
        "master_mp4": bundle["video_path"],
        "title": topic,
        "video_url": f"/api/v1/bundles/{bundle['id']}/asset/video",
    }
