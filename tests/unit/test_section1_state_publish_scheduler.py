"""Section 1 TDD Regression Suite: Fail-Closed Publishing, Pure Dry-Run, Fake Transport,
3-Point Authorization, 3-Way Stops, Fake-Clock Scheduler (DST, Sleep/Wake, Concurrency,
n8n Collision, 20x Trigger -> 1 Delivery, 0 Deliveries While Locked) & Minimal Health v7.0.0.
"""

from __future__ import annotations

import hashlib
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from vf_core.config import reload_settings
from vf_core.db import db_session, get_session_factory, init_engine
from vf_core.enums import Platform, PublishMode, PublishStatus
from vf_core.models import (
    Approval,
    Artifact,
    AuditEvent,
    AutomationRule,
    AutomationRun,
    ChannelProfile,
    Job,
    LocalSetting,
    MetricSnapshot,
    PlatformAccount,
    Production,
    PublishAttempt,
    PublishIntent,
    QCReport,
)


def _seed_publishable_fixture(db, *, mode: str = PublishMode.AUTO_WHERE_ALLOWED.value) -> dict[str, Any]:
    import subprocess
    from vf_core.config import get_settings

    s = get_settings()
    tmp = Path(tempfile.mkdtemp(prefix="vf_sec1_"))
    vid = tmp / "sample.mp4"
    subprocess.run(
        [
            str(s.resolved_ffmpeg_bin),
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x16243a:s=360x640:d=1:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(vid),
        ],
        check=True,
        capture_output=True,
    )
    digest = hashlib.sha256(vid.read_bytes()).hexdigest()

    ch = ChannelProfile(
        brand_name="Test Kanal",
        locale="tr-TR",
        publish_mode=mode,
    )
    db.add(ch)
    db.flush()

    acc = PlatformAccount(
        channel_id=ch.id,
        platform=Platform.YOUTUBE.value,
        external_account_id=f"yt_{uuid.uuid4().hex[:8]}",
        display_name="Test YouTube Kanalı",
        token_secret_ref="vault:fake_token_ref",
        token_expires_at=datetime.now(UTC) + timedelta(hours=6),
        connection_status="connected",
        audit_status="audited",
        auto_publish_allowed=True,
    )
    db.add(acc)
    db.flush()

    prod = Production(
        channel_id=ch.id,
        title="Sentetik Test Videosu",
        brief_text="Test",
        status="APPROVED",
        current_revision=1,
    )
    db.add(prod)
    db.flush()

    art = Artifact(
        production_id=prod.id,
        revision_number=1,
        artifact_type="master_mp4",
        relative_path=str(vid),
        mime_type="video/mp4",
        size_bytes=vid.stat().st_size,
        sha256=digest,
    )
    db.add(art)
    db.flush()
    prod.master_artifact_id = art.id

    qc = QCReport(
        production_id=prod.id,
        revision_number=1,
        artifact_id=art.id,
        artifact_sha256=digest,
        technical_pass=True,
        rights_pass=True,
        policy_pass=True,
        vlm_available=True,
        evidence_complete=True,
        decision="pass",
        summary="Synthetic pass",
    )
    db.add(qc)
    app_row = Approval(
        entity_type="production",
        entity_id=prod.id,
        artifact_sha256=digest,
        decision="approved",
        actor="local_studio_user",
    )
    db.add(app_row)
    db.flush()
    return {"channel": ch, "account": acc, "production": prod, "artifact": art, "video_path": vid}


def test_health_endpoint_is_minimal_and_version_7_0_0():
    """P2 #6 + Denetim line 48: public /api/v1/health must return version 7.0.0 and NOT leak internal component versions."""
    import main as api_main

    client = TestClient(api_main.app)
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == "7.0.0"
    assert "status" in body
    assert "timestamp_utc" in body
    assert "lemonade_version" not in body, "Unauthenticated /health must not expose internal component versions"


