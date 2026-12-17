"""Batch-by-Stage GPU Queue & Night Factory Thermal Guard (Viral Factory AI Studio 4.1).

Optimized for single-GPU 8 GB VRAM workstations (NVIDIA RTX 3060 Ti):
- Groups queued videos into 4 GPU-efficient stages instead of naive per-video model thrashing:
    Stage 1: LLM Scripts Batch        -> VRAM Unload Barrier (Lemonade)
    Stage 2: Voice Synthesis Batch    -> VRAM Unload Barrier (TTS Workers)
    Stage 3: 2D CPU Parallel + 3D/2.5D GPU Sequential Batch (with thermal guard)
    Stage 4: FFmpeg Mastering + Multi-Cut + QC
- Monitors live GPU temperature & VRAM via `services.gpu_orchestrator.query_gpu_vram_mb()` and
  pauses automatically if temperature > `max_temp_c` (default 80°C) or a heavy external game/app
  occupies VRAM.
- Persists Night Factory configuration, queue, and run reports under
  `<app_root>/data/factory/night_factory.json`.
"""

from __future__ import annotations

import json
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from services.gpu_orchestrator import query_gpu_vram_mb, unload_all_gpu_consumers
from vf_core.config import get_settings

_NIGHT_LOCK = threading.RLock()

_FACTORY_GPU_PROCESS_HINTS: tuple[str, ...] = (
    "python",
    "lemonade",
    "llama",
    "blender",
    "ffmpeg",
    "comfy",
    "viralfactory",
)

DEFAULT_NIGHT_FACTORY_STATE: dict[str, Any] = {
    "enabled": False,
    "start_hour": 2,
    "end_hour": 7,
    "timezone": "Europe/Istanbul",
    "max_gpu_temp_c": 80,
    "max_videos_per_night": 5,
    "default_channel_id": "bilim_3d",
    "auto_unload_vram_between_stages": True,
    "pause_on_heavy_game_vram": True,
    "queued_topics": [],
    "last_run_report": None,
    "updated_at": None,
}


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _night_factory_path(registry_dir: Path | None = None) -> Path:
    base = Path(registry_dir) if registry_dir is not None else (get_settings().data_root / "factory")
    base.mkdir(parents=True, exist_ok=True)
    return base / "night_factory.json"


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


# ===========================================================================
# 1. THERMAL & VRAM SAFETY GUARD
# ===========================================================================


def _detect_external_gpu_apps(threshold_mb: int = 1800) -> list[dict[str, Any]]:
    """Inspect active GPU apps via nvidia-smi to flag heavy external games/renderers (fail-safe)."""
    external_apps: list[dict[str, Any]] = []
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            for line in proc.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 3:
                    continue
                pname = parts[1]
                try:
                    used_mb = int(float(parts[2]))
                except ValueError:
                    used_mb = 0
                lower_p = pname.lower()
                is_factory = any(h in lower_p for h in _FACTORY_GPU_PROCESS_HINTS)
                if not is_factory and used_mb >= threshold_mb:
                    external_apps.append(
                        {
                            "pid": parts[0],
                            "process_name": pname,
                            "used_vram_mb": used_mb,
                        }
                    )
    except Exception:
        pass
    return external_apps


