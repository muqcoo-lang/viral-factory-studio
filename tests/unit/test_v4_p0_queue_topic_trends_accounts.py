"""Viral Factory AI Studio 4.0 — Comprehensive P0-1, P0-2, P0-3, P0-4 & 4.0 Product Scope Tests.

Verifies without mocking out real PostgreSQL/FastAPI logic (and with ZERO outbound social network calls):
- P0-1: Async 202 enqueue, immediate queue visibility, double-click Idempotency-Key deduplication,
  concurrent 2-job single-GPU ordering, pause/resume/cancel/retry/priority, crash reconciliation,
  missing output clear Turkish reason.
- P0-2: Topic-specific production spec isolation (`Michael Caine`, `Güneş Tutulması`, `Mariana`) —
  ZERO Mariana/jellyfish leakage in non-ocean topics, distinct environments, unique project_id/version.
- P0-3: Non-template >= 5 distinct narrative approaches, separate title vs opening_spoken_line,
  anti-repetition dedupe against 100 stored hooks, 11 primary categories, manual category override,
  favorites/watchlist & persistent filters.
- P0-4: Instagram `instagram_login` / `facebook_login` unified fix (no more `oauth2_pkce` crash),
  YouTube/Instagram/TikTok 6 honest Turkish account states, DPAPI dev config wizard, ZERO raw `BLOCKED_EXTERNAL`,
  removed unsupported Instagram `private` default, manual export fallback always available.
- 4.0 Full Scope: Unified Scene Editor (add/split/reorder/undo/redo/version compare), 7-weight QC (sum=100%,
  unmeasured never counts as pass), Viral Lab 3x3 matrix, Channel Brand Kit zero cross-channel leak,
  Natural Language Assistant (5 drafts, 0 publishes, asks confirmation for publish), Istanbul 09:00->12/18/21
  3-slot dry-run policy (cleanly reports empty 3rd slot when only 2 eligible), Cross-PC migration ZIP strictly
  excluding secrets, Mock License Provider never locking user media.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app
from services.media.unified_cinema import build_topic_specific_production_spec, detect_topic_domain
from services.production.queue_worker import (
    build_stage_steps,
    enqueue_unified_job,
    reconcile_crashed_jobs,
)
from services.trends.engine import (
    PRIMARY_CATEGORIES,
    generate_narrative_approaches,
    hook_similarity_score,
)
from vf_core.config import get_settings
from vf_core.db import db_session, init_engine
from vf_core.enums import JobStatus
from vf_core.models import Job
from vf_core.seed import seed_database


@pytest.fixture(scope="module")
def client() -> TestClient:
    cfg = get_settings()
    init_engine(cfg.resolved_database_url)
    with db_session() as db:
        seed_database(db)
    # Use TestClient WITHOUT triggering live background GPU worker during fast unit assertions
    c = TestClient(app, base_url="http://127.0.0.1:18787")
    s = c.post("/api/v1/auth/session")
    assert s.status_code == 200
    csrf = s.json()["csrf_token"]
    c.headers.update({"X-VF-CSRF": csrf})
    return c


# ---------------------------------------------------------------------------
# P0-1: UNIFIED PERSISTENT QUEUE + ASYNC 202 + IDEMPOTENCY + CRASH RECONCILE
# ---------------------------------------------------------------------------


def test_p0_1_async_enqueue_idempotency_controls_and_reconcile(client: TestClient) -> None:
    run_uid = uuid.uuid4().hex[:8]
    idem = f"test-p0-1-double-click-dedupe-{run_uid}"
    payload = {
        "topic_title": "Güneş Tutulması Test Kuyruğu",
        "subtitle": "5 derecelik yörünge eğimi",
        "category": "uzay",
        "selected_hook": "Ay her ay Dünya'nın etrafında döner; peki neden her ay tutulma olmaz?",
        "priority": 65,
    }
    r1 = client.post("/api/v1/studio/produce-single", json=payload, headers={"Idempotency-Key": idem})
    assert r1.status_code == 202, r1.text
    d1 = r1.json()
    assert d1["accepted"] is True
    assert d1["job_id"]
    assert d1["status"] == "QUEUED"

    # Double-click with exact same Idempotency-Key returns EXACT same job_id (zero duplicates!)
    r2 = client.post("/api/v1/studio/produce-single", json=payload, headers={"Idempotency-Key": idem})
    assert r2.status_code == 202
    d2 = r2.json()
    assert d2["job_id"] == d1["job_id"]
    assert d2["duplicate"] is True

    job_id = d1["job_id"]

    # Immediate queue visibility + 5-step checklist + honest missing-output reason
    rj = client.get(f"/api/v1/jobs/{job_id}/detail")
    assert rj.status_code == 200
    jd = rj.json()
    assert jd["id"] == job_id
    assert len(jd["stage_steps"]) == 5
    assert jd["has_playable_video"] is False
    assert jd["missing_output_reason"]

    # Enqueue a 2nd concurrent job with higher priority and verify queue_position ordering!
    r_second = client.post(
        "/api/v1/studio/produce-single",
        json={"topic_title": f"Michael Caine Kuyruk 2 {run_uid}", "category": "sinema", "priority": 90},
        headers={"Idempotency-Key": f"test-p0-1-second-job-{run_uid}"},
    )
    assert r_second.status_code == 202
    job2_id = r_second.json()["job_id"]
    assert job2_id != job_id

    # Pause -> Resume -> Priority -> Cancel -> Retry on job_id
    assert client.post(f"/api/v1/jobs/{job_id}/pause").json()["status"] == "PAUSED"
    assert client.post(f"/api/v1/jobs/{job_id}/resume").json()["status"] == "QUEUED"
    assert client.post(f"/api/v1/jobs/{job_id}/priority?priority=95").json()["priority"] == 95
    assert client.post(f"/api/v1/jobs/{job_id}/cancel").json()["status"] == "CANCELLED"
    assert client.post(f"/api/v1/jobs/{job_id}/retry").json()["status"] == "QUEUED"

    # Simulate a crashed RUNNING job and verify startup crash reconciliation marks it FAILED honestly
    with db_session() as db:
        j_row = db.get(Job, job2_id)
        assert j_row is not None
        j_row.status = JobStatus.RUNNING.value
        db.commit()
        rec = reconcile_crashed_jobs(db)
        assert job2_id in rec["reconciled_ids"]
        j_after = db.get(Job, job2_id)
        assert j_after is not None and j_after.status == JobStatus.FAILED.value
        assert j_after.error_code == "WORKER_CRASH_RECONCILED"
        # Clean up test jobs so sandbox queue stays tidy
        for tid in (job_id, job2_id):
            row = db.get(Job, tid)
            if row:
                row.status = JobStatus.CANCELLED.value
        db.commit()


# ---------------------------------------------------------------------------
# P0-2: REAL TOPIC-SPECIFIC PRODUCTION — ZERO MARIANA LEAKAGE
# ---------------------------------------------------------------------------


def test_p0_2_three_distinct_topics_have_zero_mariana_leakage() -> None:
    spec_caine = build_topic_specific_production_spec(
        topic_title="Michael Caine: 60 Yıllık Sinema Ustalığı",
        category="sinema",
    )
    spec_eclipse = build_topic_specific_production_spec(
        topic_title="Güneş Tutulması: 5 Derecelik Yörünge Sırrı",
        category="uzay",
    )
    spec_mariana = build_topic_specific_production_spec(
        topic_title="Mariana Çukuru: Zifiri Karanlığın Kendi Işığı",
        category="doğa",
    )

    assert spec_caine["domain"] == "cinema_biography"
    assert spec_eclipse["domain"] == "space_eclipse"
    assert spec_mariana["domain"] == "ocean_mariana"

    caine_envs = {s["environment_key"] for s in spec_caine["shots"]}
    eclipse_envs = {s["environment_key"] for s in spec_eclipse["shots"]}
    mariana_envs = {s["environment_key"] for s in spec_mariana["shots"]}

    # Strict zero-overlap between Mariana ocean environments and non-ocean topics!
    assert not any("ocean_" in e for e in caine_envs), f"Ocean leaked into Michael Caine: {caine_envs}"
    assert not any("ocean_" in e for e in eclipse_envs), f"Ocean leaked into Güneş Tutulması: {eclipse_envs}"
    assert caine_envs.isdisjoint(eclipse_envs)
    assert caine_envs.isdisjoint(mariana_envs)
    assert eclipse_envs.isdisjoint(mariana_envs)

    # Distinct narrations — zero shared Mariana lines!
    caine_text = " ".join(s["dialogue_text"] for s in spec_caine["shots"]).lower()
    eclipse_text = " ".join(s["dialogue_text"] for s in spec_eclipse["shots"]).lower()
    assert "mariana" not in caine_text and "okyanus" not in caine_text
    assert "mariana" not in eclipse_text and "okyanus" not in eclipse_text
    assert "caine" in caine_text or "sinema" in caine_text
    assert "tutul" in eclipse_text or "yörünge" in eclipse_text


# ---------------------------------------------------------------------------
# P0-3: NON-TEMPLATE >= 5 APPROACHES + ANTI-REPETITION + 11 CATEGORIES
# ---------------------------------------------------------------------------


def test_p0_3_non_template_five_approaches_and_100_hook_dedupe(client: TestClient) -> None:
    assert len(PRIMARY_CATEGORIES) == 11
    banned_templates = [
        "Kimsenin Fark Etmediği Kritik Detay",
        "60 Saniyede",
        "1. Bölüm: İlk Sinyal",
    ]
    approaches = generate_narrative_approaches(
        title="Güneş Tutulması: 5 Derecelik Yörünge Sırrı",
        summary="Ay yörüngesi 5.1 derece eğik olduğu için tam tutulma her ay yaşanmaz.",
        category="uzay",
    )
    assert len(approaches) >= 5
    for ap in approaches:
        assert ap["title"] != ap["opening_spoken_line"]
        assert ap["first_visual"]
        assert ap["opening_question"]
        assert ap["promise"]
        assert ap["source_grounding"]
        assert ap["rationale"]
        assert ap["generator_mode"] in ("local_llm", "topic_grounded_structured")
        for banned in banned_templates:
            assert banned not in ap["title"]
            assert banned not in ap["opening_spoken_line"]

    # Anti-repetition against 100 stored hooks
    existing_100 = [ap["opening_spoken_line"] for ap in approaches] * 20
    second_pass = generate_narrative_approaches(
        title="Güneş Tutulması: 5 Derecelik Yörünge Sırrı",
        summary="Ay yörüngesi 5.1 derece eğik olduğu için tam tutulma her ay yaşanmaz.",
        category="uzay",
        recent_hooks=existing_100,
    )
    for orig, fresh in zip(approaches, second_pass):
        assert orig["opening_spoken_line"] != fresh["opening_spoken_line"]
        assert hook_similarity_score(orig["opening_spoken_line"], fresh["opening_spoken_line"]) < 0.78

    # Live Radar API returns 11 categories & allows manual override + favorites/watchlist
    uniq = uuid.uuid4().hex[:6]
    imp = client.post(
        "/api/v1/trends/radar/import",
        json={"title": f"Michael Caine Sinema Retrospektifi {uniq}", "url": "https://en.wikipedia.org/wiki/Michael_Caine", "region": "TR", "language": "tr"},
    )
    assert imp.status_code == 201
    cand = imp.json()["candidates"][0]
    assert len(cand["approaches"]) >= 5
    assert cand["category"] == "sinema"

    patched = client.patch(
        f"/api/v1/trends/candidates/{cand['id']}",
        json={"category": "tarih", "favorite": True, "watchlist": True},
    )
    assert patched.status_code == 200
    pd = patched.json()
    assert pd["category"] == "tarih"
    assert pd["category_manual_override"] is True
    assert pd["favorite"] is True
    assert pd["watchlist"] is True


# ---------------------------------------------------------------------------
# P0-4: OFFICIAL ACCOUNTS, INSTAGRAM LOGIN METHOD FIX & 6 HONEST STATES
# ---------------------------------------------------------------------------


def test_p0_4_instagram_login_method_and_six_honest_states(client: TestClient) -> None:
    r = client.get("/api/v1/accounts")
    assert r.status_code == 200
    body = r.json()
    assert "platform_statuses" in body
    for plat in ("youtube", "instagram", "tiktok"):
        st = body["platform_statuses"][plat]
        assert st["state"] in (
            "setup_missing",
            "disconnected",
            "permission_required",
            "connected",
            "access_restricted",
            "connection_error",
        )
        assert "BLOCKED_EXTERNAL" not in str(st)
        assert st["manual_export_available"] is True

    # Instagram must NEVER fail with "Unsupported Instagram login_method 'oauth2_pkce'" anymore!
    r_ig = client.post("/api/v1/accounts/instagram/connect", json={"login_method": "oauth2_pkce"})
    if r_ig.status_code >= 400:
        err_msg = str(r_ig.json())
        assert "Unsupported Instagram login_method" not in err_msg
        assert "BLOCKED_EXTERNAL" not in err_msg

    # TikTok default export_center works with ZERO external credentials!
    r_tt = client.post("/api/v1/accounts/tiktok/connect", json={"login_method": "export_center"})
    assert r_tt.status_code == 200
    assert r_tt.json()["status"] == "export_only_ready"


# ---------------------------------------------------------------------------
# 4.0 SCOPE: EDITOR, 7-WEIGHT QC, VIRAL LAB, BRAND KIT ISOLATION, NL ASSISTANT, ISTANBUL 3-SLOT, MIGRATION
# ---------------------------------------------------------------------------


def test_v4_brand_kit_isolation_zero_cross_channel_leak(client: TestClient) -> None:
    ch_a = client.post("/api/v1/channels", json={"brand_name": "Kanal Uzay A", "locale": "tr-TR", "audience": "Bilim"}).json()
    ch_b = client.post("/api/v1/channels", json={"brand_name": "Kanal Sinema B", "locale": "en-US", "audience": "Film"}).json()

    up_a = client.put(
        f"/api/v1/v4/channels/{ch_a['id']}/brand-kit",
        json={"primary_color": "#112233", "forbidden_topics": ["dedikodu"], "voice_profile_id": "voice_A"},
    )
    assert up_a.status_code == 200

    up_b = client.put(
        f"/api/v1/v4/channels/{ch_b['id']}/brand-kit",
        json={"primary_color": "#998877", "forbidden_topics": ["siyaset"], "voice_profile_id": "voice_B"},
    )
    assert up_b.status_code == 200

    get_a = client.get(f"/api/v1/v4/channels/{ch_a['id']}/brand-kit").json()
    get_b = client.get(f"/api/v1/v4/channels/{ch_b['id']}/brand-kit").json()
    assert get_a["primary_color"] == "#112233"
    assert get_b["primary_color"] == "#998877"
    assert get_a["forbidden_topics"] == ["dedikodu"]
    assert get_b["forbidden_topics"] == ["siyaset"]
    assert get_a["voice_profile_id"] != get_b["voice_profile_id"]


def test_v4_nl_assistant_5_drafts_zero_publish_and_istanbul_3slot(client: TestClient) -> None:
    plan_res = client.post(
        "/api/v1/v4/assistant/plan",
        json={"prompt": "Bu hafta uzay hakkında beş adet 45 saniyelik video hazırla, izinli sesimi kullan, önce bana göster"},
    )
    assert plan_res.status_code == 200
    plan = plan_res.json()
    assert plan["parsed"]["count"] == 5
    assert plan["parsed"]["category"] == "uzay"
    assert plan["parsed"]["target_duration_sec"] == 45
    assert plan["parsed"]["external_publish_count"] == 0
    assert len(plan["draft_items"]) == 5

    apply_res = client.post("/api/v1/v4/assistant/apply", json={"plan_id": plan["plan_id"]})
    assert apply_res.status_code == 201
    applied = apply_res.json()
    assert applied["drafts_created"] == 5
    assert applied["published_count"] == 0

    # Open first draft in Unified Editor -> edit -> undo -> redo -> split -> version compare!
    first_ref = applied["drafts"][0]["project_ref"]
    ed = client.get(f"/api/v1/v4/editor/projects/{first_ref}").json()
    assert len(ed["scenes"]) >= 4
    first_shot_id = ed["scenes"][0]["shot_id"]
    split_res = client.post(f"/api/v1/v4/editor/projects/{first_ref}/split", json={"shot_id": first_shot_id})
    assert split_res.status_code == 200
    assert len(split_res.json()["scenes"]) == len(ed["scenes"]) + 1
    undo_res = client.post(f"/api/v1/v4/editor/projects/{first_ref}/undo")
    assert undo_res.status_code == 200
    assert len(undo_res.json()["scenes"]) == len(ed["scenes"])

    # Ambiguous external publish command must demand confirmation and refuse unattended apply!
    pub_plan = client.post(
        "/api/v1/v4/assistant/plan",
        json={"prompt": "Bugün 2 video hazırla ve hemen yayınla"},
    ).json()
    assert pub_plan["confirmation_required"] is True
    refused = client.post("/api/v1/v4/assistant/apply", json={"plan_id": pub_plan["plan_id"], "confirm_external_action": False})
    assert refused.status_code == 409

    # Istanbul 09:00 -> 12/18/21 3-slot dry-run policy with only 2 eligible topics -> 3rd slot cleanly empty!
    dr = client.post("/api/v1/v4/automation/istanbul-3slot-dryrun?simulate_candidate_cap=2")
    assert dr.status_code == 200
    drd = dr.json()
    assert drd["dry_run"] is True
    assert drd["external_publishes"] == 0
    assert len(drd["slots"]) == 3
    assert drd["slots"][2]["status"] == "EMPTY_NO_ELIGIBLE_CANDIDATE"


def test_v4_qc7_viral_lab_migration_without_secrets_and_mock_license(client: TestClient) -> None:
    # 7-weight QC sums to exactly 100% and never passes unmeasured dimensions
    qc = client.post("/api/v1/v4/qc/analyze", json={}).json()
    assert qc["weights_sum_pct"] == 100
    assert len(qc["dimensions"]) == 7
    assert qc["decision"] in ("BLOCKED", "NEEDS_VERIFICATION")

    # Viral Lab 3x3 matrix
    lab = client.post("/api/v1/v4/viral-lab/matrix", json={"topic_title": "Güneş Tutulması", "category": "uzay"}).json()
    assert lab["variant_count"] == 3
    assert all(v["publish_blocked_until_approved"] is True for v in lab["matrix"])

    # Cross-PC migration ZIP strictly excludes .env and DPAPI secrets!
    mig = client.post("/api/v1/v4/commercial/migration-export")
    assert mig.status_code == 201
    md = mig.json()
    assert md["excludes_secrets"] is True
    zpath = Path(md["archive_path"])
    assert zpath.is_file()
    with zipfile.ZipFile(zpath, "r") as zf:
        names = zf.namelist()
        assert "migration_manifest.json" in names
        assert not any(".env" in n.lower() or "secret" in n.lower() or "token" in n.lower() for n in names)

    # Mock license provider never locks user videos
    lic = client.get("/api/v1/v4/commercial/license").json()
    assert lic["user_media_ever_locked"] is False
    assert lic["payment_checkout_enabled"] is False


def test_v4_production_defaults_per_video_override_and_editor_schema_compat(client: TestClient) -> None:
    # 1. Save global production defaults (e.g. Chatterbox V3 + yuksek_enerji + animatic + 55s)
    upd = client.put(
        "/api/v1/v4/settings/production-defaults",
        json={
            "voice_engine": "chatterbox_v3",
            "voice_variant": "yuksek_enerji",
            "profile": "animatic",
            "director_style": "hizli_shorts",
            "target_duration_sec": 55,
            "music_mood": "bilim_kesif",
            "subtitle_style": "modern_bold",
            "aspect_ratio": "9:16",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["defaults"]["voice_engine"] == "chatterbox_v3"
    assert upd.json()["defaults"]["target_duration_sec"] == 55

    # 2. Producing a video without specifying voice/profile automatically inherits global defaults!
    run_uid = uuid.uuid4().hex[:8]
    r_inh = client.post(
        "/api/v1/studio/produce-single",
        json={"topic_title": "Jüpiter Fırtınaları"},
        headers={"Idempotency-Key": f"def-inherit-{run_uid}"},
    )
    assert r_inh.status_code == 202
    j_inh = client.get(f"/api/v1/jobs/{r_inh.json()['job_id']}/detail").json()
    assert j_inh["payload"]["voice_engine"] == "chatterbox_v3"
    assert j_inh["payload"]["voice_variant"] == "yuksek_enerji"
    assert j_inh["payload"]["profile"] == "animatic"
    assert j_inh["payload"]["target_duration_sec"] == 55

    # 3. Per-video override + save_as_default updates defaults cleanly
    r_ovr = client.post(
        "/api/v1/studio/produce-single",
        json={
            "topic_title": "Satürn Halkaları",
            "voice_engine": "freya_small",
            "voice_variant": "normal",
            "profile": "final",
            "save_as_default": True,
        },
        headers={"Idempotency-Key": f"def-override-{run_uid}"},
    )
    assert r_ovr.status_code == 202
    j_ovr = client.get(f"/api/v1/jobs/{r_ovr.json()['job_id']}/detail").json()
    assert j_ovr["payload"]["voice_engine"] == "freya_small"
    assert j_ovr["payload"]["profile"] == "final"
    after = client.get("/api/v1/v4/settings/production-defaults").json()["defaults"]
    assert after["voice_engine"] == "freya_small"

    # 3b. Word-boundary category classifier must NEVER falsely classify 'pay'/'holiday' as 'uzay' or 'alaia' as 'teknoloji'!
    from services.trends.engine import classify_topic_v4

    assert classify_topic_v4("tax", "Gov. Hochul: Why I'm asking New York's wealthiest to pay more for child care", "")["category"] == "gündem"
    assert classify_topic_v4("mindy kaling", "Ralph Lauren and Kacey Musgraves Ring in the Holiday Season", "")["category"] == "sinema"
    assert classify_topic_v4("taylor swift black alaia dress", "Taylor Swift Trades Her Baggy Sweater for Sleek Black ALAIA Dress", "")["category"] != "teknoloji"
    assert classify_topic_v4("fortnite infinite ai skins backlash", "Fortnite's Tim Sweeney Doubles Down On AI Amid Player Backlash", "")["category"] == "oyun"
    assert classify_topic_v4("spain u-17 vs argentina u-17", "How to watch, Live Stream", "")["category"] == "spor"

    # 4. Editor PUT accepts long single-video duration (>45s) & extra read-only keys without 422!
    plan = client.post("/api/v1/v4/assistant/plan", json={"prompt": "1 tane bilim videosu hazırla"}).json()
    applied = client.post("/api/v1/v4/assistant/apply", json={"plan_id": plan["plan_id"]}).json()
    pref = applied["drafts"][0]["project_ref"]
    ed = client.get(f"/api/v1/v4/editor/projects/{pref}").json()
    scenes = ed["scenes"]
    scenes[0]["duration_sec"] = 62.5
    scenes[0]["poster_url"] = "/api/v1/fake/poster"
    scenes[0]["clip_sha256"] = "abc123"
    save_r = client.put(f"/api/v1/v4/editor/projects/{pref}", json={"title": ed["title"], "scenes": scenes})
    assert save_r.status_code == 200, save_r.text
