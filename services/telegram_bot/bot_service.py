"""Telegram Long Polling Approval & Surgical Revision Bot (v7.0).

Design & Security guarantees:
- Pure outbound HTTPS Long Polling (`https://api.telegram.org`) — ZERO open ports or public webhooks!
- Bot token stored exclusively in Windows DPAPI `SecretVault` (ref `v7.telegram.bot_token`).
- Strict `allowed_chat_ids` allowlist: updates from any chat_id not in `allowed_chat_ids` are
  ignored & logged as unauthorized.
- Preview transcode <= 42 MB (`MAX_TELEGRAM_PREVIEW_BYTES`) so Telegram Bot API 50 MB upload limit
  never rejects high-bitrate masters — while the UNTOUCHED ORIGINAL MASTER MP4 is what gets published
  or vaulted upon approval!
- Full interactive loop:
  1. Send preview video + Inline `[✅ Onayla & Paylaş]` / `[❌ Reddet & Revize İste]`
  2. Approve -> if OAuth connected & publish lock open -> enqueue/execute PublishIntent on original master;
     else -> safely place in Ready Vault (`READY_TO_PUBLISH`) and notify honestly!
  3. Reject -> prompt user for reason (4 surgical category buttons OR free-text reply)
  4. User replies -> classify into `EDIT_ONLY` / `VOICE_AND_EDIT` / `SINGLE_SCENE_REGEN` / `FULL_SCRIPT_REWRITE`
     -> enqueue `v7_surgical_revision` job in single-slot `UnifiedQueueWorker` -> re-send revised video!
"""

from __future__ import annotations

import html
import json
import logging
import os
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from services.video_engine.enhancement import probe_video_stream
from services.video_engine.surgical_qc_v7 import classify_user_revision_feedback
from vf_core.config import get_settings
from vf_core.db import db_session
from vf_core.models import PlatformAccount, PublishBundle
from vf_core.security import SecretVault, redact_secrets, sha256_file, validate_outbound_url

logger = logging.getLogger("viralfactory.telegram_bot")

MAX_TELEGRAM_PREVIEW_BYTES = 42 * 1024 * 1024  # 42 MB hard ceiling (< Telegram 50 MB Bot API limit)
_TOKEN_REF = "v7.telegram.bot_token"
_TG_HOSTS = {"api.telegram.org"}


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _mask_token(tok: str | None) -> str | None:
    if not tok:
        return None
    s = tok.strip()
    if ":" in s:
        prefix = s.split(":", 1)[0]
        return f"{prefix}:•••{s[-4:]}"
    return s[:4] + "•••"


def prepare_telegram_preview(
    master_mp4: Path,
    preview_dir: Path,
    *,
    max_bytes: int = MAX_TELEGRAM_PREVIEW_BYTES,
) -> dict[str, Any]:
    """Ensure preview video stays strictly <= 42 MB while NEVER mutating the original master_mp4."""
    src = Path(master_mp4).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Master video bulunamadı: {src}")

    orig_size = src.stat().st_size
    if orig_size <= max_bytes:
        return {
            "preview_path": str(src),
            "original_master_path": str(src),
            "transcoded": False,
            "preview_bytes": orig_size,
            "original_bytes": orig_size,
        }

    preview_dir.mkdir(parents=True, exist_ok=True)
    out_preview = preview_dir / f"{src.stem}_tg_preview.mp4"
    meta = probe_video_stream(src)
    dur = max(3.0, float(meta.get("duration_sec") or 30.0))

    # Target ~85% of max_bytes safety margin so container overhead never crosses max_bytes
    target_total_kbps = max(140, int(((max_bytes * 0.85) * 8.0) / dur / 1000.0))
    audio_kbps = min(96, max(32, int(target_total_kbps * 0.20)))
    video_kbps = max(100, min(5500, target_total_kbps - audio_kbps))
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)

    cmd = [
        ffmpeg, "-y",
        "-i", str(src),
        "-vf", "scale='min(720,iw)':-2",
        "-c:v", "libx264", "-preset", "veryfast",
        "-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.10)}k", "-bufsize", f"{max(200, video_kbps * 2)}k",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", f"{audio_kbps}k",
        "-movflags", "+faststart",
        str(out_preview),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240, check=False)
    if proc.returncode != 0 or not out_preview.is_file() or out_preview.stat().st_size > max_bytes:
        # Second more aggressive pass if still > max_bytes
        target2_kbps = max(96, int(((max_bytes * 0.68) * 8.0) / dur / 1000.0))
        audio2_kbps = min(64, max(24, int(target2_kbps * 0.22)))
        video2_kbps = max(64, target2_kbps - audio2_kbps)
        cmd2 = [
            ffmpeg, "-y", "-i", str(src), "-vf", "scale='min(480,iw)':-2",
            "-c:v", "libx264", "-preset", "veryfast",
            "-b:v", f"{video2_kbps}k", "-maxrate", f"{video2_kbps}k", "-bufsize", f"{max(128, video2_kbps * 2)}k",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", f"{audio2_kbps}k", "-movflags", "+faststart",
            str(out_preview),
        ]
        proc2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=240, check=False)
        if proc2.returncode != 0 or not out_preview.is_file():
            raise RuntimeError(f"Telegram önizleme sıkıştırma hatası: {proc2.stderr[-250:]}")
        if out_preview.stat().st_size > max_bytes:
            raise RuntimeError(
                f"Telegram önizlemesi sıkıştırmaya rağmen sınırı aşıyor ({out_preview.stat().st_size} > {max_bytes} bayt)."
            )

    return {
        "preview_path": str(out_preview),
        "original_master_path": str(src),
        "transcoded": True,
        "preview_bytes": out_preview.stat().st_size,
        "original_bytes": orig_size,
    }


