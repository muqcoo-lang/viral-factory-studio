"""Persistent Commercial-Safe Native Automation Scheduler (Creator Studio 3.1).

Zero dependency on n8n for commercial builds (ADR-002), while cleanly preserving
optional personal BYO n8n interoperability with strict bidirectional mutual exclusion
so rules can NEVER double-trigger!

Features:
- 5 per-account automation modes: MANUAL, AUTO_CREATE, AUTO_CREATE_AND_SCHEDULE,
  AUTO_CREATE_AND_PUBLISH, SCHEDULE_EXISTING.
- Schedule types: once, daily, weekly, interval_hours, monthly, cron (5-field).
- True IANA timezone handling (`Europe/Istanbul` default) via `zoneinfo`, including
  safe DST spring-forward / fall-back normalization and next-5 local-time preview.
- Quiet hours, blackout dates, start/end bounds, daily cap (`max_per_day`), missed-run
  policies (`skip`, `run_latest`, `controlled_catchup`) tested with injectable clock.
- Pure in-memory dry-run (`persisted=False`): ZERO writes to DB, queues, counters, or analytics.
- Idempotent execution via PostgreSQL UNIQUE(rule_id, scheduled_for_utc, rule_version)
  plus row-level locking (`FOR UPDATE SKIP LOCKED` on PostgreSQL) & savepoint race guard.
- 3 Separate Emergency Stops (`publish_stopped`, `automation_stopped`, `production_stopped`)
  with fail-closed lock reading and explicit pending vs in-flight job impact descriptions.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from services.publishers.outbox import read_publish_lock_state
from vf_core.models import AutomationRule, AutomationRun, Job, LocalSetting, PublishIntent
from vf_core.state_machine import record_audit

logger = logging.getLogger("viralfactory.automation")

VALID_MODES = (
    "MANUAL",
    "AUTO_CREATE",
    "AUTO_CREATE_AND_SCHEDULE",
    "AUTO_CREATE_AND_PUBLISH",
    "SCHEDULE_EXISTING",
)
VALID_SCHEDULE_TYPES = ("once", "daily", "weekly", "interval_hours", "monthly", "cron")
VALID_MISSED_POLICIES = ("skip", "run_latest", "controlled_catchup")
VALID_BACKENDS = ("native", "n8n_byo")

EMERGENCY_STOPS_KEY = "system.emergency_stops"
DEFAULT_EMERGENCY_STOPS: dict[str, Any] = {
    "publish_stopped": True,      # Safe by default: never publishes externally without explicit toggle!
    "automation_stopped": False,
    "production_stopped": False,
    "updated_at": None,
    "reason": "Varsayılan güvenli başlangıç (harici yayın kapalı)",
}

STOP_IMPACT_EXPLANATIONS: dict[str, dict[str, str]] = {
    "production_stopped": {
        "title": "Üretimi Duraklat",
        "pending_effect": "Kuyruktaki yeni render/üretim işleri alınmaz ve yeni tekil/hikâye üretimi reddedilir.",
        "running_effect": "Çalışmakta olan mevcut render güvenle tamamlanır veya kontrol noktasında durur; yarım dosya tamamlandı işaretlenmez.",
    },
    "automation_stopped": {
        "title": "Planı Pasifleştir",
        "pending_effect": "Zamanlanmış otomasyon kuralları yeni tetik üretmez; bekleyen taslaklar ve plan kayıtları silinmez.",
        "running_effect": "Halihazırda başlamış üretim/işler yarıda kesilmez; yeni periyotlar devam ettirilene kadar atlanır.",
    },
    "publish_stopped": {
        "title": "Tüm Yayınları Durdur",
        "pending_effect": "SCHEDULED durumundaki tüm bekleyen yayınlar DRAFT durumuna çekilir; API, kuyruk ve taşıyıcı öncesi 3 kapıda yeni dış yayınlar reddedilir.",
        "running_effect": "Taşıyıcıya çoktan gönderilmiş (UPLOADING/PUBLISHED) istekler geri alınmış gösterilmez; belirsiz sonuçlar uzlaştırma (reconcile) gerektirir.",
    },
}


def _parse_hhmm(raw: str, default: dt_time) -> dt_time:
    try:
        parts = str(raw).strip().split(":")
        return dt_time(int(parts[0]) % 24, int(parts[1]) % 60)
    except Exception:
        return default


def _is_in_quiet_hours(local_dt: datetime, quiet_hours: dict[str, Any] | None) -> bool:
    if not quiet_hours or not quiet_hours.get("start") or not quiet_hours.get("end"):
        return False
    if quiet_hours.get("enabled") is False:
        return False
    st = _parse_hhmm(quiet_hours["start"], dt_time(23, 30))
    en = _parse_hhmm(quiet_hours["end"], dt_time(7, 30))
    cur = local_dt.time()
    if st <= en:
        return st <= cur < en
    return cur >= st or cur < en


def _normalize_dst_local(naive_or_aware: datetime, tz: ZoneInfo) -> datetime:
    """Safely attach IANA timezone across DST spring-forward gaps and fall-back overlaps."""
    naive = naive_or_aware.replace(tzinfo=None, second=0, microsecond=0)
    cand = naive.replace(tzinfo=tz, fold=0)
    # Detect spring-forward non-existent wall clock time: round-trip via UTC shifts wall clock forward
    roundtrip = cand.astimezone(timezone.utc).astimezone(tz)
    if (roundtrip.hour, roundtrip.minute) != (naive.hour, naive.minute):
        return roundtrip
    return cand


def _matches_cron_field(expr: str, value: int) -> bool:
    expr = str(expr or "*").strip()
    if expr == "*":
        return True
    for part in expr.split(","):
        part = part.strip()
        if part.startswith("*/"):
            step = max(1, int(part[2:]))
            if value % step == 0:
                return True
        elif "-" in part:
            lo, hi = part.split("-", 1)
            if int(lo) <= value <= int(hi):
                return True
        elif part.isdigit() and int(part) == value:
            return True
    return False


def compute_next_run_utc(
    schedule_type: str,
    schedule_spec: dict[str, Any],
    timezone_iana: str = "Europe/Istanbul",
    *,
    after_utc: datetime | None = None,
    quiet_hours: dict[str, Any] | None = None,
    blackout_dates: list[str] | None = None,
    start_at_utc: datetime | None = None,
    end_at_utc: datetime | None = None,
) -> datetime | None:
    """Compute the next valid UTC firing timestamp respecting IANA timezone, DST, quiet hours & bounds."""
    tz = ZoneInfo(timezone_iana or "Europe/Istanbul")
    base_utc = after_utc or datetime.now(timezone.utc)
    if base_utc.tzinfo is None:
        base_utc = base_utc.replace(tzinfo=timezone.utc)
    if start_at_utc is not None:
        s_utc = start_at_utc if start_at_utc.tzinfo else start_at_utc.replace(tzinfo=timezone.utc)
        if s_utc > base_utc:
            base_utc = s_utc - timedelta(seconds=1)
    if end_at_utc is not None and end_at_utc.tzinfo is None:
        end_at_utc = end_at_utc.replace(tzinfo=timezone.utc)

    local_now = base_utc.astimezone(tz)
    blackouts = set(str(d).strip() for d in (blackout_dates or []))

    def _adjust_quiet_and_blackout(cand_local: datetime) -> datetime | None:
        cand_local = _normalize_dst_local(cand_local, tz)
        for _ in range(45):
            date_iso = cand_local.strftime("%Y-%m-%d")
            if date_iso in blackouts:
                nxt = cand_local.replace(tzinfo=None, hour=8, minute=0, second=0, microsecond=0) + timedelta(days=1)
                cand_local = _normalize_dst_local(nxt, tz)
                continue
            if _is_in_quiet_hours(cand_local, quiet_hours):
                en = _parse_hhmm((quiet_hours or {}).get("end", "07:30"), dt_time(7, 30))
                st = _parse_hhmm((quiet_hours or {}).get("start", "23:30"), dt_time(23, 30))
                base_day = cand_local.replace(tzinfo=None)
                if cand_local.time() >= st:
                    nxt = (base_day + timedelta(days=1)).replace(hour=en.hour, minute=en.minute, second=0, microsecond=0)
                else:
                    nxt = base_day.replace(hour=en.hour, minute=en.minute, second=0, microsecond=0)
                cand_local = _normalize_dst_local(nxt, tz)
                continue
            cand_utc = cand_local.astimezone(timezone.utc)
            if cand_utc <= base_utc:
                nxt = cand_local.replace(tzinfo=None) + timedelta(minutes=1)
                cand_local = _normalize_dst_local(nxt, tz)
                continue
            if end_at_utc and cand_utc > end_at_utc:
                return None
            return cand_utc
        return None

    st = schedule_type.lower()
    spec = schedule_spec or {}

    if st == "once":
        run_at_raw = spec.get("run_at")
        if not run_at_raw:
            return None
        dt = datetime.fromisoformat(str(run_at_raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = _normalize_dst_local(dt, tz)
        dt_utc = dt.astimezone(timezone.utc)
        if dt_utc <= base_utc:
            return None
        return _adjust_quiet_and_blackout(dt_utc.astimezone(tz))

    if st == "interval_hours":
        hours = max(1, min(168, int(spec.get("hours", 6))))
        cand_utc = (base_utc + timedelta(hours=hours)).replace(second=0, microsecond=0)
        return _adjust_quiet_and_blackout(cand_utc.astimezone(tz))

    if st == "daily":
        t = _parse_hhmm(spec.get("time", "19:00"), dt_time(19, 0))
        day_cursor = local_now.date()
        for offset in range(0, 3):
            d = day_cursor + timedelta(days=offset)
            cand = _normalize_dst_local(datetime(d.year, d.month, d.day, t.hour, t.minute), tz)
            if cand.astimezone(timezone.utc) > base_utc:
                return _adjust_quiet_and_blackout(cand)
        return None

    if st == "weekly":
        days = sorted({int(d) % 7 for d in (spec.get("weekdays") or [0, 2, 4])})
        t = _parse_hhmm(spec.get("time", "19:00"), dt_time(19, 0))
        day_cursor = local_now.date()
        for offset in range(0, 15):
            d = day_cursor + timedelta(days=offset)
            if d.weekday() in days:
                cand = _normalize_dst_local(datetime(d.year, d.month, d.day, t.hour, t.minute), tz)
                if cand.astimezone(timezone.utc) > base_utc:
                    return _adjust_quiet_and_blackout(cand)
        return None

    if st == "monthly":
        dom = max(1, min(28, int(spec.get("day_of_month", 1))))
        t = _parse_hhmm(spec.get("time", "19:00"), dt_time(19, 0))
        yr, mo = local_now.year, local_now.month
        for _ in range(3):
            cand = _normalize_dst_local(datetime(yr, mo, dom, t.hour, t.minute), tz)
            if cand.astimezone(timezone.utc) > base_utc:
                return _adjust_quiet_and_blackout(cand)
            yr = yr + (1 if mo == 12 else 0)
            mo = 1 if mo == 12 else mo + 1
        return None

    if st == "cron":
        parts = str(spec.get("cron", "0 19 * * *")).split()
        if len(parts) != 5:
            raise ValueError("Cron ifadesi 5 alan içermelidir: dk saat gün ay haftanın_günü")
        c_min, c_hr, c_dom, c_mon, c_dow = parts
        probe_utc = (base_utc + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for _ in range(14 * 24 * 60):
            probe = probe_utc.astimezone(tz)
            cron_dow = (probe.weekday() + 1) % 7
            if (
                _matches_cron_field(c_mon, probe.month)
                and _matches_cron_field(c_dom, probe.day)
                and (_matches_cron_field(c_dow, cron_dow) or (cron_dow == 0 and _matches_cron_field(c_dow, 7)))
                and _matches_cron_field(c_hr, probe.hour)
                and _matches_cron_field(c_min, probe.minute)
            ):
                return _adjust_quiet_and_blackout(probe)
            probe_utc += timedelta(minutes=1)
        return None

    raise ValueError(f"Desteklenmeyen zamanlama türü: {schedule_type}")


def compute_next_runs(
    schedule_type: str,
    schedule_spec: dict[str, Any],
    timezone_iana: str = "Europe/Istanbul",
    *,
    count: int = 5,
    after_utc: datetime | None = None,
    quiet_hours: dict[str, Any] | None = None,
    blackout_dates: list[str] | None = None,
    start_at_utc: datetime | None = None,
    end_at_utc: datetime | None = None,
) -> list[dict[str, str]]:
    """Compute up to `count` upcoming executions returning both UTC ISO and local formatted strings."""
    tz = ZoneInfo(timezone_iana or "Europe/Istanbul")
    cursor = after_utc or datetime.now(timezone.utc)
    if cursor.tzinfo is None:
        cursor = cursor.replace(tzinfo=timezone.utc)
    out: list[dict[str, str]] = []
    for _ in range(max(1, min(20, count))):
        nxt = compute_next_run_utc(
            schedule_type,
            schedule_spec,
            timezone_iana,
            after_utc=cursor,
            quiet_hours=quiet_hours,
            blackout_dates=blackout_dates,
            start_at_utc=start_at_utc,
            end_at_utc=end_at_utc,
        )
        if nxt is None:
            break
        loc = nxt.astimezone(tz)
        out.append(
            {
                "utc": nxt.isoformat(),
                "local": loc.strftime("%Y-%m-%d %H:%M %Z (%z)"),
                "timezone": timezone_iana or "Europe/Istanbul",
            }
        )
        cursor = nxt + timedelta(seconds=60)
        if schedule_type.lower() == "once":
            break
    return out


class AutomationSchedulerService:
    """Manages persistent AutomationRules, 3-way Emergency Stops, idempotent firing, and BYO n8n sync."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(timezone.utc))

    def now_utc(self) -> datetime:
        dt = self._clock()
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def get_emergency_stops(self, db: Session) -> dict[str, Any]:
        now_iso = self.now_utc().isoformat()
        lock = read_publish_lock_state(db)
        row = db.get(LocalSetting, EMERGENCY_STOPS_KEY)
        if row is None or not isinstance(row.value_json, dict):
            merged = dict(DEFAULT_EMERGENCY_STOPS)
        else:
            merged = dict(DEFAULT_EMERGENCY_STOPS)
            merged.update(row.value_json)
        # Fail-closed alignment: publish_stopped ALWAYS honors read_publish_lock_state!
        merged["publish_stopped"] = bool(lock.locked)
        merged["publish_lock_status"] = lock.status
        merged["verified_at_utc"] = now_iso
        merged["impact"] = STOP_IMPACT_EXPLANATIONS
        return merged

    def set_emergency_stops(
        self,
        db: Session,
        *,
        publish_stopped: bool | None = None,
        automation_stopped: bool | None = None,
        production_stopped: bool | None = None,
        reason: str = "",
        actor: str = "local_user",
    ) -> dict[str, Any]:
        cur = self.get_emergency_stops(db)
        reverted_scheduled = 0
        in_flight_publishes = 0
        in_flight_jobs = 0

        if publish_stopped is not None:
            cur["publish_stopped"] = bool(publish_stopped)
            if cur["publish_stopped"]:
                scheduled = db.execute(select(PublishIntent).where(PublishIntent.status == "SCHEDULED")).scalars().all()
                for intent in scheduled:
                    intent.status = "DRAFT"
                    intent.error_message = f"Tüm yayınlar durduruldu: {reason or 'Acil yayın kilidi'}"
                    reverted_scheduled += 1
            in_flight_publishes = db.execute(
                select(func.count(PublishIntent.id)).where(
                    PublishIntent.status.in_(("UPLOADING", "UNKNOWN_REMOTE_STATE"))
                )
            ).scalar_one()
        if automation_stopped is not None:
            cur["automation_stopped"] = bool(automation_stopped)
        if production_stopped is not None:
            cur["production_stopped"] = bool(production_stopped)
            in_flight_jobs = db.execute(
                select(func.count(Job.id)).where(Job.status.in_(("LEASED", "RUNNING")))
            ).scalar_one()

        now_iso = self.now_utc().isoformat()
        cur["updated_at"] = now_iso
        cur["verified_at_utc"] = now_iso
        if reason:
            cur["reason"] = reason[:240]

        stored = {
            "publish_stopped": bool(cur["publish_stopped"]),
            "automation_stopped": bool(cur["automation_stopped"]),
            "production_stopped": bool(cur["production_stopped"]),
            "updated_at": now_iso,
            "reason": cur.get("reason", ""),
        }
        row = db.get(LocalSetting, EMERGENCY_STOPS_KEY)
        if row is None:
            db.add(LocalSetting(key=EMERGENCY_STOPS_KEY, value_json=stored))
        else:
            row.value_json = stored

        # Always upsert legacy system.publish_kill_switch so BOTH keys agree deterministically!
        legacy = db.get(LocalSetting, "system.publish_kill_switch")
        legacy_payload = {
            "enabled": bool(stored["publish_stopped"]),
            "reason": stored["reason"],
            "updated_by": actor,
            "updated_at": now_iso,
        }
        if legacy is None:
            db.add(LocalSetting(key="system.publish_kill_switch", value_json=legacy_payload))
        else:
            legacy.value_json = legacy_payload

        record_audit(
            db,
            action="automation.emergency_stops_update",
            entity_type="system",
            entity_id="emergency_stops",
            actor=actor,
            detail={**stored, "reverted_scheduled": reverted_scheduled, "in_flight_publishes": in_flight_publishes},
        )
        db.commit()
        refreshed = self.get_emergency_stops(db)
        refreshed["affected_counts"] = {
            "reverted_scheduled_publishes": reverted_scheduled,
            "in_flight_publishes_not_retracted": in_flight_publishes,
            "in_flight_production_jobs": in_flight_jobs,
        }
        return refreshed

    def create_rule(
        self,
        db: Session,
        *,
        name: str,
        mode: str = "AUTO_CREATE",
        scheduler_backend: str = "native",
        schedule_type: str = "daily",
        schedule_spec: dict[str, Any] | None = None,
        timezone_iana: str = "Europe/Istanbul",
        enabled: bool = False,
        account_ids: list[str] | None = None,
        channel_id: str | None = None,
        content_type_mix: dict[str, Any] | None = None,
        voice_profile_id: str | None = None,
        qc_threshold: float = 88.0,
        approval_required: bool = True,
        quiet_hours: dict[str, Any] | None = None,
        blackout_dates: list[str] | None = None,
        max_per_day: int = 2,
        missed_run_policy: str = "skip",
        start_at_utc: datetime | None = None,
        end_at_utc: datetime | None = None,
        actor: str = "local_user",
    ) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValueError(f"Geçersiz otomasyon modu: {mode}")
        if schedule_type not in VALID_SCHEDULE_TYPES:
            raise ValueError(f"Geçersiz zamanlama türü: {schedule_type}")
        if missed_run_policy not in VALID_MISSED_POLICIES:
            raise ValueError(f"Geçersiz kaçırılan çalışma politikası: {missed_run_policy}")
        if scheduler_backend not in VALID_BACKENDS:
            raise ValueError(f"Geçersiz orkestratör: {scheduler_backend}")
        # Validate IANA timezone strictly
        ZoneInfo(timezone_iana or "Europe/Istanbul")

        qh = quiet_hours if quiet_hours is not None else {"enabled": True, "start": "23:30", "end": "07:30"}
        bd = blackout_dates or []
        spec = schedule_spec or {"time": "19:00"}

        next_utc = (
            compute_next_run_utc(
                schedule_type,
                spec,
                timezone_iana,
                after_utc=self.now_utc(),
                quiet_hours=qh,
                blackout_dates=bd,
                start_at_utc=start_at_utc,
                end_at_utc=end_at_utc,
            )
            if enabled
            else None
        )
        rule = AutomationRule(
            name=name.strip()[:160],
            enabled=bool(enabled),
            paused=False,
            mode=mode,
            scheduler_backend=scheduler_backend,
            schedule_type=schedule_type,
            schedule_spec_json=spec,
            timezone_iana=timezone_iana,
            next_run_utc=next_utc,
            account_ids_json=account_ids or [],
            channel_id=channel_id,
            content_type_mix_json=content_type_mix or {"SINGLE": 1, "STORY_EPISODE": 1},
            voice_profile_id=voice_profile_id,
            qc_threshold=float(qc_threshold),
            approval_required=bool(approval_required),
            quiet_hours_json=qh,
            blackout_dates_json=bd,
            max_per_day=max(1, min(20, int(max_per_day))),
            missed_run_policy=missed_run_policy,
            start_at_utc=start_at_utc,
            end_at_utc=end_at_utc,
            rule_version=1,
        )
        db.add(rule)
        db.flush()
        record_audit(
            db,
            action="automation.rule_create",
            entity_type="automation_rule",
            entity_id=rule.id,
            actor=actor,
            detail={"name": rule.name, "mode": rule.mode, "backend": rule.scheduler_backend, "enabled": rule.enabled},
        )
        db.commit()
        return self.serialize_rule(rule, now_utc=self.now_utc())

    def transition_rule_state(
        self,
        db: Session,
        rule_id: str,
        *,
        action: str,
        actor: str = "local_user",
    ) -> dict[str, Any]:
        rule = db.get(AutomationRule, rule_id)
        if rule is None:
            raise KeyError("Otomasyon kuralı bulunamadı")

        now = self.now_utc()
        if action == "start":
            rule.enabled = True
            rule.paused = False
            rule.next_run_utc = compute_next_run_utc(
                rule.schedule_type,
                rule.schedule_spec_json,
                rule.timezone_iana,
                after_utc=now,
                quiet_hours=rule.quiet_hours_json,
                blackout_dates=rule.blackout_dates_json,
                start_at_utc=rule.start_at_utc,
                end_at_utc=rule.end_at_utc,
            )
            rule.last_status = "active"
        elif action == "pause":
            rule.paused = True
            rule.last_status = "paused"
        elif action == "resume":
            rule.enabled = True
            rule.paused = False
            rule.next_run_utc = compute_next_run_utc(
                rule.schedule_type,
                rule.schedule_spec_json,
                rule.timezone_iana,
                after_utc=now,
                quiet_hours=rule.quiet_hours_json,
                blackout_dates=rule.blackout_dates_json,
                start_at_utc=rule.start_at_utc,
                end_at_utc=rule.end_at_utc,
            )
            rule.last_status = "active"
        elif action == "stop":
            rule.enabled = False
            rule.paused = False
            rule.next_run_utc = None
            rule.last_status = "stopped"
        elif action == "cancel_queued":
            runs = db.execute(
                select(AutomationRun).where(
                    AutomationRun.rule_id == rule.id,
                    AutomationRun.status.in_(("scheduled", "queued")),
                )
            ).scalars().all()
            for r in runs:
                r.status = "cancelled"
                r.finished_at = now
            rule.last_status = f"cancelled_{len(runs)}_runs"
        elif action == "delete":
            db.delete(rule)
            record_audit(db, action="automation.rule_delete", entity_type="automation_rule", entity_id=rule_id, actor=actor)
            db.commit()
            return {"deleted": True, "rule_id": rule_id}
        else:
            raise ValueError(f"Bilinmeyen eylem: {action}")

        rule.rule_version += 1
        record_audit(
            db,
            action=f"automation.rule_{action}",
            entity_type="automation_rule",
            entity_id=rule.id,
            actor=actor,
            detail={
                "enabled": rule.enabled,
                "paused": rule.paused,
                "next_run_utc": rule.next_run_utc.isoformat() if rule.next_run_utc else None,
            },
        )
        db.commit()
        return self.serialize_rule(rule, now_utc=now)

    def execute_rule_slot(
        self,
        db: Session,
        rule_id: str,
        *,
        scheduled_for_utc: datetime | None = None,
        is_simulation: bool = False,
        actor: str = "native_scheduler",
    ) -> dict[str, Any]:
        """Idempotently execute a rule firing slot respecting 3 stops, caps, and bidirectional n8n exclusion.

        When `is_simulation=True`, performs ZERO DB writes and returns a pure in-memory plan & masked summary.
        """
        rule = db.get(AutomationRule, rule_id)
        if rule is None:
            raise KeyError("Otomasyon kuralı bulunamadı")

        now = self.now_utc()
        stops = self.get_emergency_stops(db)
        slot_utc = (scheduled_for_utc or now).replace(second=0, microsecond=0)
        if slot_utc.tzinfo is None:
            slot_utc = slot_utc.replace(tzinfo=timezone.utc)

        # Strict bidirectional mutual exclusion guard with BYO n8n!
        if rule.scheduler_backend == "n8n_byo" and actor == "native_scheduler":
            return {"skipped": True, "reason": "byo_n8n_owns_rule"}
        if rule.scheduler_backend == "native" and actor == "orchestrator_hmac":
            return {"skipped": True, "reason": "native_scheduler_owns_rule"}

        blocked_reasons: list[str] = []
        if stops["automation_stopped"]:
            blocked_reasons.append("EMERGENCY_STOP_AUTOMATION_ACTIVE")
        if stops["production_stopped"] and rule.mode in ("AUTO_CREATE", "AUTO_CREATE_AND_SCHEDULE", "AUTO_CREATE_AND_PUBLISH"):
            blocked_reasons.append("EMERGENCY_STOP_PRODUCTION_ACTIVE")
        if stops["publish_stopped"] and rule.mode == "AUTO_CREATE_AND_PUBLISH":
            blocked_reasons.append(
                "PUBLISH_LOCK_UNKNOWN" if stops.get("publish_lock_status") == "unknown" else "EMERGENCY_STOP_PUBLISH_ACTIVE"
            )

        # Pure in-memory Dry-Run: ZERO DB inserts/updates/commits!
        if is_simulation:
            next_5 = compute_next_runs(
                rule.schedule_type,
                rule.schedule_spec_json,
                rule.timezone_iana,
                count=5,
                after_utc=now,
                quiet_hours=rule.quiet_hours_json,
                blackout_dates=rule.blackout_dates_json,
                start_at_utc=rule.start_at_utc,
                end_at_utc=rule.end_at_utc,
            )
            return {
                "ok": True,
                "is_simulation": True,
                "persisted": False,
                "rule_id": rule.id,
                "status": "simulated_in_memory",
                "scheduled_for_utc": slot_utc.isoformat(),
                "would_block": len(blocked_reasons) > 0,
                "blocked_reasons": blocked_reasons,
                "next_5_runs": next_5,
                "masked_request_summary": {
                    "mode": rule.mode,
                    "channel_id": rule.channel_id,
                    "account_count": len(rule.account_ids_json or []),
                    "approval_required": rule.approval_required,
                    "publish_lock_status": stops.get("publish_lock_status"),
                    "headers": {"Authorization": "Bearer [REDACTED]"},
                    "idempotency_key": f"auto_{rule.id}_{slot_utc.strftime('%Y%m%dT%H%M')}_v{rule.rule_version}",
                },
            }

        if blocked_reasons:
            return {"blocked": True, "reason": blocked_reasons[0], "blocked_reasons": blocked_reasons}

        # Enforce daily cap (max_per_day) in rule's local timezone
        tz = ZoneInfo(rule.timezone_iana or "Europe/Istanbul")
        today_start_local = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        today_start_utc = today_start_local.astimezone(timezone.utc)
        runs_today = db.execute(
            select(func.count(AutomationRun.id)).where(
                AutomationRun.rule_id == rule.id,
                AutomationRun.scheduled_for_utc >= today_start_utc,
                AutomationRun.is_simulation.is_(False),
                AutomationRun.status.in_(("completed", "dispatched", "running")),
            )
        ).scalar_one()
        if runs_today >= rule.max_per_day:
            return {"skipped": True, "reason": f"daily_cap_reached ({runs_today}/{rule.max_per_day})"}

        # Atomic savepoint idempotency insertion via PostgreSQL UNIQUE(rule_id, scheduled_for_utc, rule_version)!
        run = AutomationRun(
            rule_id=rule.id,
            rule_version=rule.rule_version,
            scheduled_for_utc=slot_utc,
            status="dispatched",
            is_simulation=False,
            started_at=now,
            result_summary_json={
                "mode": rule.mode,
                "approval_required": rule.approval_required,
                "publish_guard_active": stops["publish_stopped"],
                "content_type_mix": rule.content_type_mix_json,
            },
        )
        try:
            with db.begin_nested():
                db.add(run)
                db.flush()
        except IntegrityError:
            return {"idempotent_duplicate_prevented": True, "rule_id": rule.id, "slot_utc": slot_utc.isoformat()}

        dispatched_job_id: str | None = None
        if rule.mode != "MANUAL":
            job = Job(
                job_type="automation_dispatch",
                status="QUEUED",
                priority=4,
                idempotency_key=f"auto_{rule.id}_{slot_utc.strftime('%Y%m%dT%H%M')}_v{rule.rule_version}",
                payload_json={
                    "rule_id": rule.id,
                    "run_id": run.id,
                    "mode": rule.mode,
                    "channel_id": rule.channel_id,
                    "voice_profile_id": rule.voice_profile_id,
                    "content_type_mix": rule.content_type_mix_json,
                    "approval_required": rule.approval_required,
                    "schedule_occurrence_utc": slot_utc.isoformat(),
                },
            )
            try:
                with db.begin_nested():
                    db.add(job)
                    db.flush()
                dispatched_job_id = job.id
                run.dispatched_job_id = job.id
            except IntegrityError:
                pass

        run.finished_at = self.now_utc()
        rule.last_run_utc = now
        rule.last_status = "dispatched"
        if rule.enabled and not rule.paused:
            rule.next_run_utc = compute_next_run_utc(
                rule.schedule_type,
                rule.schedule_spec_json,
                rule.timezone_iana,
                after_utc=max(now, slot_utc) + timedelta(minutes=1),
                quiet_hours=rule.quiet_hours_json,
                blackout_dates=rule.blackout_dates_json,
                start_at_utc=rule.start_at_utc,
                end_at_utc=rule.end_at_utc,
            )

        record_audit(
            db,
            action="automation.run_execute",
            entity_type="automation_run",
            entity_id=run.id,
            actor=actor,
            detail={"rule_id": rule.id, "is_simulation": False, "dispatched_job_id": dispatched_job_id},
        )
        db.commit()
        return {
            "ok": True,
            "run_id": run.id,
            "rule_id": rule.id,
            "status": run.status,
            "is_simulation": False,
            "persisted": True,
            "dispatched_job_id": dispatched_job_id,
            "scheduled_for_utc": slot_utc.isoformat(),
            "next_run_utc": rule.next_run_utc.isoformat() if rule.next_run_utc else None,
        }

    def _collect_due_slots(self, rule: AutomationRule, now_utc: datetime) -> list[datetime]:
        """Collect all missed slots between rule.next_run_utc and now_utc (bounded for safety)."""
        if rule.next_run_utc is None or rule.next_run_utc > now_utc:
            return []
        slots: list[datetime] = [rule.next_run_utc]
        if rule.schedule_type.lower() == "once":
            return slots
        cursor = rule.next_run_utc + timedelta(minutes=1)
        for _ in range(30):
            nxt = compute_next_run_utc(
                rule.schedule_type,
                rule.schedule_spec_json,
                rule.timezone_iana,
                after_utc=cursor,
                quiet_hours=rule.quiet_hours_json,
                blackout_dates=rule.blackout_dates_json,
                start_at_utc=rule.start_at_utc,
                end_at_utc=rule.end_at_utc,
            )
            if nxt is None or nxt > now_utc:
                break
            slots.append(nxt)
            cursor = nxt + timedelta(minutes=1)
        return slots

    def tick_due_rules(self, db: Session) -> dict[str, Any]:
        """Evaluate enabled, non-paused native rules respecting missed_run_policy and concurrency."""
        stops = self.get_emergency_stops(db)
        if stops["automation_stopped"]:
            return {"ticked": 0, "blocked": True, "reason": "automation_stopped"}
        now_utc = self.now_utc()
        stmt = (
            select(AutomationRule)
            .where(
                AutomationRule.enabled.is_(True),
                AutomationRule.paused.is_(False),
                AutomationRule.scheduler_backend == "native",
                AutomationRule.next_run_utc.is_not(None),
                AutomationRule.next_run_utc <= now_utc,
            )
        )
        dialect = db.bind.dialect.name if db.bind is not None else ""
        if dialect == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        due_rules = db.execute(stmt).scalars().all()

        fired: list[dict[str, Any]] = []
        grace_window = timedelta(minutes=2)
        for r in due_rules:
            due_slots = self._collect_due_slots(r, now_utc)
            if not due_slots:
                continue
            policy = (r.missed_run_policy or "skip").lower()
            is_stale = (now_utc - due_slots[-1]) > grace_window

            if policy == "skip" and is_stale:
                # Advance cleanly past now without running stale missed slots
                r.next_run_utc = compute_next_run_utc(
                    r.schedule_type,
                    r.schedule_spec_json,
                    r.timezone_iana,
                    after_utc=now_utc + timedelta(minutes=1),
                    quiet_hours=r.quiet_hours_json,
                    blackout_dates=r.blackout_dates_json,
                    start_at_utc=r.start_at_utc,
                    end_at_utc=r.end_at_utc,
                )
                r.last_status = f"skipped_{len(due_slots)}_missed"
                db.commit()
                fired.append({"rule_id": r.id, "skipped_missed": len(due_slots), "policy": "skip"})
                continue

            if policy == "run_latest":
                target_slots = [due_slots[-1]]
            elif policy == "controlled_catchup":
                cap = max(1, min(int(r.max_per_day or 2), 3))
                target_slots = due_slots[-cap:]
            else:
                target_slots = [due_slots[-1]]

            for slot in target_slots:
                fired.append(self.execute_rule_slot(db, r.id, scheduled_for_utc=slot, actor="native_scheduler"))

        return {"ticked": len(due_rules), "results": fired}

    def list_rules_and_runs(self, db: Session) -> dict[str, Any]:
        now = self.now_utc()
        rules = db.execute(select(AutomationRule).order_by(desc(AutomationRule.created_at))).scalars().all()
        runs = db.execute(select(AutomationRun).order_by(desc(AutomationRun.created_at)).limit(40)).scalars().all()
        return {
            "emergency_stops": self.get_emergency_stops(db),
            "verified_at_utc": now.isoformat(),
            "rules": [self.serialize_rule(r, now_utc=now) for r in rules],
            "recent_runs": [
                {
                    "id": rn.id,
                    "rule_id": rn.rule_id,
                    "rule_version": rn.rule_version,
                    "scheduled_for_utc": rn.scheduled_for_utc.isoformat(),
                    "status": rn.status,
                    "is_simulation": rn.is_simulation,
                    "dispatched_job_id": rn.dispatched_job_id,
                    "result_summary": rn.result_summary_json,
                    "error_message": rn.error_message,
                    "created_at": rn.created_at.isoformat(),
                }
                for rn in runs
            ],
        }

    @staticmethod
    def serialize_rule(r: AutomationRule, *, now_utc: datetime | None = None) -> dict[str, Any]:
        try:
            next_5 = compute_next_runs(
                r.schedule_type,
                r.schedule_spec_json,
                r.timezone_iana,
                count=5,
                after_utc=now_utc,
                quiet_hours=r.quiet_hours_json,
                blackout_dates=r.blackout_dates_json,
                start_at_utc=r.start_at_utc,
                end_at_utc=r.end_at_utc,
            )
        except Exception:
            next_5 = []
        return {
            "id": r.id,
            "name": r.name,
            "enabled": r.enabled,
            "paused": r.paused,
            "mode": r.mode,
            "scheduler_backend": r.scheduler_backend,
            "schedule_type": r.schedule_type,
            "schedule_spec": r.schedule_spec_json,
            "timezone_iana": r.timezone_iana,
            "next_run_utc": r.next_run_utc.isoformat() if r.next_run_utc else None,
            "next_5_runs": next_5,
            "last_run_utc": r.last_run_utc.isoformat() if r.last_run_utc else None,
            "last_status": r.last_status,
            "account_ids": r.account_ids_json,
            "channel_id": r.channel_id,
            "content_type_mix": r.content_type_mix_json,
            "voice_profile_id": r.voice_profile_id,
            "qc_threshold": r.qc_threshold,
            "approval_required": r.approval_required,
            "quiet_hours": r.quiet_hours_json,
            "blackout_dates": r.blackout_dates_json,
            "max_per_day": r.max_per_day,
            "missed_run_policy": r.missed_run_policy,
            "start_at_utc": r.start_at_utc.isoformat() if r.start_at_utc else None,
            "end_at_utc": r.end_at_utc.isoformat() if r.end_at_utc else None,
            "rule_version": r.rule_version,
            "created_at": r.created_at.isoformat(),
        }
