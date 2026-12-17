"""FFmpeg Master Video & Clean Platform Variant Exporter with Governance Manifests.

Capabilities:
- Probes & benchmarks ``h264_nvenc`` vs ``libx264`` on the live system cleanly (never guesses NVENC works).
- Exports ``master.mp4`` (9:16 1080x1920, constant 30fps, H.264 ``yuv420p``, BT.709 color tags,
  ``+faststart``, AAC-LC 48 kHz 192 kbps stereo) without ever silently downgrading resolution.
- Optional pixel-exact 9:16 safe-zone burned subtitles (converts SRT -> explicit PlayRes 1080x1920 ASS).
- Extracts high-impact ``poster.png`` representative frame.
- Produces clean, zero-watermark platform variants:
  ``youtube_shorts.mp4``, ``instagram_reels.mp4``, ``tiktok_export.mp4``.
- Atomically writes ``artifact_manifest.json``, ``provenance.json``, and ``rights.json`` with SHA-256,
  byte size, MIME type, parent artifact IDs, and license uncertainty verification.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vf_core.config import get_settings
from vf_core.security import sha256_file


class ExportError(RuntimeError):
    """Raised when FFmpeg encoding, probing, or manifest generation fails."""


@dataclass
class EncoderProbeResult:
    selected_encoder: str  # "h264_nvenc" or "libx264"
    nvenc_listed: bool
    nvenc_functional: bool
    nvenc_benchmark_ms: float | None
    libx264_listed: bool
    ffmpeg_version: str
    fallback_reason: str | None = None


@dataclass
class MediaProbeSummary:
    path: str
    width: int | None
    height: int | None
    fps: float | None
    duration_sec: float | None
    video_codec: str | None
    pix_fmt: str | None
    color_space: str | None
    audio_codec: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    bitrate_kbps: int | None
    size_bytes: int
    has_video: bool
    has_audio: bool


@dataclass
class VideoExporterConfig:
    production_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    revision_number: int = 1
    title: str = "Viral Factory Studio Master"
    engine_type: str = "blender_3d"
    template_name: str = "mechanical_loop"
    seed: int = 42
    fps: int = 30
    resolution_profile: str = "balanced"
    target_width: int = 1080
    target_height: int = 1920
    prefer_nvenc: bool = True
    burn_subtitles: bool = False
    poster_fraction: float = 0.34
    asset_ids: list[str] = field(default_factory=list)
    scene_sha256: str | None = None
    blender_version: str | None = None
    audio_metadata: dict[str, Any] = field(default_factory=dict)
    ai_synthetic_disclosure: bool = True


@dataclass
class ExportResult:
    output_dir: Path
    master_path: Path
    master_sha256: str
    master_probe: MediaProbeSummary
    poster_path: Path
    poster_sha256: str
    variants: dict[str, Path]
    encoder_probe: EncoderProbeResult
    artifact_manifest_path: Path
    provenance_path: Path
    rights_path: Path
    rights_cleared: bool
    resolution_profile: str
    elapsed_sec: float


# Known local/procedural asset license registry (anything unknown is flagged license_uncertain=True)
_KNOWN_ASSET_LICENSES: dict[str, dict[str, Any]] = {
    "procedural:": {
        "asset_type": "procedural_generated",
        "license_spdx": "CC0-1.0",
        "commercial_allowed": True,
        "derivative_allowed": True,
        "attribution_required": False,
        "license_uncertain": False,
    },
    "font:windows-segoe-ui-local": {
        "asset_type": "system_font",
        "license_spdx": "Windows-System-Font-Local",
        "commercial_allowed": True,
        "derivative_allowed": True,
        "attribution_required": False,
        "license_uncertain": False,
    },
    "tts:windows-sapi5-local": {
        "asset_type": "tts_voice",
        "license_spdx": "Windows-System-Speech-Local",
        "commercial_allowed": True,
        "derivative_allowed": True,
        "attribution_required": False,
        "license_uncertain": False,
    },
    "tts:piper-local": {
        "asset_type": "tts_voice",
        "license_spdx": "MIT",
        "commercial_allowed": True,
        "derivative_allowed": True,
        "attribution_required": False,
        "license_uncertain": False,
    },
}


def _resolve_ffmpeg(ffmpeg_bin: Path | None) -> Path:
    exe = Path(ffmpeg_bin) if ffmpeg_bin else get_settings().resolved_ffmpeg_bin
    if not exe.is_file():
        raise ExportError(f"FFmpeg binary not found at: {exe}")
    return exe


def _resolve_ffprobe(ffprobe_bin: Path | None) -> Path:
    exe = Path(ffprobe_bin) if ffprobe_bin else get_settings().resolved_ffprobe_bin
    if not exe.is_file():
        raise ExportError(f"FFprobe binary not found at: {exe}")
    return exe


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows path safely for FFmpeg libass/subtitles filter syntax."""
    posix = str(path.resolve()).replace("\\", "/")
    posix = posix.replace(":", r"\:").replace("'", r"\'")
    return posix