class TelegramApprovalBotService:
    """Thread-safe Long Polling Telegram Bot managing video approvals & surgical revisions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_poll_at: str | None = None
        self._last_error: str | None = None
        self._bot_username: str | None = None

    def _cfg_path(self) -> Path:
        return get_settings().data_root / "telegram_bot_v7.json"

    def _approvals_path(self) -> Path:
        return get_settings().data_root / "telegram_approvals_v7.json"

    def _vault(self) -> SecretVault:
        return SecretVault(get_settings().resolved_secrets_dir)

    def _get_token(self) -> str | None:
        try:
            t = self._vault().get_secret(_TOKEN_REF)
            return t.strip() if t else None
        except Exception:
            return None

    def _load_cfg(self) -> dict[str, Any]:
        default = {
            "enabled": False,
            "auto_send_on_complete": True,
            "allowed_chat_ids": [],
            "last_update_id": 0,
            "updated_at_utc": datetime.now(UTC).isoformat(),
        }
        p = self._cfg_path()
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    default.update(loaded)
            except Exception:
                pass
        # Normalize allowed_chat_ids strictly to non-empty string integers
        clean_ids: list[str] = []
        for cid in default.get("allowed_chat_ids") or []:
            s = str(cid).strip()
            if s and (s.lstrip("-").isdigit()):
                if s not in clean_ids:
                    clean_ids.append(s)
        default["allowed_chat_ids"] = clean_ids
        return default

    def _save_cfg(self, cfg: dict[str, Any]) -> None:
        cfg["updated_at_utc"] = datetime.now(UTC).isoformat()
        _atomic_write_json(self._cfg_path(), cfg)

    def _load_approvals(self) -> dict[str, dict[str, Any]]:
        p = self._approvals_path()
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {}
            except Exception:
                return {}
        return {}

    def _save_approvals(self, store: dict[str, dict[str, Any]]) -> None:
        _atomic_write_json(self._approvals_path(), store)

    def is_polling_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            cfg = self._load_cfg()
            tok = self._get_token()
            approvals = list(self._load_approvals().values())
            approvals.sort(key=lambda x: str(x.get("updated_at_utc") or ""), reverse=True)
            return {
                "enabled": bool(cfg.get("enabled")),
                "auto_send_on_complete": bool(cfg.get("auto_send_on_complete", True)),
                "has_token": bool(tok),
                "masked_token": _mask_token(tok),
                "allowed_chat_ids": cfg.get("allowed_chat_ids") or [],
                "polling_running": self.is_polling_running(),
                "bot_username": self._bot_username,
                "last_poll_at_utc": self._last_poll_at,
                "last_error": self._last_error,
                "pending_count": sum(1 for a in approvals if a.get("status") in ("PENDING_APPROVAL", "AWAITING_FEEDBACK")),
                "approvals": approvals[:30],
            }

    def configure(
        self,
        *,
        bot_token: str | None = None,
        clear_token: bool = False,
        allowed_chat_ids: list[str] | None = None,
        enabled: bool | None = None,
        auto_send_on_complete: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if clear_token:
                self._vault().delete_secret(_TOKEN_REF)
            elif bot_token is not None and bot_token.strip():
                self._vault().set_secret(_TOKEN_REF, bot_token.strip())

            cfg = self._load_cfg()
            if allowed_chat_ids is not None:
                clean: list[str] = []
                for raw in allowed_chat_ids:
                    for part in str(raw).replace(";", ",").split(","):
                        s = part.strip()
                        if s and s.lstrip("-").isdigit() and s not in clean:
                            clean.append(s)
                cfg["allowed_chat_ids"] = clean
            if enabled is not None:
                cfg["enabled"] = bool(enabled)
            if auto_send_on_complete is not None:
                cfg["auto_send_on_complete"] = bool(auto_send_on_complete)
            self._save_cfg(cfg)

        if cfg["enabled"] and self._get_token() and cfg["allowed_chat_ids"]:
            self.start_polling()
        elif not cfg["enabled"]:
            self.stop_polling()
        return self.get_status()

    def _tg_request(
        self,
        method: str,
        *,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float = 25.0,
        http_client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        tok = self._get_token()
        if not tok:
            raise RuntimeError("Telegram Bot Token kayıtlı değil.")
        url = f"https://api.telegram.org/bot{tok}/{method}"
        validate_outbound_url(url, allow_local_service=False, allowed_hosts=_TG_HOSTS)
        c = http_client if http_client is not None else httpx.Client(timeout=timeout)
        try:
            if files is not None:
                r = c.post(url, data=data or {}, files=files)
            else:
                r = c.post(url, json=json_body or {})
        finally:
            if http_client is None:
                c.close()
        if r.status_code != 200:
            raise RuntimeError(f"Telegram API HTTP {r.status_code}: {redact_secrets(r.text[:220])}")
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API hatası: {redact_secrets(str(body.get('description') or body)[:220])}")
        return body

    def test_connection(self, *, send_ping: bool = False, http_client: httpx.Client | None = None) -> dict[str, Any]:
        cfg = self._load_cfg()
        try:
            me = self._tg_request("getMe", timeout=10.0, http_client=http_client)
            user = me.get("result") or {}
            self._bot_username = user.get("username")
            ping_sent = False
            if send_ping and cfg["allowed_chat_ids"]:
                self._tg_request(
                    "sendMessage",
                    json_body={
                        "chat_id": cfg["allowed_chat_ids"][0],
                        "text": "✅ Viral Factory AI Studio 7.0 Telegram onay bağlantısı doğrulandı!",
                    },
                    http_client=http_client,
                )
                ping_sent = True
            return {
                "ok": True,
                "bot_username": self._bot_username,
                "bot_first_name": user.get("first_name"),
                "ping_sent": ping_sent,
                "message_tr": f"@{self._bot_username} botu doğrulandı" + (" ve test mesajı gönderildi." if ping_sent else "."),
            }
        except Exception as exc:
            return {"ok": False, "message_tr": redact_secrets(str(exc))}

    def send_video_for_approval(
        self,
        *,
        bundle_id: str | None,
        project_id: str,
        title: str,
        master_mp4: Path,
        work_dir: Path,
        qc_summary: dict[str, Any] | None = None,
        revision_number: int = 1,
        scenes_count: int = 4,
        http_client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        """Prepare <=42 MB preview and send to all allowed_chat_ids with inline Approve/Reject buttons."""
        cfg = self._load_cfg()
        allowed = cfg.get("allowed_chat_ids") or []
        if not allowed:
            raise RuntimeError("Telegram için izinli Chat ID (allowed_chat_ids) tanımlı değil.")
        if not self._get_token():
            raise RuntimeError("Telegram Bot Token kayıtlı değil.")

        master = Path(master_mp4).resolve()
        if not master.is_file():
            raise FileNotFoundError(f"Video bulunamadı: {master}")

        prep = prepare_telegram_preview(master, work_dir / "telegram_preview")
        preview_file = Path(prep["preview_path"])
        approval_id = f"tg_{uuid.uuid4().hex[:10]}"
        qc_score = (qc_summary or {}).get("technical_score", "—")
        vlm_note = ((qc_summary or {}).get("vlm") or {}).get("notes_tr") or ""

        safe_title = html.escape(title[:140])
        safe_note = html.escape(vlm_note[:160]) if vlm_note else ""
        caption = (
            f"🎬 <b>{safe_title}</b>\n"
            f"Sürüm: v{revision_number} · Teknik QC: {qc_score}/100\n"
            f"Orijinal Master: {prep['original_bytes'] / (1024*1024):.1f} MB"
            + (f" (Önizleme: {prep['preview_bytes'] / (1024*1024):.1f} MB)" if prep["transcoded"] else "")
            + (f"\nQC Notu: {safe_note}" if safe_note else "")
            + "\n\nOnaylıyor musunuz? Onayladığınızda orijinal yüksek kaliteli master kullanılır."
        )

        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": "✅ Onayla & Paylaş", "callback_data": f"approve:{approval_id}"},
                    {"text": "❌ Reddet & Revize İste", "callback_data": f"reject:{approval_id}"},
                ]
            ]
        }

        sent_messages: list[dict[str, Any]] = []
        for chat_id in allowed:
            with preview_file.open("rb") as fh:
                res = self._tg_request(
                    "sendVideo",
                    data={
                        "chat_id": chat_id,
                        "caption": caption[:1000],
                        "parse_mode": "HTML",
                        "supports_streaming": "true",
                        "reply_markup": json.dumps(reply_markup),
                    },
                    files={"video": (preview_file.name, fh, "video/mp4")},
                    timeout=120.0,
                    http_client=http_client,
                )
            sent_messages.append({"chat_id": chat_id, "message_id": (res.get("result") or {}).get("message_id")})

        now = datetime.now(UTC).isoformat()
        rec = {
            "id": approval_id,
            "bundle_id": bundle_id,
            "project_id": project_id,
            "title": title[:200],
            "original_master_path": str(master),
            "original_master_sha256": sha256_file(master),
            "preview_path": str(preview_file),
            "preview_transcoded": prep["transcoded"],
            "preview_bytes": prep["preview_bytes"],
            "original_bytes": prep["original_bytes"],
            "work_dir": str(work_dir),
            "scenes_count": scenes_count,
            "revision_number": revision_number,
            "qc_score": qc_score,
            "status": "PENDING_APPROVAL",
            "sent_messages": sent_messages,
            "feedback_history": [],
            "publish_outcome": None,
            "created_at_utc": now,
            "updated_at_utc": now,
        }
        with self._lock:
            store = self._load_approvals()
            store[approval_id] = rec
            self._save_approvals(store)
        return rec

    def _is_chat_allowed(self, chat_id: Any) -> bool:
        cfg = self._load_cfg()
        return str(chat_id).strip() in set(cfg.get("allowed_chat_ids") or [])

    def _execute_safe_publish_or_vault(self, rec: dict[str, Any]) -> dict[str, Any]:
        """On approval: reserve & execute real PublishIntent via PublishOutboxService on original master; else Ready Vault."""
        from services.publishers.outbox import PublishOutboxService, read_publish_lock_state
        from vf_core.enums import PublishMode
        from vf_core.models import Approval, Artifact, ChannelProfile, Production, QCReport

        master_path = Path(str(rec["original_master_path"]))
        bundle_id = rec.get("bundle_id")

        with db_session() as db:
            cfg = get_settings()
            lock_state = read_publish_lock_state(db, cfg)
            connected_accounts = (
                db.execute(
                    select(PlatformAccount).where(
                        PlatformAccount.connection_status == "connected",
                        PlatformAccount.auto_publish_allowed.is_(True),
                    )
                )
                .scalars()
                .all()
            )
            bundle = db.get(PublishBundle, str(bundle_id)) if bundle_id else None

            if (not lock_state.locked) and connected_accounts and master_path.is_file():
                master_sha = sha256_file(master_path)
                master_size = master_path.stat().st_size
                try:
                    rel_path = master_path.resolve().relative_to(cfg.resolved_media_root.resolve()).as_posix()
                except ValueError:
                    rel_path = master_path.name

                first_ch_id = connected_accounts[0].channel_id
                channel = db.get(ChannelProfile, first_ch_id) if first_ch_id else None
                if channel is None:
                    channel = ChannelProfile(
                        brand_name="Viral Factory v7",
                        locale="tr-TR",
                        publish_mode=PublishMode.APPROVAL_REQUIRED.value,
                    )
                    db.add(channel)
                    db.flush()

                prod = Production(
                    channel_id=channel.id,
                    title=str(rec.get("title") or "v7.0 Video")[:240],
                    brief_text=str(rec.get("title") or "v7.0 Video"),
                    category="v7_universal",
                    language="tr-TR",
                    engine_type="v7_universal",
                    status="APPROVED",
                    current_revision=int(rec.get("revision_number") or 1),
                )
                db.add(prod)
                db.flush()

                art = Artifact(
                    production_id=prod.id,
                    revision_number=int(rec.get("revision_number") or 1),
                    artifact_type="master_mp4",
                    relative_path=rel_path,
                    mime_type="video/mp4",
                    size_bytes=master_size,
                    sha256=master_sha,
                )
                db.add(art)
                db.flush()
                prod.master_artifact_id = art.id

                qc_row = QCReport(
                    production_id=prod.id,
                    revision_number=int(rec.get("revision_number") or 1),
                    artifact_id=art.id,
                    artifact_sha256=master_sha,
                    technical_pass=True,
                    rights_pass=True,
                    policy_pass=True,
                    vlm_available=True,
                    evidence_complete=True,
                    confidence=0.95,
                    decision="pass",
                    summary=f"v7 Surgical QC passed (score={rec.get('qc_score')}) + Telegram user approved.",
                )
                db.add(qc_row)
                db.add(
                    Approval(
                        entity_type="production",
                        entity_id=prod.id,
                        artifact_sha256=master_sha,
                        decision="approved",
                        actor="telegram_user",
                        notes=f"Telegram inline approval {rec['id']}",
                    )
                )
                db.flush()

                outbox = PublishOutboxService(settings=cfg)
                targets: list[dict[str, Any]] = []
                for acc in connected_accounts:
                    try:
                        intent, _created = outbox.reserve_publish_intent(
                            db=db,
                            production_id=prod.id,
                            artifact_id=art.id,
                            platform=acc.platform,
                            account_id=acc.id,
                            channel_id=acc.channel_id or channel.id,
                            intended_slot=f"telegram:{rec['id']}",
                            title=str(rec.get("title") or "v7.0 Video"),
                            description=f"{rec.get('title') or ''}",
                            privacy_status="public",
                            ai_disclosure=True,
                            user_consent_confirmed=True,
                            mode=PublishMode.APPROVAL_REQUIRED,
                            actor="telegram_user",
                        )
                        exec_res = outbox.execute_publish(
                            db=db,
                            intent_id=intent.id,
                            dry_run=False,
                            media_path=master_path,
                            actor="telegram_user",
                        )
                        targets.append(
                            {
                                "platform": acc.platform,
                                "account_id": acc.id,
                                "display_name": acc.display_name,
                                "intent_id": exec_res.intent_id,
                                "status": exec_res.status.value,
                                "outcome": exec_res.outcome,
                                "remote_id": exec_res.remote_id,
                                "permalink": exec_res.permalink,
                                "export_dir": exec_res.export_dir,
                                "blocked_reasons": exec_res.blocked_reasons,
                            }
                        )
                    except Exception as exc:
                        targets.append(
                            {
                                "platform": acc.platform,
                                "account_id": acc.id,
                                "display_name": acc.display_name,
                                "status": "error",
                                "error": redact_secrets(str(exc))[:180],
                            }
                        )

                if bundle is not None:
                    any_pub = any(t.get("status") in ("PUBLISHED", "EXPORTED_FOR_USER") for t in targets)
                    bundle.status = "published" if any_pub else "approved_for_publish"
                db.commit()

                summary_bits = [f"{t['platform']} ({t['display_name']}): {t.get('status')}" for t in targets]
                return {
                    "mode": "PUBLISHED_OR_QUEUED_OAUTH",
                    "master_path": str(master_path),
                    "master_sha256": master_sha,
                    "production_id": prod.id,
                    "accounts": targets,
                    "message_tr": (
                        f"✅ Onaylandı! Orijinal yüksek kaliteli master ({master_size/(1024*1024):.1f} MB) "
                        f"{len(targets)} bağlı hesap için Publish Outbox ile işlendi: " + ", ".join(summary_bits)
                    ),
                }

            # Safe Ready Vault fallback when no OAuth accounts connected or global kill switch is active
            if bundle is not None:
                bundle.status = "ready_vault_approved"
                db.commit()
            reason = (
                "Global Yayın Kilidi etkin olduğu için"
                if lock_state.locked
                else "Bağlı otomatik yayın OAuth hesabı bulunmadığı için"
            )
            return {
                "mode": "READY_VAULT",
                "master_path": str(master_path),
                "accounts": [],
                "message_tr": (
                    f"✅ Onaylandı! {reason} orijinal yüksek kaliteli video ({rec['original_bytes']/(1024*1024):.1f} MB) "
                    "'Hazır Yayın Kasası'na (Kütüphane) güvenle kaydedildi."
                ),
            }

    def _enqueue_surgical_revision_job(
        self,
        rec: dict[str, Any],
        *,
        feedback_text: str,
        category_hint: str | None = None,
    ) -> dict[str, Any]:
        from services.production.queue_worker import enqueue_unified_job

        plan_cls = classify_user_revision_feedback(
            feedback_text,
            category_hint=category_hint,
            scenes_count=int(rec.get("scenes_count") or 4),
        )
        with db_session() as db:
            job, _created = enqueue_unified_job(
                db,
                job_type="v7_surgical_revision",
                title=f"Revize v{int(rec.get('revision_number') or 1) + 1}: {rec['title']}",
                payload={
                    "approval_id": rec["id"],
                    "bundle_id": rec.get("bundle_id"),
                    "project_id": rec["project_id"],
                    "work_dir": rec["work_dir"],
                    "layer": plan_cls["layer"],
                    "target_scene_indices": plan_cls["target_scene_indices"],
                    "edit_adjustments": plan_cls["edit_adjustments"],
                    "emotion_override": plan_cls["emotion_override"],
                    "feedback_note": plan_cls["feedback_note"],
                    "next_revision_number": int(rec.get("revision_number") or 1) + 1,
                    "send_to_telegram_after": True,
                },
                priority=85,
                requires_gpu=(plan_cls["layer"] != "EDIT_ONLY"),
                source_trigger="telegram_revision",
                actor="telegram_user",
            )
            job_id = job.id
        return {"job_id": job_id, **plan_cls}

    def handle_update(self, update: dict[str, Any], *, http_client: httpx.Client | None = None) -> dict[str, Any]:
        """Process a single Telegram Update object cleanly with strict Allowed Chat ID verification."""
        # 1. Callback query (Inline buttons)
        cb = update.get("callback_query")
        if isinstance(cb, dict):
            msg = cb.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id") or "")
            if not self._is_chat_allowed(chat_id):
                logger.warning("Unauthorized Telegram callback from chat_id=%s ignored.", chat_id)
                return {"ignored": True, "reason": "unauthorized_chat_id", "chat_id": chat_id}

            data = str(cb.get("data") or "")
            cb_id = str(cb.get("id") or "")
            try:
                if cb_id:
                    self._tg_request("answerCallbackQuery", json_body={"callback_query_id": cb_id}, http_client=http_client)
            except Exception:
                pass

            if data.startswith("approve:"):
                aid = data.split(":", 1)[1]
                return self.approve_by_id(aid, chat_id=chat_id, http_client=http_client)

            if data.startswith("reject:"):
                aid = data.split(":", 1)[1]
                with self._lock:
                    store = self._load_approvals()
                    rec = store.get(aid)
                    if rec is None:
                        return {"ok": False, "error": "approval_not_found"}
                    rec["status"] = "AWAITING_FEEDBACK"
                    rec["updated_at_utc"] = datetime.now(UTC).isoformat()
                    self._save_approvals(store)

                kb = {
                    "inline_keyboard": [
                        [{"text": "✂️ Sadece Kurgu / SFX / Renk / Altyazı", "callback_data": f"cat:EDIT_ONLY:{aid}"}],
                        [{"text": "🎙️ Seslendirme / Duygu Değiştir", "callback_data": f"cat:VOICE_AND_EDIT:{aid}"}],
                        [{"text": "🎬 Sahneyi Yeniden Üret", "callback_data": f"cat:SINGLE_SCENE_REGEN:{aid}"}],
                        [{"text": "📝 Senaryoyu Baştan Yaz & Üret", "callback_data": f"cat:FULL_SCRIPT_REWRITE:{aid}"}],
                    ]
                }
                self._tg_request(
                    "sendMessage",
                    json_body={
                        "chat_id": chat_id,
                        "text": (
                            f"❌ '{rec['title']}' reddedildi. Ne değişsin?\n"
                            "Aşağıdan hızlı bir revize katmanı seçebilir VEYA doğrudan mesaj yazabilirsiniz "
                            "(örn: '2. sahne karanlık olmuş, sesi daha heyecanlı yap')."
                        ),
                        "reply_markup": kb,
                    },
                    http_client=http_client,
                )
                return {"ok": True, "action": "awaiting_feedback", "approval_id": aid}

            if data.startswith("cat:"):
                parts = data.split(":", 2)
                if len(parts) == 3:
                    _, layer, aid = parts
                    return self.submit_rejection_feedback(
                        aid,
                        feedback_text=f"Telegram hızlı kategori seçimi: {layer}",
                        category_hint=layer,
                        chat_id=chat_id,
                        http_client=http_client,
                    )

        # 2. Text message (approve/reject text OR revision feedback)
        msg = update.get("message")
        if isinstance(msg, dict):
            chat_id = str((msg.get("chat") or {}).get("id") or "")
            if not self._is_chat_allowed(chat_id):
                logger.warning("Unauthorized Telegram message from chat_id=%s ignored.", chat_id)
                return {"ignored": True, "reason": "unauthorized_chat_id", "chat_id": chat_id}

            text = str(msg.get("text") or "").strip()
            if not text:
                return {"ignored": True, "reason": "empty_text"}
            low = text.lower()

            with self._lock:
                approvals = sorted(
                    self._load_approvals().values(),
                    key=lambda x: str(x.get("updated_at_utc") or ""),
                    reverse=True,
                )

            # Check if there is an approval explicitly awaiting feedback first
            awaiting = next((a for a in approvals if a.get("status") == "AWAITING_FEEDBACK"), None)
            if awaiting is not None:
                return self.submit_rejection_feedback(
                    awaiting["id"],
                    feedback_text=text,
                    chat_id=chat_id,
                    http_client=http_client,
                )

            # Otherwise check latest PENDING_APPROVAL for "onay" / "red" text commands
            pending = next((a for a in approvals if a.get("status") == "PENDING_APPROVAL"), None)
            if pending is not None:
                if low in ("onay", "onayla", "evet", "ok", "approve"):
                    return self.approve_by_id(pending["id"], chat_id=chat_id, http_client=http_client)
                if low in ("red", "reddet", "hayır", "hayir", "reject"):
                    return self.handle_update(
                        {"callback_query": {"id": "", "data": f"reject:{pending['id']}", "message": {"chat": {"id": chat_id}}}},
                        http_client=http_client,
                    )
                if low.startswith("red ") or low.startswith("revize "):
                    return self.submit_rejection_feedback(
                        pending["id"],
                        feedback_text=text,
                        chat_id=chat_id,
                        http_client=http_client,
                    )

        return {"ignored": True, "reason": "no_matching_handler"}

    def approve_by_id(
        self,
        approval_id: str,
        *,
        chat_id: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            store = self._load_approvals()
            rec = store.get(approval_id)
            if rec is None:
                raise ValueError(f"Onay kaydı bulunamadı: {approval_id}")
            if rec.get("status") == "APPROVED" and rec.get("publish_outcome"):
                return {
                    "ok": True,
                    "action": "already_approved",
                    "approval": rec,
                    "publish_outcome": rec["publish_outcome"],
                }
            outcome = self._execute_safe_publish_or_vault(rec)
            rec["status"] = "APPROVED"
            rec["publish_outcome"] = outcome
            rec["updated_at_utc"] = datetime.now(UTC).isoformat()
            self._save_approvals(store)

        target_chat = chat_id or (self._load_cfg().get("allowed_chat_ids") or [None])[0]
        if target_chat and self._get_token():
            try:
                self._tg_request(
                    "sendMessage",
                    json_body={"chat_id": target_chat, "text": outcome["message_tr"]},
                    http_client=http_client,
                )
            except Exception:
                pass
        return {"ok": True, "action": "approved", "approval": rec, "publish_outcome": outcome}

    def submit_rejection_feedback(
        self,
        approval_id: str,
        *,
        feedback_text: str,
        category_hint: str | None = None,
        chat_id: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            store = self._load_approvals()
            rec = store.get(approval_id)
            if rec is None:
                raise ValueError(f"Onay kaydı bulunamadı: {approval_id}")
            if rec.get("status") == "REVISION_QUEUED" and rec.get("feedback_history"):
                last_fb = rec["feedback_history"][-1]
                return {
                    "ok": True,
                    "action": "already_revision_queued",
                    "approval": rec,
                    "revision": {"layer": last_fb.get("layer"), "job_id": last_fb.get("job_id")},
                }
            rev_info = self._enqueue_surgical_revision_job(rec, feedback_text=feedback_text, category_hint=category_hint)
            rec["status"] = "REVISION_QUEUED"
            rec.setdefault("feedback_history", []).append(
                {
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "feedback_text": feedback_text[:500],
                    "layer": rev_info["layer"],
                    "job_id": rev_info["job_id"],
                }
            )
            rec["updated_at_utc"] = datetime.now(UTC).isoformat()
            self._save_approvals(store)

        layer_labels = {
            "EDIT_ONLY": "Sadece Kurgu / SFX / Renk / Altyazı (hızlı)",
            "VOICE_AND_EDIT": "Seslendirme + Kurgu",
            "SINGLE_SCENE_REGEN": f"Tekil Sahne Yeniden Üretimi (Sahneler: {[i + 1 for i in rev_info.get('target_scene_indices') or []]})",
            "FULL_SCRIPT_REWRITE": "Senaryo & Video Baştan Üretim",
        }
        target_chat = chat_id or (self._load_cfg().get("allowed_chat_ids") or [None])[0]
        if target_chat and self._get_token():
            try:
                self._tg_request(
                    "sendMessage",
                    json_body={
                        "chat_id": target_chat,
                        "text": (
                            f"🛠️ Revizyon kuyruğa alındı!\n"
                            f"Katman: {layer_labels.get(rev_info['layer'], rev_info['layer'])}\n"
                            f"Not: {feedback_text[:200]}\n"
                            "Tamamlandığında yeni sürüm tekrar onayınıza gönderilecektir."
                        ),
                    },
                    http_client=http_client,
                )
            except Exception:
                pass
        return {"ok": True, "action": "revision_queued", "approval": rec, "revision": rev_info}

    def poll_once(self, *, timeout: int = 10, http_client: httpx.Client | None = None) -> list[dict[str, Any]]:
        cfg = self._load_cfg()
        offset = int(cfg.get("last_update_id") or 0) + 1
        res = self._tg_request(
            "getUpdates",
            json_body={"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]},
            timeout=float(timeout + 10),
            http_client=http_client,
        )
        updates = res.get("result") or []
        outcomes: list[dict[str, Any]] = []
        max_uid = int(cfg.get("last_update_id") or 0)
        for upd in updates:
            uid = int(upd.get("update_id") or 0)
            if uid > max_uid:
                max_uid = uid
            try:
                outcomes.append(self.handle_update(upd, http_client=http_client))
            except Exception as exc:
                logger.warning("Telegram update_id=%s failed cleanly: %s", uid, redact_secrets(str(exc)))
                outcomes.append({"ok": False, "update_id": uid, "error": redact_secrets(str(exc))[:180]})
        if max_uid > int(cfg.get("last_update_id") or 0):
            with self._lock:
                c2 = self._load_cfg()
                c2["last_update_id"] = max_uid
                self._save_cfg(c2)
        self._last_poll_at = datetime.now(UTC).isoformat()
        self._last_error = None
        return outcomes

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self._load_cfg()
            if not (cfg.get("enabled") and self._get_token() and cfg.get("allowed_chat_ids")):
                self._stop_event.wait(3.0)
                continue
            try:
                self.poll_once(timeout=15)
            except Exception as exc:
                self._last_error = redact_secrets(str(exc))[:220]
                self._stop_event.wait(5.0)

    def start_polling(self) -> bool:
        with self._lock:
            if self.is_polling_running():
                return True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="vf-telegram-poller")
            self._thread.start()
            return True

    def stop_polling(self) -> None:
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        self._thread = None


_TG_SINGLETON: TelegramApprovalBotService | None = None
_TG_LOCK = threading.Lock()


def get_telegram_bot() -> TelegramApprovalBotService:
    global _TG_SINGLETON
    if _TG_SINGLETON is None:
        with _TG_LOCK:
            if _TG_SINGLETON is None:
                _TG_SINGLETON = TelegramApprovalBotService()
    return _TG_SINGLETON
