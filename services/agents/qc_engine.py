"""Independent Multimodal Quality Control Engine (`QC-01` .. `QC-05`).

Combines:
1. Deterministic Technical QC on the REAL final MP4:
   - FFprobe stream/codec/pix_fmt/resolution/fps/duration/color metadata
   - Full FFmpeg decode verification (`ffmpeg -v error -i <mp4> -f null -`) (`QC-01`)
   - FFmpeg `blackdetect`, `freezedetect`, and `ebur128` loudness/true-peak/clipping (`QC-02`)
   - OpenCV REAL frame sampling (first 3s @ 4fps, remainder @ 1.5fps + scene cuts)
   - Real JPEG/PNG evidence frame thumbnails + stitched labeled Contact Sheet PNG (`QC-03`)
   - Visual brightness, contrast, histogram clipping, Laplacian sharpness/blur, and
     64-bit perceptual dHash originality check against prior productions
   - 9:16 subtitle safe-zone verification (top 14%, bottom 22%, right 12% overlay exclusion)
2. Honest Visual QC:
   - Inspects contact sheet & anomaly frames via local VLM ONLY if a downloaded VLM exists.
   - If NO downloaded VLM exists: explicitly sets `vlm_available=False`, `evidence_complete=False`,
     blocks auto-publish, and routes to `NEEDS_REVIEW` (`QC-05`).
3. Fail-Closed Rights & Policy QC (`QC-04`) via `RightsPolicyChecker`.
4. Weighted 8-Criterion Viral Heuristic Scorer via `compute_viral_heuristic_score`.
5. Deterministic Section 7.3 Quality Gate & Targeted Revision Router.
"""

from __future__ import annotations

import base64
import json
import math
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from services.model_router import ModelRouter
from vf_core.config import Settings, get_settings
from vf_core.models import ChannelProfile, Production, QCFinding, QCReport
from vf_core.security import sha256_file

from .revision_router import GateEvaluationResult, GateThresholds, evaluate_quality_gate
from .rights_checker import AssetLicenseSnapshot, RightsPolicyChecker, RightsPolicyResult
from .runner import AgentRunner, AgentValidationError
from .viral_scorer import (
    ViralScoreResult,
    compute_viral_heuristic_score,
    derive_criteria_from_qc_evidence,
)

_BLACKDETECT_RE = re.compile(
    r"black_start:(\d+(?:\.\d+)?)\s+black_end:(\d+(?:\.\d+)?)\s+black_duration:(\d+(?:\.\d+)?)"
)
_FREEZE_START_RE = re.compile(r"freeze_start:\s*(\d+(?:\.\d+)?)")
_FREEZE_END_RE = re.compile(r"freeze_end:\s*(\d+(?:\.\d+)?)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*(\d+(?:\.\d+)?)")
_EBUR_I_RE = re.compile(r"I:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS")
_EBUR_LRA_RE = re.compile(r"LRA:\s*([-+]?\d+(?:\.\d+)?)\s*LU")
_EBUR_PEAK_RE = re.compile(r"Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dB(?:FS|TP)?")
_SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})"
)


@dataclass
class SampledFrameEvidence:
    frame_id: str
    frame_index: int
    timestamp_ms: int
    reason: str  # hook_4fps | body_sample | scene_cut | anomaly
    thumbnail_path: str
    brightness_mean: float
    contrast_std: float
    highlight_clip_pct: float
    shadow_clip_pct: float
    blur_laplacian_var: float
    dhash_hex: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TechnicalQCResult:
    artifact_sha256: str
    technical_pass: bool
    decode_verified: bool
    metrics: dict[str, Any]
    sampled_frames: list[SampledFrameEvidence] = field(default_factory=list)
    contact_sheet_path: str | None = None
    findings: list[dict[str, Any]] = field(default_factory=list)
    recommended_fix_stage: str | None = None
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_sha256": self.artifact_sha256,
            "technical_pass": self.technical_pass,
            "decode_verified": self.decode_verified,
            "metrics": self.metrics,
            "sampled_frames": [f.to_dict() for f in self.sampled_frames],
            "contact_sheet_path": self.contact_sheet_path,
            "findings": self.findings,
            "recommended_fix_stage": self.recommended_fix_stage,
            "summary": self.summary,
        }

    def to_agent_schema_payload(self) -> dict[str, Any]:
        """Serialize strictly matching `contracts/technical_qc.schema.json`."""
        schema_metrics_keys = (
            "width",
            "height",
            "fps",
            "duration_sec",
            "video_codec",
            "audio_codec",
            "pix_fmt",
            "has_audio",
            "integrated_lufs",
            "true_peak_dbtp",
            "black_segments_count",
            "freeze_segments_count",
            "blur_score_mean",
            "brightness_mean",
            "originality_min_dhash_distance",
        )
        return {
            "schema_version": "1.0.0",
            "agent_role": "technical_qc",
            "artifact_sha256": self.artifact_sha256,
            "technical_pass": self.technical_pass,
            "decode_verified": self.decode_verified,
            "metrics": {k: self.metrics.get(k) for k in schema_metrics_keys},
            "findings": [
                {
                    "category": f["category"],
                    "severity": f["severity"],
                    "timestamp_ms": f.get("timestamp_ms"),
                    "frame_id": f.get("frame_id"),
                    "description": f["description"][:500],
                    "fix_stage": f["fix_stage"],
                    "confidence": float(f.get("confidence", 1.0)),
                }
                for f in self.findings
            ],
            "recommended_fix_stage": self.recommended_fix_stage,
            "summary": self.summary[:1000],
        }