def _parse_srt_time_to_ass(ts: str) -> str:
    # SRT: HH:MM:SS,mmm -> ASS: H:MM:SS.cc
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*$", ts)
    if not m:
        return "0:00:00.00"
    hh, mm, ss, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    cs = min(99, round(ms / 10.0))
    return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"


def _srt_to_safezone_ass(srt_path: Path, ass_path: Path, *, width: int = 1080, height: int = 1920) -> Path:
    """Convert UTF-8 SRT to explicit PlayRes 9:16 safe-zone ASS preventing UI chrome collision."""
    raw = srt_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    blocks = [b.strip() for b in re.split(r"\n{2,}", raw) if b.strip()]

    scale = width / 1080.0
    font_size = max(22, round(52 * scale))
    margin_l = round(92 * scale)
    margin_r = round(154 * scale)  # Extra right clearance for Shorts/Reels/TikTok action icons
    margin_v = round(height * 0.225)  # Bottom 22.5% clearance for platform description & captions

    style_format = (
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding"
    )
    style_row = (
        f"Style: SafeDefault,Segoe UI,{font_size},&H00FFFFFF,&H0038BDF8,&H00121824,&H80090D16,"
        f"-1,0,0,0,100,100,0,0,1,3,1,2,{margin_l},{margin_r},{margin_v},1"
    )
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        style_format,
        style_row,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    events: list[str] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
        if ts_idx < 0:
            continue
        ts_parts = lines[ts_idx].split("-->")
        if len(ts_parts) != 2:
            continue
        start_ass = _parse_srt_time_to_ass(ts_parts[0])
        end_ass = _parse_srt_time_to_ass(ts_parts[1])
        text_lines = lines[ts_idx + 1 :]
        if not text_lines:
            continue
        ass_text = r"\N".join(ln.replace("{", "(").replace("}", ")") for ln in text_lines)
        events.append(f"Dialogue: 0,{start_ass},{end_ass},SafeDefault,,0,0,0,,{ass_text}")

    tmp = ass_path.with_name(ass_path.name + ".tmp")
    tmp.write_text("\n".join(header + events) + "\n", encoding="utf-8")
    os.replace(tmp, ass_path)
    return ass_path


