"""Host orchestrator for Blender 4.5 LTS headless 3D rendering.

Security & Reliability:
- Invokes ``blender.exe`` exclusively with ``shell=False``, explicit arg list, ``--factory-startup``,
  and ``--disable-autoexec``.
- Strictly validates ``SceneDSL`` with Pydantic v2 before writing ``scene.json`` or starting Blender.
- Streams real-time frame progress (``VF_FRAME_DONE``), supports graceful mid-render pause/cancel
  preserving completed frames on disk for ``--resume`` recovery (VID-04), and enforces timeouts.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engines.blender.scene_builder import is_valid_png
from engines.blender.scene_dsl import SceneDSL, validate_scene_dsl
from vf_core.config import get_settings
from vf_core.hardware import check_resource_guardrails
from vf_core.security import sha256_file


class BlenderRenderError(RuntimeError):
    """Raised when Blender fails to build or render a scene."""


class BlenderRenderTimeoutError(BlenderRenderError):
    """Raised when a Blender render exceeds its configured wall-clock timeout."""


class BlenderRenderCancelledError(BlenderRenderError):
    """Raised when a render is cleanly paused or cancelled via callback."""


@dataclass
class RenderProgress:
    frame: int
    completed: int
    total: int
    resumed: bool
    measured_fps: float | None = None
    eta_seconds: float | None = None

    @property
    def progress_pct(self) -> float:
        return round((self.completed / max(1, self.total)) * 100.0, 2)


@dataclass
class BlenderRenderResult:
    scene_id: str
    template_name: str
    render_profile: str
    playblast: bool
    frames_dir: Path
    scene_json_path: Path
    scene_json_sha256: str
    blend_path: Path
    blend_sha256: str
    manifest_path: Path
    completed_frames: int
    resumed_frames: int
    total_target_frames: int
    measured_fps: float | None
    elapsed_sec: float
    frame_files: list[Path] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)


def inspect_blender_version(blender_bin: Path | None = None) -> dict[str, Any]:
    """Probe Blender executable availability and version string cleanly (shell=False)."""
    exe = Path(blender_bin) if blender_bin else get_settings().resolved_blender_bin
    if not exe.is_file():
        return {"available": False, "path": str(exe), "version": None, "error": "blender.exe not found"}
    try:
        proc = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
            return {
                "available": False,
                "path": str(exe),
                "version": None,
                "error": (proc.stderr or proc.stdout).strip()[:300],
            }
        first_line = (proc.stdout or "").strip().splitlines()[0] if proc.stdout else "unknown"
        return {"available": True, "path": str(exe), "version": first_line, "error": None}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"available": False, "path": str(exe), "version": None, "error": str(exc)}


def _reader_thread(stream: Any, out_queue: queue.Queue[str | None]) -> None:
    try:
        for line in iter(stream.readline, ""):
            out_queue.put(line)
    except (ValueError, OSError):
        pass
    finally:
        out_queue.put(None)


def render_scene(
    scene_dsl: SceneDSL | dict[str, Any] | Path,
    work_dir: Path,
    *,
    blender_bin: Path | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
    resume: bool = True,
    playblast: bool = False,
    timeout_sec: float = 1800.0,
    enforce_guardrails: bool = True,
    min_free_vram_mb: int = 2048,
    progress_cb: Callable[[RenderProgress], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> BlenderRenderResult:
    """Validate SceneDSL and execute Blender 4.5 LTS headless render with resume & cancel support."""
    dsl = validate_scene_dsl(scene_dsl)
    exe = Path(blender_bin) if blender_bin else get_settings().resolved_blender_bin
    if not exe.is_file():
        raise BlenderRenderError(f"Blender binary not found at: {exe}")

    if enforce_guardrails:
        ok, violations, _ = check_resource_guardrails(
            min_free_vram_mb=min_free_vram_mb,
            require_gpu=(dsl.renderer == "CYCLES" or not playblast),
        )
        if not ok:
            raise BlenderRenderError(f"Hardware guardrails blocked Blender render: {'; '.join(violations)}")

    work_dir = Path(work_dir).resolve()
    frames_dir = work_dir / ("playblast_frames" if playblast else "frames")
    work_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)

    scene_json_path = work_dir / "scene.json"
    tmp_scene = work_dir / "scene.json.tmp"
    tmp_scene.write_text(dsl.to_canonical_json(), encoding="utf-8")
    os.replace(tmp_scene, scene_json_path)

    blend_path = work_dir / "project.blend"
    builder_script = Path(__file__).resolve().parent / "scene_builder.py"
    if not builder_script.is_file():
        raise BlenderRenderError(f"Missing scene_builder.py at {builder_script}")

    f_start = dsl.frame_start if start_frame is None else max(dsl.frame_start, int(start_frame))
    f_end = dsl.frame_end if end_frame is None else min(dsl.frame_end, int(end_frame))
    if f_end < f_start:
        raise BlenderRenderError(f"Invalid frame range: {f_start}..{f_end}")

    cmd = [
        str(exe),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--python",
        str(builder_script),
        "--",
        "--scene",
        str(scene_json_path),
        "--out-dir",
        str(frames_dir),
        "--blend-out",
        str(blend_path),
        "--start-frame",
        str(f_start),
        "--end-frame",
        str(f_end),
    ]
    if resume:
        cmd.append("--resume")
    if playblast:
        cmd.append("--playblast")

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        cwd=str(work_dir),
    )

    line_queue: queue.Queue[str | None] = queue.Queue()
    reader = threading.Thread(target=_reader_thread, args=(proc.stdout, line_queue), daemon=True)
    reader.start()

    tail_logs: list[str] = []
    eof = False
    try:
        while True:
            if cancel_check is not None and cancel_check():
                proc.terminate()
                try:
                    proc.wait(timeout=6.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
                raise BlenderRenderCancelledError(
                    f"Blender render cancelled cleanly; valid frames preserved in {frames_dir}"
                )

            elapsed = time.perf_counter() - t0
            if elapsed > timeout_sec:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
                raise BlenderRenderTimeoutError(
                    f"Blender render timed out after {elapsed:.1f}s (limit {timeout_sec:.1f}s)"
                )

            try:
                line = line_queue.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None and eof:
                    break
                continue

            if line is None:
                eof = True
                if proc.poll() is not None:
                    break
                continue

            stripped = line.strip()
            if stripped:
                tail_logs.append(stripped)
                if len(tail_logs) > 80:
                    tail_logs = tail_logs[-80:]

            if stripped.startswith("VF_FRAME_DONE "):
                raw_json = stripped[len("VF_FRAME_DONE ") :].strip()
                with contextlib.suppress(json.JSONDecodeError, KeyError, TypeError, ValueError):
                    evt = json.loads(raw_json)
                    if progress_cb is not None:
                        progress_cb(
                            RenderProgress(
                                frame=int(evt["frame"]),
                                completed=int(evt["completed"]),
                                total=int(evt["total"]),
                                resumed=bool(evt.get("resumed", False)),
                                measured_fps=evt.get("measured_fps"),
                                eta_seconds=evt.get("eta_seconds"),
                            )
                        )
    finally:
        if proc.stdout is not None:
            with contextlib.suppress(OSError):
                proc.stdout.close()
        reader.join(timeout=2.0)

    returncode = proc.wait(timeout=10.0)
    elapsed_total = round(time.perf_counter() - t0, 3)
    if returncode != 0:
        log_excerpt = "\n".join(tail_logs[-20:])
        raise BlenderRenderError(
            f"Blender exited with code {returncode} after {elapsed_total}s:\n{log_excerpt}"
        )

    manifest_path = frames_dir / "frame_manifest.json"
    if not manifest_path.is_file():
        raise BlenderRenderError(f"Blender completed without producing {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if not blend_path.is_file() or blend_path.stat().st_size == 0:
        raise BlenderRenderError(f"Blender did not save a valid .blend file at {blend_path}")

    frame_files = sorted(frames_dir.glob("frame_*.png"))
    valid_frames = [p for p in frame_files if is_valid_png(p)]
    expected_count = int(manifest.get("total_target_frames", 0))
    if len(valid_frames) < expected_count or expected_count == 0:
        raise BlenderRenderError(
            f"Frame verification failed: found {len(valid_frames)} valid PNGs, expected {expected_count}"
        )

    return BlenderRenderResult(
        scene_id=dsl.scene_id,
        template_name=dsl.template_name,
        render_profile="preview" if playblast else dsl.render_profile,
        playblast=playblast,
        frames_dir=frames_dir,
        scene_json_path=scene_json_path,
        scene_json_sha256=sha256_file(scene_json_path),
        blend_path=blend_path,
        blend_sha256=sha256_file(blend_path),
        manifest_path=manifest_path,
        completed_frames=int(manifest.get("completed_frames", len(valid_frames))),
        resumed_frames=int(manifest.get("resumed_frames", 0)),
        total_target_frames=expected_count,
        measured_fps=manifest.get("measured_fps"),
        elapsed_sec=elapsed_total,
        frame_files=valid_frames,
        manifest=manifest,
    )