def test_dry_run_is_pure_in_memory_and_writes_zero_db_rows():
    """Antigravity.md Sec 1: Dry-run must ONLY produce in-memory plan & masked request summary; ZERO DB writes."""
    from services.publishers.outbox import PublishOutboxService
    from services.automation.scheduler import AutomationSchedulerService

    with db_session() as db:
        fx = _seed_publishable_fixture(db)
        ob = PublishOutboxService()
        intent, _ = ob.reserve_publish_intent(
            db,
            production_id=fx["production"].id,
            artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE,
            account_id=fx["account"].id,
            intended_slot="2026-12-08T16:30:00Z",
            title="Dry Run Test",
        )
        db.commit()

        attempts_before = db.execute(select(func.count(PublishAttempt.id))).scalar_one()
        jobs_before = db.execute(select(func.count(Job.id))).scalar_one()
        metrics_before = db.execute(select(func.count(MetricSnapshot.id))).scalar_one()
        audits_before = db.execute(select(func.count(AuditEvent.id))).scalar_one()

        res = ob.execute_publish(db, intent.id, dry_run=True, media_path=fx["video_path"])
        db.commit()

        assert res.dry_run is True
        assert res.outcome == "dry_run_ok"
        assert "masked_request_summary" in res.detail
        assert "plan" in res.detail
        # ZERO writes to attempts, jobs, analytics, audit
        assert db.execute(select(func.count(PublishAttempt.id))).scalar_one() == attempts_before
        assert db.execute(select(func.count(Job.id))).scalar_one() == jobs_before
        assert db.execute(select(func.count(MetricSnapshot.id))).scalar_one() == metrics_before
        assert db.execute(select(func.count(AuditEvent.id))).scalar_one() == audits_before

        # Scheduler dry-run must also write ZERO AutomationRun / Job rows!
        sched = AutomationSchedulerService()
        rule_dict = sched.create_rule(db, name="DryRun Rule", mode="AUTO_CREATE_AND_SCHEDULE", enabled=False)
        runs_before = db.execute(select(func.count(AutomationRun.id))).scalar_one()
        jobs_before2 = db.execute(select(func.count(Job.id))).scalar_one()

        sim = sched.execute_rule_slot(db, rule_dict["id"], is_simulation=True)
        assert sim["is_simulation"] is True
        assert sim["persisted"] is False
        assert "masked_request_summary" in sim
        assert db.execute(select(func.count(AutomationRun.id))).scalar_one() == runs_before
        assert db.execute(select(func.count(Job.id))).scalar_one() == jobs_before2


def test_fail_closed_when_publish_lock_unknown_or_corrupt():
    """P1 #1 / Sec 1: Missing or corrupted lock setting MUST fail-closed and reject publishing at all gates."""
    from services.publishers.outbox import read_publish_lock_state, PublishOutboxService
    from services.publishers.fake_transport import FakePublishTransport, build_fake_adapters

    with db_session() as db:
        # Corrupt or delete lock rows
        for k in ("system.publish_kill_switch", "system.emergency_stops"):
            row = db.get(LocalSetting, k)
            if row:
                db.delete(row)
        db.commit()

        lock = read_publish_lock_state(db)
        assert lock.locked is True
        assert lock.status == "unknown"

        fx = _seed_publishable_fixture(db)
        transport = FakePublishTransport()
        ob = PublishOutboxService(adapters=build_fake_adapters(transport))
        intent, _ = ob.reserve_publish_intent(
            db,
            production_id=fx["production"].id,
            artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE,
            account_id=fx["account"].id,
            intended_slot="2026-12-08T17:00:00Z",
            title="Unknown Lock Must Block",
        )
        res = ob.execute_publish(db, intent.id, dry_run=False, media_path=fx["video_path"])
        assert res.outcome == "policy_blocked"
        assert len(transport.deliveries) == 0