@dataclass
class FullQCResult:
    artifact_sha256: str
    technical: TechnicalQCResult
    visual: dict[str, Any]
    rights_policy: RightsPolicyResult
    viral: ViralScoreResult
    gate: GateEvaluationResult
    all_findings: list[dict[str, Any]]
    qc_report_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "qc_report_id": self.qc_report_id,
            "artifact_sha256": self.artifact_sha256,
            "technical": self.technical.to_dict(),
            "visual": self.visual,
            "rights_policy": self.rights_policy.to_dict(),
            "viral": self.viral.to_dict(),
            "gate": self.gate.to_dict(),
            "all_findings": self.all_findings,
        }


def compute_dhash_hex(gray_frame: np.ndarray) -> str:
    """Compute 64-bit perceptual difference hash (dHash) as a 16-char lowercase hex string."""
    resized = cv2.resize(gray_frame, (9, 8), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(bool(val))
    return f"{bits:016x}"


def dhash_hamming_distance(hash_a: str, hash_b: str) -> int:
    return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()


def _parse_fps(rate_str: str | None) -> float | None:
    if not rate_str or rate_str == "0/0":
        return None
    try:
        if "/" in rate_str:
            num, den = rate_str.split("/", 1)
            den_f = float(den)
            return round(float(num) / den_f, 3) if den_f > 0 else None
        return round(float(rate_str), 3)
    except ValueError:
        return None


def _build_contact_sheet(
    sampled: list[SampledFrameEvidence],
    output_path: Path,
    *,
    cols: int = 4,
    tile_width: int = 270,
) -> str | None:
    if not sampled:
        return None
    valid_tiles: list[tuple[SampledFrameEvidence, Image.Image]] = []
    for item in sampled[:24]:
        p = Path(item.thumbnail_path)
        if not p.exists():
            continue
        with Image.open(p) as im:
            rgb = im.convert("RGB")
            aspect = rgb.height / max(1, rgb.width)
            tile_h = max(120, round(tile_width * aspect))
            valid_tiles.append((item, rgb.resize((tile_width, tile_h), Image.Resampling.LANCZOS)))

    if not valid_tiles:
        return None

    tile_h = valid_tiles[0][1].height
    header_h = 26
    pad = 8
    rows = math.ceil(len(valid_tiles) / cols)
    sheet_w = cols * tile_width + (cols + 1) * pad
    sheet_h = rows * (tile_h + header_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (sheet_w, sheet_h), color=(20, 24, 31))
    draw = ImageDraw.Draw(sheet)

    for idx, (meta, tile) in enumerate(valid_tiles):
        r, c = divmod(idx, cols)
        x = pad + c * (tile_width + pad)
        y = pad + r * (tile_h + header_h + pad)
        draw.rectangle([x, y, x + tile_width, y + header_h], fill=(30, 36, 48))
        label = f"{meta.frame_id} | {meta.timestamp_ms}ms ({meta.reason})"
        draw.text((x + 6, y + 6), label[:36], fill=(245, 247, 250))
        sheet.paste(tile, (x, y + header_h))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".tmp.png")
    sheet.save(tmp_path, format="PNG")
    tmp_path.replace(output_path)
    return str(output_path)


