"""Windows Host Media Worker for Viral Factory AI Studio.

Claims durable jobs atomically from PostgreSQL (`SKIP LOCKED`), coordinates the single-GPU
budget on RTX 3060 Ti (Lemonade unload -> Blender/FFmpeg handoff), renders real 3D/2D
frames with atomic resume (`VID-04`), synthesizes CC0 audio + EBU R128 loudness mix,
exports 9:16 H.264/AAC master + platform variants, and executes independent QC + revision gate.
"""

from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import socket
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

# Ensure repository root is importable when executed directly as a script
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from engines.animation2d import build_2d_spec_from_brief, render_2d_animation  # noqa: E402
from engines.audio import (  # noqa: E402
    cues_from_timeline_shots,
    export_srt_and_vtt,
    generate_subtitles_from_beats,
    mix_audio_stems,
    synthesize_narration,
    synthesize_soundtrack,
)
from engines.blender import (  # noqa: E402
    BlenderRenderCancelledError,
    generate_scene_dsl,
    render_scene,
)
from engines.editing import VideoExporterConfig, export_master_and_variants  # noqa: E402
from services.agents.qc_engine import IndependentQCEngine  # noqa: E402
from services.agents.revision_router import GateThresholds  # noqa: E402
from services.agents.runner import AgentRunner, AgentValidationError  # noqa: E402
from services.model_router import GPUManager, ModelRouter  # noqa: E402
from vf_core.config import get_settings  # noqa: E402
from vf_core.db import db_session, init_engine  # noqa: E402
from vf_core.enums import JobStatus, ProductionStatus  # noqa: E402
from vf_core.hardware import query_nvidia_gpu  # noqa: E402
from vf_core.models import (  # noqa: E402
    Artifact,
    ChannelProfile,
    Job,
    JobAttempt,
    LocalSetting,
    Production,
    ProductionRevision,
)
from vf_core.security import redact_secrets, sha256_file  # noqa: E402
from vf_core.state_machine import (  # noqa: E402
    InvalidTransitionError,
    claim_next_job,
    emit_job_event,
    recover_expired_leases,
    renew_job_lease,
    transition_job,
    transition_production,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("viralfactory.worker")


def _worker_id() -> str:
    return f"win-worker-{socket.gethostname()}-{os.getpid()}"


def _is_production_paused(db: Session) -> bool:
    row = db.get(LocalSetting, "system.automation_mode")
    if row is None:
        return False
    val = row.value_json or {}
    return bool(val.get("production_paused", False)) or val.get("mode") == "off"


def _resolve_media_root(db: Session) -> Path:
    row = db.get(LocalSetting, "system.storage")
    if row and isinstance(row.value_json, dict) and row.value_json.get("media_root"):
        p = Path(row.value_json["media_root"])
        p.mkdir(parents=True, exist_ok=True)
        return p
    p = get_settings().resolved_media_root
    p.mkdir(parents=True, exist_ok=True)
    return p


def _register_artifact(
    db: Session,
    *,
    media_root: Path,
    production_id: str,
    revision_number: int,
    artifact_type: str,
    file_path: Path,
    mime_type: str | None = None,
    parent_artifact_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Artifact:
    rel = file_path.resolve().relative_to(media_root.resolve()).as_posix()
    mime = mime_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    art = Artifact(
        production_id=production_id,
        revision_number=revision_number,
        artifact_type=artifact_type,
        relative_path=rel,
        mime_type=mime,
        size_bytes=file_path.stat().st_size,
        sha256=sha256_file(file_path),
        parent_artifact_id=parent_artifact_id,
        metadata_json=metadata or {},
    )
    db.add(art)
    db.flush()
    return art


def _safe_prod_transition(db: Session, prod: Production, target: ProductionStatus, actor: str, reason: str) -> None:
    try:
        transition_production(db, prod, target, actor=actor, reason=reason)
    except InvalidTransitionError:
        prod.status = target.value
        prod.updated_at = datetime.now(UTC)


def _check_cancel_or_pause(job_id: str) -> bool:
    with db_session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return True
        return j.status in (JobStatus.CANCEL_REQUESTED.value, JobStatus.CANCELLED.value, JobStatus.PAUSE_REQUESTED.value)


def _update_progress(
    job_id: str,
    worker_id: str,
    *,
    stage: str,
    progress_pct: float,
    frames_completed: int | None = None,
    frames_total: int | None = None,
    eta_seconds: float | None = None,
    message: str | None = None,
) -> None:
    with db_session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return
        j.current_stage = stage
        j.progress_pct = round(max(0.0, min(100.0, progress_pct)), 1)
        if frames_completed is not None:
            j.frames_completed = frames_completed
        if frames_total is not None:
            j.frames_total = frames_total
        j.eta_seconds = round(eta_seconds, 1) if eta_seconds is not None else None
        renew_job_lease(s, job_id, worker_id, lease_seconds=180)
        if message:
            emit_job_event(
                s,
                job_id=job_id,
                production_id=j.production_id,
                event_type="job.progress",
                stage=stage,
                message=message,
                payload={"progress_pct": j.progress_pct, "frames_completed": j.frames_completed, "frames_total": j.frames_total},
            )


def execute_production_job(job_id: str, attempt_id: str, worker_id: str) -> None:
    """Execute end-to-end production pipeline (Planning -> GPU Handoff -> Render -> Audio -> Export -> QC)."""
    t0 = time.perf_counter()
    peak_vram_mb = 0
    settings = get_settings()

    def _track_vram() -> None:
        nonlocal peak_vram_mb
        g = query_nvidia_gpu()
        if g.available and g.vram_used_mb is not None:
            peak_vram_mb = max(peak_vram_mb, g.vram_used_mb)

    with db_session() as db:
        job = db.get(Job, job_id)
        if job is None or not job.production_id:
            raise RuntimeError(f"Job {job_id} missing production_id")
        prod = db.get(Production, job.production_id)
        if prod is None:
            raise RuntimeError(f"Production {job.production_id} not found")
        channel = db.get(ChannelProfile, prod.channel_id)
        media_root = _resolve_media_root(db)

        transition_job(db, job, JobStatus.RUNNING, actor=worker_id, reason="execution_started")
        payload = dict(job.payload_json or {})
        revision_number = int(payload.get("revision_number") or prod.current_revision)
        use_llm = bool(payload.get("use_llm", True))
        voice_mode = str(payload.get("voice_mode") or (prod.config_snapshot or {}).get("voice_mode") or "non_verbal")

        prod_id = prod.id
        title = prod.title
        brief_text = prod.brief_text
        template_name = prod.template_name
        engine_type = prod.engine_type
        render_profile = prod.render_profile
        duration_sec = prod.target_duration_sec
        seed = prod.seed
        palette = dict(channel.brand_palette) if channel else {}
        brand_name = channel.brand_name if channel else "Kinetic Atelier Shorts"
        qc_thresh_cfg = (db.get(LocalSetting, "system.qc_thresholds").value_json if db.get(LocalSetting, "system.qc_thresholds") else {})

    # UUID-based project directory (never use untrusted user title as path!)
    rev_dir = media_root / "projects" / prod_id / f"rev_{revision_number}"
    frames_dir = rev_dir / "frames"
    audio_dir = rev_dir / "audio"
    export_dir = rev_dir / "export"
    qc_dir = rev_dir / "qc"
    for d in (rev_dir, frames_dir, audio_dir, export_dir, qc_dir):
        d.mkdir(parents=True, exist_ok=True)

    router = ModelRouter(settings=settings)
    gpu_mgr = GPUManager(lemonade_client=router.lemonade, settings=settings)
    agent_runner = AgentRunner(router=router, settings=settings)
    qc_engine = IndependentQCEngine(settings=settings, model_router=router, agent_runner=agent_runner)

    # 1. PLANNING STAGE (Lemonade Local AI when enabled & healthy)
    _update_progress(job_id, worker_id, stage="planning", progress_pct=8.0, message="Yaratıcı senaryo ve sahne planı hazırlanıyor")
    with db_session() as db:
        prod = db.get(Production, prod_id)
        assert prod is not None
        _safe_prod_transition(db, prod, ProductionStatus.SCRIPT, worker_id, "planning_started")

    creative_out: dict[str, Any] = {}
    script_out: dict[str, Any] = {}
    storyboard_out: dict[str, Any] = {}
    llm_used = False

    lem_health = router.lemonade.health()
    offline_mode = (not use_llm) or (not lem_health.healthy)
    if use_llm and not lem_health.healthy:
        logger.warning("Lemonade unreachable for job %s; using explicit local deterministic planner fallback.", job_id)

    try:
        with db_session() as db:
            res_creative = agent_runner.run_agent(
                "creative_director",
                {
                    "channel_brand": brand_name,
                    "template_name": template_name,
                    "target_duration_sec": duration_sec,
                    "seed": seed,
                },
                untrusted_fields={"title": title, "brief_text": brief_text},
                db=db,
                offline_fallback=offline_mode,
            )
            creative_out = res_creative.output
            llm_used = not res_creative.offline_fallback_used
            _track_vram()

            res_script = agent_runner.run_agent(
                "script_writer",
                {
                    "concept": creative_out,
                    "target_duration_sec": duration_sec,
                    "voice_mode": voice_mode,
                    "language": "en-US",
                },
                db=db,
                offline_fallback=offline_mode,
            )
            script_out = res_script.output
            _track_vram()

            res_sb = agent_runner.run_agent(
                "storyboard_artist",
                {
                    "script": script_out,
                    "template_name": template_name,
                    "target_duration_sec": duration_sec,
                    "brand_palette": palette,
                },
                db=db,
                offline_fallback=offline_mode,
            )
            storyboard_out = res_sb.output
            _track_vram()
    except (AgentValidationError, Exception) as exc:
        logger.warning("Live LLM agent step failed (%s); falling back cleanly to deterministic planner.", redact_secrets(str(exc)))
        res_creative = agent_runner.run_agent("creative_director", {"title": title, "brief_text": brief_text, "target_duration_sec": duration_sec}, offline_fallback=True)
        res_script = agent_runner.run_agent("script_writer", {"concept": res_creative.output, "target_duration_sec": duration_sec}, offline_fallback=True)
        res_sb = agent_runner.run_agent("storyboard_artist", {"script": res_script.output, "target_duration_sec": duration_sec}, offline_fallback=True)
        creative_out, script_out, storyboard_out = res_creative.output, res_script.output, res_sb.output

    # CRITICAL RTX 3060 Ti 8 GB VRAM HANDOFF: unload Lemonade LLM BEFORE Blender / NVENC starts!
    if llm_used:
        _update_progress(job_id, worker_id, stage="vram_handoff", progress_pct=18.0, message="Lemonade VRAM boşaltılıyor (Blender GPU hazırlığı)")
        gpu_mgr.unload_llm_for_vram()

    # Save brief, script, storyboard JSON files
    brief_path = rev_dir / "brief.json"
    script_path = rev_dir / "script.json"
    sb_path = rev_dir / "storyboard.json"
    brief_path.write_text(json.dumps({"title": title, "brief": brief_text, "seed": seed, "template": template_name, "creative": creative_out}, indent=2, ensure_ascii=False), encoding="utf-8")
    script_path.write_text(json.dumps(script_out, indent=2, ensure_ascii=False), encoding="utf-8")
    sb_path.write_text(json.dumps(storyboard_out, indent=2, ensure_ascii=False), encoding="utf-8")

    with db_session() as db:
        prod = db.get(Production, prod_id)
        assert prod is not None
        _safe_prod_transition(db, prod, ProductionStatus.STORYBOARD, worker_id, "storyboard_ready")
        rev_row = db.execute(
            select(ProductionRevision)
            .where(ProductionRevision.production_id == prod_id, ProductionRevision.revision_number == revision_number)
            .limit(1)
        ).scalar_one_or_none()
        if rev_row:
            rev_row.script_json = script_out
            rev_row.storyboard_json = storyboard_out

    # 2. RENDER STAGE (Real Blender 4.5 LTS 3D OR Real Pillow/NumPy 2D Motion)
    asset_ids: list[str] = []
    scene_json_path: Path | None = None
    blend_path: Path | None = None
    cues = []
    fps = 30
    res_wh = (1080, 1920)
    if render_profile == "preview":
        res_wh = (360, 640)

    with db_session() as db:
        prod = db.get(Production, prod_id)
        assert prod is not None
        _safe_prod_transition(db, prod, ProductionStatus.RENDERING, worker_id, f"render_{engine_type}")

    if engine_type == "animation_2d" or template_name in ("kinetic_typography", "science_explainer"):
        _update_progress(job_id, worker_id, stage="render_2d", progress_pct=24.0, message="2D Motion Graphics kareleri üretiliyor")
        style_2d = "science_blueprint" if template_name == "science_explainer" else "editorial_dark"
        spec_2d = build_2d_spec_from_brief(
            brief_text,
            title=title,
            duration_sec=duration_sec,
            seed=seed,
            render_profile=render_profile,  # type: ignore[arg-type]
            resolution=res_wh,
            fps=fps,
            style=style_2d,  # type: ignore[arg-type]
            brand_label=brand_name.upper()[:36],
        )
        scene_json_path = rev_dir / "scene.json"
        scene_json_path.write_text(spec_2d.model_dump_json(indent=2), encoding="utf-8")
        asset_ids.extend(spec_2d.asset_ids)

        def _on_2d_prog(pr):
            pct = 24.0 + 46.0 * (pr.completed / max(1, pr.total))
            if pr.completed % 30 == 0 or pr.completed == pr.total:
                _update_progress(
                    job_id,
                    worker_id,
                    stage="render_2d",
                    progress_pct=pct,
                    frames_completed=pr.completed,
                    frames_total=pr.total,
                    eta_seconds=pr.eta_seconds,
                )

        res_2d = render_2d_animation(
            spec_2d,
            rev_dir,
            resume=True,
            progress_cb=_on_2d_prog,
            cancel_check=lambda: _check_cancel_or_pause(job_id),
        )
        frames_dir = res_2d.frames_dir
        cues = cues_from_timeline_shots(
            [{"start_frame": i * (duration_sec * fps // len(spec_2d.beats)) + 1, "sfx_cue": b.beat_cue} for i, b in enumerate(spec_2d.beats)],
            fps=fps,
        )
    else:
        _update_progress(job_id, worker_id, stage="render_3d", progress_pct=24.0, message=f"Blender 4.5 LTS 3D render başlıyor ({template_name})")
        # Balanced default uses 720x1280 for fast 8GB-VRAM EEVEE render, then exporter scales cleanly or keeps 1080x1920!
        # Let's render native 1080x1920 on balanced/premium when duration <= 25s (EEVEE Next on RTX 3060 Ti is super fast!).
        dsl = generate_scene_dsl(
            template_name,
            brief=brief_text,
            seed=seed,
            palette=palette or None,
            duration_sec=duration_sec,
            render_profile=render_profile,  # type: ignore[arg-type]
            title=title,
            fps=fps,
            resolution=res_wh,
        )
        asset_ids.extend(dsl.asset_ids)
        with db_session() as db:
            rev_row = db.execute(
                select(ProductionRevision)
                .where(ProductionRevision.production_id == prod_id, ProductionRevision.revision_number == revision_number)
                .limit(1)
            ).scalar_one_or_none()
            if rev_row:
                rev_row.scene_dsl_json = dsl.model_dump(mode="json")

        def _on_3d_prog(pr):
            _track_vram()
            pct = 24.0 + 46.0 * (pr.completed / max(1, pr.total))
            if pr.completed % 15 == 0 or pr.completed == pr.total:
                _update_progress(
                    job_id,
                    worker_id,
                    stage="render_3d",
                    progress_pct=pct,
                    frames_completed=pr.completed,
                    frames_total=pr.total,
                    eta_seconds=pr.eta_seconds,
                )

        with gpu_mgr.exclusive_gpu_session(
            owner=f"blender:{prod_id}",
            mode="render",
            min_free_vram_mb=1800,
            unload_llm_first=True,
            wait_after_unload_sec=1.5,
        ):
            res_3d = render_scene(
                dsl,
                rev_dir,
                resume=True,
                timeout_sec=1800.0,
                enforce_guardrails=True,
                min_free_vram_mb=1800,
                progress_cb=_on_3d_prog,
                cancel_check=lambda: _check_cancel_or_pause(job_id),
            )
        frames_dir = res_3d.frames_dir
        scene_json_path = res_3d.scene_json_path
        blend_path = res_3d.blend_path
        cues = cues_from_timeline_shots([s.model_dump() for s in dsl.timeline_shots], fps=fps)

    # 3. AUDIO SYNTHESIS, OPTIONAL TTS, MIX & EBU R128 NORMALIZATION
    _update_progress(job_id, worker_id, stage="audio_mix", progress_pct=74.0, message="CC0 ses tasarımı ve -14 LUFS ses miksajı yapılıyor")
    with db_session() as db:
        prod = db.get(Production, prod_id)
        assert prod is not None
        _safe_prod_transition(db, prod, ProductionStatus.EDITING, worker_id, "audio_and_export")

    synth_res = synthesize_soundtrack(
        audio_dir,
        duration_sec=float(duration_sec),
        seed=seed,
        template_name=template_name,
        cue_events=cues,
    )
    asset_ids.extend(["procedural:vf-audio-synth-music-v1", "procedural:vf-audio-synth-foley-v1"])

    narration_wav: Path | None = None
    subtitles_srt: Path | None = None
    if voice_mode == "local_tts":
        narration_text = " ".join(
            str(seg.get("narration_text", "")).strip()
            for seg in (script_out.get("segments") or [])
            if seg.get("narration_text")
        ).strip() or f"{title}. {brief_text[:180]}"
        tts_res = synthesize_narration(narration_text, audio_dir, profile="auto")
        narration_wav = tts_res.narration_path
        if tts_res.narration_path:
            asset_ids.append("tts:windows-sapi5-local")
        asr_res = generate_subtitles_from_beats(
            [{"start_frame": 18, "end_frame": min(duration_sec * fps - 15, 135), "caption": title[:60]}],
            export_dir / "subtitles",
            fps=fps,
        )
        subtitles_srt = asr_res.srt_path

    mixed_wav = audio_dir / "mixed_master.wav"
    mix_audio_stems(
        synth_res.music_path,
        mixed_wav,
        duration_sec=float(duration_sec),
        narration_wav=narration_wav,
        sfx_wav=synth_res.sfx_path,
    )

    # 4. FFMPEG MASTER 9:16 H.264/AAC + POSTER + VARIANTS EXPORT
    _update_progress(job_id, worker_id, stage="export_mp4", progress_pct=82.0, message="FFmpeg 9:16 H.264/AAC master MP4 ve platform varyantları oluşturuluyor")
    unique_assets = list(dict.fromkeys(asset_ids))
    export_cfg = VideoExporterConfig(
        production_id=prod_id,
        revision_number=revision_number,
        title=title,
        fps=fps,
        target_width=1080 if render_profile != "preview" else 360,
        target_height=1920 if render_profile != "preview" else 640,
        resolution_profile=render_profile,
        prefer_nvenc=True,
        asset_ids=unique_assets,
        seed=seed,
        template_name=template_name,
        engine_type=engine_type,
    )
    export_res = export_master_and_variants(
        frames_dir,
        mixed_wav,
        export_dir,
        config=export_cfg,
        subtitles_srt=subtitles_srt,
    )
    _track_vram()

    # Register all real artifacts in PostgreSQL
    with db_session() as db:
        master_art = _register_artifact(
            db,
            media_root=media_root,
            production_id=prod_id,
            revision_number=revision_number,
            artifact_type="master_mp4",
            file_path=export_res.master_path,
            mime_type="video/mp4",
            metadata={
                "encoder": export_res.encoder_probe.selected_encoder,
                "resolution": f"{export_cfg.target_width}x{export_cfg.target_height}",
                "fps": fps,
            },
        )
        poster_art = _register_artifact(
            db,
            media_root=media_root,
            production_id=prod_id,
            revision_number=revision_number,
            artifact_type="poster_png",
            file_path=export_res.poster_path,
            mime_type="image/png",
            parent_artifact_id=master_art.id,
        )
        for v_name, v_path in export_res.variants.items():
            if v_path.exists():
                _register_artifact(
                    db,
                    media_root=media_root,
                    production_id=prod_id,
                    revision_number=revision_number,
                    artifact_type=f"variant_{v_name}",
                    file_path=v_path,
                    mime_type="video/mp4",
                    parent_artifact_id=master_art.id,
                )
        for a_type, a_path in [
            ("brief_json", brief_path),
            ("script_json", script_path),
            ("storyboard_json", sb_path),
            ("scene_json", scene_json_path),
            ("blend_project", blend_path),
            ("mixed_audio_wav", mixed_wav),
            ("subtitles_srt", subtitles_srt),
            ("artifact_manifest_json", export_res.artifact_manifest_path),
            ("provenance_json", export_res.provenance_path),
            ("rights_json", export_res.rights_path),
        ]:
            if a_path and a_path.exists():
                _register_artifact(
                    db,
                    media_root=media_root,
                    production_id=prod_id,
                    revision_number=revision_number,
                    artifact_type=a_type,
                    file_path=a_path,
                )

        prod = db.get(Production, prod_id)
        assert prod is not None
        prod.master_artifact_id = master_art.id
        prod.poster_artifact_id = poster_art.id
        rev_row = db.execute(
            select(ProductionRevision)
            .where(ProductionRevision.production_id == prod_id, ProductionRevision.revision_number == revision_number)
            .limit(1)
        ).scalar_one_or_none()
        if rev_row:
            rev_row.master_sha256 = master_art.sha256
        _safe_prod_transition(db, prod, ProductionStatus.QC_PENDING, worker_id, "master_mp4_ready")
        master_art_id = master_art.id

    # 5. INDEPENDENT QUALITY CONTROL & GATE
    _update_progress(job_id, worker_id, stage="quality_control", progress_pct=91.0, message="Bağımsız teknik, görsel, hak ve viral heuristic QC çalıştırılıyor")
    thresholds = GateThresholds(
        creative_min=float(qc_thresh_cfg.get("creative_min", 85.0)),
        viral_heuristic_min=float(qc_thresh_cfg.get("viral_heuristic_min", 88.0)),
        confidence_min=float(qc_thresh_cfg.get("confidence_min", 0.60)),
        max_auto_revisions=int(qc_thresh_cfg.get("max_auto_revisions", 3)),
        require_vlm_for_auto_publish=bool(qc_thresh_cfg.get("require_vlm_for_auto_publish", True)),
    )

    with db_session() as db:
        prod = db.get(Production, prod_id)
        assert prod is not None
        channel = db.get(ChannelProfile, prod.channel_id)
        qc_res = qc_engine.run_full_qc(
            export_res.master_path,
            asset_ids=unique_assets,
            content_texts=[title, brief_text],
            channel=channel,
            script_data=script_out,
            creative_data=creative_out,
            evidence_dir=qc_dir,
            probe_live_vlm=True,
            revision_number=revision_number,
            max_revisions=prod.max_revisions,
            thresholds=thresholds,
            db=db,
            production_id=prod_id,
            artifact_id=master_art_id,
        )

        # Register sampled evidence frames & contact sheet so Studio UI can render them safely by artifact_id
        enriched_frames: list[dict[str, Any]] = []
        for fr in qc_res.technical.sampled_frames[:12]:
            fd = fr.to_dict()
            p = Path(fr.thumbnail_path)
            if p.exists():
                f_art = _register_artifact(
                    db,
                    media_root=media_root,
                    production_id=prod_id,
                    revision_number=revision_number,
                    artifact_type="qc_frame_thumb",
                    file_path=p,
                    mime_type="image/jpeg",
                    parent_artifact_id=master_art_id,
                    metadata={"frame_id": fr.frame_id, "timestamp_ms": fr.timestamp_ms},
                )
                fd["artifact_id"] = f_art.id
            enriched_frames.append(fd)

        if qc_res.technical.contact_sheet_path and Path(qc_res.technical.contact_sheet_path).exists():
            _register_artifact(
                db,
                media_root=media_root,
                production_id=prod_id,
                revision_number=revision_number,
                artifact_type="qc_contact_sheet",
                file_path=Path(qc_res.technical.contact_sheet_path),
                mime_type="image/png",
                parent_artifact_id=master_art_id,
            )

        if qc_res.qc_report_id:
            from vf_core.models import QCReport

            rep = db.get(QCReport, qc_res.qc_report_id)
            if rep:
                rep.sampled_frames_json = enriched_frames

        # Save qc.json artifact
        qc_json_path = qc_dir / "qc.json"
        qc_json_path.write_text(json.dumps(qc_res.to_dict(), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        _register_artifact(
            db,
            media_root=media_root,
            production_id=prod_id,
            revision_number=revision_number,
            artifact_type="qc_json",
            file_path=qc_json_path,
            mime_type="application/json",
            parent_artifact_id=master_art_id,
        )

        # Apply Section 7.3 Gate decision to Production status
        gate_dec = qc_res.gate.gate_decision
        if gate_dec == "BLOCKED":
            _safe_prod_transition(db, prod, ProductionStatus.FAILED, worker_id, "qc_hard_block")
        elif gate_dec == "NEEDS_REVIEW":
            _safe_prod_transition(db, prod, ProductionStatus.NEEDS_REVIEW, worker_id, "qc_needs_human_review")
        elif gate_dec == "TARGETED_REVISION":
            _safe_prod_transition(db, prod, ProductionStatus.NEEDS_REVIEW, worker_id, "qc_below_threshold")
        else:
            _safe_prod_transition(db, prod, ProductionStatus.APPROVED, worker_id, "qc_passed_eligible")

        # Mark Job & Attempt SUCCEEDED
        job = db.get(Job, job_id)
        att = db.get(JobAttempt, attempt_id)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if job:
            job.current_stage = "completed"
            job.progress_pct = 100.0
            job.eta_seconds = 0.0
            job.lease_owner = None
            job.lease_expires_at = None
            job.result_json = {
                "production_id": prod_id,
                "master_artifact_id": master_art_id,
                "master_sha256": qc_res.artifact_sha256,
                "qc_decision": gate_dec,
                "technical_pass": qc_res.technical.technical_pass,
                "rights_pass": qc_res.rights_policy.rights_pass,
                "viral_heuristic_score": qc_res.viral.viral_heuristic_score,
                "elapsed_ms": elapsed_ms,
                "peak_vram_mb": peak_vram_mb,
            }
            transition_job(db, job, JobStatus.SUCCEEDED, actor=worker_id, reason=f"done_{gate_dec}")
        if att:
            att.status = JobStatus.SUCCEEDED.value
            att.finished_at = datetime.now(UTC)
            att.duration_ms = elapsed_ms
            att.peak_vram_mb = peak_vram_mb

    logger.info("Job %s completed in %.1fs (gate=%s, peak_vram=%d MiB)", job_id, time.perf_counter() - t0, gate_dec, peak_vram_mb)


def run_worker_loop(*, once: bool = False, poll_interval: float = 2.0) -> int:
    settings = get_settings()
    init_engine(settings.resolved_database_url)
    wid = _worker_id()
    logger.info("Windows Media Worker starting (worker_id=%s, once=%s)", wid, once)

    processed = 0
    while True:
        # Periodically recover crashed worker leases
        with db_session() as db:
            recover_expired_leases(db, actor=wid)
            if _is_production_paused(db):
                if once:
                    return processed
                time.sleep(poll_interval)
                continue
            claimed = claim_next_job(db, worker_id=wid, lease_seconds=180, allow_gpu=True)
            if claimed is None:
                job_id, attempt_id = None, None
            else:
                job_id, attempt_id = claimed[0].id, claimed[1].id

        if job_id is None:
            if once:
                return processed
            time.sleep(poll_interval)
            continue

        assert attempt_id is not None
        cap_fence_token: int | None = None
        try:
            from services.production.queue_worker import (
                acquire_heavy_capacity_slot,
                release_heavy_capacity_slot,
            )

            with db_session() as db:
                cap_fence_token = acquire_heavy_capacity_slot(
                    db,
                    worker_id=wid,
                    job_id=job_id,
                    lease_seconds=180,
                )
            if cap_fence_token is None:
                # Another heavy worker holds the single machine-wide slot; yield back to QUEUED cleanly
                with db_session() as db:
                    j = db.get(Job, job_id)
                    att = db.get(JobAttempt, attempt_id)
                    if j and j.status == JobStatus.LEASED.value:
                        j.lease_owner = None
                        j.lease_expires_at = None
                        transition_job(db, j, JobStatus.QUEUED, actor=wid, reason="heavy_slot_busy_yield")
                    if att:
                        att.status = "CANCELLED"
                        att.finished_at = datetime.now(UTC)
                if once:
                    return processed
                time.sleep(poll_interval)
                continue

            execute_production_job(job_id, attempt_id, wid)
            processed += 1
        except BlenderRenderCancelledError:
            logger.info("Job %s paused/cancelled cleanly; committed frames preserved for resume.", job_id)
            with db_session() as db:
                j = db.get(Job, job_id)
                att = db.get(JobAttempt, attempt_id)
                if j:
                    target = JobStatus.PAUSED if j.status == JobStatus.PAUSE_REQUESTED.value else JobStatus.CANCELLED
                    j.lease_owner = None
                    j.lease_expires_at = None
                    try:
                        transition_job(db, j, target, actor=wid, reason="graceful_interrupt")
                    except InvalidTransitionError:
                        j.status = target.value
                if att:
                    att.status = "CANCELLED"
                    att.finished_at = datetime.now(UTC)
        except Exception as exc:
            err_text = redact_secrets(str(exc))
            logger.exception("Job %s failed: %s", job_id, err_text)
            with db_session() as db:
                j = db.get(Job, job_id)
                att = db.get(JobAttempt, attempt_id)
                if j:
                    j.error_code = type(exc).__name__
                    j.error_message = err_text[:1000]
                    j.lease_owner = None
                    j.lease_expires_at = None
                    try:
                        transition_job(db, j, JobStatus.FAILED, actor=wid, reason=type(exc).__name__)
                    except InvalidTransitionError:
                        j.status = JobStatus.FAILED.value
                    if j.production_id:
                        p = db.get(Production, j.production_id)
                        if p:
                            _safe_prod_transition(db, p, ProductionStatus.FAILED, wid, type(exc).__name__)
                if att:
                    att.status = JobStatus.FAILED.value
                    att.finished_at = datetime.now(UTC)
                    att.error_class = "permanent"
                    att.error_detail = err_text[:1000]
            processed += 1
        finally:
            if cap_fence_token is not None:
                try:
                    with db_session() as db:
                        release_heavy_capacity_slot(db, worker_id=wid, job_id=job_id, fence_token=cap_fence_token)
                except Exception:
                    pass

        if once:
            return processed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Viral Factory AI Studio Windows Media Worker")
    parser.add_argument("--once", action="store_true", help="Claim and execute at most one job, then exit.")
    parser.add_argument("--poll-interval", type=float, default=2.0)
    args = parser.parse_args()
    run_worker_loop(once=args.once, poll_interval=args.poll_interval)
