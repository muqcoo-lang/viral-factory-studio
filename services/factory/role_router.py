"""Multi-AI Specialist Role Router for Viral Factory AI Studio 4.1.

Routes specialized production roles (`creative_script`, `director_json`,
`fact_check`, `fast_hooks`, `vlm_qc`, `comment_miner`) across locally
downloaded Lemonade Server models (`http://127.0.0.1:13305`) with:
- Strict local-only loopback enforcement (zero silent paid cloud fallback).
- Live model availability & Vision (VLM) detection via `GET /api/v1/models`.
- Dual persistence for user role overrides: `LocalSetting` (`factory.ai_role_routing`)
  and atomic JSON at `app_root/data/ai_role_routing.json`.
- Safe RTX 3060 Ti 8 GB VRAM handoff via `services.gpu_orchestrator.prepare_gpu_for_llm`.
- Safe `<think>...</think>` stripping & structured JSON extraction.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from PIL import Image

from services.gpu_orchestrator import prepare_gpu_for_llm, query_gpu_vram_mb
from vf_core.config import Settings, get_settings
from vf_core.security import redact_secrets

ROLE_SETTING_KEY = "factory.ai_role_routing"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_VISION_KEYWORDS = (
    "gemma-4",
    "gemma4",
    "qwen3.6",
    "qwen3_6",
    "-vl",
    "vl-",
    "vision",
    "vlm",
    "llava",
    "multimodal",
    "pixtral",
    "moondream",
    "minicpm-v",
)

ROLE_SPECS: dict[str, dict[str, Any]] = {
    "creative_script": {
        "label_tr": "Yaratıcı Senarist",
        "description_tr": "Türkçe hikâye akışı, dramatik ritim ve konuya özgü anlatı metni yazar.",
        "requires_vision": False,
        "preferred_models": ["Gemma-4-12B-it-GGUF"],
    },
    "director_json": {
        "label_tr": "Hibrit Yönetmen (JSON)",
        "description_tr": "5–6 sahnelik yapılandırılmış 2D/2.5D/3D yönetmen planı ve kamera JSON çıktısı üretir.",
        "requires_vision": False,
        "preferred_models": ["Gemma-4-12B-it-GGUF"],
    },
    "fact_check": {
        "label_tr": "Doğrulama Kalkanı (Fact-Check)",
        "description_tr": "Sayısal ve olgusal iddiaları kaynak özetine göre denetler, abartı ve riskleri işaretler.",
        "requires_vision": False,
        "preferred_models": ["Gemma-4-12B-it-GGUF"],
    },
    "fast_hooks": {
        "label_tr": "Hızlı Kanca & Başlık Uzmanı",
        "description_tr": "İlk 3 saniye merak kancaları, başlık A/B varyantları ve kapak metinleri üretir.",
        "requires_vision": False,
        "preferred_models": ["Gemma-4-12B-it-GGUF"],
    },
    "vlm_qc": {
        "label_tr": "Görsel Kalite Denetçisi (VLM QC)",
        "description_tr": "Render edilmiş video karelerini ve kapak görsellerini multimodal görüş ile inceler.",
        "requires_vision": True,
        "preferred_models": ["Gemma-4-12B-it-GGUF"],
    },
    "comment_miner": {
        "label_tr": "Yorum & Trend Madencisi",
        "description_tr": "İzleyici yorumlarından yeni bölüm fikirleri, soru kalıpları ve viral açılar çıkarır.",
        "requires_vision": False,
        "preferred_models": ["Gemma-4-12B-it-GGUF"],
    },
}

DEFAULT_ROLE_PREFERENCES: dict[str, list[str]] = {
    role: list(spec["preferred_models"]) for role, spec in ROLE_SPECS.items()
}

_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think>", flags=re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*$", flags=re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", flags=re.IGNORECASE)


def _assert_loopback_url(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in _LOOPBACK_HOSTS:
        raise PermissionError(
            f"Yerel güvenlik politikası ihlali: yalnızca 127.0.0.1/localhost Lemonade adresine izin verilir ({url!r})."
        )
    return url.rstrip("/")


def _lemonade_root_url(settings: Settings | None = None, base_url: str | None = None) -> str:
    cfg = settings or get_settings()
    raw = (base_url or cfg.lemonade_base_url or "http://127.0.0.1:13305/v1").strip().rstrip("/")
    for suffix in ("/api/v1", "/v1"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    return _assert_loopback_url(raw or "http://127.0.0.1:13305")


def _routing_json_path(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    return cfg.data_root / "ai_role_routing.json"


def _infer_vision_support(model_id: str, labels: list[str], raw: dict[str, Any]) -> bool:
    if raw.get("supports_vision") is True:
        return True
    label_set = {str(x).strip().lower() for x in labels}
    if label_set & {"vision", "vlm", "multimodal", "image"}:
        return True
    mid = (model_id or "").lower()
    if "coder" in mid and "vl" not in mid and "vision" not in mid:
        return False
    return any(kw in mid for kw in _VISION_KEYWORDS)


def strip_think_blocks(text: str) -> str:
    """Safely strip `<think>...</think>` reasoning blocks from model outputs."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
    return cleaned.strip()


