"""End-to-end real local demo video generator exercising the live Control API + Windows Media Worker.

Produces the mandatory deliverables required by Sections 14.1 & 16.5:
1. VID-01: Real 20s 9:16 1080x1920 3D `mechanical_loop` (Lemonade LLM + VRAM unload + Blender 4.5 LTS + CC0 Audio + FFmpeg + Real QC)
2. VID-02: Real 16s 9:16 1080x1920 3D `planet_scale` (distinct category, seed, geometry, camera, palette)
3. VID-03: Real 16s 9:16 1080x1920 2D `science_explainer` (Turkish UTF-8 kinetic typography & motion graphics)
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from vf_core.config import get_settings  # noqa: E402
from vf_core.hardware import query_nvidia_gpu  # noqa: E402


def main() -> None:
    settings = get_settings()
    base_url = f"http://127.0.0.1:{settings.api_port}"
    headers = {"X-VF-Token": settings.local_api_token, "Content-Type": "application/json"}
    py_exe = str(settings.app_root / "runtime" / "venv" / "Scripts" / "python.exe")
    worker_script = str(settings.app_root / "services" / "media-worker" / "worker.py")

    demos = [
        {
            "tag": "VID-01_3D_MECHANICAL_LOOP",
            "payload": {
                "title": "Brass Planetary Escapement — 20s Seamless Kinetic Loop",
                "brief_text": "Open within 1.5 seconds on interlocking brushed-brass planetary gears and an anodized titanium escapement pendulum moving in a mathematically seamless 20-second loop under warm key and cool cyan rim light.",
                "category": "mechanical_loop_3d",
                "language": "en-US",
                "target_duration_sec": 20,
                "render_profile": "balanced",
                "engine_type": "blender_3d",
                "template_name": "mechanical_loop",
                "seed": 108,
                "use_llm": True,
                "voice_mode": "non_verbal",
                "idempotency_key": "demo-vid01-mechanical-loop-v2",
            },
        },
        {
            "tag": "VID-02_3D_PLANET_SCALE",
            "payload": {
                "title": "Deep-Space Exoplanet Scale Ladder — Orbital Reveal",
                "brief_text": "Dramatic pull-back dolly through glowing orbital rings comparing rocky super-earths, banded gas giants, and crisp luminous scale bars in deep space.",
                "category": "science_comparison",
                "language": "en-US",
                "target_duration_sec": 16,
                "render_profile": "balanced",
                "engine_type": "blender_3d",
                "template_name": "planet_scale",
                "seed": 2026,
                "use_llm": False,
                "voice_mode": "non_verbal",
                "idempotency_key": "demo-vid02-planet-scale-v2",
            },
        },
        {
            "tag": "VID-03_2D_SCIENCE_EXPLAINER",
            "payload": {
                "title": "Işık Hızı ve Güneş Sistemi Ölçeği — 2D Kinetik Grafik",
                "brief_text": "Güneş ışığının Dünya'ya 8 dakika 20 saniyede ulaşmasını, yüksek kontrastlı 2D hareketli grafikler, yörünge yayları ve Türkçe kinetik tipografi ile anlatan 16 saniyelik dikey bilim videosu.",
                "category": "science_graphics_2d",
                "language": "tr-TR",
                "target_duration_sec": 16,
                "render_profile": "balanced",
                "engine_type": "animation_2d",
                "template_name": "science_explainer",
                "seed": 409,
                "use_llm": False,
                "voice_mode": "non_verbal",
                "idempotency_key": "demo-vid03-2d-science-v2",
            },
        },
    ]

    summary: list[dict] = []
    with httpx.Client(base_url=base_url, headers=headers, timeout=30.0) as client:
        for item in demos:
            tag = item["tag"]
            print(f"\n=== STARTING {tag} ===", flush=True)
            t0 = time.perf_counter()
            r = client.post("/api/v1/productions", json=item["payload"])
            r.raise_for_status()
            created = r.json()
            prod_id = created["production"]["id"]
            job_id = created["job_id"]
            print(f"Queued production_id={prod_id} job_id={job_id}", flush=True)

            # Execute single job deterministically via Windows Media Worker (--once)
            proc = subprocess.run(
                [py_exe, worker_script, "--once"],
                cwd=str(settings.app_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=900,
                shell=False,
                check=False,
            )
            elapsed = round(time.perf_counter() - t0, 2)
            if proc.returncode != 0:
                print("WORKER STDERR:", proc.stderr[-1000:], flush=True)
                raise RuntimeError(f"Worker failed for {tag} (rc={proc.returncode})")

            job_detail = client.get(f"/api/v1/jobs/{job_id}").json()
            prod_detail = client.get(f"/api/v1/productions/{prod_id}").json()
            qc_list = client.get(f"/api/v1/productions/{prod_id}/qc").json().get("data", [])
            latest_qc = qc_list[0] if qc_list else {}
            gpu = query_nvidia_gpu()

            entry = {
                "tag": tag,
                "production_id": prod_id,
                "job_id": job_id,
                "job_status": job_detail.get("status"),
                "production_status": prod_detail.get("status"),
                "elapsed_sec": elapsed,
                "peak_vram_mb": (job_detail.get("result") or {}).get("peak_vram_mb"),
                "post_vram_free_mb": gpu.vram_free_mb,
                "master_artifact_id": prod_detail.get("master_artifact_id"),
                "poster_artifact_id": prod_detail.get("poster_artifact_id"),
                "artifact_count": len(prod_detail.get("artifacts") or []),
                "qc_decision": latest_qc.get("decision"),
                "technical_pass": latest_qc.get("technical_pass"),
                "rights_pass": latest_qc.get("rights_pass"),
                "policy_pass": latest_qc.get("policy_pass"),
                "vlm_available": latest_qc.get("vlm_available"),
                "creative_score": latest_qc.get("creative_score"),
                "viral_heuristic_score": latest_qc.get("viral_heuristic_score"),
                "confidence": latest_qc.get("confidence"),
                "sampled_frames_count": len(latest_qc.get("sampled_frames") or []),
                "master_sha256": (job_detail.get("result") or {}).get("master_sha256"),
                "master_rel_path": next(
                    (a for a in (prod_detail.get("artifacts") or []) if a["artifact_type"] == "master_mp4"),
                    {},
                ),
            }
            summary.append(entry)
            print(json.dumps(entry, indent=2, ensure_ascii=False), flush=True)

    out_path = settings.app_root / "docs" / "DEMO_BENCHMARKS.json"
    out_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nALL 3 REAL DEMO VIDEOS COMPLETED -> {out_path}", flush=True)


if __name__ == "__main__":
    main()