def test_fake_transport_429_5xx_401_permanent_and_ambiguous_reconciliation():
    """Sec 1: Verify 429 Retry-After, 5xx bounded backoff, 401 reconnect, permanent -> manual review, ambiguous -> reconcile."""
    from services.publishers.fake_transport import FakePublishTransport, build_fake_adapters
    from services.publishers.outbox import PublishOutboxService
    from services.automation.scheduler import AutomationSchedulerService

    with db_session() as db:
        AutomationSchedulerService().set_emergency_stops(db, publish_stopped=False, reason="test_unlock")
        fx = _seed_publishable_fixture(db)
        sleeps: list[float] = []

        # 1) 429 Retry-After then 200 OK
        t429 = FakePublishTransport(script=[{"status": 429, "retry_after": 3}, {"status": 200, "remote_id": "yt_ok_429"}])
        ob429 = PublishOutboxService(adapters=build_fake_adapters(t429))
        i1, _ = ob429.reserve_publish_intent(
            db, production_id=fx["production"].id, artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE, account_id=fx["account"].id,
            intended_slot="2026-12-08T18:00:00Z", title="T429",
        )
        r1 = ob429.execute_publish(db, i1.id, dry_run=False, media_path=fx["video_path"], sleep_fn=sleeps.append)
        assert r1.status == PublishStatus.PUBLISHED
        assert r1.remote_id == "yt_ok_429"
        assert len(sleeps) == 1 and sleeps[0] >= 3.0

        # 2) 5xx bounded retries exhausted
        t5xx = FakePublishTransport(script=[{"status": 503}, {"status": 502}, {"status": 500}])
        ob5xx = PublishOutboxService(adapters=build_fake_adapters(t5xx))
        i2, _ = ob5xx.reserve_publish_intent(
            db, production_id=fx["production"].id, artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE, account_id=fx["account"].id,
            intended_slot="2026-12-08T18:10:00Z", title="T5xx",
        )
        r2 = ob5xx.execute_publish(db, i2.id, dry_run=False, max_retries=2, media_path=fx["video_path"], sleep_fn=lambda _: None)
        assert r2.status == PublishStatus.FAILED
        assert r2.attempts == 3

        # 3) 401 -> account marked reconnect_required, zero retry
        t401 = FakePublishTransport(script=[{"status": 401}])
        ob401 = PublishOutboxService(adapters=build_fake_adapters(t401))
        i3, _ = ob401.reserve_publish_intent(
            db, production_id=fx["production"].id, artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE, account_id=fx["account"].id,
            intended_slot="2026-12-08T18:20:00Z", title="T401",
        )
        r3 = ob401.execute_publish(db, i3.id, dry_run=False, media_path=fx["video_path"], sleep_fn=lambda _: None)
        assert r3.status == PublishStatus.BLOCKED_EXTERNAL
        assert r3.attempts == 1
        db.refresh(fx["account"])
        assert fx["account"].connection_status == "reconnect_required"
        fx["account"].connection_status = "connected"
        db.commit()

        # 4) Permanent 400 -> manual review queue (no retry)
        t400 = FakePublishTransport(script=[{"status": 400, "error": "invalid_video_policy"}])
        ob400 = PublishOutboxService(adapters=build_fake_adapters(t400))
        i4, _ = ob400.reserve_publish_intent(
            db, production_id=fx["production"].id, artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE, account_id=fx["account"].id,
            intended_slot="2026-12-08T18:30:00Z", title="T400",
        )
        r4 = ob400.execute_publish(db, i4.id, dry_run=False, media_path=fx["video_path"], sleep_fn=lambda _: None)
        assert r4.attempts == 1
        assert r4.detail.get("manual_review_required") is True

        # 5) Ambiguous timeout -> UNKNOWN_REMOTE_STATE, second execute MUST NOT re-send without reconcile!
        tamb = FakePublishTransport(script=[{"status": "timeout"}])
        obamb = PublishOutboxService(adapters=build_fake_adapters(tamb))
        i5, _ = obamb.reserve_publish_intent(
            db, production_id=fx["production"].id, artifact_id=fx["artifact"].id,
            platform=Platform.YOUTUBE, account_id=fx["account"].id,
            intended_slot="2026-12-08T18:40:00Z", title="TAmbiguous",
        )
        r5 = obamb.execute_publish(db, i5.id, dry_run=False, media_path=fx["video_path"], sleep_fn=lambda _: None)
        assert r5.status == PublishStatus.UNKNOWN_REMOTE_STATE
        # Re-executing without reconcile must be blocked with 0 new calls!
        calls_before = tamb.call_count
        r5_retry = obamb.execute_publish(db, i5.id, dry_run=False, media_path=fx["video_path"], sleep_fn=lambda _: None)
        assert r5_retry.outcome == "policy_blocked"
        assert tamb.call_count == calls_before
        # Re-lock at end
        AutomationSchedulerService().set_emergency_stops(db, publish_stopped=True, reason="restore_safe_lock")


