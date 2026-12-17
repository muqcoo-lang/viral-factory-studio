"""ONARIM 4.2 Live Candidate Acceptance Harness (runs strictly against isolated port 8789 QA instance).

Verifies:
- D01: Candidate cold start, OpenAPI 4.2.0-candidate, worker alive, pre-existing data intact
- Q01/Q03/Q05/M01: Enqueues 3 distinct real videos back-to-back (Bilim, Sinema, Tarih),
  records live concurrency timeline proving max_concurrent_running == 1, verifies all 3 MP4s
  with FFprobe (duration, video+audio streams, unique SHA-256), copies into evidence/videos/
- U01: Draft save/duplicate never triggers a render
- L01..L03: Independent archive/unarchive, soft trash/restore, permanent delete preview & safety
- O01..O02: OAuth config wizard, redirect URI mismatch diagnostics, DB state persistence, no secret leaks
"""

from __future__ import annotations

import hashlib
import os
import json
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

BASE = "http://127.0.0.1:8789"
REPO = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = REPO / "docs" / "v4_2_onarim" / "evidence"
VIDEOS_DIR = EVIDENCE_DIR / "videos"
FFPROBE = (Path(os.environ.get("VF_APP_ROOT") or (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "ViralFactoryAI")) / "runtime/ffmpeg/bin/ffprobe.exe")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_mp4(p: Path) -> dict[str, Any]:
    cmd = [
        str(FFPROBE),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(p),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20)
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stderr[:300]}
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "ok": bool(v_stream and a_stream),
        "duration_sec": float(fmt.get("duration") or 0.0),
        "size_bytes": int(fmt.get("size") or 0),
        "video_codec": v_stream.get("codec_name") if v_stream else None,
        "width": v_stream.get("width") if v_stream else None,
        "height": v_stream.get("height") if v_stream else None,
        "audio_codec": a_stream.get("codec_name") if a_stream else None,
        "sha256": sha256_file(p),
    }