def _parse_srt_entries(srt_path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    text = srt_path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\r?\n\r?\n+", text.strip())
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        time_line = lines[1] if _SRT_TIME_RE.search(lines[1]) else lines[0]
        m = _SRT_TIME_RE.search(time_line)
        if not m:
            continue
        sh, sm, ss, sms, eh, em, es, ems = (int(g) for g in m.groups())
        start_ms = ((sh * 3600 + sm * 60 + ss) * 1000) + sms
        end_ms = ((eh * 3600 + em * 60 + es) * 1000) + ems
        txt_start = 2 if time_line == lines[1] else 1
        caption_text = "\n".join(lines[txt_start:])
        entries.append({"start_ms": start_ms, "end_ms": end_ms, "text": caption_text, "y_pct": None})
    return entries


class IndependentQCEngine:
    """Runs deterministic Technical QC, honest Visual QC, Rights/Policy QC, Viral Heuristic, and Gate."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        model_router: ModelRouter | None = None,
        agent_runner: AgentRunner | None = None,
        rights_checker: RightsPolicyChecker | None = None,
        ffmpeg_bin: Path | str | None = None,
        ffprobe_bin: Path | str | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self.router = model_router or ModelRouter(settings=self._settings)
        self.runner = agent_runner or AgentRunner(router=self.router, settings=self._settings)
        self.rights_checker = rights_checker or RightsPolicyChecker()
        self._ffmpeg_override = Path(ffmpeg_bin) if ffmpeg_bin else None
        self._ffprobe_override = Path(ffprobe_bin) if ffprobe_bin else None

    def _resolve_ffmpeg(self) -> str:
        if self._ffmpeg_override and self._ffmpeg_override.exists():
            return str(self._ffmpeg_override)
        p = self._settings.resolved_ffmpeg_bin
        if p.exists():
            return str(p)
        found = shutil.which("ffmpeg")
        if found:
            return found
        raise FileNotFoundError(f"FFmpeg binary not found at {p} or PATH")

    def _resolve_ffprobe(self) -> str:
        if self._ffprobe_override and self._ffprobe_override.exists():
            return str(self._ffprobe_override)
        p = self._settings.resolved_ffprobe_bin
        if p.exists():
            return str(p)
        found = shutil.which("ffprobe")
        if found:
            return found
        raise FileNotFoundError(f"FFprobe binary not found at {p} or PATH")

    def _load_prior_dhashes(
        self,
        db: Session | None,
        *,
        exclude_production_id: str | None = None,
        extra_dhashes: list[str] | None = None,
    ) -> list[str]:
        hashes: list[str] = list(extra_dhashes or [])
        if db is not None:
            stmt = (
                select(QCReport.production_id, QCReport.technical_metrics_json)
                .join(Production, Production.id == QCReport.production_id)
                .where(Production.deleted_at.is_(None))
                .where(Production.status.notin_(("FAILED", "REJECTED", "ARCHIVED")))
            )
            for prod_id, metrics_json in db.execute(stmt).all():
                if exclude_production_id and prod_id == exclude_production_id:
                    continue
                if isinstance(metrics_json, dict):
                    rep_hash = metrics_json.get("representative_dhash")
                    if isinstance(rep_hash, str) and len(rep_hash) == 16:
                        hashes.append(rep_hash)
        return list(dict.fromkeys(hashes))

    def run_technical_qc(
        self,
        video_path: Path | str,
        *,
        evidence_dir: Path | None = None,
        expect_audio: bool = True,
        require_vertical_9_16: bool = True,
        min_duration_sec: float = 1.0,
        max_duration_sec: float = 65.0,
        subtitles_metadata: list[dict[str, Any]] | None = None,
        subtitles_path: Path | str | None = None,
        prior_dhashes: list[str] | None = None,
        db: Session | None = None,
        exclude_production_id: str | None = None,
    ) -> TechnicalQCResult:
        """Run deterministic FFprobe, full FFmpeg decode, black/freeze/ebur128, OpenCV frames & dHash."""
        vpath = Path(video_path)
        if not vpath.exists() or not vpath.is_file():
            return TechnicalQCResult(
                artifact_sha256="0" * 64,
                technical_pass=False,
                decode_verified=False,
                metrics={"has_audio": False, "black_segments_count": 0, "freeze_segments_count": 0},
                findings=[
                    {
                        "category": "technical",
                        "severity": "critical",
                        "timestamp_ms": None,
                        "frame_id": None,
                        "description": f"Master video file does not exist: {vpath}",
                        "fix_stage": "encode",
                        "confidence": 1.0,
                    }
                ],
                recommended_fix_stage="encode",
                summary=f"Technical QC failed: file not found ({vpath.name}).",
            )

        artifact_sha = sha256_file(vpath)
        ev_dir = evidence_dir or (vpath.parent / f"qc_evidence_{artifact_sha[:12]}")
        frames_dir = ev_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        ffmpeg = self._resolve_ffmpeg()
        ffprobe = self._resolve_ffprobe()
        findings: list[dict[str, Any]] = []
        hard_fail = False

        metrics: dict[str, Any] = {
            "width": None,
            "height": None,
            "fps": None,
            "duration_sec": None,
            "video_codec": None,
            "audio_codec": None,
            "pix_fmt": None,
            "color_space": None,
            "color_primaries": None,
            "color_transfer": None,
            "has_audio": False,
            "integrated_lufs": None,
            "loudness_range_lu": None,
            "true_peak_dbtp": None,
            "black_segments_count": 0,
            "black_segments": [],
            "freeze_segments_count": 0,
            "freeze_segments": [],
            "blur_score_mean": None,
            "brightness_mean": None,
            "contrast_mean": None,
            "representative_dhash": None,
            "originality_min_dhash_distance": None,
        }

        # 1. FFprobe metadata inspection
        probe_proc = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(vpath)],
            capture_output=True,
            text=True,
            timeout=30,
            shell=False,
            check=False,
        )
        if probe_proc.returncode != 0 or not probe_proc.stdout.strip():
            hard_fail = True
            findings.append(
                {
                    "category": "technical",
                    "severity": "critical",
                    "timestamp_ms": 0,
                    "frame_id": None,
                    "description": f"FFprobe failed on container/streams: {(probe_proc.stderr or 'invalid file').strip()[:260]}",
                    "fix_stage": "encode",
                    "confidence": 1.0,
                }
            )
        else:
            probe_data = json.loads(probe_proc.stdout)
            streams = probe_data.get("streams") or []
            fmt = probe_data.get("format") or {}
            v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
            a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

            if v_stream is None:
                hard_fail = True
                findings.append(
                    {
                        "category": "technical",
                        "severity": "critical",
                        "timestamp_ms": 0,
                        "frame_id": None,
                        "description": "No video stream found in master MP4.",
                        "fix_stage": "encode",
                        "confidence": 1.0,
                    }
                )
            else:
                metrics["width"] = int(v_stream.get("width") or 0) or None
                metrics["height"] = int(v_stream.get("height") or 0) or None
                metrics["fps"] = _parse_fps(v_stream.get("avg_frame_rate")) or _parse_fps(v_stream.get("r_frame_rate"))
                metrics["video_codec"] = v_stream.get("codec_name")
                metrics["pix_fmt"] = v_stream.get("pix_fmt")
                metrics["color_space"] = v_stream.get("color_space")
                metrics["color_primaries"] = v_stream.get("color_primaries")
                metrics["color_transfer"] = v_stream.get("color_transfer")
                dur_raw = v_stream.get("duration") or fmt.get("duration")
                if dur_raw is not None:
                    try:
                        metrics["duration_sec"] = round(float(dur_raw), 3)
                    except ValueError:
                        metrics["duration_sec"] = None

                if metrics["pix_fmt"] and metrics["pix_fmt"] != "yuv420p":
                    findings.append(
                        {
                            "category": "technical",
                            "severity": "major",
                            "timestamp_ms": 0,
                            "frame_id": None,
                            "description": f"Pixel format is {metrics['pix_fmt']!r}; yuv420p is required for universal mobile playback.",
                            "fix_stage": "encode",
                            "confidence": 1.0,
                        }
                    )
                    hard_fail = True

                w, h = metrics["width"], metrics["height"]
                if require_vertical_9_16 and w and h:
                    ratio = w / h
                    if abs(ratio - (9.0 / 16.0)) > 0.03:
                        hard_fail = True
                        findings.append(
                            {
                                "category": "technical",
                                "severity": "critical",
                                "timestamp_ms": 0,
                                "frame_id": None,
                                "description": f"Aspect ratio {w}x{h} ({ratio:.3f}) deviates from required 9:16 vertical format.",
                                "fix_stage": "editing",
                                "confidence": 1.0,
                            }
                        )

                dur = metrics["duration_sec"]
                if dur is None or dur < min_duration_sec or dur > max_duration_sec:
                    hard_fail = True
                    findings.append(
                        {
                            "category": "technical",
                            "severity": "critical",
                            "timestamp_ms": 0,
                            "frame_id": None,
                            "description": f"Video duration {dur}s outside permitted bounds [{min_duration_sec}s, {max_duration_sec}s].",
                            "fix_stage": "editing",
                            "confidence": 1.0,
                        }
                    )

            if a_stream is not None:
                metrics["has_audio"] = True
                metrics["audio_codec"] = a_stream.get("codec_name")
            elif expect_audio:
                hard_fail = True
                findings.append(
                    {
                        "category": "audio",
                        "severity": "critical",
                        "timestamp_ms": 0,
                        "frame_id": None,
                        "description": "Audio stream is missing from final master MP4.",
                        "fix_stage": "audio",
                        "confidence": 1.0,
                    }
                )

        # 2. Full FFmpeg decode verification (QC-01: corrupt video MUST fail!)
        decode_proc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", str(vpath), "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=120,
            shell=False,
            check=False,
        )
        decode_stderr = (decode_proc.stderr or "").strip()
        decode_verified = decode_proc.returncode == 0 and not decode_stderr
        if not decode_verified:
            hard_fail = True
            findings.append(
                {
                    "category": "technical",
                    "severity": "critical",
                    "timestamp_ms": 0,
                    "frame_id": None,
                    "description": f"Full FFmpeg decode verification failed (rc={decode_proc.returncode}): {decode_stderr[:260]}",
                    "fix_stage": "encode",
                    "confidence": 1.0,
                }
            )

        # 3. Blackdetect & Freezedetect (QC-02)
        if decode_verified:
            bf_proc = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-i",
                    str(vpath),
                    "-vf",
                    "blackdetect=d=0.4:pix_th=0.10,freezedetect=n=-60dB:d=1.2",
                    "-an",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=120,
                shell=False,
                check=False,
            )
            bf_err = bf_proc.stderr or ""
            black_segments: list[dict[str, float]] = []
            for m in _BLACKDETECT_RE.finditer(bf_err):
                b_start, b_end, b_dur = float(m.group(1)), float(m.group(2)), float(m.group(3))
                black_segments.append({"start_sec": b_start, "end_sec": b_end, "duration_sec": b_dur})
                hard_fail = True
                findings.append(
                    {
                        "category": "technical",
                        "severity": "critical" if b_dur >= 0.8 else "major",
                        "timestamp_ms": round(b_start * 1000),
                        "frame_id": None,
                        "description": f"Black frame segment detected ({b_start:.2f}s - {b_end:.2f}s, duration {b_dur:.2f}s).",
                        "fix_stage": "scene",
                        "confidence": 1.0,
                    }
                )
            metrics["black_segments"] = black_segments
            metrics["black_segments_count"] = len(black_segments)

            freeze_starts = [float(m.group(1)) for m in _FREEZE_START_RE.finditer(bf_err)]
            freeze_ends = [float(m.group(1)) for m in _FREEZE_END_RE.finditer(bf_err)]
            freeze_durs = [float(m.group(1)) for m in _FREEZE_DUR_RE.finditer(bf_err)]
            freeze_segments: list[dict[str, float]] = []
            for idx, f_start in enumerate(freeze_starts):
                f_end = freeze_ends[idx] if idx < len(freeze_ends) else float(metrics["duration_sec"] or f_start)
                f_dur = freeze_durs[idx] if idx < len(freeze_durs) else max(0.0, f_end - f_start)
                freeze_segments.append({"start_sec": f_start, "end_sec": f_end, "duration_sec": round(f_dur, 3)})
                hard_fail = True
                findings.append(
                    {
                        "category": "technical",
                        "severity": "major",
                        "timestamp_ms": round(f_start * 1000),
                        "frame_id": None,
                        "description": f"Frozen video segment detected ({f_start:.2f}s - {f_end:.2f}s, duration {f_dur:.2f}s).",
                        "fix_stage": "scene",
                        "confidence": 0.95,
                    }
                )
            metrics["freeze_segments"] = freeze_segments
            metrics["freeze_segments_count"] = len(freeze_segments)

        # 4. Audio Loudness & Clipping via ebur128 (QC-02)
        if decode_verified and metrics["has_audio"]:
            ebur_proc = subprocess.run(
                [ffmpeg, "-hide_banner", "-i", str(vpath), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                capture_output=True,
                text=True,
                timeout=90,
                shell=False,
                check=False,
            )
            ebur_err = ebur_proc.stderr or ""
            i_matches = _EBUR_I_RE.findall(ebur_err)
            lra_matches = _EBUR_LRA_RE.findall(ebur_err)
            peak_matches = _EBUR_PEAK_RE.findall(ebur_err)
            if i_matches:
                metrics["integrated_lufs"] = float(i_matches[-1])
            if lra_matches:
                metrics["loudness_range_lu"] = float(lra_matches[-1])
            if peak_matches:
                metrics["true_peak_dbtp"] = float(peak_matches[-1])

            if metrics["true_peak_dbtp"] is not None and metrics["true_peak_dbtp"] > -0.1:
                hard_fail = True
                findings.append(
                    {
                        "category": "audio",
                        "severity": "critical",
                        "timestamp_ms": 0,
                        "frame_id": None,
                        "description": f"Audio clipping detected: true peak {metrics['true_peak_dbtp']:.2f} dBTP exceeds -0.1 dBTP limit.",
                        "fix_stage": "audio",
                        "confidence": 1.0,
                    }
                )
            if metrics["integrated_lufs"] is not None:
                lufs = metrics["integrated_lufs"]
                if lufs < -50.0:
                    hard_fail = True
                    findings.append(
                        {
                            "category": "audio",
                            "severity": "critical",
                            "timestamp_ms": 0,
                            "frame_id": None,
                            "description": f"Audio track is effectively silent ({lufs:.1f} LUFS).",
                            "fix_stage": "audio",
                            "confidence": 1.0,
                        }
                    )
                elif lufs > -8.0 or lufs < -28.0:
                    findings.append(
                        {
                            "category": "audio",
                            "severity": "minor",
                            "timestamp_ms": 0,
                            "frame_id": None,
                            "description": f"Integrated loudness {lufs:.1f} LUFS drifts from target -14 LUFS window.",
                            "fix_stage": "audio",
                            "confidence": 0.9,
                        }
                    )

        # 5. OpenCV Real Frame Sampling + Visual Metrics + Perceptual dHash + Contact Sheet (QC-03)
        sampled_frames: list[SampledFrameEvidence] = []
        contact_sheet_path: str | None = None
        if decode_verified:
            cap = cv2.VideoCapture(str(vpath))
            try:
                if cap.isOpened():
                    cap_fps = cap.get(cv2.CAP_PROP_FPS) or float(metrics["fps"] or 30.0)
                    if cap_fps <= 0:
                        cap_fps = 30.0
                    hook_step = max(1, round(cap_fps / 4.0))  # 4 fps during first 3s
                    body_step = max(1, round(cap_fps / 1.5))  # ~1.5 fps remainder
                    hook_end_frame = round(3.0 * cap_fps)

                    frame_idx = 0
                    prev_hist: np.ndarray | None = None
                    sample_counter = 0

                    while True:
                        ok, frame = cap.read()
                        if not ok or frame is None:
                            break
                        ts_ms = round((frame_idx / cap_fps) * 1000.0)
                        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                        hist = cv2.calcHist([gray], [0], None, [32], [0, 256])
                        cv2.normalize(hist, hist)
                        scene_cut = False
                        if prev_hist is not None:
                            diff = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
                            if diff > 0.35:
                                scene_cut = True
                        prev_hist = hist

                        is_hook_sample = frame_idx <= hook_end_frame and (frame_idx % hook_step == 0)
                        is_body_sample = frame_idx > hook_end_frame and (frame_idx % body_step == 0)

                        if is_hook_sample or is_body_sample or scene_cut:
                            reason = "scene_cut" if scene_cut else ("hook_4fps" if is_hook_sample else "body_sample")
                            frame_id = f"f_{sample_counter:04d}_{ts_ms}ms"
                            sample_counter += 1

                            brightness = float(np.mean(gray))
                            contrast = float(np.std(gray))
                            hi_clip = float(np.mean(gray >= 250) * 100.0)
                            lo_clip = float(np.mean(gray <= 5) * 100.0)
                            lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
                            dhash_hex = compute_dhash_hex(gray)

                            thumb_h = 480
                            h_src, w_src = frame.shape[:2]
                            thumb_w = max(160, round(w_src * (thumb_h / max(1, h_src))))
                            thumb = cv2.resize(frame, (thumb_w, thumb_h), interpolation=cv2.INTER_AREA)
                            thumb_file = frames_dir / f"{frame_id}.jpg"
                            cv2.imwrite(str(thumb_file), thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

                            sampled_frames.append(
                                SampledFrameEvidence(
                                    frame_id=frame_id,
                                    frame_index=frame_idx,
                                    timestamp_ms=ts_ms,
                                    reason=reason,
                                    thumbnail_path=str(thumb_file),
                                    brightness_mean=round(brightness, 2),
                                    contrast_std=round(contrast, 2),
                                    highlight_clip_pct=round(hi_clip, 2),
                                    shadow_clip_pct=round(lo_clip, 2),
                                    blur_laplacian_var=round(lap_var, 2),
                                    dhash_hex=dhash_hex,
                                )
                            )
                        frame_idx += 1
            finally:
                cap.release()

            if sampled_frames:
                metrics["brightness_mean"] = round(
                    float(np.mean([f.brightness_mean for f in sampled_frames])), 2
                )
                metrics["contrast_mean"] = round(
                    float(np.mean([f.contrast_std for f in sampled_frames])), 2
                )
                metrics["blur_score_mean"] = round(
                    float(np.mean([f.blur_laplacian_var for f in sampled_frames])), 2
                )
                # Pick representative mid-video keyframe dHash for cross-production originality check
                rep_frame = sampled_frames[len(sampled_frames) // 2]
                metrics["representative_dhash"] = rep_frame.dhash_hex

                contact_sheet_path = _build_contact_sheet(
                    sampled_frames,
                    ev_dir / "contact_sheet.png",
                )

                # Exposure / clipping anomaly checks
                if metrics["brightness_mean"] < 10.0:
                    hard_fail = True
                    findings.append(
                        {
                            "category": "visual",
                            "severity": "critical",
                            "timestamp_ms": sampled_frames[0].timestamp_ms,
                            "frame_id": sampled_frames[0].frame_id,
                            "description": f"Rendered video is excessively dark (mean brightness {metrics['brightness_mean']:.1f}/255).",
                            "fix_stage": "scene",
                            "confidence": 0.95,
                        }
                    )
                elif metrics["brightness_mean"] > 246.0:
                    findings.append(
                        {
                            "category": "visual",
                            "severity": "major",
                            "timestamp_ms": sampled_frames[0].timestamp_ms,
                            "frame_id": sampled_frames[0].frame_id,
                            "description": f"Rendered video is heavily overexposed/clipped (mean brightness {metrics['brightness_mean']:.1f}/255).",
                            "fix_stage": "scene",
                            "confidence": 0.95,
                        }
                    )

                # Originality check via perceptual dHash Hamming distance
                compare_hashes = self._load_prior_dhashes(
                    db,
                    exclude_production_id=exclude_production_id,
                    extra_dhashes=prior_dhashes,
                )
                if compare_hashes:
                    min_dist = min(dhash_hamming_distance(rep_frame.dhash_hex, h) for h in compare_hashes)
                    metrics["originality_min_dhash_distance"] = int(min_dist)
                    if min_dist <= 4:
                        hard_fail = True
                        findings.append(
                            {
                                "category": "originality",
                                "severity": "critical",
                                "timestamp_ms": rep_frame.timestamp_ms,
                                "frame_id": rep_frame.frame_id,
                                "description": (
                                    f"Near-duplicate perceptual dHash detected (Hamming distance={min_dist} <= 4) "
                                    "against a prior production."
                                ),
                                "fix_stage": "scene",
                                "confidence": 0.95,
                            }
                        )
            else:
                hard_fail = True
                findings.append(
                    {
                        "category": "technical",
                        "severity": "critical",
                        "timestamp_ms": 0,
                        "frame_id": None,
                        "description": "OpenCV failed to sample any readable video frames from MP4.",
                        "fix_stage": "encode",
                        "confidence": 1.0,
                    }
                )

        # 6. 9:16 Subtitle Safe-Zone Verification (top 14%, bottom 22%, right 12% exclusion)
        sub_entries: list[dict[str, Any]] = list(subtitles_metadata or [])
        if subtitles_path and Path(subtitles_path).exists():
            sub_entries.extend(_parse_srt_entries(Path(subtitles_path)))

        for idx, sub in enumerate(sub_entries):
            text_val = str(sub.get("text") or "")
            y_pct = sub.get("y_pct")
            x_right_pct = sub.get("x_right_pct")
            start_ms = sub.get("start_ms")
            if y_pct is not None and (float(y_pct) < 14.0 or float(y_pct) > 78.0):
                hard_fail = True
                findings.append(
                    {
                        "category": "subtitle",
                        "severity": "major",
                        "timestamp_ms": int(start_ms) if start_ms is not None else 0,
                        "frame_id": None,
                        "description": (
                            f"Subtitle #{idx + 1} vertical position y={float(y_pct):.1f}% violates "
                            "9:16 safe zone (must stay within 14%-78%)."
                        ),
                        "fix_stage": "editing",
                        "confidence": 1.0,
                    }
                )
            if x_right_pct is not None and float(x_right_pct) > 88.0:
                hard_fail = True
                findings.append(
                    {
                        "category": "subtitle",
                        "severity": "major",
                        "timestamp_ms": int(start_ms) if start_ms is not None else 0,
                        "frame_id": None,
                        "description": (
                            f"Subtitle #{idx + 1} right edge {float(x_right_pct):.1f}% overlaps 9:16 right-side UI zone (>88%)."
                        ),
                        "fix_stage": "editing",
                        "confidence": 1.0,
                    }
                )
            max_line = max((len(ln) for ln in text_val.splitlines()), default=0)
            if max_line > 42:
                findings.append(
                    {
                        "category": "subtitle",
                        "severity": "minor",
                        "timestamp_ms": int(start_ms) if start_ms is not None else 0,
                        "frame_id": None,
                        "description": f"Subtitle #{idx + 1} line length ({max_line} chars) may wrap awkwardly on mobile.",
                        "fix_stage": "editing",
                        "confidence": 0.85,
                    }
                )

        technical_pass = decode_verified and not hard_fail
        rec_stage = None if technical_pass else (findings[0]["fix_stage"] if findings else "encode")
        summary = (
            f"Technical QC PASSED ({metrics['width']}x{metrics['height']} @ {metrics['fps']}fps, "
            f"{metrics['duration_sec']}s, {len(sampled_frames)} sampled frames)."
            if technical_pass
            else f"Technical QC FAILED ({len(findings)} finding(s); decode_verified={decode_verified})."
        )

        return TechnicalQCResult(
            artifact_sha256=artifact_sha,
            technical_pass=technical_pass,
            decode_verified=decode_verified,
            metrics=metrics,
            sampled_frames=sampled_frames,
            contact_sheet_path=contact_sheet_path,
            findings=findings,
            recommended_fix_stage=rec_stage,
            summary=summary,
        )

    def run_visual_qc(
        self,
        technical_result: TechnicalQCResult,
        *,
        db: Session | None = None,
        probe_live_models: bool = True,
    ) -> dict[str, Any]:
        """Run VLM frame inspection if a downloaded VLM exists; otherwise block auto-publish honestly (`QC-05`)."""
        route = self.router.resolve_route(
            "visual_qc",
            db=db,
            requires_vision=True,
            probe_live_models=probe_live_models,
        )
        if not route.available or not route.model_id:
            return {
                "schema_version": "1.0.0",
                "agent_role": "visual_qc",
                "vlm_available": False,
                "evidence_complete": False,
                "inspected_frame_ids": [],
                "visual_craft_score": None,
                "hook_visual_clarity_score": None,
                "safe_zone_ok": None,
                "findings": [
                    {
                        "timestamp_ms": None,
                        "frame_id": None,
                        "severity": "major",
                        "description": (
                            f"Visual QC VLM unavailable ({route.status}): {route.reason} "
                            "Auto-publish is blocked; human visual review is required (NEEDS_REVIEW)."
                        ),
                        "fix_stage": "scene",
                        "confidence": 1.0,
                    }
                ],
                "unseen_frame_disclaimer": (
                    "No frames were inspected by a local Vision Language Model because none is downloaded. "
                    "No visual craft claims are asserted."
                ),
                "summary": "VLM unavailable in Lemonade; visual evidence incomplete — routing to NEEDS_REVIEW.",
            }

        if not technical_result.sampled_frames:
            return {
                "schema_version": "1.0.0",
                "agent_role": "visual_qc",
                "vlm_available": True,
                "evidence_complete": False,
                "inspected_frame_ids": [],
                "visual_craft_score": None,
                "hook_visual_clarity_score": None,
                "safe_zone_ok": None,
                "findings": [
                    {
                        "timestamp_ms": None,
                        "frame_id": None,
                        "severity": "major",
                        "description": "No sampled frames available for VLM visual inspection.",
                        "fix_stage": "encode",
                        "confidence": 1.0,
                    }
                ],
                "unseen_frame_disclaimer": "Zero video frames could be sampled for visual inspection.",
                "summary": "Visual QC incomplete because no frames were sampled.",
            }

        # Attach real contact sheet + up to 3 high-priority sampled frames (opening hook + midpoint + end)
        images_b64: list[tuple[str, str]] = []
        if technical_result.contact_sheet_path and Path(technical_result.contact_sheet_path).exists():
            raw = Path(technical_result.contact_sheet_path).read_bytes()
            images_b64.append(("image/png", base64.b64encode(raw).decode("ascii")))

        key_indices = sorted({0, len(technical_result.sampled_frames) // 2, len(technical_result.sampled_frames) - 1})
        inspected_meta = []
        for idx in key_indices[:3]:
            sf = technical_result.sampled_frames[idx]
            p = Path(sf.thumbnail_path)
            if p.exists():
                images_b64.append(("image/jpeg", base64.b64encode(p.read_bytes()).decode("ascii")))
                inspected_meta.append({"frame_id": sf.frame_id, "timestamp_ms": sf.timestamp_ms, "reason": sf.reason})

        all_sampled_ids = [sf.frame_id for sf in technical_result.sampled_frames]
        try:
            run_res = self.runner.run_agent(
                "visual_qc",
                {
                    "artifact_sha256": technical_result.artifact_sha256,
                    "sampled_frames": [
                        {"frame_id": sf.frame_id, "timestamp_ms": sf.timestamp_ms, "reason": sf.reason}
                        for sf in technical_result.sampled_frames[:24]
                    ],
                    "high_res_attached_frames": inspected_meta,
                    "technical_summary": technical_result.summary,
                },
                db=db,
                override_model_id=route.model_id,
                images_b64=images_b64,
            )
            output = dict(run_res.output)
            # Enforce frame-evidence integrity: keep only real sampled frame IDs
            valid_id_set = set(all_sampled_ids)
            output["inspected_frame_ids"] = [fid for fid in output.get("inspected_frame_ids", []) if fid in valid_id_set] or [
                m["frame_id"] for m in inspected_meta
            ]
            output["vlm_available"] = True
            return output
        except AgentValidationError as exc:
            return {
                "schema_version": "1.0.0",
                "agent_role": "visual_qc",
                "vlm_available": False,
                "evidence_complete": False,
                "inspected_frame_ids": [],
                "visual_craft_score": None,
                "hook_visual_clarity_score": None,
                "safe_zone_ok": None,
                "findings": [
                    {
                        "timestamp_ms": None,
                        "frame_id": None,
                        "severity": "major",
                        "description": f"Local VLM visual inspection failed validation: {str(exc)[:300]}",
                        "fix_stage": "scene",
                        "confidence": 1.0,
                    }
                ],
                "unseen_frame_disclaimer": "VLM call failed; frames were not verified by vision model.",
                "summary": "Visual QC failed during VLM evaluation; routing to NEEDS_REVIEW.",
            }

    def run_full_qc(
        self,
        video_path: Path | str,
        *,
        asset_ids: list[str],
        content_texts: list[str] | None = None,
        channel: ChannelProfile | None = None,
        blocked_topics_override: list[str] | None = None,
        ai_disclosure_present: bool = True,
        is_synthetic_media: bool = True,
        is_sponsored: bool = False,
        sponsor_disclosure_present: bool = False,
        factual_check_status: str = "clear",
        script_data: dict[str, Any] | None = None,
        creative_data: dict[str, Any] | None = None,
        trend_mode: str = "evergreen_fallback",
        subtitles_metadata: list[dict[str, Any]] | None = None,
        subtitles_path: Path | str | None = None,
        prior_dhashes: list[str] | None = None,
        license_override: dict[str, AssetLicenseSnapshot | dict[str, Any]] | None = None,
        viral_criteria_override: dict[str, float | int | None] | None = None,
        evidence_dir: Path | None = None,
        expect_audio: bool = True,
        require_vertical_9_16: bool = True,
        probe_live_vlm: bool = True,
        revision_number: int = 1,
        max_revisions: int = 3,
        previous_failure_signatures: list[str] | None = None,
        thresholds: GateThresholds | None = None,
        db: Session | None = None,
        production_id: str | None = None,
        artifact_id: str | None = None,
    ) -> FullQCResult:
        """Execute full independent QC pipeline and optionally persist `QCReport` + `QCFinding` rows."""
        tech = self.run_technical_qc(
            video_path,
            evidence_dir=evidence_dir,
            expect_audio=expect_audio,
            require_vertical_9_16=require_vertical_9_16,
            subtitles_metadata=subtitles_metadata,
            subtitles_path=subtitles_path,
            prior_dhashes=prior_dhashes,
            db=db,
            exclude_production_id=production_id,
        )

        visual = self.run_visual_qc(tech, db=db, probe_live_models=probe_live_vlm)

        rights = self.rights_checker.evaluate(
            asset_ids=asset_ids,
            content_texts=content_texts,
            channel=channel,
            blocked_topics_override=blocked_topics_override,
            ai_disclosure_present=ai_disclosure_present,
            is_synthetic_media=is_synthetic_media,
            is_sponsored=is_sponsored,
            sponsor_disclosure_present=sponsor_disclosure_present,
            factual_check_status=factual_check_status,
            db=db,
            license_override=license_override,
        )

        criteria = (
            dict(viral_criteria_override)
            if viral_criteria_override is not None
            else derive_criteria_from_qc_evidence(
                technical_metrics=tech.metrics,
                visual_qc=visual,
                script_data=script_data,
                creative_data=creative_data,
                trend_mode=trend_mode,
            )
        )
        vlm_available = bool(visual.get("vlm_available", False))
        evidence_complete = bool(visual.get("evidence_complete", False)) and bool(tech.sampled_frames)

        viral: ViralScoreResult = compute_viral_heuristic_score(
            criteria,
            vlm_available=vlm_available,
            evidence_complete=evidence_complete,
        )

        all_findings: list[dict[str, Any]] = []
        for f in tech.findings:
            all_findings.append(dict(f))
        for f in visual.get("findings", []):
            all_findings.append(
                {
                    "category": "visual",
                    "severity": f["severity"],
                    "timestamp_ms": f.get("timestamp_ms"),
                    "frame_id": f.get("frame_id"),
                    "description": f["description"],
                    "fix_stage": f["fix_stage"],
                    "confidence": float(f.get("confidence", 0.8)),
                }
            )
        for f in rights.findings:
            all_findings.append(
                {
                    "category": f["category"],
                    "severity": f["severity"],
                    "timestamp_ms": None,
                    "frame_id": None,
                    "description": f["description"],
                    "fix_stage": f["fix_stage"],
                    "confidence": float(f.get("confidence", 1.0)),
                }
            )

        creative_score: float | None = (
            float(visual["visual_craft_score"])
            if visual.get("visual_craft_score") is not None
            else viral.viral_heuristic_score
        )
        eff_thresholds = thresholds or GateThresholds.from_db(db)
        gate = evaluate_quality_gate(
            technical_pass=tech.technical_pass,
            rights_pass=rights.rights_pass,
            policy_pass=rights.policy_pass,
            vlm_available=vlm_available,
            evidence_complete=evidence_complete,
            creative_score=creative_score,
            viral_heuristic_score=viral.viral_heuristic_score,
            confidence=viral.confidence,
            findings=all_findings,
            revision_number=revision_number,
            max_revisions=max_revisions,
            thresholds=eff_thresholds,
            top_revisions=viral.top_revisions,
            previous_failure_signatures=previous_failure_signatures,
        )

        qc_report_id: str | None = None
        if db is not None and production_id and artifact_id:
            report = QCReport(
                production_id=production_id,
                revision_number=revision_number,
                artifact_id=artifact_id,
                artifact_sha256=tech.artifact_sha256,
                technical_pass=tech.technical_pass,
                rights_pass=rights.rights_pass,
                policy_pass=rights.policy_pass,
                vlm_available=vlm_available,
                evidence_complete=evidence_complete,
                creative_score=creative_score,
                viral_heuristic_score=viral.viral_heuristic_score,
                confidence=viral.confidence,
                decision=gate.qc_decision,
                recommended_fix_stage=gate.recommended_fix_stage,
                technical_metrics_json=tech.metrics,
                viral_breakdown_json=viral.to_dict(),
                sampled_frames_json=[sf.to_dict() for sf in tech.sampled_frames],
                summary=gate.summary,
            )
            db.add(report)
            db.flush()
            for f in all_findings:
                db.add(
                    QCFinding(
                        qc_report_id=report.id,
                        category=str(f.get("category", "technical")),
                        severity=str(f.get("severity", "info")),
                        timestamp_ms=f.get("timestamp_ms"),
                        frame_id=f.get("frame_id"),
                        description=str(f.get("description", ""))[:1000],
                        fix_stage=str(f.get("fix_stage", "scene")),
                        confidence=float(f.get("confidence", 1.0)),
                        evidence_json={
                            "contact_sheet_path": tech.contact_sheet_path,
                            "failure_signature": gate.failure_signature,
                        },
                    )
                )
            db.flush()
            qc_report_id = report.id

        return FullQCResult(
            artifact_sha256=tech.artifact_sha256,
            technical=tech,
            visual=visual,
            rights_policy=rights,
            viral=viral,
            gate=gate,
            all_findings=all_findings,
            qc_report_id=qc_report_id,
        )
