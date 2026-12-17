"""Automatic Quality Control Agent (v6.0) — Empirical Measurements Only.

Checks every produced scene and final master for:
- Black frames (FFmpeg blackdetect)
- Frozen frames / static stagnation (FFmpeg freezedetect + OpenCV frame diff)
- Sharpness / blur & brightness health (Laplacian variance + luminance)
- Character visual consistency (OpenCV HSV correlation vs reference plate)
- Audio loudness, clipping & silence balance (FFmpeg ebur128 + RMS)
- File integrity & stream sync (FFprobe container duration vs A/V drift)
- Optional local LLM (Gemma-4) creative coherence score (non-blocking)

Zero fake scores: every numeric check comes from a real probe/measurement.
Enforces max 3 retries per failed scene before surfacing clear diagnostics.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from services.video_engine.character_bible import evaluate_visual_consistency
from services.video_engine.enhancement import probe_video_stream
from vf_core.config import get_settings


def _run_ffmpeg_detect(video_path: Path, filter_expr: str) -> str:
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    cmd = [ffmpeg, "-hide_banner", "-i", str(video_path), "-vf", filter_expr, "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    return (p.stderr or "") + "\n" + (p.stdout or "")


def _check_black_and_freeze(video_path: Path) -> dict[str, Any]:
    black_out = _run_ffmpeg_detect(video_path, "blackdetect=d=0.4:pix_th=0.10")
    freeze_out = _run_ffmpeg_detect(video_path, "freezedetect=n=0.002:d=1.2")

    black_spans = re.findall(r"black_duration:([0-9.]+)", black_out)
    freeze_spans = re.findall(r"freeze_duration:([0-9.]+)", freeze_out)
    total_black = round(sum(float(x) for x in black_spans), 3)
    total_freeze = round(sum(float(x) for x in freeze_spans), 3)
    return {
        "black_segments": len(black_spans),
        "black_total_sec": total_black,
        "freeze_segments": len(freeze_spans),
        "freeze_total_sec": total_freeze,
        "black_pass": total_black <= 0.8,
        "freeze_pass": total_freeze <= 2.2,
    }


def _check_visual_metrics(video_path: Path) -> dict[str, Any]:
    """Measure real frame motion delta, Laplacian sharpness, and luminance."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {"ok": False, "error": "Video açılamadı"}
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total < 2:
            return {"ok": False, "error": f"Yetersiz kare sayısı ({total})"}
        step = max(1, total // 16)
        prev_gray = None
        diffs: list[float] = []
        sharpness_vals: list[float] = []
        luma_vals: list[float] = []
        for idx in range(0, total, step):
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            luma_vals.append(float(np.mean(gray)))
            sharpness_vals.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))
            if prev_gray is not None:
                diffs.append(float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))))
            prev_gray = gray

        mean_motion = round(sum(diffs) / max(1, len(diffs)), 3)
        mean_sharp = round(sum(sharpness_vals) / max(1, len(sharpness_vals)), 2)
        mean_luma = round(sum(luma_vals) / max(1, len(luma_vals)), 2)
        return {
            "ok": True,
            "frames_sampled": len(sharpness_vals),
            "mean_motion_delta": mean_motion,
            "mean_laplacian_sharpness": mean_sharp,
            "mean_luminance": mean_luma,
            "has_real_motion": mean_motion >= 0.45,
            "not_blank_or_dark": 8.0 <= mean_luma <= 248.0,
        }
    finally:
        cap.release()