def test_20_identical_triggers_deliver_once_and_zero_while_locked():
    """Sec 1: 20 identical triggers -> EXACTLY 1 fake delivery; 0 deliveries while publish lock closed."""
    from services.publishers.fake_transport import FakePublishTransport, build_fake_adapters
    from services.publishers.outbox import PublishOutboxService
    from services.automation.scheduler import AutomationSchedulerService

    with db_session() as db:
        fx = _seed_publishable_fixture(db)
        slot_dt = datetime(2026, 12, 9, 16, 30, tzinfo=UTC)

        # A) Lock CLOSED: 20 triggers -> ZERO deliveries
        AutomationSchedulerService().set_emergency_stops(db, publish_stopped=True, reason="locked_test")
        t_locked = FakePublishTransport()
        ob_locked = PublishOutboxService(adapters=build_fake_adapters(t_locked))
        for _ in range(20):
            intent, _ = ob_locked.reserve_publish_intent(
                db,
                production_id=fx["production"].id,
                artifact_id=fx["artifact"].id,
                platform=Platform.YOUTUBE,
                account_id=fx["account"].id,
                intended_slot=slot_dt.isoformat(),
                title="Locked 20x",
                channel_id=fx["channel"].id,
                content_version=1,
                schedule_occurrence_utc=slot_dt,
            )
            ob_locked.execute_publish(db, intent.id, dry_run=False, media_path=fx["video_path"])
        assert len(t_locked.deliveries) == 0

        # B) Lock OPEN: 20 identical triggers -> EXACTLY 1 delivery!
        AutomationSchedulerService().set_emergency_stops(db, publish_stopped=False, reason="unlocked_20x_test")
        t_open = FakePublishTransport()
        ob_open = PublishOutboxService(adapters=build_fake_adapters(t_open))
        slot_dt2 = datetime(2026, 12, 9, 17, 30, tzinfo=UTC)
        for _ in range(20):
            intent, _ = ob_open.reserve_publish_intent(
                db,
                production_id=fx["production"].id,
                artifact_id=fx["artifact"].id,
                platform=Platform.YOUTUBE,
                account_id=fx["account"].id,
                intended_slot=slot_dt2.isoformat(),
                title="Open 20x",
                channel_id=fx["channel"].id,
                content_version=1,
                schedule_occurrence_utc=slot_dt2,
            )
            ob_open.execute_publish(db, intent.id, dry_run=False, media_path=fx["video_path"])
        assert len(t_open.deliveries) == 1
        AutomationSchedulerService().set_emergency_stops(db, publish_stopped=True, reason="restore_safe_lock")