def check_thermal_and_vram_guard(
    max_temp_c: int = 80,
    *,
    min_free_vram_mb: int = 2200,
    heavy_external_vram_mb: int = 1800,
    check_external_games: bool = True,
) -> dict[str, Any]:
    """Evaluate live RTX 3060 Ti temperature & VRAM before starting or advancing a batch stage."""
    gpu = query_gpu_vram_mb()
    external_apps = _detect_external_gpu_apps(threshold_mb=heavy_external_vram_mb) if (gpu.get("available") and check_external_games) else []

    temp_c = gpu.get("temp_c")
    total_mb = int(gpu.get("total_mb") or 0)
    used_mb = int(gpu.get("used_mb") or 0)
    free_mb = int(gpu.get("free_mb") or 0)

    safe_to_run = True
    action = "proceed"
    pause_reason: str | None = None
    warnings: list[str] = []

    if not gpu.get("available"):
        warnings.append("nvidia-smi GPU telemetrisi alınamadı; CPU ağırlıklı veya temkinli mod önerilir.")
    else:
        if temp_c is not None and int(temp_c) > int(max_temp_c):
            safe_to_run = False
            action = "pause_thermal"
            pause_reason = (
                f"GPU sıcaklığı {temp_c}°C seviyesinde (güvenli sınır: {max_temp_c}°C). "
                "Termal koruma nedeniyle toplu üretim otomatik duraklatıldı."
            )
        elif external_apps:
            top_app = external_apps[0]
            safe_to_run = False
            action = "pause_external_gpu_app"
            pause_reason = (
                f"Harici ağır GPU uygulaması tespit edildi ({top_app['process_name']}, "
                f"{top_app['used_vram_mb']} MB VRAM). Oyun/uygulama kapanana kadar bekleniyor."
            )
        elif check_external_games and total_mb > 0 and free_mb < min_free_vram_mb:
            # On Windows WDDM, DirectX games often consume VRAM without appearing in compute-apps!
            used_ratio = used_mb / max(1, total_mb)
            if used_ratio >= 0.72:
                safe_to_run = False
                action = "pause_vram_busy"
                pause_reason = (
                    f"Boş GPU VRAM yetersiz ({free_mb} MB boş / {total_mb} MB toplam). "
                    "Ağır bir oyun veya harici GPU işlemi çalışıyor olabilir; toplu işlem duraklatıldı."
                )
            else:
                warnings.append(f"Boş VRAM düşük ({free_mb} MB); aşamalar arası VRAM boşaltma zorunlu olacak.")

        if temp_c is not None and safe_to_run and int(temp_c) >= int(max_temp_c) - 5:
            warnings.append(f"GPU sıcaklığı sınıra yaklaşıyor ({temp_c}°C / {max_temp_c}°C).")

    return {
        "safe_to_run": safe_to_run,
        "action": action,
        "pause_reason": pause_reason,
        "warnings": warnings,
        "gpu": gpu,
        "external_heavy_apps": external_apps,
        "thresholds": {
            "max_temp_c": int(max_temp_c),
            "min_free_vram_mb": int(min_free_vram_mb),
        },
        "checked_at": _utcnow_iso(),
    }


# ===========================================================================
# 2. BATCH-BY-STAGE EXECUTION PLANNER (4 GPU-EFFICIENT STAGES)
# ===========================================================================


def _normalize_batch_item(raw: dict[str, Any], index: int) -> dict[str, Any]:
    title = str(raw.get("topic_title") or raw.get("title") or f"Video #{index + 1}").strip()[:200]
    visual_mix = raw.get("visual_mix") if isinstance(raw.get("visual_mix"), dict) else {}
    vmode = str(raw.get("visual_mode") or "").strip().lower()

    pct_2d = int(visual_mix.get("pct_2d", 85 if vmode == "2d" else 30))
    pct_2_5d = int(visual_mix.get("pct_2_5d", 60 if vmode in ("2.5d", "2_5d") else 10))
    pct_3d = int(visual_mix.get("pct_3d", 0 if vmode == "2d" else 60))
    pct_ai = int(visual_mix.get("pct_ai_video", 0))

    return {
        "item_id": str(raw.get("item_id") or raw.get("id") or f"nf_{index + 1:02d}_{uuid.uuid4().hex[:6]}"),
        "topic_title": title,
        "channel_id": str(raw.get("channel_id") or "bilim_3d"),
        "format_key": str(raw.get("format_key") or "mit_vs_gercek"),
        "voice_engine": str(raw.get("voice_engine") or "voxcpm2"),
        "duration_sec": max(15, min(180, int(raw.get("duration_sec") or 40))),
        "visual_mix": {
            "pct_2d": pct_2d,
            "pct_2_5d": pct_2_5d,
            "pct_3d": pct_3d,
            "pct_ai_video": pct_ai,
        },
        "priority": int(raw.get("priority") or 40),
    }


