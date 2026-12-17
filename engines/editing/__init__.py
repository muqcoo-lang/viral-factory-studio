"""FFmpeg master video, poster, zero-watermark platform variant, and provenance/rights exporter."""

from __future__ import annotations

from engines.editing.exporter import (
    EncoderProbeResult,
    ExportError,
    ExportResult,
    MediaProbeSummary,
    VideoExporterConfig,
    detect_best_h264_encoder,
    export_master_and_variants,
    probe_media_file,
)

__all__ = [
    "EncoderProbeResult",
    "ExportError",
    "ExportResult",
    "MediaProbeSummary",
    "VideoExporterConfig",
    "detect_best_h264_encoder",
    "export_master_and_variants",
    "probe_media_file",
]