def extract_json_payload(text: str) -> Any | None:
    """Extract and parse the first valid JSON object or array from LLM text."""
    cleaned = strip_think_blocks(text)
    if not cleaned:
        return None

    candidates: list[str] = [cleaned]
    for match in _CODE_FENCE_RE.finditer(cleaned):
        inner = match.group(1).strip()
        if inner:
            candidates.insert(0, inner)

    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            pass

    # Balanced brace/bracket extraction fallback
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        if start == -1:
            continue
        depth = 0
        in_str = False
        esc = False
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
                    if depth == 0:
                        snippet = cleaned[start : idx + 1]
                        try:
                            return json.loads(snippet)
                        except json.JSONDecodeError:
                            break
    return None


def _load_persisted_overrides(*, db: Any | None = None, settings: Settings | None = None) -> tuple[dict[str, str], str]:
    """Load persisted role-to-model overrides from DB `LocalSetting` or JSON file."""
    overrides: dict[str, str] = {}
    source = "default"

    # 1. Try LocalSetting in DB if session passed or DB is reachable
    try:
        from vf_core.models import LocalSetting

        if db is not None:
            row = db.get(LocalSetting, ROLE_SETTING_KEY)
            if row is not None and isinstance(row.value_json, dict):
                raw_map = row.value_json.get("overrides", row.value_json)
                if isinstance(raw_map, dict):
                    overrides = {
                        str(k): str(v).strip()
                        for k, v in raw_map.items()
                        if str(k) in ROLE_SPECS and str(v or "").strip()
                    }
                    source = "db_local_setting"
    except Exception:
        pass

    # 2. Load JSON fallback / mirror under app_root/data/ai_role_routing.json
    json_path = _routing_json_path(settings)
    if not overrides and json_path.is_file():
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            raw_map = payload.get("overrides", payload) if isinstance(payload, dict) else {}
            if isinstance(raw_map, dict):
                overrides = {
                    str(k): str(v).strip()
                    for k, v in raw_map.items()
                    if str(k) in ROLE_SPECS and str(v or "").strip()
                }
                source = "json_file"
        except (OSError, ValueError):
            pass

    return overrides, source