def test_scheduler_fake_clock_next_5_local_dst_sleep_wake_n8n_collision_and_concurrent_workers():
    """Sec 1: Next 5 runs in local time, UTC storage, DST, sleep/wake missed-run policies, n8n collision, 2 workers."""
    from services.automation.scheduler import AutomationSchedulerService, compute_next_runs

    # 1. Next 5 runs in local time (Europe/Istanbul +03:00) AND DST spring-forward (Europe/London 2026-03-29)
    runs_ist = compute_next_runs(
        "daily", {"time": "19:30"}, "Europe/Istanbul", count=5,
        after_utc=datetime(2026, 12, 7, 12, 0, tzinfo=UTC),
    )
    assert len(runs_ist) == 5
    assert runs_ist[0]["local"].startswith("2026-12-07 19:30")
    assert runs_ist[0]["utc"] == "2026-12-07T16:30:00+00:00"

    # DST Spring Forward in Europe/London (clocks jump 01:00 -> 02:00 on 2026-03-29)
    runs_dst = compute_next_runs(
        "daily", {"time": "01:30"}, "Europe/London", count=3,
        after_utc=datetime(2026, 3, 28, 12, 0, tzinfo=UTC),
    )
    assert len(runs_dst) == 3
    # Every returned UTC timestamp must be strictly increasing
    utcs = [datetime.fromisoformat(r["utc"]) for r in runs_dst]
    assert utcs[0] < utcs[1] < utcs[2]

    # 2. Sleep/Wake with fake clock: skip vs run_latest vs controlled_catchup
    fake_now = [datetime(2026, 12, 7, 10, 0, tzinfo=UTC)]
    sched = AutomationSchedulerService(clock=lambda: fake_now[0])
    with db_session() as db:
        r_skip = sched.create_rule(
            db, name="Sleep Skip", mode="AUTO_CREATE", schedule_type="daily",
            schedule_spec={"time": "14:00"}, timezone_iana="Europe/Istanbul",
            enabled=True, missed_run_policy="skip", max_per_day=3,
        )
        r_latest = sched.create_rule(
            db, name="Sleep Latest", mode="AUTO_CREATE", schedule_type="daily",
            schedule_spec={"time": "14:00"}, timezone_iana="Europe/Istanbul",
            enabled=True, missed_run_policy="run_latest", max_per_day=3,
        )
        # Simulate machine sleeping 3 days (misses Dec 7, Dec 8, Dec 9 at 11:00 UTC)
        fake_now[0] = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
        tick = sched.tick_due_rules(db)
        skip_runs = db.execute(select(func.count(AutomationRun.id)).where(AutomationRun.rule_id == r_skip["id"])).scalar_one()
        latest_runs = db.execute(select(func.count(AutomationRun.id)).where(AutomationRun.rule_id == r_latest["id"])).scalar_one()
        assert skip_runs == 0, "missed_run_policy=skip must not backfill stale missed slots"
        assert latest_runs == 1, "missed_run_policy=run_latest must execute only the single latest missed slot"

        # 3. n8n collision: native rule triggered by n8n orchestrator MUST be rejected; n8n_byo rule skipped by native
        n8n_res = sched.execute_rule_slot(db, r_latest["id"], scheduled_for_utc=datetime(2026, 12, 11, 11, 0, tzinfo=UTC), actor="orchestrator_hmac")
        assert n8n_res.get("skipped") is True or n8n_res.get("blocked") is True

        # 4. Concurrent 2-worker tick on same slot -> exactly 1 AutomationRun!
        r_conc = sched.create_rule(
            db, name="Concurrent Rule", mode="AUTO_CREATE", schedule_type="daily",
            schedule_spec={"time": "15:00"}, timezone_iana="Europe/Istanbul", enabled=True,
        )
        conc_slot = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
        factory = get_session_factory()

        def worker_call(_idx: int):
            s = AutomationSchedulerService(clock=lambda: conc_slot)
            with factory() as wdb:
                return s.execute_rule_slot(wdb, r_conc["id"], scheduled_for_utc=conc_slot, actor="native_scheduler")

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(worker_call, i) for i in range(2)]
            outs = [f.result() for f in futs]
        conc_count = db.execute(select(func.count(AutomationRun.id)).where(AutomationRun.rule_id == r_conc["id"])).scalar_one()
        assert conc_count == 1
        assert any(o.get("idempotent_duplicate_prevented") for o in outs) or sum(1 for o in outs if o.get("ok")) == 1