def plan_batch_stages(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Group queued videos into 4 GPU-efficient stages to eliminate RTX 3060 Ti VRAM thrashing."""
    normalized = [_normalize_batch_item(it, idx) for idx, it in enumerate(items or [])]
    n = len(normalized)

    # Group Stage 2 voice synthesis by engine so each TTS model loads at most once!
    voice_groups: dict[str, list[dict[str, Any]]] = {}
    for it in normalized:
        voice_groups.setdefault(it["voice_engine"], []).append(
            {
                "item_id": it["item_id"],
                "topic_title": it["topic_title"],
                "voice_engine": it["voice_engine"],
                "duration_sec": it["duration_sec"],
            }
        )

    # Split Stage 3 into CPU-parallel 2D tasks and GPU-sequential 3D/2.5D tasks
    cpu_2d_tasks: list[dict[str, Any]] = []
    gpu_3d_2_5d_tasks: list[dict[str, Any]] = []
    for it in normalized:
        mix = it["visual_mix"]
        if mix["pct_2d"] > 0:
            cpu_2d_tasks.append(
                {
                    "item_id": it["item_id"],
                    "topic_title": it["topic_title"],
                    "pct_2d": mix["pct_2d"],
                    "execution": "cpu_parallel",
                }
            )
        if mix["pct_3d"] > 0 or mix["pct_2_5d"] > 0:
            gpu_3d_2_5d_tasks.append(
                {
                    "item_id": it["item_id"],
                    "topic_title": it["topic_title"],
                    "pct_3d": mix["pct_3d"],
                    "pct_2_5d": mix["pct_2_5d"],
                    "execution": "gpu_sequential_1_at_a_time",
                    "thermal_check_before_item": True,
                }
            )

    stages: list[dict[str, Any]] = [
        {
            "stage_number": 1,
            "stage_key": "llm_scripts_batch",
            "title_tr": "Aşama 1 · Toplu Senaryo, Doğrulama & Kanca (LLM Batch)",
            "compute_target": "GPU (Lemonade LLM · Tek Yükleme)",
            "concurrency": 1,
            "vram_unload_after": True,
            "vram_unload_target": "lemonade",
            "item_count": n,
            "tasks": [
                {
                    "item_id": it["item_id"],
                    "topic_title": it["topic_title"],
                    "format_key": it["format_key"],
                    "channel_id": it["channel_id"],
                }
                for it in normalized
            ],
            "estimated_minutes": round(n * 0.8, 1),
        },
        {
            "stage_number": 2,
            "stage_key": "voice_synthesis_batch",
            "title_tr": "Aşama 2 · Toplu Türkçe Seslendirme (TTS Batch)",
            "compute_target": "GPU/CPU (Motor Bazlı Gruplu Tek Yükleme)",
            "concurrency": 1,
            "vram_unload_after": True,
            "vram_unload_target": "tts_workers",
            "item_count": n,
            "engine_groups": [
                {"voice_engine": eng, "count": len(grp), "items": grp}
                for eng, grp in voice_groups.items()
            ],
            "estimated_minutes": round(n * 1.1, 1),
        },
        {
            "stage_number": 3,
            "stage_key": "visual_rendering_batch",
            "title_tr": "Aşama 3 · Hibrit Görsel Üretim (2B CPU Paralel + 3B/2.5B GPU Sıralı)",
            "compute_target": "CPU Paralel (2B) + RTX 3060 Ti Sıralı (3B/2.5B)",
            "concurrency": {"cpu_2d_workers": 4, "gpu_3d_workers": 1},
            "vram_unload_after": True,
            "vram_unload_target": "all_gpu",
            "item_count": n,
            "cpu_2d_parallel_tasks": cpu_2d_tasks,
            "gpu_3d_2_5d_sequential_tasks": gpu_3d_2_5d_tasks,
            "estimated_minutes": round(len(cpu_2d_tasks) * 0.4 + len(gpu_3d_2_5d_tasks) * 2.5, 1),
        },
        {
            "stage_number": 4,
            "stage_key": "ffmpeg_mastering_qc",
            "title_tr": "Aşama 4 · FFmpeg Mastering, Çoklu Kesim (Multi-Cut) & QC",
            "compute_target": "CPU / Hafif NVENC",
            "concurrency": 2,
            "vram_unload_after": False,
            "vram_unload_target": None,
            "item_count": n,
            "tasks": [
                {
                    "item_id": it["item_id"],
                    "topic_title": it["topic_title"],
                    "outputs": ["9:16_master", "20s_teaser", "16:9_landscape", "qc_7_weight"],
                }
                for it in normalized
            ],
            "estimated_minutes": round(n * 0.7, 1),
        },
    ]

    naive_model_swaps = n * 3
    optimized_model_swaps = min(3, n * 3) if n > 0 else 0
    swaps_saved = max(0, naive_model_swaps - optimized_model_swaps)
    total_est_min = round(sum(float(s["estimated_minutes"]) for s in stages), 1)

    return {
        "strategy": "batch_by_stage_rtx3060ti",
        "total_items": n,
        "stage_count": len(stages),
        "stages": stages,
        "vram_optimization": {
            "naive_model_loads": naive_model_swaps,
            "optimized_model_loads": optimized_model_swaps,
            "vram_swaps_saved": swaps_saved,
            "summary_tr": (
                f"{n} video için model yükleme/boşaltma sayısı {naive_model_swaps} yerine "
                f"{optimized_model_swaps} aşamaya indirildi ({swaps_saved} gereksiz VRAM geçişi önlendi)."
                if n > 0
                else "Kuyrukta planlanacak video bulunmuyor."
            ),
        },
        "estimated_total_minutes": total_est_min,
        "planned_at": _utcnow_iso(),
    }


# ===========================================================================
# 3. PERSISTENT NIGHT FACTORY STATE & RUNNER
# ===========================================================================


def is_within_night_window(state: dict[str, Any], now_local: datetime | None = None) -> bool:
    tz_name = str(state.get("timezone") or "Europe/Istanbul")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = UTC
    now = now_local or datetime.now(tz)
    start_h = int(state.get("start_hour", 2)) % 24
    end_h = int(state.get("end_hour", 7)) % 24
    cur_h = now.hour
    if start_h == end_h:
        return True
    if start_h < end_h:
        return start_h <= cur_h < end_h
    return cur_h >= start_h or cur_h < end_h


def get_night_factory_state(*, registry_dir: Path | None = None, include_live_guard: bool = True) -> dict[str, Any]:
    with _NIGHT_LOCK:
        saved = _read_json(_night_factory_path(registry_dir), {})
    state = dict(DEFAULT_NIGHT_FACTORY_STATE)
    if isinstance(saved, dict):
        state.update(saved)
    if not isinstance(state.get("queued_topics"), list):
        state["queued_topics"] = []

    queued_pending = [t for t in state["queued_topics"] if t.get("status") == "queued"]
    state["pending_count"] = len(queued_pending)
    state["within_night_window"] = is_within_night_window(state)
    state["batch_plan_preview"] = plan_batch_stages(queued_pending[: int(state.get("max_videos_per_night") or 5)])
    if include_live_guard:
        state["thermal_guard"] = check_thermal_and_vram_guard(
            max_temp_c=int(state.get("max_gpu_temp_c") or 80),
            check_external_games=bool(state.get("pause_on_heavy_game_vram", True)),
        )
    return state


def update_night_factory_config(patch: dict[str, Any], *, registry_dir: Path | None = None) -> dict[str, Any]:
    with _NIGHT_LOCK:
        saved = _read_json(_night_factory_path(registry_dir), {})
        state = dict(DEFAULT_NIGHT_FACTORY_STATE)
        if isinstance(saved, dict):
            state.update(saved)

        if "enabled" in patch:
            state["enabled"] = bool(patch["enabled"])
        if "start_hour" in patch:
            state["start_hour"] = max(0, min(23, int(patch["start_hour"])))
        if "end_hour" in patch:
            state["end_hour"] = max(0, min(23, int(patch["end_hour"])))
        if "max_gpu_temp_c" in patch:
            state["max_gpu_temp_c"] = max(65, min(88, int(patch["max_gpu_temp_c"])))
        if "max_videos_per_night" in patch:
            state["max_videos_per_night"] = max(1, min(25, int(patch["max_videos_per_night"])))
        if "default_channel_id" in patch and str(patch["default_channel_id"]).strip():
            state["default_channel_id"] = str(patch["default_channel_id"]).strip()[:64]
        if "auto_unload_vram_between_stages" in patch:
            state["auto_unload_vram_between_stages"] = bool(patch["auto_unload_vram_between_stages"])
        if "pause_on_heavy_game_vram" in patch:
            state["pause_on_heavy_game_vram"] = bool(patch["pause_on_heavy_game_vram"])
        if "clear_completed" in patch and patch["clear_completed"]:
            state["queued_topics"] = [
                t for t in (state.get("queued_topics") or []) if t.get("status") == "queued"
            ]

        state["updated_at"] = _utcnow_iso()
        _write_json_atomic(_night_factory_path(registry_dir), state)
    return get_night_factory_state(registry_dir=registry_dir, include_live_guard=True)


def enqueue_night_batch(
    topics: list[str | dict[str, Any]],
    *,
    channel_id: str | None = None,
    format_key: str | None = None,
    visual_mode: str | None = None,
    voice_engine: str | None = None,
    duration_sec: int = 40,
    priority: int = 40,
    registry_dir: Path | None = None,
) -> dict[str, Any]:
    """Add one or more topics into the Night Factory Batch-by-Stage queue."""
    if not topics:
        raise ValueError("Kuyruğa eklenecek en az bir konu gerekli.")

    from services.factory.asset_vault import get_channel_dna

    with _NIGHT_LOCK:
        saved = _read_json(_night_factory_path(registry_dir), {})
        state = dict(DEFAULT_NIGHT_FACTORY_STATE)
        if isinstance(saved, dict):
            state.update(saved)
        queue: list[dict[str, Any]] = list(state.get("queued_topics") or [])

        existing_queued_titles = {
            str(item.get("topic_title") or "").strip().lower()
            for item in queue
            if item.get("status") == "queued"
        }

        added: list[dict[str, Any]] = []
        skipped_duplicates = 0

        for raw in topics[:25]:
            if isinstance(raw, str):
                t_title = raw.strip()
                t_dict: dict[str, Any] = {}
            elif isinstance(raw, dict):
                t_title = str(raw.get("topic_title") or raw.get("title") or "").strip()
                t_dict = raw
            else:
                continue

            if len(t_title) < 3:
                continue
            if t_title.lower() in existing_queued_titles:
                skipped_duplicates += 1
                continue

            ch_key = str(t_dict.get("channel_id") or channel_id or state.get("default_channel_id") or "bilim_3d")
            dna = get_channel_dna(ch_key, registry_dir=registry_dir)

            entry: dict[str, Any] = {
                "item_id": f"nf_{uuid.uuid4().hex[:12]}",
                "topic_title": t_title[:200],
                "subtitle": str(t_dict.get("subtitle") or "").strip()[:240],
                "channel_id": ch_key,
                "format_key": str(t_dict.get("format_key") or format_key or dna.get("format_default") or "mit_vs_gercek"),
                "voice_engine": str(t_dict.get("voice_engine") or voice_engine or dna.get("voice_engine") or "voxcpm2"),
                "visual_mix": t_dict.get("visual_mix") if isinstance(t_dict.get("visual_mix"), dict) else dict(dna.get("visual_mix") or {}),
                "visual_mode": str(t_dict.get("visual_mode") or visual_mode or "hibrit"),
                "duration_sec": max(15, min(180, int(t_dict.get("duration_sec") or duration_sec or 40))),
                "priority": max(1, min(100, int(t_dict.get("priority") or priority))),
                "status": "queued",
                "job_id": None,
                "queued_at": _utcnow_iso(),
            }
            queue.append(entry)
            existing_queued_titles.add(t_title.lower())
            added.append(entry)

        state["queued_topics"] = queue[-120:]
        state["updated_at"] = _utcnow_iso()
        _write_json_atomic(_night_factory_path(registry_dir), state)

    pending = [t for t in state["queued_topics"] if t.get("status") == "queued"]
    return {
        "added_count": len(added),
        "skipped_duplicates": skipped_duplicates,
        "added_items": added,
        "pending_count": len(pending),
        "batch_plan": plan_batch_stages(pending[: int(state.get("max_videos_per_night") or 5)]),
    }


def run_night_batch_now(
    db: Session | None,
    dry_run: bool = False,
    max_items: int = 3,
    *,
    actor: str = "local_studio_user",
    registry_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute (or dry-run) the Night Factory batch with thermal/VRAM guard & 4-stage batch plan."""
    max_n = max(1, min(25, int(max_items)))
    with _NIGHT_LOCK:
        saved = _read_json(_night_factory_path(registry_dir), {})
        state = dict(DEFAULT_NIGHT_FACTORY_STATE)
        if isinstance(saved, dict):
            state.update(saved)
        queue: list[dict[str, Any]] = list(state.get("queued_topics") or [])

    cap = min(max_n, int(state.get("max_videos_per_night") or 5))
    selected = [t for t in queue if t.get("status") == "queued"][:cap]

    guard = check_thermal_and_vram_guard(
        max_temp_c=int(state.get("max_gpu_temp_c") or 80),
        check_external_games=bool(state.get("pause_on_heavy_game_vram", True)),
    )
    plan = plan_batch_stages(selected)
    batch_id = f"nfbatch_{uuid.uuid4().hex[:10]}"

    if not selected:
        report = {
            "batch_id": batch_id,
            "status": "idle_empty_queue",
            "dry_run": dry_run,
            "message_tr": "Gece Fabrikası kuyruğunda bekleyen konu yok.",
            "dispatched_jobs": [],
            "thermal_guard": guard,
            "batch_plan": plan,
            "ran_at": _utcnow_iso(),
        }
        return report

    if not guard["safe_to_run"] and not dry_run:
        report = {
            "batch_id": batch_id,
            "status": "paused_by_guard",
            "dry_run": False,
            "message_tr": guard["pause_reason"] or "GPU termal/VRAM koruması nedeniyle duraklatıldı.",
            "dispatched_jobs": [],
            "thermal_guard": guard,
            "batch_plan": plan,
            "ran_at": _utcnow_iso(),
        }
        with _NIGHT_LOCK:
            state["last_run_report"] = report
            state["updated_at"] = _utcnow_iso()
            _write_json_atomic(_night_factory_path(registry_dir), state)
        return report

    if dry_run:
        return {
            "batch_id": batch_id,
            "status": "dry_run_ready" if guard["safe_to_run"] else "dry_run_guard_warning",
            "dry_run": True,
            "message_tr": (
                f"{len(selected)} video için 4 aşamalı Gece Fabrikası önizleme planı hazır."
                if guard["safe_to_run"]
                else f"Önizleme hazır ancak canlı koruma uyarısı var: {guard['pause_reason']}"
            ),
            "dispatched_jobs": [],
            "thermal_guard": guard,
            "batch_plan": plan,
            "ran_at": _utcnow_iso(),
        }

    # Live execution: optionally clear stale VRAM before Stage 1, then dispatch via UnifiedQueueWorker
    vram_prep: dict[str, Any] | None = None
    if state.get("auto_unload_vram_between_stages", True):
        try:
            vram_prep = unload_all_gpu_consumers(include_lemonade=False, include_tts=True)
        except Exception as exc:
            vram_prep = {"warning": str(exc)}

    dispatched: list[dict[str, Any]] = []
    if db is not None:
        from services.production.queue_worker import enqueue_unified_job

        for order_idx, item in enumerate(selected, start=1):
            job, created = enqueue_unified_job(
                db,
                job_type="single_video",
                title=item["topic_title"],
                payload={
                    "topic_title": item["topic_title"],
                    "subtitle": item.get("subtitle") or f"Gece Fabrikası · {item.get('format_key')}",
                    "channel_id": item.get("channel_id"),
                    "voice_engine": item.get("voice_engine") or "voxcpm2",
                    "target_duration_sec": int(item.get("duration_sec") or 40),
                    "night_factory_batch_id": batch_id,
                    "night_factory_order": order_idx,
                    "batch_strategy": "batch_by_stage_rtx3060ti",
                    "visual_mix": item.get("visual_mix") or {},
                    "format_key": item.get("format_key") or "mit_vs_gercek",
                },
                idempotency_key=f"night_factory:{batch_id}:{item['item_id']}",
                priority=int(item.get("priority") or 40),
                requires_gpu=True,
                actor=actor,
                wake_worker=True,
            )
            item["status"] = "dispatched"
            item["job_id"] = job.id
            item["dispatched_at"] = _utcnow_iso()
            dispatched.append(
                {
                    "item_id": item["item_id"],
                    "topic_title": item["topic_title"],
                    "job_id": job.id,
                    "created": created,
                }
            )
    else:
        for item in selected:
            item["status"] = "planned_local"
            item["dispatched_at"] = _utcnow_iso()
            dispatched.append(
                {
                    "item_id": item["item_id"],
                    "topic_title": item["topic_title"],
                    "job_id": None,
                    "created": False,
                }
            )

    report = {
        "batch_id": batch_id,
        "status": "dispatched",
        "dry_run": False,
        "message_tr": f"{len(dispatched)} video 4 aşamalı Gece Fabrikası planıyla sıraya aktarıldı.",
        "dispatched_jobs": dispatched,
        "vram_prep": vram_prep,
        "thermal_guard": guard,
        "batch_plan": plan,
        "ran_at": _utcnow_iso(),
    }

    with _NIGHT_LOCK:
        state["queued_topics"] = queue
        state["last_run_report"] = report
        state["updated_at"] = _utcnow_iso()
        _write_json_atomic(_night_factory_path(registry_dir), state)

    return report