def _save_persisted_overrides(
    overrides: dict[str, str],
    *,
    db: Any | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Atomically persist role overrides to JSON and optionally sync `LocalSetting`."""
    clean = {
        str(k): str(v).strip()
        for k, v in overrides.items()
        if str(k) in ROLE_SPECS and str(v or "").strip() and str(v).strip().lower() != "auto"
    }
    now_iso = datetime.now(UTC).isoformat()
    payload = {
        "schema_version": 1,
        "setting_key": ROLE_SETTING_KEY,
        "updated_at": now_iso,
        "overrides": clean,
    }

    json_path = _routing_json_path(settings)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = json_path.with_name(json_path.name + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, json_path)

    db_synced = False
    try:
        from vf_core.models import LocalSetting

        def _upsert(sess: Any) -> None:
            row = sess.get(LocalSetting, ROLE_SETTING_KEY)
            if row is None:
                row = LocalSetting(
                    key=ROLE_SETTING_KEY,
                    value_json=payload,
                    description="Multi-AI specialist role-to-model routing overrides",
                )
                sess.add(row)
            else:
                row.value_json = payload

        if db is not None:
            _upsert(db)
            db.flush()
            db_synced = True
        else:
            # Opportunistic DB sync only if DB is already live (short fail-safe)
            from vf_core.db import db_session

            with db_session() as sess:
                _upsert(sess)
            db_synced = True
    except Exception:
        db_synced = False

    return {"json_path": str(json_path), "db_synced": db_synced, "overrides": clean}


def fetch_downloaded_lemonade_models(
    *,
    base_url: str | None = None,
    timeout_sec: float = 6.0,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Live query `GET http://127.0.0.1:13305/api/v1/models` for actually downloaded local models."""
    root = _lemonade_root_url(settings=settings, base_url=base_url)
    cfg = settings or get_settings()
    headers = {"Accept": "application/json"}
    if cfg.lemonade_api_key:
        headers["Authorization"] = f"Bearer {cfg.lemonade_api_key}"

    endpoints = [f"{root}/api/v1/models", f"{root}/v1/models"]
    last_error: str | None = None
    for url in endpoints:
        try:
            with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
                resp = client.get(url, headers=headers)
            if resp.status_code != 200:
                last_error = f"HTTP {resp.status_code} ({url})"
                continue
            data = resp.json()
            raw_items = data.get("data", []) if isinstance(data, dict) else []
            models: list[dict[str, Any]] = []
            for item in raw_items:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                mid = str(item["id"])
                downloaded = bool(item.get("downloaded", True))
                if not downloaded:
                    continue
                labels_raw = item.get("labels") or []
                labels = [str(x) for x in labels_raw] if isinstance(labels_raw, list) else []
                size_val = item.get("size") or item.get("size_gb")
                models.append(
                    {
                        "id": mid,
                        "downloaded": True,
                        "loaded": bool(item.get("loaded", False)),
                        "size_gb": float(size_val) if isinstance(size_val, (int, float)) else None,
                        "recipe": str(item.get("recipe") or "llamacpp"),
                        "checkpoint": str(item["checkpoint"]) if item.get("checkpoint") else None,
                        "labels": labels,
                        "supports_vision": _infer_vision_support(mid, labels, item),
                    }
                )
            return {
                "online": True,
                "endpoint": url,
                "root_url": root,
                "models": models,
                "error": None,
            }
        except (httpx.HTTPError, ValueError, OSError) as exc:
            last_error = redact_secrets(str(exc))

    return {
        "online": False,
        "endpoint": endpoints[0],
        "root_url": root,
        "models": [],
        "error": last_error or "Lemonade sunucusuna erişilemedi.",
    }


def _resolve_single_role(
    role: str,
    downloaded_models: list[dict[str, Any]],
    overrides: dict[str, str],
) -> dict[str, Any]:
    spec = ROLE_SPECS[role]
    requires_vision = bool(spec["requires_vision"])
    preferred_order: list[str] = list(spec["preferred_models"])
    preferred_specialist = preferred_order[0]
    user_override = overrides.get(role) or None

    by_id = {m["id"]: m for m in downloaded_models}
    by_lower = {m["id"].lower(): m for m in downloaded_models}

    def _lookup(mid: str | None) -> dict[str, Any] | None:
        if not mid:
            return None
        return by_id.get(mid) or by_lower.get(mid.lower())

    resolved_info: dict[str, Any] | None = None
    resolution_source = "unavailable"
    fallback_reason: str | None = None

    # 1. User-pinned override first (only if downloaded and vision-compatible when required)
    if user_override:
        cand = _lookup(user_override)
        if cand is not None:
            if not requires_vision or cand["supports_vision"]:
                resolved_info = cand
                resolution_source = "user_override"
            else:
                fallback_reason = (
                    f"Seçilen model ({user_override}) görsel (VLM) desteklemiyor; otomatik sıraya geçildi."
                )
        else:
            fallback_reason = f"Seçilen model ({user_override}) yerel Lemonade'de indirili değil."

    # 2. Specialist priority order
    if resolved_info is None:
        for idx, pref_id in enumerate(preferred_order):
            cand = _lookup(pref_id)
            if cand is None:
                continue
            if requires_vision and not cand["supports_vision"]:
                continue
            resolved_info = cand
            resolution_source = "preferred_specialist" if idx == 0 else "priority_fallback"
            if idx > 0 and fallback_reason is None:
                fallback_reason = (
                    f"Birincil uzman ({preferred_specialist}) indirili değil; "
                    f"mevcut en uygun model ({cand['id']}) seçildi."
                )
            break

    # 3. Any compatible downloaded model as graceful fallback
    # Filter downloaded models in text/VLM roles so image/whisper/upscale models aren't treated as chat fallback
    chat_downloaded = [
        m for m in downloaded_models
        if "sd-cpp" not in str(m.get("recipe") or "").lower()
        and "whisper" not in str(m.get("recipe") or "").lower()
        and "image" not in [str(x).lower() for x in (m.get("labels") or [])]
        and "transcription" not in [str(x).lower() for x in (m.get("labels") or [])]
    ]
    if resolved_info is None:
        for cand in chat_downloaded:
            if requires_vision and not cand["supports_vision"]:
                continue
            resolved_info = cand
            resolution_source = "any_downloaded_fallback"
            if fallback_reason is None:
                fallback_reason = f"Önerilen uzmanlar indirili değil; yerel {cand['id']} kullanılıyor."
            break

    if resolved_info is None:
        status = "vlm_missing" if requires_vision else "no_model_downloaded"
        if fallback_reason is None:
            fallback_reason = (
                "Görsel (VLM) destekli indirilmiş model yok (önerilen: Gemma-4-12B-it-GGUF)."
                if requires_vision
                else "Lemonade sunucusunda indirili model bulunamadı."
            )
    else:
        status = "optimal" if resolved_info["id"].lower() == preferred_specialist.lower() else "fallback_active"

    return {
        "role": role,
        "label_tr": spec["label_tr"],
        "description_tr": spec["description_tr"],
        "requires_vision": requires_vision,
        "preferred_specialist": preferred_specialist,
        "preferred_order": preferred_order,
        "user_override": user_override,
        "resolved_model": resolved_info["id"] if resolved_info else None,
        "available": resolved_info is not None,
        "supports_vision": bool(resolved_info["supports_vision"]) if resolved_info else False,
        "resolution_source": resolution_source,
        "status": status,
        "fallback_reason": fallback_reason,
    }


def get_role_routing_status(
    *,
    db: Any | None = None,
    base_url: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Return full live routing status across all 6 AI specialist roles and downloaded local models."""
    live = fetch_downloaded_lemonade_models(base_url=base_url, settings=settings)
    downloaded_models: list[dict[str, Any]] = live["models"]
    overrides, persistence_source = _load_persisted_overrides(db=db, settings=settings)

    roles_status: dict[str, dict[str, Any]] = {}
    for role in ROLE_SPECS:
        roles_status[role] = _resolve_single_role(role, downloaded_models, overrides)

    vlm_models = [m["id"] for m in downloaded_models if m.get("supports_vision")]
    return {
        "ok": True,
        "lemonade_online": bool(live["online"]),
        "endpoint": live["endpoint"],
        "lemonade_error": live["error"],
        "downloaded_models": downloaded_models,
        "downloaded_model_ids": [m["id"] for m in downloaded_models],
        "downloaded_count": len(downloaded_models),
        "vlm_available": len(vlm_models) > 0,
        "vlm_models": vlm_models,
        "overrides": overrides,
        "persistence": {
            "source": persistence_source,
            "setting_key": ROLE_SETTING_KEY,
            "json_path": str(_routing_json_path(settings)),
        },
        "gpu": query_gpu_vram_mb(),
        "roles": roles_status,
    }


def update_role_routing(
    overrides: dict[str, str],
    *,
    db: Any | None = None,
    base_url: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Persist user's preferred model overrides per role and return refreshed routing status."""
    if not isinstance(overrides, dict):
        raise ValueError("overrides bir sözlük (dict[str, str]) olmalıdır.")
    invalid_roles = [k for k in overrides if str(k) not in ROLE_SPECS]
    if invalid_roles:
        raise ValueError(
            f"Geçersiz AI rol anahtarı: {', '.join(invalid_roles)}. Geçerli roller: {', '.join(ROLE_SPECS)}"
        )

    existing, _ = _load_persisted_overrides(db=db, settings=settings)
    merged = dict(existing)
    for role_key, model_id in overrides.items():
        val = str(model_id or "").strip()
        if not val or val.lower() == "auto":
            merged.pop(str(role_key), None)
        else:
            merged[str(role_key)] = val

    saved = _save_persisted_overrides(merged, db=db, settings=settings)
    status = get_role_routing_status(db=db, base_url=base_url, settings=settings)
    status["saved"] = saved
    return status


def call_role_llm(
    role: str,
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 900,
    temperature: float = 0.7,
    json_mode: bool = False,
    timeout_sec: float = 95.0,
    model_override: str | None = None,
    base_url: str | None = None,
    db: Any | None = None,
    prepare_gpu: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute a local Lemonade OpenAI-compatible chat completion routed by specialist role."""
    if role not in ROLE_SPECS:
        return {
            "ok": False,
            "model_used": None,
            "role": role,
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": f"Bilinmeyen AI rolü: {role!r}",
        }

    cfg = settings or get_settings()
    root = _lemonade_root_url(settings=cfg, base_url=base_url)
    live = fetch_downloaded_lemonade_models(base_url=root, settings=cfg)
    if not live["online"]:
        try:
            from services.model_router.lemonade_client import ensure_lemonade_server_running

            if ensure_lemonade_server_running(settings=cfg):
                live = fetch_downloaded_lemonade_models(base_url=root, settings=cfg)
        except Exception:
            pass
    if not live["online"]:
        return {
            "ok": False,
            "model_used": None,
            "role": role,
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": f"Yerel Lemonade sunucusu çevrimdışı: {live['error']}",
        }

    overrides, _ = _load_persisted_overrides(db=db, settings=cfg)
    resolved = _resolve_single_role(role, live["models"], overrides)
    target_model = (model_override or "").strip() or resolved["resolved_model"]
    if not target_model:
        return {
            "ok": False,
            "model_used": None,
            "role": role,
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": resolved["fallback_reason"] or "Uygun indirili yerel model bulunamadı.",
        }

    if prepare_gpu:
        try:
            prepare_gpu_for_llm()
        except Exception:
            pass

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg.lemonade_api_key:
        headers["Authorization"] = f"Bearer {cfg.lemonade_api_key}"

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    body: dict[str, Any] = {
        "model": target_model,
        "messages": messages,
        "max_tokens": int(max_tokens),
        "temperature": float(temperature),
        "stream": False,
        "enable_thinking": False,
        "reasoning_effort": "none",
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}

    url = f"{root}/v1/chat/completions"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
            # Ensure target model is cleanly loaded with bounded 8192 context on 8 GB VRAM
            try:
                h_resp = client.get(f"{root}/api/v1/health", headers=headers, timeout=6.0)
                if h_resp.status_code == 200:
                    h_data = h_resp.json()
                    loaded = h_data.get("all_models_loaded") or []
                    loaded_names = {
                        (x.get("model_name") if isinstance(x, dict) else str(x)).lower()
                        for x in loaded
                    }
                    if target_model.lower() not in loaded_names:
                        if loaded_names:
                            client.post(f"{root}/api/v1/unload", json={}, headers=headers, timeout=20.0)
                        client.post(
                            f"{root}/api/v1/load",
                            json={"model_name": target_model, "ctx_size": int(getattr(cfg, "lemonade_ctx_size", 8192))},
                            headers=headers,
                            timeout=120.0,
                        )
            except Exception:
                pass

            resp = client.post(url, json=body, headers=headers)
            # Some llamacpp recipes reject json_object or chat_template_kwargs; retry gracefully
            if resp.status_code == 400:
                body.pop("response_format", None)
                body.pop("enable_thinking", None)
                body.pop("reasoning_effort", None)
                body.pop("chat_template_kwargs", None)
                resp = client.post(url, json=body, headers=headers)
    except (httpx.HTTPError, OSError) as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "model_used": target_model,
            "role": role,
            "content": "",
            "parsed_json": None,
            "latency_ms": latency_ms,
            "error": f"Lemonade bağlantı hatası: {redact_secrets(str(exc))}",
        }

    latency_ms = int((time.perf_counter() - t0) * 1000)
    if resp.status_code != 200:
        return {
            "ok": False,
            "model_used": target_model,
            "role": role,
            "content": "",
            "parsed_json": None,
            "latency_ms": latency_ms,
            "error": f"Lemonade HTTP {resp.status_code}: {redact_secrets(resp.text[:320])}",
        }

    try:
        data = resp.json()
        choices = data.get("choices") or []
        msg = choices[0].get("message") or {} if choices else {}
        raw_content = msg.get("content")
        if isinstance(raw_content, list):
            raw_text = "".join(str(p.get("text", "")) for p in raw_content if isinstance(p, dict))
        else:
            raw_text = str(raw_content or "")
        if not raw_text.strip() and msg.get("reasoning_content"):
            raw_text = str(msg.get("reasoning_content") or "")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return {
            "ok": False,
            "model_used": target_model,
            "role": role,
            "content": "",
            "parsed_json": None,
            "latency_ms": latency_ms,
            "error": f"Lemonade yanıtı çözümlenemedi: {exc}",
        }

    clean_content = strip_think_blocks(raw_text)
    parsed_json = extract_json_payload(clean_content) if json_mode else extract_json_payload(clean_content)
    model_used = str(data.get("model") or target_model)

    return {
        "ok": True,
        "model_used": model_used,
        "role": role,
        "content": clean_content,
        "parsed_json": parsed_json,
        "latency_ms": latency_ms,
        "error": None,
    }


def _encode_image_data_uri(image_path: Path, *, max_side: int = 1024) -> tuple[str, dict[str, int]]:
    """Load an image safely, downscale if huge (8 GB VRAM safety), and encode as base64 data URI."""
    with Image.open(image_path) as img:
        orig_w, orig_h = img.size
        rgb = img.convert("RGB")
        if max(orig_w, orig_h) > max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=88, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", {
            "orig_width": orig_w,
            "orig_height": orig_h,
            "sent_width": rgb.width,
            "sent_height": rgb.height,
        }


def inspect_image_with_vlm(
    image_path: Path | str,
    prompt: str,
    *,
    max_tokens: int = 512,
    temperature: float = 0.2,
    timeout_sec: float = 75.0,
    base_url: str | None = None,
    db: Any | None = None,
    prepare_gpu: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Inspect a rendered video frame or thumbnail using a locally downloaded Vision model (`vlm_qc`).

    Fails honestly with `vlm_available: False` when only text-only models are installed.
    """
    img_p = Path(image_path)
    if not img_p.is_file():
        return {
            "ok": False,
            "vlm_available": False,
            "model_used": None,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": f"İncelenecek görsel bulunamadı: {img_p}",
        }

    cfg = settings or get_settings()
    root = _lemonade_root_url(settings=cfg, base_url=base_url)
    live = fetch_downloaded_lemonade_models(base_url=root, settings=cfg)
    if not live["online"]:
        try:
            from services.model_router.lemonade_client import ensure_lemonade_server_running

            if ensure_lemonade_server_running(settings=cfg):
                live = fetch_downloaded_lemonade_models(base_url=root, settings=cfg)
        except Exception:
            pass
    if not live["online"]:
        return {
            "ok": False,
            "vlm_available": False,
            "model_used": None,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": f"Yerel Lemonade sunucusu çevrimdışı: {live['error']}",
        }

    overrides, _ = _load_persisted_overrides(db=db, settings=cfg)
    vlm_role = _resolve_single_role("vlm_qc", live["models"], overrides)
    if not vlm_role["available"] or not vlm_role["supports_vision"] or not vlm_role["resolved_model"]:
        return {
            "ok": False,
            "vlm_available": False,
            "model_used": None,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": (
                "Yerel Lemonade sunucusunda görsel (VLM) destekli indirili model yok. "
                "Görsel kare denetimi için Gemma-4-12B-it-GGUF veya Gemma-4-26B-A4B-it-GGUF indirin."
            ),
        }

    target_model = str(vlm_role["resolved_model"])
    try:
        data_uri, img_meta = _encode_image_data_uri(img_p)
    except Exception as exc:
        return {
            "ok": False,
            "vlm_available": True,
            "model_used": target_model,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": 0,
            "error": f"Görsel okunamadı/kodlanamadı: {exc}",
        }

    if prepare_gpu:
        try:
            prepare_gpu_for_llm()
        except Exception:
            pass

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg.lemonade_api_key:
        headers["Authorization"] = f"Bearer {cfg.lemonade_api_key}"

    body = {
        "model": target_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Sen Viral Factory AI Studio görsel kalite denetçisisin. "
                    "Kare kompozisyonu, okunabilirlik, Türkçe güvenli alanlar ve görsel hataları net biçimde değerlendir."
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            },
        ],
        "max_tokens": int(max_tokens),
        "temperature": float(temperature),
        "stream": False,
        "enable_thinking": False,
        "reasoning_effort": "none",
        "chat_template_kwargs": {"enable_thinking": False},
    }

    url = f"{root}/v1/chat/completions"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
            try:
                h_resp = client.get(f"{root}/api/v1/health", headers=headers, timeout=5.0)
                if h_resp.status_code == 200:
                    loaded = h_resp.json().get("all_models_loaded") or []
                    loaded_names = {
                        (x.get("model_name") if isinstance(x, dict) else str(x)).lower()
                        for x in loaded
                    }
                    if target_model.lower() not in loaded_names:
                        if loaded_names:
                            client.post(f"{root}/api/v1/unload", json={}, headers=headers, timeout=20.0)
                        client.post(
                            f"{root}/api/v1/load",
                            json={"model_name": target_model, "ctx_size": int(getattr(cfg, "lemonade_ctx_size", 8192))},
                            headers=headers,
                            timeout=120.0,
                        )
            except Exception:
                pass
            resp = client.post(url, json=body, headers=headers)
            if resp.status_code == 400:
                body.pop("enable_thinking", None)
                body.pop("reasoning_effort", None)
                body.pop("chat_template_kwargs", None)
                resp = client.post(url, json=body, headers=headers)
    except (httpx.HTTPError, OSError) as exc:
        return {
            "ok": False,
            "vlm_available": True,
            "model_used": target_model,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "error": f"VLM bağlantı hatası: {redact_secrets(str(exc))}",
        }

    latency_ms = int((time.perf_counter() - t0) * 1000)
    if resp.status_code != 200:
        return {
            "ok": False,
            "vlm_available": True,
            "model_used": target_model,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": latency_ms,
            "error": f"VLM HTTP {resp.status_code}: {redact_secrets(resp.text[:320])}",
        }

    try:
        data = resp.json()
        raw_content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        if isinstance(raw_content, list):
            raw_text = "".join(str(p.get("text", "")) for p in raw_content if isinstance(p, dict))
        else:
            raw_text = str(raw_content or "")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return {
            "ok": False,
            "vlm_available": True,
            "model_used": target_model,
            "role": "vlm_qc",
            "content": "",
            "parsed_json": None,
            "latency_ms": latency_ms,
            "error": f"VLM yanıtı çözümlenemedi: {exc}",
        }

    clean = strip_think_blocks(raw_text)
    return {
        "ok": True,
        "vlm_available": True,
        "model_used": str(data.get("model") or target_model),
        "role": "vlm_qc",
        "content": clean,
        "parsed_json": extract_json_payload(clean),
        "image_meta": img_meta,
        "latency_ms": latency_ms,
        "error": None,
    }


__all__ = [
    "DEFAULT_ROLE_PREFERENCES",
    "ROLE_SETTING_KEY",
    "ROLE_SPECS",
    "call_role_llm",
    "extract_json_payload",
    "fetch_downloaded_lemonade_models",
    "get_role_routing_status",
    "inspect_image_with_vlm",
    "strip_think_blocks",
    "update_role_routing",
]


def resolve_model_for_role(role: str, *, settings: Settings | None = None, db: Any | None = None) -> dict[str, Any]:
    """Resolve one local role for trend generation without starting a model."""
    if role not in ROLE_SPECS:
        raise ValueError("Unknown routing role")
    live = fetch_downloaded_lemonade_models(settings=settings)
    overrides, _ = _load_persisted_overrides(db=db, settings=settings)
    result = _resolve_single_role(role, live["models"] if live["online"] else [], overrides)
    return {**result, "model_id": result["resolved_model"]}