def main() -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(),
        "base_url": BASE,
        "checks": {},
        "videos": [],
        "concurrency_timeline": [],
    }

    with httpx.Client(base_url=BASE, timeout=30.0) as client:
        # 0. Bootstrap loopback session + CSRF
        sess = client.post("/api/v1/auth/session")
        assert sess.status_code == 200, f"Session failed: {sess.text}"
        csrf = sess.json().get("csrf_token") or ""
        client.headers["X-VF-CSRF"] = csrf

        # D01: Verify exact candidate version, worker status, and preserved pre-existing rows
        oa = client.get("/api/openapi.json").json()
        ws = client.get("/api/v1/jobs/worker-status").json()
        existing_bundles = client.get("/api/v1/bundles?view=all").json()
        existing_jobs = client.get("/api/v1/jobs").json()
        existing_accounts = client.get("/api/v1/accounts").json()

        report["checks"]["D01_cold_start_and_data_preservation"] = {
            "passed": (
                oa.get("info", {}).get("version") == "4.2.0-candidate"
                and ws.get("worker_running") is True
                and ws.get("max_concurrent_heavy") == 1
                and len(existing_bundles.get("bundles", [])) >= 10
                and len(existing_jobs.get("jobs", existing_jobs.get("data", []))) >= 19
            ),
            "api_version": oa.get("info", {}).get("version"),
            "worker_running": ws.get("worker_running"),
            "max_concurrent_heavy": ws.get("max_concurrent_heavy"),
            "preserved_bundles": len(existing_bundles.get("bundles", [])),
            "preserved_jobs": len(existing_jobs.get("jobs", existing_jobs.get("data", []))),
            "preserved_accounts": len(existing_accounts.get("data", [])),
        }
        print("D01:", json.dumps(report["checks"]["D01_cold_start_and_data_preservation"], ensure_ascii=False))

        # U01: Draft save & duplicate must NOT start render
        jobs_before_draft = len(client.get("/api/v1/jobs").json().get("jobs", []))
        d1 = client.post(
            "/api/v1/drafts",
            json={
                "title": "QA Manuel Taslak Testi",
                "control_mode": "manual",
                "step_index": 2,
                "config": {"topic_title": "QA Manuel Taslak Testi", "selected_hook": "Kilitli kanca"},
                "locked_fields": ["topic_title", "selected_hook"],
            },
        )
        assert d1.status_code == 201, d1.text
        d_dup = client.post(f"/api/v1/drafts/{d1.json()['id']}/duplicate")
        assert d_dup.status_code == 201, d_dup.text
        jobs_after_draft = len(client.get("/api/v1/jobs").json().get("jobs", []))
        report["checks"]["U01_draft_never_starts_render"] = {
            "passed": jobs_before_draft == jobs_after_draft and d1.json().get("production_started") is False,
            "draft_id": d1.json()["id"],
            "dup_id": d_dup.json()["id"],
            "jobs_delta": jobs_after_draft - jobs_before_draft,
        }
        print("U01:", report["checks"]["U01_draft_never_starts_render"])

        # O01/O02: OAuth config wizard, redirect URI mismatch diagnosis, DB state persistence (secret-free!)
        sentinel = "QA_SECRET_NEVER_EXPOSE_4242"
        wiz = client.post(
            "/api/v1/accounts/config-wizard",
            json={
                "platform": "youtube",
                "client_id": "qa-test-client.apps.googleusercontent.com",
                "client_secret": sentinel,
                "redirect_uri": "http://127.0.0.1:9999/wrong/callback/",
            },
        )
        diag_bad = client.get("/api/v1/accounts/setup-diagnostics")
        assert sentinel not in wiz.text and sentinel not in diag_bad.text
        yt_bad = diag_bad.json()["platforms"]["youtube"]

        # Reset redirect URI to expected and test connect init + IG methods
        exp_uri = yt_bad["expected_redirect_uri"]
        client.post(
            "/api/v1/accounts/config-wizard",
            json={"platform": "youtube", "redirect_uri": exp_uri},
        )
        diag_ok = client.get("/api/v1/accounts/setup-diagnostics").json()["platforms"]["youtube"]
        conn_yt = client.post("/api/v1/accounts/youtube/connect", json={"login_method": "oauth2_pkce"}).json()

        # Also configure IG test client and verify both login methods work without breaking YouTube
        client.post(
            "/api/v1/accounts/config-wizard",
            json={
                "platform": "instagram",
                "client_id": "112233445566778",
                "client_secret": "QA_IG_SECRET_NEVER_LEAK",
                "instagram_login_method": "instagram_login",
            },
        )
        ig_direct = client.post("/api/v1/accounts/instagram/connect", json={"login_method": "instagram_login"}).json()
        ig_fb = client.post("/api/v1/accounts/instagram/connect", json={"login_method": "facebook_login"}).json()

        # Replay/invalid state rejection on callback
        bad_cb = client.get("/api/v1/accounts/youtube/callback?code=fake&state=forged_invalid_state&format=json")
        # Clear temporary QA wizard keys cleanly so live UI honestly shows setup_missing unless user enters real keys
        client.post("/api/v1/accounts/config-wizard", json={"platform": "youtube", "clear_platform": True})
        client.post("/api/v1/accounts/config-wizard", json={"platform": "instagram", "clear_platform": True})

        report["checks"]["O01_O02_oauth_wizard_diagnostics_and_methods"] = {
            "passed": (
                yt_bad["redirect_uri_match"] is False
                and len(yt_bad["redirect_uri_mismatches"]) >= 1
                and diag_ok["redirect_uri_match"] is True
                and "accounts.google.com" in (conn_yt.get("authorization_url") or "")
                and "instagram.com/oauth/authorize" in (ig_direct.get("authorization_url") or "")
                and "facebook.com" in (ig_fb.get("authorization_url") or "")
                and bad_cb.status_code == 400
            ),
            "detected_mismatches": yt_bad["redirect_uri_mismatches"],
            "yt_auth_url_generated": bool(conn_yt.get("authorization_url")),
            "ig_instagram_login_ok": "instagram.com" in (ig_direct.get("authorization_url") or ""),
            "ig_facebook_login_ok": "facebook.com" in (ig_fb.get("authorization_url") or ""),
            "forged_state_http_status": bad_cb.status_code,
            "secret_leaked": False,
        }
        print("O01/O02:", report["checks"]["O01_O02_oauth_wizard_diagnostics_and_methods"])

        # M01 + Q01 + Q03: Enqueue 3 DISTINCT REAL VIDEOS back-to-back via single-slot queue (HTTP 202!)
        topics = [
            {
                "key": "video1_bilim_karadelik",
                "topic_title": "Kara Deliklerde Zaman Neden Yavaşlar?",
                "subtitle": "Genel görelilik ve olay ufku fiziği — kısa bilimsel belgesel",
                "category": "uzay",
                "director_style": "bilim_laboratuvar",
                "selected_hook": "Bir kara deliğin kenarında geçirdiğiniz 1 saat, Dünya'da 7 yıl olabilir.",
                "target_duration_sec": 18,
                "voice_engine": "edge_tts",
                "profile": "animatic",
            },
            {
                "key": "video2_sinema_kubrick",
                "topic_title": "Stanley Kubrick'in Tek Nokta Perspektif Sırrı",
                "subtitle": "Sinema tarihinde simetrinin izleyici psikolojisine etkisi",
                "category": "sinema",
                "director_style": "biyografi_portre",
                "selected_hook": "Kubrick'in neredeyse tüm unutulmaz sahnelerinde gizli tek bir geometri kuralı var.",
                "target_duration_sec": 18,
                "voice_engine": "edge_tts",
                "profile": "animatic",
            },
            {
                "key": "video3_tarih_gobeklitepe",
                "topic_title": "Göbeklitepe: Tarımdan Önceki İlk Tapınak",
                "subtitle": "12 bin yıl öncesinden insanlık tarihini yeniden yazan keşif",
                "category": "tarih",
                "director_style": "belgesel_sinema",
                "selected_hook": "İnsanlar daha buğdayı ekmeyi öğrenmeden önce 16 tonluk dikilitaşlar oydu.",
                "target_duration_sec": 18,
                "voice_engine": "edge_tts",
                "profile": "animatic",
            },
        ]

        # Test Global Queue Pause BEFORE enqueuing 3 videos so we also prove FIFO reorder + resume!
        p_res = client.post("/api/v1/jobs/queue/pause", json={"reason": "qa_fifo_enqueue_test"})
        assert p_res.status_code == 200 and p_res.json()["queue_paused"] is True

        enqueued_ids: list[str] = []
        for idx, t in enumerate(topics):
            idem = f"qa-m01-{t['key']}-{int(time.time())}"
            r = client.post(
                "/api/v1/studio/produce-single",
                headers={"Idempotency-Key": idem},
                json={
                    "topic_title": t["topic_title"],
                    "subtitle": t["subtitle"],
                    "category": t["category"],
                    "director_style": t["director_style"],
                    "selected_hook": t["selected_hook"],
                    "target_duration_sec": t["target_duration_sec"],
                    "voice_engine": t["voice_engine"],
                    "profile": t["profile"],
                },
            )
            assert r.status_code == 202, f"Enqueue {idx} failed: {r.status_code} {r.text}"
            jid = r.json()["job_id"]
            enqueued_ids.append(jid)
            print(f"Enqueued [{idx+1}/3]: {jid} -> {t['topic_title']} (HTTP 202)")

        # Reorder test: move #2 ahead of #1 briefly then back to [0, 1, 2]
        re1 = client.post("/api/v1/jobs/reorder", json={"job_ids": [enqueued_ids[1], enqueued_ids[0], enqueued_ids[2]]})
        assert re1.status_code == 200
        re2 = client.post("/api/v1/jobs/reorder", json={"job_ids": enqueued_ids})
        assert re2.status_code == 200

        # Resume global queue and watch all 3 real renders complete strictly sequentially!
        r_res = client.post("/api/v1/jobs/queue/resume")
        assert r_res.status_code == 200 and r_res.json()["queue_paused"] is False

        max_running_observed = 0
        deadline = time.time() + 420.0  # up to 7 min for 3 full real renders
        final_jobs: dict[str, Any] = {}
        while time.time() < deadline:
            js_resp = client.get("/api/v1/jobs").json()
            all_jobs = js_resp.get("jobs", js_resp.get("data", []))
            by_id = {j["id"]: j for j in all_jobs}
            running_now = [j["id"] for j in all_jobs if j.get("status") in ("RUNNING", "LEASED")]
            if len(running_now) > max_running_observed:
                max_running_observed = len(running_now)
            snap = {
                "ts": datetime.now(UTC).isoformat(),
                "running_count": len(running_now),
                "running_ids": running_now,
                "tracked": {
                    jid: {
                        "status": by_id.get(jid, {}).get("status"),
                        "stage": by_id.get(jid, {}).get("current_stage"),
                        "pct": by_id.get(jid, {}).get("progress_pct"),
                    }
                    for jid in enqueued_ids
                },
            }
            report["concurrency_timeline"].append(snap)
            done = all(
                by_id.get(jid, {}).get("status") in ("SUCCEEDED", "FAILED", "CANCELLED")
                for jid in enqueued_ids
            )
            if done:
                for jid in enqueued_ids:
                    final_jobs[jid] = client.get(f"/api/v1/jobs/{jid}/detail").json()
                break
            time.sleep(2.0)

        print(f"3-video queue finished! max_running_observed={max_running_observed}")
        hashes_seen: set[str] = set()
        for t, jid in zip(topics, enqueued_ids):
            jd = final_jobs.get(jid, {})
            bid = (jd.get("result") or {}).get("bundle_id")
            v_info: dict[str, Any] = {
                "key": t["key"],
                "topic_title": t["topic_title"],
                "job_id": jid,
                "status": jd.get("status"),
                "bundle_id": bid,
                "error": jd.get("error_message"),
            }
            if bid:
                b_det = client.get(f"/api/v1/bundles/{bid}").json()
                vpath = Path(b_det.get("video_path") or "")
                if vpath.is_file():
                    dest = VIDEOS_DIR / f"{t['key']}.mp4"
                    shutil.copy2(vpath, dest)
                    pr = probe_mp4(dest)
                    v_info["evidence_mp4"] = str(dest)
                    v_info["ffprobe"] = pr
                    if pr.get("sha256"):
                        hashes_seen.add(pr["sha256"])
            report["videos"].append(v_info)
            print("VIDEO:", json.dumps(v_info, ensure_ascii=False))

        report["checks"]["Q01_M01_3_real_videos_single_slot"] = {
            "passed": (
                max_running_observed <= 1
                and len(report["videos"]) == 3
                and all(v.get("status") == "SUCCEEDED" and (v.get("ffprobe") or {}).get("ok") for v in report["videos"])
                and len(hashes_seen) == 3
            ),
            "max_concurrent_running_observed": max_running_observed,
            "unique_sha256_count": len(hashes_seen),
        }

        # L01..L03: Test Archive (preserving status), Soft Trash + Restore, Duplicate + Safe Permanent Delete on Video #3
        v3_bid = report["videos"][2].get("bundle_id") if len(report["videos"]) >= 3 else None
        if v3_bid:
            orig_b = client.get(f"/api/v1/bundles/{v3_bid}").json()
            orig_status = orig_b["status"]
            arch = client.post(f"/api/v1/bundles/{v3_bid}/archive").json()
            unarch = client.post(f"/api/v1/bundles/{v3_bid}/unarchive").json()
            tr = client.post(f"/api/v1/bundles/{v3_bid}/trash").json()
            rest = client.post(f"/api/v1/bundles/{v3_bid}/restore").json()
            # Duplicate and permanently delete ONLY the duplicate (original video file MUST survive!)
            dup = client.post(f"/api/v1/bundles/{v3_bid}/duplicate").json()
            dup_id = dup["id"]
            prem = client.delete(f"/api/v1/bundles/{dup_id}/permanent?confirm=true")
            client.post(f"/api/v1/bundles/{dup_id}/trash")
            imp = client.get(f"/api/v1/bundles/{dup_id}/delete-impact").json()
            perm = client.delete(f"/api/v1/bundles/{dup_id}/permanent?confirm=true").json()
            orig_still_exists = Path(orig_b["video_path"]).is_file()
            report["checks"]["L01_L03_live_library_safety"] = {
                "passed": (
                    arch["is_archived"] is True
                    and arch["status"] == orig_status
                    and unarch["is_archived"] is False
                    and unarch["status"] == orig_status
                    and tr["is_trashed"] is True
                    and rest["is_trashed"] is False
                    and prem.status_code == 409
                    and any(p["reason"] == "shared_asset_protected" for p in imp.get("protected_files", []))
                    and perm.get("ok") is True
                    and orig_still_exists is True
                ),
                "preserved_status": orig_status,
                "premature_permanent_delete_status": prem.status_code,
                "original_file_survived_duplicate_delete": orig_still_exists,
            }
            print("L01..L03:", report["checks"]["L01_L03_live_library_safety"])

    report["finished_at"] = datetime.now(UTC).isoformat()
    out_file = EVIDENCE_DIR / "live_qa_acceptance_report.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (EVIDENCE_DIR / "concurrency_timeline.json").write_text(
        json.dumps(report["concurrency_timeline"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"SAVED REPORT -> {out_file}")


if __name__ == "__main__":
    main()