def detect_best_h264_encoder(
    *,
    prefer_nvenc: bool = True,
    ffmpeg_bin: Path | None = None,
) -> EncoderProbeResult:
    """Benchmark live ``h264_nvenc`` initialization vs ``libx264`` and return honest availability."""
    exe = _resolve_ffmpeg(ffmpeg_bin)

    ver_proc = subprocess.run(
        [str(exe), "-version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        shell=False,
        check=False,
    )
    ffmpeg_ver = (ver_proc.stdout or "").strip().splitlines()[0] if ver_proc.stdout else "unknown"

    enc_proc = subprocess.run(
        [str(exe), "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        shell=False,
        check=False,
    )
    enc_text = enc_proc.stdout or ""
    nvenc_listed = "h264_nvenc" in enc_text
    libx264_listed = "libx264" in enc_text

    if prefer_nvenc and nvenc_listed:
        t0 = time.perf_counter()
        test_proc = subprocess.run(
            [
                str(exe),
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=360x640:r=30:d=0.1",
                "-frames:v",
                "3",
                "-c:v",
                "h264_nvenc",
                "-pix_fmt",
                "yuv420p",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            shell=False,
            check=False,
        )
        bench_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if test_proc.returncode == 0:
            return EncoderProbeResult(
                selected_encoder="h264_nvenc",
                nvenc_listed=True,
                nvenc_functional=True,
                nvenc_benchmark_ms=bench_ms,
                libx264_listed=libx264_listed,
                ffmpeg_version=ffmpeg_ver,
            )
        reason = (test_proc.stderr or "NVENC probe failed").strip()[:220]
    else:
        reason = "NVENC disabled by caller" if not prefer_nvenc else "h264_nvenc not compiled in FFmpeg"

    if not libx264_listed:
        raise ExportError("Neither functional h264_nvenc nor libx264 encoder is available in FFmpeg")

    return EncoderProbeResult(
        selected_encoder="libx264",
        nvenc_listed=nvenc_listed,
        nvenc_functional=False,
        nvenc_benchmark_ms=None,
        libx264_listed=True,
        ffmpeg_version=ffmpeg_ver,
        fallback_reason=reason,
    )


def probe_media_file(
    media_path: Path,
    *,
    ffprobe_bin: Path | None = None,
    timeout_sec: float = 30.0,
) -> MediaProbeSummary:
    """Inspect real stream codecs, resolution, framerate, color space, and duration with ffprobe."""
    exe = _resolve_ffprobe(ffprobe_bin)
    media_path = Path(media_path).resolve()
    if not media_path.is_file():
        raise ExportError(f"Media file not found for ffprobe: {media_path}")

    proc = subprocess.run(
        [
            str(exe),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        shell=False,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ExportError(f"ffprobe failed on {media_path}: {proc.stderr[:300]}")

    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    fps_val: float | None = None
    if v_stream:
        rate_str = str(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "")
        if "/" in rate_str:
            num, den = rate_str.split("/", 1)
            try:
                if float(den) > 0:
                    fps_val = round(float(num) / float(den), 3)
            except ValueError:
                fps_val = None

    dur_val: float | None = None
    try:
        if fmt.get("duration") is not None:
            dur_val = round(float(fmt["duration"]), 3)
    except ValueError:
        dur_val = None

    bitrate_kbps: int | None = None
    try:
        if fmt.get("bit_rate") is not None:
            bitrate_kbps = round(float(fmt["bit_rate"]) / 1000.0)
    except ValueError:
        bitrate_kbps = None

    return MediaProbeSummary(
        path=str(media_path),
        width=int(v_stream["width"]) if v_stream and v_stream.get("width") else None,
        height=int(v_stream["height"]) if v_stream and v_stream.get("height") else None,
        fps=fps_val,
        duration_sec=dur_val,
        video_codec=v_stream.get("codec_name") if v_stream else None,
        pix_fmt=v_stream.get("pix_fmt") if v_stream else None,
        color_space=v_stream.get("color_space") if v_stream else None,
        audio_codec=a_stream.get("codec_name") if a_stream else None,
        audio_sample_rate=int(a_stream["sample_rate"]) if a_stream and a_stream.get("sample_rate") else None,
        audio_channels=int(a_stream["channels"]) if a_stream and a_stream.get("channels") else None,
        bitrate_kbps=bitrate_kbps,
        size_bytes=media_path.stat().st_size,
        has_video=v_stream is not None,
        has_audio=a_stream is not None,
    )


def _video_encoder_args(encoder: str, *, maxrate_mbps: int | None = None) -> list[str]:
    if encoder == "h264_nvenc":
        args = [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p5",
            "-rc",
            "vbr",
            "-cq",
            "19",
            "-b:v",
            "10M",
            "-profile:v",
            "high",
            "-level:v",
            "4.2",
        ]
    else:
        args = [
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-profile:v",
            "high",
            "-level:v",
            "4.2",
        ]
    if maxrate_mbps is not None:
        args.extend(["-maxrate", f"{maxrate_mbps}M", "-bufsize", f"{maxrate_mbps * 2}M"])
    return args


def _build_rights_manifest(asset_ids: list[str], production_id: str) -> tuple[dict[str, Any], bool]:
    unique_ids = sorted({a.strip() for a in asset_ids if a and a.strip()})
    entries: list[dict[str, Any]] = []
    any_uncertain = False

    if not unique_ids:
        any_uncertain = True

    for aid in unique_ids:
        matched: dict[str, Any] | None = None
        for prefix, meta in _KNOWN_ASSET_LICENSES.items():
            if aid == prefix or aid.startswith(prefix):
                matched = dict(meta)
                break
        if matched is None:
            any_uncertain = True
            matched = {
                "asset_type": "unverified_external",
                "license_spdx": "UNKNOWN",
                "commercial_allowed": False,
                "derivative_allowed": False,
                "attribution_required": True,
                "license_uncertain": True,
            }
        entries.append({"asset_id": aid, **matched})

    rights_cleared = (not any_uncertain) and len(entries) > 0
    payload = {
        "schema_version": "1.0",
        "production_id": production_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "rights_cleared": rights_cleared,
        "has_uncertain_licenses": any_uncertain,
        "assets": entries,
    }
    return payload, rights_cleared


def export_master_and_variants(
    frames_dir: Path,
    mixed_audio_wav: Path,
    out_dir: Path,
    *,
    config: VideoExporterConfig | None = None,
    subtitles_srt: Path | None = None,
    ffmpeg_bin: Path | None = None,
    ffprobe_bin: Path | None = None,
    timeout_sec: float = 300.0,
) -> ExportResult:
    """Encode 9:16 master.mp4, poster.png, clean zero-watermark platform variants, and governance manifests."""
    t_start = time.perf_counter()
    cfg = config or VideoExporterConfig()
    exe_ffmpeg = _resolve_ffmpeg(ffmpeg_bin)
    exe_ffprobe = _resolve_ffprobe(ffprobe_bin)

    frames_dir = Path(frames_dir).resolve()
    mixed_audio_wav = Path(mixed_audio_wav).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not frames_dir.is_dir():
        raise ExportError(f"Frames directory not found: {frames_dir}")
    frame_files = sorted(frames_dir.glob("frame_*.png"))
    if not frame_files:
        raise ExportError(f"No frame_*.png files found in {frames_dir}")
    if not mixed_audio_wav.is_file():
        raise ExportError(f"Mixed audio WAV not found: {mixed_audio_wav}")

    # Probe first frame to verify actual source resolution (never silently lie about upscaling/downgrading)
    first_probe = probe_media_file(frame_files[0], ffprobe_bin=exe_ffprobe)
    src_w = first_probe.width or cfg.target_width
    src_h = first_probe.height or cfg.target_height

    # Detect start frame number cleanly from first frame filename (e.g. frame_0001.png -> 1)
    m_start = re.search(r"frame_(\d+)\.png$", frame_files[0].name)
    start_number = int(m_start.group(1)) if m_start else 1

    enc_probe = detect_best_h264_encoder(prefer_nvenc=cfg.prefer_nvenc, ffmpeg_bin=exe_ffmpeg)

    # Assemble video filter chain
    vf_parts: list[str] = []
    if src_w != cfg.target_width or src_h != cfg.target_height:
        vf_parts.append(f"scale={cfg.target_width}:{cfg.target_height}:flags=lanczos")
    vf_parts.append("setsar=1")

    ass_path: Path | None = None
    if cfg.burn_subtitles and subtitles_srt is not None and Path(subtitles_srt).is_file():
        srt_p = Path(subtitles_srt).resolve()
        if srt_p.stat().st_size > 10:
            ass_path = _srt_to_safezone_ass(
                srt_p,
                out_dir / "subtitles_safezone.ass",
                width=cfg.target_width,
                height=cfg.target_height,
            )
            vf_parts.append(f"ass='{_escape_ffmpeg_filter_path(ass_path)}'")

    vf_str = ",".join(vf_parts)
    master_path = out_dir / "master.mp4"
    tmp_master = out_dir / "master.tmp.mp4"

    cmd_master = [
        str(exe_ffmpeg),
        "-hide_banner",
        "-y",
        "-framerate",
        str(cfg.fps),
        "-start_number",
        str(start_number),
        "-i",
        str(frames_dir / "frame_%04d.png"),
        "-i",
        str(mixed_audio_wav),
        "-vf",
        vf_str,
        "-r",
        str(cfg.fps),
        *_video_encoder_args(enc_probe.selected_encoder),
        "-pix_fmt",
        "yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-metadata",
        f"title={cfg.title}",
        "-shortest",
        str(tmp_master),
    ]
    proc_m = subprocess.run(
        cmd_master,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        shell=False,
        check=False,
    )
    if proc_m.returncode != 0 or not tmp_master.is_file() or tmp_master.stat().st_size == 0:
        raise ExportError(f"FFmpeg master.mp4 encode failed: {proc_m.stderr[-600:]}")
    os.replace(tmp_master, master_path)

    master_probe = probe_media_file(master_path, ffprobe_bin=exe_ffprobe)
    if not master_probe.has_video or not master_probe.has_audio:
        raise ExportError("Encoded master.mp4 is missing video or audio stream")

    # Extract high-impact representative poster.png cleanly
    poster_path = out_dir / "poster.png"
    tmp_poster = out_dir / "poster.tmp.png"
    dur = master_probe.duration_sec or (len(frame_files) / float(cfg.fps))
    poster_ts = max(0.25, min(max(0.25, dur - 0.5), dur * cfg.poster_fraction))
    cmd_poster = [
        str(exe_ffmpeg),
        "-hide_banner",
        "-y",
        "-ss",
        f"{poster_ts:.3f}",
        "-i",
        str(master_path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={cfg.target_width}:{cfg.target_height}:flags=lanczos",
        str(tmp_poster),
    ]
    proc_p = subprocess.run(
        cmd_poster,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
        shell=False,
        check=False,
    )
    if proc_p.returncode != 0 or not tmp_poster.is_file() or tmp_poster.stat().st_size < 256:
        raise ExportError(f"Poster extraction failed: {proc_p.stderr[-300:]}")
    os.replace(tmp_poster, poster_path)

    # Clean, zero-watermark platform variants
    variant_specs: list[tuple[str, str, int | None]] = [
        ("youtube_shorts", "youtube_shorts.mp4", None),
        ("instagram_reels", "instagram_reels.mp4", 12),
        ("tiktok_export", "tiktok_export.mp4", 14),
    ]
    variants_out: dict[str, Path] = {}
    variant_probes: dict[str, MediaProbeSummary] = {}

    for v_key, v_filename, maxrate_mbps in variant_specs:
        v_path = out_dir / v_filename
        v_tmp = out_dir / f"{v_key}.tmp.mp4"
        # Remux losslessly when bitrate already safely within platform ceiling, else clean capped encode
        needs_reencode = (
            maxrate_mbps is not None
            and master_probe.bitrate_kbps is not None
            and master_probe.bitrate_kbps > maxrate_mbps * 1000
        )
        if needs_reencode:
            v_cmd = [
                str(exe_ffmpeg),
                "-hide_banner",
                "-y",
                "-i",
                str(master_path),
                *_video_encoder_args(enc_probe.selected_encoder, maxrate_mbps=maxrate_mbps),
                "-pix_fmt",
                "yuv420p",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                "-metadata",
                f"comment=clean_variant:{v_key}",
                str(v_tmp),
            ]
        else:
            v_cmd = [
                str(exe_ffmpeg),
                "-hide_banner",
                "-y",
                "-i",
                str(master_path),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                "-metadata",
                f"comment=clean_variant:{v_key}",
                str(v_tmp),
            ]
        vp = subprocess.run(
            v_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            shell=False,
            check=False,
        )
        if vp.returncode != 0 or not v_tmp.is_file() or v_tmp.stat().st_size == 0:
            raise ExportError(f"Variant export '{v_key}' failed: {vp.stderr[-400:]}")
        os.replace(v_tmp, v_path)
        variants_out[v_key] = v_path
        variant_probes[v_key] = probe_media_file(v_path, ffprobe_bin=exe_ffprobe)

    # Governance manifests: artifact_manifest.json, provenance.json, rights.json
    master_id = str(uuid.uuid4())
    master_sha = sha256_file(master_path)
    poster_sha = sha256_file(poster_path)

    artifacts_entries: list[dict[str, Any]] = [
        {
            "artifact_id": master_id,
            "artifact_type": "master_mp4",
            "relative_path": master_path.name,
            "mime_type": "video/mp4",
            "size_bytes": master_path.stat().st_size,
            "sha256": master_sha,
            "parent_artifact_id": None,
            "resolution_profile": cfg.resolution_profile,
            "source_resolution": f"{src_w}x{src_h}",
            "output_resolution": f"{master_probe.width}x{master_probe.height}",
            "upscaled_from_source": (src_w != master_probe.width or src_h != master_probe.height),
            "probe": asdict(master_probe),
        },
        {
            "artifact_id": str(uuid.uuid4()),
            "artifact_type": "poster_png",
            "relative_path": poster_path.name,
            "mime_type": "image/png",
            "size_bytes": poster_path.stat().st_size,
            "sha256": poster_sha,
            "parent_artifact_id": master_id,
            "resolution_profile": cfg.resolution_profile,
        },
    ]

    for v_key, v_path in variants_out.items():
        artifacts_entries.append(
            {
                "artifact_id": str(uuid.uuid4()),
                "artifact_type": f"variant_{v_key}",
                "relative_path": v_path.name,
                "mime_type": "video/mp4",
                "size_bytes": v_path.stat().st_size,
                "sha256": sha256_file(v_path),
                "parent_artifact_id": master_id,
                "resolution_profile": cfg.resolution_profile,
                "watermark_free": True,
                "probe": asdict(variant_probes[v_key]),
            }
        )

    if subtitles_srt is not None and Path(subtitles_srt).is_file():
        srt_p = Path(subtitles_srt).resolve()
        artifacts_entries.append(
            {
                "artifact_id": str(uuid.uuid4()),
                "artifact_type": "subtitles_srt",
                "relative_path": srt_p.name,
                "mime_type": "application/x-subrip",
                "size_bytes": srt_p.stat().st_size,
                "sha256": sha256_file(srt_p),
                "parent_artifact_id": master_id,
                "burned_into_master": cfg.burn_subtitles and ass_path is not None,
            }
        )

    artifact_manifest_path = out_dir / "artifact_manifest.json"
    _atomic_write_json(
        artifact_manifest_path,
        {
            "schema_version": "1.0",
            "production_id": cfg.production_id,
            "revision_number": cfg.revision_number,
            "resolution_profile": cfg.resolution_profile,
            "generated_at": datetime.now(UTC).isoformat(),
            "artifacts": artifacts_entries,
        },
    )

    provenance_path = out_dir / "provenance.json"
    _atomic_write_json(
        provenance_path,
        {
            "schema_version": "1.0",
            "production_id": cfg.production_id,
            "revision_number": cfg.revision_number,
            "title": cfg.title,
            "engine_type": cfg.engine_type,
            "template_name": cfg.template_name,
            "seed": cfg.seed,
            "scene_sha256": cfg.scene_sha256,
            "master_sha256": master_sha,
            "resolution_profile": cfg.resolution_profile,
            "source_resolution": f"{src_w}x{src_h}",
            "output_resolution": f"{master_probe.width}x{master_probe.height}",
            "encoder": asdict(enc_probe),
            "blender_version": cfg.blender_version,
            "audio": cfg.audio_metadata,
            "ai_synthetic_disclosure": cfg.ai_synthetic_disclosure,
            "local_only_zero_cloud_api": True,
            "generated_at": datetime.now(UTC).isoformat(),
        },
    )

    rights_payload, rights_cleared = _build_rights_manifest(cfg.asset_ids, cfg.production_id)
    rights_path = out_dir / "rights.json"
    _atomic_write_json(rights_path, rights_payload)

    return ExportResult(
        output_dir=out_dir,
        master_path=master_path,
        master_sha256=master_sha,
        master_probe=master_probe,
        poster_path=poster_path,
        poster_sha256=poster_sha,
        variants=variants_out,
        encoder_probe=enc_probe,
        artifact_manifest_path=artifact_manifest_path,
        provenance_path=provenance_path,
        rights_path=rights_path,
        rights_cleared=rights_cleared,
        resolution_profile=cfg.resolution_profile,
        elapsed_sec=round(time.perf_counter() - t_start, 3),
    )
