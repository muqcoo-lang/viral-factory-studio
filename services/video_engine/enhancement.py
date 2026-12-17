"""AI Video Enhancement & Final Assembly Engine (Stage 6 & 7).

Runs sequentially via AIResourceOrchestrator AFTER Wan 2.2 Stage 3 is unloaded:
- Stage 6: Real-ESRGAN x4plus 480p -> 1080p upscaling (via ComfyUI sequential batch
  or FFmpeg high-precision Lanczos/unsharp fallback when eco/disabled), plus
  temporal smoothing / motion interpolation (minterpolate/NVENC) when beneficial.
- Stage 7: FFmpeg NVENC / x264 final render supporting:
  * 1080x1920 (Shorts / TikTok / Reels)
  * 1920x1080 (YouTube)
  * 1080x1080 (Square)
  * 720p (1280x720 / 720x1280)
  * 4K (2160x3840 / 3840x2160)
  * MP4, WebM, MOV
  * Loudnorm + ducking background music during voiceover + animated ASS/SRT subtitles
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image

from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from vf_core.config import get_settings

OUTPUT_PRESETS: dict[str, tuple[int, int]] = {
    "1080x1920": (1080, 1920),
    "1920x1080": (1920, 1080),
    "1080x1080": (1080, 1080),
    "720p_portrait": (720, 1280),
    "720p_landscape": (1280, 720),
    "4k_portrait": (2160, 3840),
    "4k_landscape": (3840, 2160),
}


def resolve_output_dimensions(output_format: str = "1080x1920", aspect_ratio: str = "9:16") -> tuple[int, int]:
    fmt = (output_format or "1080x1920").strip().lower()
    if fmt == "720p":
        return (1280, 720) if aspect_ratio == "16:9" else (720, 720) if aspect_ratio == "1:1" else (720, 1280)
    if fmt in ("4k", "2160p"):
        return (3840, 2160) if aspect_ratio == "16:9" else (2160, 2160) if aspect_ratio == "1:1" else (2160, 3840)
    if fmt in OUTPUT_PRESETS:
        return OUTPUT_PRESETS[fmt]
    if aspect_ratio == "16:9":
        return (1920, 1080)
    if aspect_ratio == "1:1":
        return (1080, 1080)
    return (1080, 1920)


def probe_video_stream(path: Path) -> dict[str, Any]:
    ffprobe = str(get_settings().resolved_ffprobe_bin)
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stderr[:400]}
    try:
        data = json.loads(proc.stdout)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    v_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    a_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    fmt = data.get("format", {})
    v0 = v_streams[0] if v_streams else {}
    a0 = a_streams[0] if a_streams else {}
    v_dur = round(float(v0.get("duration") or 0.0), 3) if v0 else 0.0
    a_dur = round(float(a0.get("duration") or 0.0), 3) if a0 else 0.0
    container_dur = round(float(fmt.get("duration") or v_dur or 0.0), 3)
    av_diff = round(abs(v_dur - a_dur), 3) if (v0 and a0 and v_dur > 0 and a_dur > 0) else 0.0
    return {
        "ok": bool(v_streams),
        "width": int(v0.get("width") or 0),
        "height": int(v0.get("height") or 0),
        "codec": v0.get("codec_name"),
        "r_frame_rate": v0.get("r_frame_rate"),
        "has_audio": bool(a_streams),
        "audio_codec": a0.get("codec_name"),
        "duration_sec": container_dur,
        "video_duration_sec": v_dur,
        "audio_duration_sec": a_dur,
        "av_duration_diff_sec": av_diff,
        "size_bytes": int(fmt.get("size") or (path.stat().st_size if path.is_file() else 0)),
    }


def upscale_clip_realesrgan_comfy(
    input_mp4: Path,
    output_mp4: Path,
    *,
    target_w: int = 1080,
    target_h: int = 1920,
    fps_out: int = 24,
    smooth_motion: bool = False,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Extract key/video frames, upscale via ComfyUI RealESRGAN_x4plus cleanly in Orchestrator slot, re-encode."""
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    meta = probe_video_stream(input_mp4)
    in_w = meta.get("width") or 0
    in_h = meta.get("height") or 0
    if in_w >= target_w and in_h >= target_h:
        return {"skipped": True, "reason": "Zaten hedef çözünürlükte", "output_mp4": str(input_mp4), "meta": meta}

    work_dir = output_mp4.parent / f"_realesrgan_{input_mp4.stem}_{int(time.time())}"
    in_frames_dir = work_dir / "in"
    up_frames_dir = work_dir / "up"
    in_frames_dir.mkdir(parents=True, exist_ok=True)
    up_frames_dir.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [ffmpeg, "-y", "-i", str(input_mp4), "-qscale:v", "2", str(in_frames_dir / "f_%04d.png")],
        capture_output=True,
        check=True,
        timeout=120,
    )
    src_frames = sorted(in_frames_dir.glob("f_*.png"))
    if not src_frames:
        raise RuntimeError("Real-ESRGAN için kare çıkarılamadı.")

    stage_res = _run_realesrgan_worker_manifest(
        jobs_manifest=[{"input_dir": str(in_frames_dir), "output_dir": str(up_frames_dir), "target_w": target_w, "target_h": target_h}],
        manifest_path=work_dir / "manifest.json",
        job_id=job_id,
    )

    in_fps_str = str(meta.get("r_frame_rate") or "16/1")
    vf_chain = []
    if smooth_motion:
        vf_chain.append(f"minterpolate=fps={fps_out}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    vf_arg = ["-vf", ",".join(vf_chain)] if vf_chain else []

    if "/" in in_fps_str:
        num, den = in_fps_str.split("/", 1)
        src_fps = round(float(num) / max(1.0, float(den)), 3)
    else:
        src_fps = float(in_fps_str)

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    for codec_args in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"], ["-c:v", "libx264", "-preset", "medium", "-crf", "17"]):
        cmd = [
            ffmpeg, "-y",
            "-framerate", str(src_fps),
            "-i", str(up_frames_dir / "f_%04d.png"),
            *vf_arg,
            "-r", str(fps_out),
            *codec_args,
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(output_mp4),
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
        if p.returncode == 0 and output_mp4.is_file() and output_mp4.stat().st_size > 1000:
            break
    else:
        raise RuntimeError(f"Upscale MP4 kodlama başarısız: {p.stderr[-500:]}")

    return {
        "skipped": False,
        "output_mp4": str(output_mp4),
        "target_w": target_w,
        "target_h": target_h,
        "frames_upscaled": len(src_frames),
        "meta": probe_video_stream(output_mp4),
        "orchestrator": stage_res,
    }


def _run_realesrgan_worker_manifest(
    *,
    jobs_manifest: list[dict[str, Any]],
    manifest_path: Path,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Run engines/wan22/realesrgan_worker.py inside an isolated Orchestrator slot."""
    from engines.wan22.comfy_wan22 import _comfy_python_exe
    from services.models.model_manager import MODEL_CATALOG, resolve_model_target_path

    model_path = resolve_model_target_path(MODEL_CATALOG["realesrgan_x4plus"])
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps({"model_path": str(model_path), "jobs": jobs_manifest}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    comfy_py = str(_comfy_python_exe())
    worker_py = str((Path(__file__).resolve().parents[2] / "engines" / "wan22" / "realesrgan_worker.py").resolve())
    log_path = get_settings().logs_dir / "realesrgan_worker.log"
    orch = get_orchestrator()
    proc_key = "realesrgan_cuda_worker"

    def _run_isolated(_ctx: Any) -> dict[str, Any]:
        mp = orch.spawn_managed_process(
            proc_key,
            [comfy_py, "-u", worker_py, "--manifest", str(manifest_path)],
            model_id="RealESRGAN-x4plus",
            engine="spandrel_cuda",
            job_id=job_id,
            log_path=log_path,
        )
        import psutil
        p = psutil.Process(mp.pid)
        rc = p.wait(timeout=1200)
        if rc != 0:
            tail = log_path.read_text(encoding="utf-8", errors="ignore")[-800:] if log_path.is_file() else ""
            raise RuntimeError(f"Real-ESRGAN worker çıkış kodu={rc}: {tail}")
        return {"ok": True, "pid": mp.pid}

    return orch.execute_managed_stage(
        model_id="RealESRGAN-x4plus",
        engine="spandrel_cuda",
        job_id=job_id,
        min_free_vram_mb=2200,
        unload_after=True,
        run_fn=_run_isolated,
        unload_fn=lambda: orch.stop_owned_process(proc_key),
    )


def upscale_scenes_batch_realesrgan_comfy(
    scene_clips: list[Path],
    out_dir: Path,
    *,
    target_w: int = 1080,
    target_h: int = 1920,
    fps_out: int = 24,
    smooth_motion: bool = False,
    job_id: str | None = None,
) -> list[Path]:
    """Extract all pending scene frames, upscale in ONE isolated FP16 CUDA worker, then encode."""
    if not scene_clips:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)

    jobs: list[tuple[Path, Path, dict[str, Any], Path, Path]] = []
    manifest_jobs: list[dict[str, Any]] = []
    results: list[Path] = []
    for idx, clip in enumerate(scene_clips):
        meta = probe_video_stream(clip)
        out_mp4 = out_dir / f"upscaled_{idx:03d}_{clip.stem}.mp4"
        if out_mp4.is_file() and out_mp4.stat().st_size > 2000:
            results.append(out_mp4)
            continue
        if (meta.get("width") or 0) >= target_w and (meta.get("height") or 0) >= target_h:
            results.append(clip)
            continue
        work = out_dir / f"_esr_{idx:03d}"
        in_f = work / "in"
        up_f = work / "up"
        in_f.mkdir(parents=True, exist_ok=True)
        up_f.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ffmpeg, "-y", "-i", str(clip), "-qscale:v", "2", str(in_f / "f_%04d.png")],
            capture_output=True,
            check=True,
            timeout=120,
        )
        jobs.append((clip, out_mp4, meta, in_f, up_f))
        manifest_jobs.append({"input_dir": str(in_f), "output_dir": str(up_f), "target_w": target_w, "target_h": target_h})
        results.append(out_mp4)

    if not jobs:
        return results

    _run_realesrgan_worker_manifest(
        jobs_manifest=manifest_jobs,
        manifest_path=out_dir / "_realesrgan_batch_manifest.json",
        job_id=job_id,
    )

    for _clip, out_mp4, meta, _in_f, up_f in jobs:
        in_fps_str = str(meta.get("r_frame_rate") or "16/1")
        if "/" in in_fps_str:
            num, den = in_fps_str.split("/", 1)
            src_fps = round(float(num) / max(1.0, float(den)), 3)
        else:
            src_fps = float(in_fps_str)
        vf_arg = ["-vf", f"minterpolate=fps={fps_out}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"] if smooth_motion else []
        for codec_args in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"], ["-c:v", "libx264", "-preset", "medium", "-crf", "17"]):
            p = subprocess.run(
                [ffmpeg, "-y", "-framerate", str(src_fps), "-i", str(up_f / "f_%04d.png"), *vf_arg, "-r", str(fps_out), *codec_args, "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_mp4)],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            if p.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 1000:
                break
        else:
            raise RuntimeError(f"Batch upscale MP4 kodlama başarısız: {p.stderr[-500:]}")
    return results


def assemble_final_video(
    *,
    scene_clips: list[Path],
    output_path: Path,
    target_w: int = 1080,
    target_h: int = 1920,
    fps_out: int = 24,
    voice_audio_path: Path | None = None,
    bgm_audio_path: Path | None = None,
    subtitle_path: Path | None = None,
    container_format: str = "mp4",
    target_duration_sec: float | None = None,
) -> dict[str, Any]:
    """Concatenate scenes seamlessly, normalize scale/fps, duck BGM under narration, burn optional ASS/SRT subtitles."""
    if not scene_clips:
        raise ValueError("Birleştirilecek sahne klibi yok.")
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    work_dir = output_path.parent / f"_final_asm_{int(time.time())}"
    work_dir.mkdir(parents=True, exist_ok=True)

    # First normalize every scene clip to identical resolution/pix_fmt/fps cleanly
    norm_clips: list[Path] = []
    for i, clip in enumerate(scene_clips):
        nc = work_dir / f"norm_{i:03d}.mp4"
        vf = (
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h},setsar=1,fps={fps_out},format=yuv420p"
        )
        # Try NVENC then libx264
        ok = False
        for cargs in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"], ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]):
            p = subprocess.run(
                [ffmpeg, "-y", "-i", str(clip), "-vf", vf, "-an", *cargs, str(nc)],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            if p.returncode == 0 and nc.is_file() and nc.stat().st_size > 500:
                ok = True
                break
        if not ok:
            raise RuntimeError(f"Sahne normalizasyon hatası ({clip}): {p.stderr[-500:]}")
        norm_clips.append(nc)

    # Loop/extend sequence if voiceover is slightly longer or target_duration_sec is set
    voice_dur = 0.0
    if voice_audio_path and voice_audio_path.is_file():
        ffprobe = str(get_settings().resolved_ffprobe_bin)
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

    desired_dur = max(voice_dur, float(target_duration_sec or 0.0))
    total_clip_dur = sum(probe_video_stream(c).get("duration_sec", 0.0) for c in norm_clips)
    concat_entries = list(norm_clips)
    if desired_dur > 0 and total_clip_dur > 0.5 and 0.3 < (desired_dur - total_clip_dur) <= 3.5:
        # Subtle end-tail match only (never loop a single short clip repeatedly to fake long durations)
        src = norm_clips[-1]
        concat_entries.append(src)
        total_clip_dur += probe_video_stream(src).get("duration_sec", 2.0)

    concat_list = work_dir / "concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{c.resolve().as_posix()}'" for c in concat_entries),
        encoding="utf-8",
    )
    video_only = work_dir / "concat_video.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(video_only)],
        capture_output=True,
        check=True,
        timeout=180,
    )

    # Mix audio (voice + ducked BGM) or silent track so players never fail on missing audio stream
    mixed_audio = work_dir / "mixed_audio.m4a"
    final_dur = desired_dur if desired_dur > 0 else total_clip_dur
    if voice_audio_path and voice_audio_path.is_file() and bgm_audio_path and bgm_audio_path.is_file():
        subprocess.run(
            [
                ffmpeg, "-y",
                "-i", str(voice_audio_path),
                "-stream_loop", "-1", "-i", str(bgm_audio_path),
                "-filter_complex",
                "[0:a]loudnorm=I=-16:TP=-1.5:LRA=11[vox];"
                "[1:a]volume=0.22[bgm];"
                "[bgm][vox]sidechaincompress=threshold=0.02:ratio=6:attack=40:release=350[ducked];"
                "[vox][ducked]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "[aout]", "-t", f"{final_dur:.2f}",
                "-c:a", "aac", "-b:a", "192k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    elif voice_audio_path and voice_audio_path.is_file():
        subprocess.run(
            [
                ffmpeg, "-y",
                "-i", str(voice_audio_path),
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-c:a", "aac", "-b:a", "192k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    else:
        # Clean silent stereo bed when prompt was visual-only
        subprocess.run(
            [
                ffmpeg, "-y",
                "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-t", f"{max(1.0, final_dur):.2f}",
                "-c:a", "aac", "-b:a", "128k", str(mixed_audio),
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )

    # Subtitle burn-in filter (escape Windows drive colon safely for FFmpeg subtitles filter)
    vf_final: list[str] = []
    if subtitle_path and subtitle_path.is_file():
        esc = str(subtitle_path.resolve()).replace("\\", "/").replace(":", "\\:")
        vf_final = ["-vf", f"subtitles='{esc}'"]

    fmt = (container_format or "mp4").strip().lower()
    if fmt == "webm":
        vcodec_choices = [["-c:v", "libvpx-vp9", "-crf", "28", "-b:v", "0"]]
        acodec_args = ["-c:a", "libopus", "-b:a", "128k"]
    else:
        # MP4 & MOV support h264_nvenc / libx264 + aac
        vcodec_choices = [
            ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"],
            ["-c:v", "libx264", "-preset", "medium", "-crf", "18"],
        ]
        acodec_args = ["-c:a", "aac", "-b:a", "192k"]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    faststart = ["-movflags", "+faststart"] if fmt in ("mp4", "mov") else []
    dur_cap = ["-t", f"{final_dur:.2f}"] if final_dur > 0 else []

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
            *dur_cap,
            *faststart,
            str(output_path),
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
        if p.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 2000:
            break
    else:
        raise RuntimeError(f"Final render başarısız: {p.stderr[-700:]}")

    final_meta = probe_video_stream(output_path)
    return {
        "ok": True,
        "output_path": str(output_path),
        "container": fmt,
        "target_w": target_w,
        "target_h": target_h,
        "fps": fps_out,
        "has_subtitles": bool(subtitle_path and subtitle_path.is_file()),
        "has_voiceover": bool(voice_audio_path and voice_audio_path.is_file()),
        "meta": final_meta,
    }


def make_contact_sheet(video_path: Path, out_image: Path, cols: int = 4, rows: int = 2) -> Path | None:
    """Create a real frame contact sheet image for visual QA inspection via read_file."""
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            return None
        n = min(cols * rows, total)
        indices = [int(i * (total - 1) / max(1, n - 1)) for i in range(n)]
        tiles: list[Image.Image] = []
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if ok and frame is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                pil = Image.fromarray(rgb)
                pil.thumbnail((360, 480))
                tiles.append(pil)
        if not tiles:
            return None
        tw, th = tiles[0].size
        sheet = Image.new("RGB", (tw * cols, th * rows), (18, 18, 22))
        for i, t in enumerate(tiles):
            r_idx, c_idx = divmod(i, cols)
            sheet.paste(t, (c_idx * tw, r_idx * th))
        out_image.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out_image)
        return out_image
    finally:
        cap.release()


def extract_hero_cover_frame(video_path: Path, out_image: Path) -> Path | None:
    """Extract a single crisp, well-lit hero frame (NOT a 4x2 contact grid) for Library cover art."""
    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            return None
        pcts = (0.12, 0.28, 0.45, 0.62, 0.78)
        best_frame = None
        best_score = -1.0
        for p in pcts:
            idx = min(max(0, total - 1), int(round((total - 1) * p)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            luma = float(np.mean(gray))
            sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            # Prefer sharp frames with balanced brightness (avoid pure black/blown white)
            luma_factor = 1.0 if 25.0 <= luma <= 220.0 else 0.25
            score = sharp * luma_factor + (luma * 0.2)
            if best_frame is None or score > best_score:
                best_score = score
                best_frame = frame
        if best_frame is None:
            return None
        rgb = cv2.cvtColor(best_frame, cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(rgb)
        out_image.parent.mkdir(parents=True, exist_ok=True)
        pil.save(out_image)
        return out_image
    finally:
        cap.release()