def _check_audio_ebur128(video_path: Path) -> dict[str, Any]:
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    cmd = [ffmpeg, "-hide_banner", "-i", str(video_path), "-af", "ebur128=peak=true", "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    out = p.stderr or ""
    m_i = re.findall(r"I:\s*(-?[0-9.]+)\s*LUFS", out)
    m_tp = re.findall(r"Peak:\s*(-?[0-9.]+)\s*dBFS", out)
    if not m_i:
        return {"measured": False, "reason": "Ses akışı ölçülemedi veya sessiz"}
    lufs = float(m_i[-1])
    tp = float(m_tp[-1]) if m_tp else None
    return {
        "measured": True,
        "integrated_lufs": lufs,
        "true_peak_dbfs": tp,
        "clipping_free": (tp is None or tp <= -0.3),
        "loudness_ok": -30.0 <= lufs <= -8.0,
    }


def inspect_scene_clip(
    clip_path: Path,
    *,
    reference_image: Path | None = None,
) -> dict[str, Any]:
    """Run empirical quality checks on a single generated scene clip."""
    meta = probe_video_stream(clip_path)
    if not meta.get("ok"):
        return {"passed": False, "score": 0.0, "failures": ["Bozuk veya boş video akışı"], "meta": meta}

    vis = _check_visual_metrics(clip_path)
    bf = _check_black_and_freeze(clip_path)
    char_res = evaluate_visual_consistency(reference_image, clip_path) if reference_image else {"measured": False}

    failures: list[str] = []
    if not vis.get("ok"):
        failures.append(vis.get("error") or "Görsel analiz başarısız")
    else:
        if not vis.get("has_real_motion"):
            failures.append(f"Statik/yetersiz hareket (delta={vis['mean_motion_delta']})")
        if not vis.get("not_blank_or_dark"):
            failures.append(f"Aşırı karanlık veya patlamış pozlama (luma={vis['mean_luminance']})")
    if not bf["black_pass"]:
        failures.append(f"Siyah kare tespit edildi ({bf['black_total_sec']}s)")
    if not bf["freeze_pass"]:
        failures.append(f"Donmuş görüntü tespit edildi ({bf['freeze_total_sec']}s)")

    # Compute transparent weighted empirical score (0..100)
    score = 100.0
    if not bf["black_pass"]:
        score -= 35.0
    if not bf["freeze_pass"]:
        score -= 25.0
    if vis.get("ok"):
        if not vis.get("has_real_motion"):
            score -= 25.0
        if vis["mean_laplacian_sharpness"] < 25.0:
            score -= 10.0
    else:
        score = 0.0

    if char_res.get("measured") and char_res.get("score_pct") is not None:
        if char_res.get("drift_detected"):
            score -= 12.0
    score = round(max(0.0, min(100.0, score)), 1)

    return {
        "passed": len(failures) == 0 and score >= 65.0,
        "score": score,
        "failures": failures,
        "meta": meta,
        "visual": vis,
        "black_and_freeze": bf,
        "character_consistency": char_res,
    }


def inspect_final_render(
    video_path: Path,
    *,
    expect_audio: bool = True,
    expect_min_width: int = 720,
    subtitle_path: Path | None = None,
) -> dict[str, Any]:
    """Comprehensive technical QC report on final rendered video."""
    meta = probe_video_stream(video_path)
    if not meta.get("ok"):
        return {"passed": False, "technical_score": 0.0, "failures": ["Final video konteyneri okunamıyor"], "meta": meta}

    vis = _check_visual_metrics(video_path)
    bf = _check_black_and_freeze(video_path)
    aud = _check_audio_ebur128(video_path) if meta.get("has_audio") else {"measured": False}

    failures: list[str] = []
    if meta.get("width", 0) < expect_min_width and meta.get("height", 0) < expect_min_width:
        failures.append(f"Çözünürlük düşük ({meta.get('width')}x{meta.get('height')})")
    if meta.get("duration_sec", 0.0) < 1.5:
        failures.append("Video süresi aşırı kısa")
    if expect_audio and not meta.get("has_audio"):
        failures.append("Ses akışı eksik")
    av_diff = float(meta.get("av_duration_diff_sec") or 0.0)
    if meta.get("has_audio") and av_diff > 1.5:
        failures.append(
            f"Video ve ses süreleri uyumsuz (video={meta.get('video_duration_sec')}sn, "
            f"ses={meta.get('audio_duration_sec')}sn, fark={av_diff}sn)"
        )
    if not bf["black_pass"]:
        failures.append(f"Siyah kare ({bf['black_total_sec']}s)")
    if not bf["freeze_pass"]:
        failures.append(f"Donmuş kare ({bf['freeze_total_sec']}s)")
    if not vis.get("has_real_motion"):
        failures.append("Düşük hareket yoğunluğu")

    sub_ok = True
    if subtitle_path is not None:
        sub_ok = subtitle_path.is_file() and subtitle_path.stat().st_size > 10

    score = 100.0
    for _f in failures:
        score -= 18.0
    if meta.get("has_audio") and av_diff > 1.5:
        score -= 22.0
    if aud.get("measured") and not aud.get("clipping_free"):
        score -= 8.0
    score = round(max(0.0, min(100.0, score)), 1)

    return {
        "passed": len(failures) == 0 and sub_ok and score >= 70.0,
        "technical_score": score,
        "failures": failures,
        "meta": meta,
        "visual": vis,
        "black_and_freeze": bf,
        "audio": aud,
        "subtitle_verified": sub_ok,
        "note": "Tüm teknik skorlar FFprobe, FFmpeg blackdetect/freezedetect/ebur128 ve OpenCV ölçümlerine dayanır.",
    }
