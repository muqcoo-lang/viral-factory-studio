"""3-Slot Universal Local/Cloud Multi-Provider AI Router + DPAPI Vault + Cost Guard (v7.0).

Slots:
1. director (Yönetmen / Beyin / Senaryo / Araştırma / VLM QC):
   - Local: ollama (keep_alive=0), lemonade
   - Cloud BYOK: openai, gemini, claude, openrouter
2. video (Video Üretim Motoru — Slaytsız Gerçek Video):
   - Local: wan22_local (+ optional Blender 4.5 LTS toggle for editable 3D)
   - Cloud BYOK: higgsfield (https://api.higgsfield.ai), kling (https://api.klingai.com), fal_ai (https://queue.fal.run)
3. voice (Seslendirme & Katalog Motoru):
   - Local: voxcpm2_local
   - Cloud BYOK: elevenlabs, openai_tts

Security & Cost Guard invariants:
- ALL cloud API keys are stored encrypted via Windows DPAPI SecretVault (`vf_core.security.SecretVault`).
- Plaintext keys are NEVER returned by APIs or written to JSON/logs.
- STRICT NO-SILENT-CLOUD-FALLBACK: if a local provider fails, the router NEVER silently switches to a paid cloud provider.
- Cloud auto-revision cap (`max_cloud_auto_revisions`, default 1) and session/job USD budget caps enforced pre-flight.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from services.ai_providers.hardware_advisor import (
    CONSUMER_WEB_VS_API_NOTICE_TR,
    scan_installed_local_models,
)
from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from vf_core.config import get_settings
from vf_core.security import SecretVault, SecurityError, redact_secrets, validate_outbound_url

_CONFIG_LOCK = threading.RLock()
_SCAN_CACHE: dict[str, Any] = {"ts": 0.0, "dirs": (), "data": None}
_SCAN_TTL_SEC = 5.0


class ProviderConfigError(RuntimeError):
    """Raised when a configured AI provider is missing keys or misconfigured."""


class CostGuardError(PermissionError):
    """Raised when a paid cloud call violates Cost Guard policy or budget cap."""


class SilentCloudFallbackBlockedError(CostGuardError):
    """Raised when local provider fails and silent paid cloud fallback is strictly blocked."""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    slot: str  # director | video | voice
    name: str
    mode: str  # local | cloud
    default_model: str
    models: tuple[str, ...]
    supports_vision: bool
    endpoint: str
    allowed_hosts: tuple[str, ...]
    estimated_cost_per_call_usd: float
    requires_api_key: bool
    supports_secret_key: bool = False
    docs_url: str = ""
    description_tr: str = ""


PROVIDER_REGISTRY: dict[str, ProviderSpec] = {
    # ── SLOT 1: DIRECTOR / BRAIN ──
    "ollama": ProviderSpec(
        id="ollama",
        slot="director",
        name="Ollama (Yerel LLM · Qwen 3)",
        mode="local",
        default_model="qwen3:8b",
        models=("qwen3:8b", "qwen3:14b", "qwen3:30b-a3b", "qwen3:32b", "qwen2.5vl:7b"),
        supports_vision=True,
        endpoint="http://127.0.0.1:11434",
        allowed_hosts=("127.0.0.1", "localhost"),
        estimated_cost_per_call_usd=0.0,
        requires_api_key=False,
        docs_url="https://ollama.com/download",
        description_tr="Ücretsiz yerel LLM motoru; keep_alive=0 ile işlem bittiği an VRAM boşaltılır.",
    ),
    "lemonade": ProviderSpec(
        id="lemonade",
        slot="director",
        name="Lemonade Server (Yerel LLM/VLM)",
        mode="local",
        default_model="Gemma-4-12B-it-GGUF",
        models=("Gemma-4-12B-it-GGUF",),
        supports_vision=True,
        endpoint="http://127.0.0.1:13305/v1",
        allowed_hosts=("127.0.0.1", "localhost"),
        estimated_cost_per_call_usd=0.0,
        requires_api_key=False,
        docs_url="https://github.com/lemonade-sdk/lemonade/releases",
        description_tr="Mevcut yerel Lemonade sunucunuz (127.0.0.1:13305); kurulu tüm modeller otomatik taranır ve sıralanır.",
    ),
    "openai": ProviderSpec(
        id="openai",
        slot="director",
        name="OpenAI (ChatGPT API · BYOK)",
        mode="cloud",
        default_model="gpt-4o-mini",
        models=("gpt-4o-mini", "gpt-4.1-mini", "gpt-4.1", "gpt-4o"),
        supports_vision=True,
        endpoint="https://api.openai.com/v1/chat/completions",
        allowed_hosts=("api.openai.com",),
        estimated_cost_per_call_usd=0.02,
        requires_api_key=True,
        docs_url="https://platform.openai.com/api-keys",
        description_tr="OpenAI API (ChatGPT Plus aboneliğinden ayrıdır; API anahtarı DPAPI ile şifrelenir).",
    ),
    "gemini": ProviderSpec(
        id="gemini",
        slot="director",
        name="Google Gemini API (BYOK)",
        mode="cloud",
        default_model="gemini-2.5-flash",
        models=("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"),
        supports_vision=True,
        endpoint="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        allowed_hosts=("generativelanguage.googleapis.com",),
        estimated_cost_per_call_usd=0.01,
        requires_api_key=True,
        docs_url="https://aistudio.google.com/apikey",
        description_tr="Google AI Studio Gemini API (hızlı Türkçe senaryo + görsel QC destekli).",
    ),
    "claude": ProviderSpec(
        id="claude",
        slot="director",
        name="Anthropic Claude API (BYOK)",
        mode="cloud",
        default_model="claude-sonnet-4-20250514",
        models=("claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"),
        supports_vision=True,
        endpoint="https://api.anthropic.com/v1/messages",
        allowed_hosts=("api.anthropic.com",),
        estimated_cost_per_call_usd=0.03,
        requires_api_key=True,
        docs_url="https://console.anthropic.com/settings/keys",
        description_tr="Anthropic Claude API (yüksek yaratıcı yazarlık, dizi & hikâye kalitesi + VLM QC).",
    ),
    "openrouter": ProviderSpec(
        id="openrouter",
        slot="director",
        name="OpenRouter API (BYOK · Çoklu Model)",
        mode="cloud",
        default_model="qwen/qwen3-32b",
        models=("qwen/qwen3-32b", "anthropic/claude-3.5-sonnet", "google/gemini-2.5-flash", "openai/gpt-4o-mini"),
        supports_vision=True,
        endpoint="https://openrouter.ai/api/v1/chat/completions",
        allowed_hosts=("openrouter.ai",),
        estimated_cost_per_call_usd=0.02,
        requires_api_key=True,
        docs_url="https://openrouter.ai/keys",
        description_tr="Tek anahtarla Qwen 3, Claude, Gemini ve GPT modellerine erişim.",
    ),
    # ── SLOT 2: VIDEO ENGINE (STRICTLY NO PHOTO SLIDESHOW!) ──
    "wan22_local": ProviderSpec(
        id="wan22_local",
        slot="video",
        name="Wan 2.2 TI2V 5B (Yerel GPU · Apache-2.0)",
        mode="local",
        default_model="wan22_ti2v_5b_q5",
        models=("wan22_ti2v_5b_q5", "wan22_ti2v_5b_q4"),
        supports_vision=False,
        endpoint="http://127.0.0.1:8189",
        allowed_hosts=("127.0.0.1", "localhost"),
        estimated_cost_per_call_usd=0.0,
        requires_api_key=False,
        docs_url="https://huggingface.co/QuantStack/Wan2.2-TI2V-5B-GGUF",
        description_tr="Cihazınızda ücretsiz, slaytsız gerçek 2D/3D/Realistik video üretimi (6-8+ GB NVIDIA CUDA).",
    ),
    "higgsfield": ProviderSpec(
        id="higgsfield",
        slot="video",
        name="Higgsfield Video API (Bulut · BYOK)",
        mode="cloud",
        default_model="dop-turbo",
        models=("dop-turbo", "dop-lite", "kling-2.1", "wan-2.2"),
        supports_vision=False,
        endpoint="https://api.higgsfield.ai",
        allowed_hosts=("api.higgsfield.ai",),
        estimated_cost_per_call_usd=0.35,
        requires_api_key=True,
        supports_secret_key=True,
        docs_url="https://docs.higgsfield.ai",
        description_tr="GPU gerektirmez! Resmi https://api.higgsfield.ai üzerinden sinematik AI video üretimi.",
    ),
    "kling": ProviderSpec(
        id="kling",
        slot="video",
        name="Kling AI Resmi API (Bulut · BYOK)",
        mode="cloud",
        default_model="kling-v2-master",
        models=("kling-v2-master", "kling-v1-6", "kling-v1-5"),
        supports_vision=False,
        endpoint="https://api.klingai.com",
        allowed_hosts=("api.klingai.com",),
        estimated_cost_per_call_usd=0.40,
        requires_api_key=True,
        supports_secret_key=True,
        docs_url="https://app.klingai.com/global/dev/document-api",
        description_tr="Resmi Kling AI API (Access Key + Secret Key veya Bearer Token; web aboneliğinden ayrıdır).",
    ),
    "fal_ai": ProviderSpec(
        id="fal_ai",
        slot="video",
        name="fal.ai Video API (Bulut · Wan 2.2 / Kling)",
        mode="cloud",
        default_model="fal-ai/wan/v2.2-5b/text-to-video",
        models=(
            "fal-ai/wan/v2.2-5b/text-to-video",
            "fal-ai/kling-video/v2/master/text-to-video",
            "fal-ai/minimax/video-01",
        ),
        supports_vision=False,
        endpoint="https://queue.fal.run",
        allowed_hosts=("queue.fal.run", "fal.run", "fal.media", "v3.fal.media"),
        estimated_cost_per_call_usd=0.25,
        requires_api_key=True,
        docs_url="https://fal.ai/dashboard/keys",
        description_tr="GPU olmayan PC'ler için kullandıkça öde Wan 2.2 / Kling bulut video motoru.",
    ),
    # ── SLOT 3: VOICE ENGINE ──
    "voxcpm2_local": ProviderSpec(
        id="voxcpm2_local",
        slot="voice",
        name="VoxCPM2 48 kHz (Yerel GPU · Apache-2.0)",
        mode="local",
        default_model="VoxCPM2-48kHz",
        models=("VoxCPM2-48kHz",),
        supports_vision=False,
        endpoint="local://voxcpm2",
        allowed_hosts=("127.0.0.1", "localhost"),
        estimated_cost_per_call_usd=0.0,
        requires_api_key=False,
        docs_url="https://huggingface.co/openbmb/VoxCPM2",
        description_tr="Ücretsiz yerel 48 kHz Türkçe/İngilizce duygulu seslendirme, ses tasarımı ve klonlama.",
    ),
    "elevenlabs": ProviderSpec(
        id="elevenlabs",
        slot="voice",
        name="ElevenLabs API (Bulut · Canlı Ses Kataloğu)",
        mode="cloud",
        default_model="eleven_multilingual_v2",
        models=("eleven_multilingual_v2", "eleven_flash_v2_5", "eleven_turbo_v2_5"),
        supports_vision=False,
        endpoint="https://api.elevenlabs.io/v1",
        allowed_hosts=("api.elevenlabs.io", "storage.googleapis.com"),
        estimated_cost_per_call_usd=0.05,
        requires_api_key=True,
        docs_url="https://elevenlabs.io/app/settings/api-keys",
        description_tr="Canlı ElevenLabs ses kataloğu + anlık örnek dinleme + yüksek doğal Türkçe telaffuz.",
    ),
    "openai_tts": ProviderSpec(
        id="openai_tts",
        slot="voice",
        name="OpenAI TTS API (Bulut · BYOK)",
        mode="cloud",
        default_model="gpt-4o-mini-tts",
        models=("gpt-4o-mini-tts", "tts-1-hd", "tts-1"),
        supports_vision=False,
        endpoint="https://api.openai.com/v1/audio/speech",
        allowed_hosts=("api.openai.com",),
        estimated_cost_per_call_usd=0.03,
        requires_api_key=True,
        docs_url="https://platform.openai.com/api-keys",
        description_tr="OpenAI ses sentezi (alloy, ash, coral, nova, onyx, sage, shimmer, verse).",
    ),
}


def _config_path() -> Path:
    return get_settings().data_root / "ai_router_v7.json"


def _ledger_path() -> Path:
    return get_settings().data_root / "cloud_spend_ledger.json"


def _vault() -> SecretVault:
    return SecretVault(get_settings().resolved_secrets_dir)


def _secret_ref(provider_id: str, kind: str = "api_key") -> str:
    return f"v7.provider.{provider_id}.{kind}"


def _mask_key(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    if len(s) <= 8:
        return s[:2] + "•••"
    return f"{s[:4]}•••{s[-4:]}"


def _atomic_save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _default_router_state() -> dict[str, Any]:
    return {
        "version": "7.0.0",
        "onboarding_completed": False,
        "custom_model_scan_dirs": [],
        "slots": {
            "director": {"provider": "ollama", "model": "qwen3:8b", "endpoint_override": ""},
            "video": {"provider": "wan22_local", "model": "wan22_ti2v_5b_q5", "endpoint_override": ""},
            "voice": {"provider": "voxcpm2_local", "model": "VoxCPM2-48kHz", "endpoint_override": ""},
        },
        "cost_guard": {
            "allow_paid_cloud": False,
            "allow_silent_cloud_fallback": False,  # Strictly locked False!
            "max_cloud_auto_revisions": 1,
            "job_budget_usd_cap": 2.0,
            "session_budget_usd_cap": 10.0,
        },
        "updated_at_utc": datetime.now(UTC).isoformat(),
    }


def invalidate_model_scan_cache() -> None:
    with _CONFIG_LOCK:
        _SCAN_CACHE["ts"] = 0.0
        _SCAN_CACHE["data"] = None


def _get_live_installed_scan(
    *,
    force: bool = False,
    custom_dirs: list[str] | None = None,
) -> dict[str, Any]:
    dirs_key = tuple(str(d).strip() for d in (custom_dirs or []) if str(d).strip())
    now = time.monotonic()
    with _CONFIG_LOCK:
        cached = _SCAN_CACHE.get("data")
        if (
            not force
            and cached is not None
            and _SCAN_CACHE.get("dirs") == dirs_key
            and (now - float(_SCAN_CACHE.get("ts") or 0.0)) < _SCAN_TTL_SEC
        ):
            return cached
    scan = scan_installed_local_models(custom_dirs=list(dirs_key))
    with _CONFIG_LOCK:
        _SCAN_CACHE["ts"] = time.monotonic()
        _SCAN_CACHE["dirs"] = dirs_key
        _SCAN_CACHE["data"] = scan
    return scan


def _load_raw_state() -> dict[str, Any]:
    p = _config_path()
    base = _default_router_state()
    if p.is_file():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base["onboarding_completed"] = bool(loaded.get("onboarding_completed", False))
                if isinstance(loaded.get("custom_model_scan_dirs"), list):
                    base["custom_model_scan_dirs"] = [str(d).strip() for d in loaded["custom_model_scan_dirs"] if str(d).strip()]
                for slot in ("director", "video", "voice"):
                    if isinstance(loaded.get("slots", {}).get(slot), dict):
                        base["slots"][slot].update(loaded["slots"][slot])
                if isinstance(loaded.get("cost_guard"), dict):
                    base["cost_guard"].update(loaded["cost_guard"])
                # Security invariant: NEVER allow silent paid cloud fallback
                base["cost_guard"]["allow_silent_cloud_fallback"] = False
                if loaded.get("updated_at_utc"):
                    base["updated_at_utc"] = loaded["updated_at_utc"]
        except Exception:
            pass
    return base


def _load_ledger() -> dict[str, Any]:
    p = _ledger_path()
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {"session_spent_usd": 0.0, "entries": []}


def record_cloud_spend(
    *,
    provider_id: str,
    slot: str,
    estimated_usd: float,
    job_id: str | None = None,
    detail: str = "",
) -> dict[str, Any]:
    with _CONFIG_LOCK:
        led = _load_ledger()
        amt = max(0.0, round(float(estimated_usd), 4))
        led["session_spent_usd"] = round(float(led.get("session_spent_usd") or 0.0) + amt, 4)
        entries = list(led.get("entries") or [])
        entries.append(
            {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "provider_id": provider_id,
                "slot": slot,
                "estimated_usd": amt,
                "job_id": job_id,
                "detail": detail[:180],
            }
        )
        led["entries"] = entries[-200:]
        _atomic_save_json(_ledger_path(), led)
        return led


def reset_cloud_spend_ledger() -> dict[str, Any]:
    with _CONFIG_LOCK:
        led = {"session_spent_usd": 0.0, "entries": [], "reset_at_utc": datetime.now(UTC).isoformat()}
        _atomic_save_json(_ledger_path(), led)
        return led


def get_provider_api_key(provider_id: str, *, kind: str = "api_key") -> str | None:
    try:
        val = _vault().get_secret(_secret_ref(provider_id, kind))
        if val:
            return val.strip()
        # Allow OpenAI TTS to reuse OpenAI Director key automatically if dedicated TTS key wasn't set separately
        if provider_id == "openai_tts" and kind == "api_key":
            shared = _vault().get_secret(_secret_ref("openai", "api_key"))
            if shared:
                return shared.strip()
    except Exception:
        pass
    return None


def save_provider_key(
    provider_id: str,
    *,
    api_key: str | None = None,
    secret_key: str | None = None,
    clear: bool = False,
) -> dict[str, Any]:
    if provider_id not in PROVIDER_REGISTRY:
        raise ProviderConfigError(f"Bilinmeyen sağlayıcı: {provider_id}")
    v = _vault()
    if clear:
        v.delete_secret(_secret_ref(provider_id, "api_key"))
        v.delete_secret(_secret_ref(provider_id, "secret_key"))
        return {"ok": True, "provider_id": provider_id, "has_key": False, "masked_key": None}
    if api_key is not None and api_key.strip():
        v.set_secret(_secret_ref(provider_id, "api_key"), api_key.strip())
    if secret_key is not None and secret_key.strip():
        v.set_secret(_secret_ref(provider_id, "secret_key"), secret_key.strip())
    stored = get_provider_api_key(provider_id, kind="api_key")
    stored_sec = get_provider_api_key(provider_id, kind="secret_key")
    return {
        "ok": True,
        "provider_id": provider_id,
        "has_key": bool(stored),
        "masked_key": _mask_key(stored),
        "has_secret_key": bool(stored_sec),
    }


def get_router_config(*, force_rescan: bool = False) -> dict[str, Any]:
    st = _load_raw_state()
    custom_dirs = list(st.get("custom_model_scan_dirs") or [])
    scan = _get_live_installed_scan(force=force_rescan, custom_dirs=custom_dirs)
    by_prov = scan.get("by_provider") or {}

    lem_chat = [m for m in (by_prov.get("lemonade") or []) if m.get("slot") == "director"]
    lem_ids = [m["id"] for m in lem_chat]
    oll_items = list(by_prov.get("ollama") or [])
    oll_ids = [m["id"] for m in oll_items]
    wan_items = list(by_prov.get("wan22_local") or [])
    wan_ids = [m["id"] for m in wan_items]

    slot_warnings: list[dict[str, Any]] = []

    with _CONFIG_LOCK:
        st = _load_raw_state()
        led = _load_ledger()

        # Auto-heal stale Lemonade model (e.g. legacy hardcoded "Qwen3-14B-GGUF" missing on live host)
        dir_slot = st["slots"]["director"]
        if dir_slot.get("provider") == "lemonade" and lem_ids and dir_slot.get("model") not in lem_ids:
            old_m = str(dir_slot.get("model") or "")
            new_m = "Gemma-4-12B-it-GGUF" if "Gemma-4-12B-it-GGUF" in lem_ids else lem_ids[0]
            dir_slot["model"] = new_m
            st["updated_at_utc"] = datetime.now(UTC).isoformat()
            if _config_path().is_file():
                _atomic_save_json(_config_path(), st)
            slot_warnings.append(
                {
                    "slot": "director",
                    "severity": "info",
                    "message_tr": f"Lemonade içinde '{old_m}' kurulu olmadığı için Yönetmen modeli otomatik olarak kurulu '{new_m}' modeline geçirildi.",
                }
            )
        elif dir_slot.get("provider") == "ollama" and not oll_ids:
            slot_warnings.append(
                {
                    "slot": "director",
                    "severity": "warning",
                    "message_tr": (
                        "Ollama üzerinde kurulu model tespit edilemedi. "
                        + (f"Lemonade üzerinde hazır {len(lem_ids)} kurulu model bulundu ({', '.join(lem_ids[:3])})." if lem_ids else "Kurulum Sihirbazından model indirin veya Bulut API seçin.")
                    ),
                }
            )
        elif dir_slot.get("provider") == "ollama" and oll_ids and dir_slot.get("model") not in oll_ids:
            slot_warnings.append(
                {
                    "slot": "director",
                    "severity": "warning",
                    "message_tr": f"Seçili Ollama modeli '{dir_slot.get('model')}' kurulu listede yok ({', '.join(oll_ids[:4])}).",
                }
            )

        providers_out: dict[str, dict[str, Any]] = {}
        for pid, spec in PROVIDER_REGISTRY.items():
            key_val = get_provider_api_key(pid, kind="api_key") if spec.requires_api_key else None
            sec_val = get_provider_api_key(pid, kind="secret_key") if spec.supports_secret_key else None
            row = asdict(spec)
            row["allowed_hosts"] = list(spec.allowed_hosts)
            row["has_key"] = bool(key_val) if spec.requires_api_key else True
            row["masked_key"] = _mask_key(key_val)
            row["has_secret_key"] = bool(sec_val)

            if pid == "lemonade":
                merged_lem = list(dict.fromkeys([*lem_ids, *(spec.models if not lem_ids else [])]))
                row["models"] = merged_lem
                row["installed_models"] = lem_ids
                row["model_details"] = lem_chat
                if lem_ids and row["default_model"] not in lem_ids:
                    row["default_model"] = "Gemma-4-12B-it-GGUF" if "Gemma-4-12B-it-GGUF" in lem_ids else lem_ids[0]
            elif pid == "ollama":
                row["models"] = list(dict.fromkeys([*oll_ids, *list(spec.models)]))
                row["installed_models"] = oll_ids
                row["model_details"] = oll_items
            elif pid == "wan22_local":
                row["models"] = list(dict.fromkeys([*wan_ids, *list(spec.models)]))
                row["installed_models"] = wan_ids
                row["model_details"] = wan_items
            else:
                row["models"] = list(spec.models)
                row["installed_models"] = []
                row["model_details"] = []

            providers_out[pid] = row

        return {
            **st,
            "providers": providers_out,
            "installed_local_models": scan,
            "slot_warnings": slot_warnings,
            "spend_ledger": {
                "session_spent_usd": float(led.get("session_spent_usd") or 0.0),
                "recent_count": len(led.get("entries") or []),
                "recent_entries": (led.get("entries") or [])[-12:],
            },
            "consumer_web_vs_api_notice_tr": CONSUMER_WEB_VS_API_NOTICE_TR,
        }


def update_custom_scan_dirs(dirs: list[str]) -> dict[str, Any]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for d in dirs:
        s = str(d or "").strip()
        if not s or len(s) > 260 or "\x00" in s:
            continue
        low = s.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(s)
    with _CONFIG_LOCK:
        st = _load_raw_state()
        st["custom_model_scan_dirs"] = cleaned
        st["updated_at_utc"] = datetime.now(UTC).isoformat()
        _atomic_save_json(_config_path(), st)
    invalidate_model_scan_cache()
    return get_router_config(force_rescan=True)


def select_slot_provider(
    slot: str,
    provider_id: str,
    *,
    model: str | None = None,
    endpoint_override: str | None = None,
    auto_enable_paid_cloud: bool = True,
) -> dict[str, Any]:
    if slot not in ("director", "video", "voice"):
        raise ProviderConfigError(f"Geçersiz slot: {slot}")
    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None or spec.slot != slot:
        raise ProviderConfigError(f"'{provider_id}' sağlayıcısı '{slot}' slotuna ait değil.")
    clean_model = re.sub(r"[\x00-\x1f]", "", str(model or "")).strip()[:180]
    if endpoint_override and endpoint_override.strip():
        ep = endpoint_override.strip()
        if spec.mode == "local":
            validate_outbound_url(ep, allow_local_service=True, allowed_hosts=set(spec.allowed_hosts))
        else:
            validate_outbound_url(ep, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
    with _CONFIG_LOCK:
        st = _load_raw_state()
        st["slots"][slot] = {
            "provider": provider_id,
            "model": clean_model or spec.default_model,
            "endpoint_override": (endpoint_override or "").strip(),
        }
        if spec.mode == "cloud" and auto_enable_paid_cloud:
            st["cost_guard"]["allow_paid_cloud"] = True
        st["updated_at_utc"] = datetime.now(UTC).isoformat()
        _atomic_save_json(_config_path(), st)
    return get_router_config()


def update_cost_guard(updates: dict[str, Any]) -> dict[str, Any]:
    with _CONFIG_LOCK:
        st = _load_raw_state()
        cg = st["cost_guard"]
        if "allow_paid_cloud" in updates and updates["allow_paid_cloud"] is not None:
            cg["allow_paid_cloud"] = bool(updates["allow_paid_cloud"])
        if "max_cloud_auto_revisions" in updates and updates["max_cloud_auto_revisions"] is not None:
            cg["max_cloud_auto_revisions"] = max(0, min(2, int(updates["max_cloud_auto_revisions"])))
        if "job_budget_usd_cap" in updates and updates["job_budget_usd_cap"] is not None:
            cg["job_budget_usd_cap"] = max(0.0, min(500.0, float(updates["job_budget_usd_cap"])))
        if "session_budget_usd_cap" in updates and updates["session_budget_usd_cap"] is not None:
            cg["session_budget_usd_cap"] = max(0.0, min(2000.0, float(updates["session_budget_usd_cap"])))
        # Hard security & cost rule: silent paid cloud fallback can NEVER be turned on
        cg["allow_silent_cloud_fallback"] = False
        st["updated_at_utc"] = datetime.now(UTC).isoformat()
        _atomic_save_json(_config_path(), st)
    return get_router_config()


def set_onboarding_completed(completed: bool = True) -> dict[str, Any]:
    with _CONFIG_LOCK:
        st = _load_raw_state()
        st["onboarding_completed"] = bool(completed)
        st["updated_at_utc"] = datetime.now(UTC).isoformat()
        _atomic_save_json(_config_path(), st)
    return get_router_config()


def enforce_cost_guard(
    *,
    provider_id: str,
    estimated_cost_usd: float,
    job_spent_usd: float = 0.0,
    is_silent_fallback: bool = False,
) -> None:
    """Enforce zero-silent-cloud-fallback and explicit USD caps BEFORE every cloud API request."""
    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None or spec.mode == "local":
        return
    if is_silent_fallback:
        raise SilentCloudFallbackBlockedError(
            "Maliyet Koruması: Yerel yapay zekâ başarısız olduğunda ücretli bulut sağlayıcıya "
            "sessiz geçiş yasaktır. Bulut kullanmak için AI Sağlayıcılar ekranından bilinçli olarak seçin."
        )
    st = _load_raw_state()
    cg = st["cost_guard"]
    if not cg.get("allow_paid_cloud", False):
        raise CostGuardError(
            f"Maliyet Koruması kapalı: '{spec.name}' ücretli bulut çağrısı engellendi. "
            "Devam etmek için Ayarlar -> Maliyet Koruması üzerinden bulut API kullanımına izin verin."
        )
    job_cap = float(cg.get("job_budget_usd_cap") or 2.0)
    if job_spent_usd + estimated_cost_usd > job_cap + 1e-6:
        raise CostGuardError(
            f"İş bütçe sınırı aşıldı ({job_spent_usd + estimated_cost_usd:.2f}$ > {job_cap:.2f}$ limit). "
            "Bulut maliyetini korumak için işlem durduruldu."
        )
    led = _load_ledger()
    session_spent = float(led.get("session_spent_usd") or 0.0)
    session_cap = float(cg.get("session_budget_usd_cap") or 10.0)
    if session_spent + estimated_cost_usd > session_cap + 1e-6:
        raise CostGuardError(
            f"Oturum bulut bütçe sınırı aşıldı ({session_spent + estimated_cost_usd:.2f}$ > {session_cap:.2f}$ limit)."
        )


def test_provider_connection(
    provider_id: str,
    *,
    model_override: str | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Run an honest, live connectivity & authentication test for any local or cloud provider."""
    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None:
        raise ProviderConfigError(f"Bilinmeyen sağlayıcı: {provider_id}")
    t0 = time.perf_counter()

    def _client() -> httpx.Client:
        return http_client if http_client is not None else httpx.Client(timeout=10.0)

    if provider_id == "ollama":
        url = f"{spec.endpoint.rstrip('/')}/api/tags"
        try:
            c = _client()
            try:
                r = c.get(url)
            finally:
                if http_client is None:
                    c.close()
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                models = [str(m.get("name")) for m in (r.json().get("models") or []) if isinstance(m, dict) and m.get("name")]
                return {"ok": True, "provider_id": provider_id, "latency_ms": ms, "models": models, "message_tr": f"Ollama çalışıyor ({len(models)} yerel model kurulu)."}
            return {"ok": False, "provider_id": provider_id, "latency_ms": ms, "message_tr": f"Ollama HTTP {r.status_code} döndürdü."}
        except Exception as exc:
            return {"ok": False, "provider_id": provider_id, "message_tr": f"Ollama erişilemiyor (127.0.0.1:11434): {redact_secrets(str(exc))[:140]}"}

    if provider_id == "lemonade":
        cfg = get_settings()
        try:
            c = _client()
            try:
                r = c.get(f"{cfg.lemonade_api_url.rstrip('/')}/health")
            finally:
                if http_client is None:
                    c.close()
            ms = int((time.perf_counter() - t0) * 1000)
            if r.status_code == 200:
                return {"ok": True, "provider_id": provider_id, "latency_ms": ms, "message_tr": "Lemonade Server sağlıklı (127.0.0.1:13305)."}
            return {"ok": False, "provider_id": provider_id, "latency_ms": ms, "message_tr": f"Lemonade HTTP {r.status_code} döndürdü."}
        except Exception as exc:
            return {"ok": False, "provider_id": provider_id, "message_tr": f"Lemonade kapalı veya erişilemiyor: {redact_secrets(str(exc))[:140]}"}

    if provider_id == "wan22_local":
        from services.models.model_manager import analyze_system_and_recommend

        ana = analyze_system_and_recommend()
        missing = ana.get("missing_required") or []
        gpu_ok = bool((ana.get("hardware") or {}).get("gpu_available"))
        ok = gpu_ok and len(missing) == 0
        msg = (
            "Wan 2.2 TI2V 5B yerel ağırlıkları ve NVIDIA CUDA GPU hazır."
            if ok
            else (
                "NVIDIA CUDA GPU bulunamadı; Wan 2.2 yerine Bulut Video (Higgsfield / Kling / fal.ai) önerilir."
                if not gpu_ok
                else f"Eksik Wan 2.2 modelleri var: {', '.join(missing)}"
            )
        )
        return {"ok": ok, "provider_id": provider_id, "missing_models": missing, "gpu_available": gpu_ok, "message_tr": msg}

    if provider_id == "voxcpm2_local":
        from services.ai_providers.hardware_advisor import probe_voxcpm2_status

        st = probe_voxcpm2_status()
        ok = bool(st.get("installed"))
        return {
            "ok": ok,
            "provider_id": provider_id,
            "message_tr": "VoxCPM2 48 kHz yerel ortamı hazır." if ok else "VoxCPM2 yerel ortamı kurulu değil (ElevenLabs / OpenAI TTS seçebilirsiniz).",
        }

    # Cloud BYOK providers — require DPAPI key & perform lightweight auth probe
    api_key = get_provider_api_key(provider_id, kind="api_key")
    secret_key = get_provider_api_key(provider_id, kind="secret_key") if spec.supports_secret_key else None
    if not api_key:
        return {"ok": False, "provider_id": provider_id, "message_tr": f"{spec.name} için DPAPI kasasında kayıtlı API anahtarı yok."}

    kling_bearer = api_key
    if provider_id == "kling" and secret_key:
        now = int(time.time())
        hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8")).rstrip(b"=")
        pay = base64.urlsafe_b64encode(
            json.dumps({"iss": api_key, "exp": now + 1800, "nbf": now - 5}, separators=(",", ":")).encode("utf-8")
        ).rstrip(b"=")
        signing_input = hdr + b"." + pay
        sig = base64.urlsafe_b64encode(hmac.new(secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()).rstrip(b"=")
        kling_bearer = (signing_input + b"." + sig).decode("ascii")

    hf_headers: dict[str, str] = {"hf-api-key": api_key, "Authorization": f"Bearer {api_key}"}
    if secret_key:
        hf_headers["hf-secret"] = secret_key

    probe_map: dict[str, tuple[str, dict[str, str]]] = {
        "openai": ("https://api.openai.com/v1/models", {"Authorization": f"Bearer {api_key}"}),
        "openai_tts": ("https://api.openai.com/v1/models", {"Authorization": f"Bearer {api_key}"}),
        "gemini": ("https://generativelanguage.googleapis.com/v1beta/models", {"x-goog-api-key": api_key}),
        "claude": ("https://api.anthropic.com/v1/models", {"x-api-key": api_key, "anthropic-version": "2023-06-01"}),
        "openrouter": ("https://openrouter.ai/api/v1/models", {"Authorization": f"Bearer {api_key}"}),
        "elevenlabs": ("https://api.elevenlabs.io/v1/voices", {"xi-api-key": api_key}),
        "higgsfield": ("https://api.higgsfield.ai/v1/models", hf_headers),
        "kling": ("https://api.klingai.com/v1/videos/text2video", {"Authorization": f"Bearer {kling_bearer}"}),
        "fal_ai": ("https://queue.fal.run/fal-ai/wan/v2.2-5b/text-to-video", {"Authorization": f"Key {api_key}"}),
    }
    probe_url, headers = probe_map[provider_id]
    try:
        validate_outbound_url(probe_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
    except SecurityError as exc:
        return {"ok": False, "provider_id": provider_id, "message_tr": f"Güvenlik doğrulama hatası: {exc}"}

    try:
        c = _client()
        try:
            r = c.get(probe_url, headers=headers)
        finally:
            if http_client is None:
                c.close()
        ms = int((time.perf_counter() - t0) * 1000)
        if r.status_code in (200, 201):
            extra: dict[str, Any] = {}
            if provider_id == "elevenlabs":
                voices = r.json().get("voices") or []
                extra["voice_count"] = len(voices)
            return {
                "ok": True,
                "provider_id": provider_id,
                "latency_ms": ms,
                "message_tr": f"{spec.name} bağlantısı ve API anahtarı doğrulandı ({ms} ms).",
                **extra,
            }
        if r.status_code in (401, 403):
            return {"ok": False, "provider_id": provider_id, "latency_ms": ms, "message_tr": f"Kimlik doğrulama reddedildi (HTTP {r.status_code}). API anahtarınızı kontrol edin."}
        # For video queue endpoints where GET returns 405 Method Not Allowed when key is valid/reachable
        if provider_id in ("higgsfield", "kling", "fal_ai") and r.status_code in (400, 404, 405):
            return {
                "ok": True,
                "provider_id": provider_id,
                "latency_ms": ms,
                "message_tr": f"{spec.name} sunucusu erişilebilir ve anahtar kayıtlı (HTTP {r.status_code}; üretimde doğrulanır).",
            }
        return {"ok": False, "provider_id": provider_id, "latency_ms": ms, "message_tr": f"{spec.name} HTTP {r.status_code}: {redact_secrets(r.text[:160])}"}
    except Exception as exc:
        return {"ok": False, "provider_id": provider_id, "message_tr": f"Bağlantı hatası: {redact_secrets(str(exc))[:160]}"}


def director_chat(
    *,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.55,
    max_tokens: int = 2200,
    images_b64: list[tuple[str, str]] | None = None,
    provider_override: str | None = None,
    model_override: str | None = None,
    job_id: str | None = None,
    job_spent_usd: float = 0.0,
    use_orchestrator: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Execute a Director/Script/Research/VLM chat completion on the active Slot-1 provider.

    Enforces:
    - Ollama always uses `keep_alive: 0` so VRAM is immediately freed for Wan 2.2 / VoxCPM2.
    - Local models run inside `AIResourceOrchestrator` (max=1) when `use_orchestrator=True`.
    - Cloud providers enforce DPAPI keys, HTTPS allowlist, and Cost Guard budget caps.
    - NEVER silently falls back from local -> paid cloud!
    """
    state = _load_raw_state()
    slot_cfg = state["slots"]["director"]
    provider_id = provider_override or slot_cfg["provider"]
    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None or spec.slot != "director":
        raise ProviderConfigError(f"Geçersiz yönetmen sağlayıcısı: {provider_id}")
    slot_model = slot_cfg.get("model") if provider_id == slot_cfg["provider"] else None
    model = (model_override or slot_model or spec.default_model).strip()
    t0 = time.perf_counter()

    # Enforce Cost Guard before any cloud call
    if spec.mode == "cloud":
        enforce_cost_guard(
            provider_id=provider_id,
            estimated_cost_usd=spec.estimated_cost_per_call_usd,
            job_spent_usd=job_spent_usd,
            is_silent_fallback=False,
        )

    def _invoke_once() -> str:
        c = http_client if http_client is not None else httpx.Client(timeout=120.0)
        try:
            if provider_id == "ollama":
                endpoint = (slot_cfg.get("endpoint_override") or spec.endpoint).rstrip("/")
                validate_outbound_url(f"{endpoint}/api/chat", allow_local_service=True, allowed_hosts=set(spec.allowed_hosts))
                msg_user: dict[str, Any] = {"role": "user", "content": user_prompt}
                if images_b64:
                    msg_user["images"] = [b64 for _mime, b64 in images_b64]
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        msg_user,
                    ],
                    "stream": False,
                    "think": False,  # Disable Qwen 3 thinking tokens so JSON output is never truncated
                    "keep_alive": 0,  # CRITICAL: immediately unload Ollama model from VRAM after completion!
                    "options": {"temperature": temperature, "num_predict": max_tokens},
                }
                r = c.post(f"{endpoint}/api/chat", json=payload)
                if r.status_code == 400 and "think" in (r.text or "").lower():
                    payload.pop("think", None)
                    r = c.post(f"{endpoint}/api/chat", json=payload)
                if r.status_code != 200:
                    raise ProviderConfigError(f"Ollama HTTP {r.status_code}: {redact_secrets(r.text[:240])}")
                data = r.json()
                raw_txt = str((data.get("message") or {}).get("content") or "").strip()
                return re.sub(r"<think>.*?</think>", "", raw_txt, flags=re.DOTALL | re.IGNORECASE).strip()

            if provider_id == "lemonade":
                cfg = get_settings()
                endpoint = (slot_cfg.get("endpoint_override") or cfg.lemonade_base_url).rstrip("/")
                validate_outbound_url(f"{endpoint}/chat/completions", allow_local_service=True, allowed_hosts=set(spec.allowed_hosts))
                user_content: Any = user_prompt
                if images_b64:
                    user_content = [
                        {"type": "text", "text": user_prompt},
                        *[{"type": "image_url", "image_url": {"url": f"data:{m};base64,{b}"}} for m, b in images_b64],
                    ]
                r = c.post(
                    f"{endpoint}/chat/completions",
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content},
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "enable_thinking": False,
                    },
                )
                if r.status_code != 200:
                    err_txt = redact_secrets(r.text[:240])
                    if r.status_code in (400, 404):
                        avail: list[str] = []
                        try:
                            rm = c.get(f"{endpoint}/models")
                            if rm.status_code == 200:
                                avail = [str(m.get("id")) for m in (rm.json().get("data") or []) if isinstance(m, dict) and m.get("id")]
                        except Exception:
                            pass
                        hint = f" Mevcut Lemonade modelleri: {', '.join(avail[:8])}" if avail else ""
                        raise ProviderConfigError(f"Lemonade model hatası ({model}, HTTP {r.status_code}): {err_txt}.{hint}")
                    raise ProviderConfigError(f"Lemonade HTTP {r.status_code}: {err_txt}")
                return str(r.json()["choices"][0]["message"]["content"] or "").strip()

            api_key = get_provider_api_key(provider_id, kind="api_key")
            if not api_key:
                raise ProviderConfigError(f"{spec.name} için API anahtarı kayıtlı değil.")

            if provider_id == "claude":
                validate_outbound_url(spec.endpoint, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
                content_blocks: list[dict[str, Any]] = []
                if images_b64:
                    for mime, b64 in images_b64:
                        content_blocks.append(
                            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
                        )
                content_blocks.append({"type": "text", "text": user_prompt})
                r = c.post(
                    spec.endpoint,
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json={
                        "model": model,
                        "system": system_prompt,
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                        "messages": [{"role": "user", "content": content_blocks}],
                    },
                )
                if r.status_code != 200:
                    raise ProviderConfigError(f"Claude HTTP {r.status_code}: {redact_secrets(r.text[:240])}")
                parts = r.json().get("content") or []
                return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("type") == "text").strip()

            # OpenAI / Gemini OpenAI-compatible / OpenRouter
            validate_outbound_url(spec.endpoint, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            if provider_id == "openrouter":
                headers["HTTP-Referer"] = "https://viralfactory.local"
                headers["X-Title"] = "Viral Factory AI Studio 7.0"
            user_content_oa: Any = user_prompt
            if images_b64:
                user_content_oa = [
                    {"type": "text", "text": user_prompt},
                    *[{"type": "image_url", "image_url": {"url": f"data:{m};base64,{b}"}} for m, b in images_b64],
                ]
            r = c.post(
                spec.endpoint,
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content_oa},
                    ],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                },
            )
            if r.status_code != 200:
                raise ProviderConfigError(f"{spec.name} HTTP {r.status_code}: {redact_secrets(r.text[:240])}")
            return str(r.json()["choices"][0]["message"]["content"] or "").strip()
        finally:
            if http_client is None:
                c.close()

    if spec.mode == "local" and use_orchestrator and http_client is None:
        orch = get_orchestrator()
        unload_cb = orch.unload_ollama_safely if provider_id == "ollama" else orch.unload_lemonade_safely
        res = orch.execute_managed_stage(
            model_id=f"{provider_id}:{model}",
            engine=f"{provider_id}_llm",
            job_id=job_id,
            min_free_vram_mb=1500,
            require_gpu=False,
            unload_after=True,
            run_fn=lambda _ctx: _invoke_once(),
            unload_fn=unload_cb,
        )
        content = str(res.get("result") or "")
    else:
        content = _invoke_once()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    if spec.mode == "cloud":
        record_cloud_spend(
            provider_id=provider_id,
            slot="director",
            estimated_usd=spec.estimated_cost_per_call_usd,
            job_id=job_id,
            detail=f"model={model} vision={bool(images_b64)}",
        )

    return {
        "provider_id": provider_id,
        "model": model,
        "mode": spec.mode,
        "content": content,
        "latency_ms": elapsed_ms,
        "estimated_cost_usd": spec.estimated_cost_per_call_usd if spec.mode == "cloud" else 0.0,
    }


def synthesize_cloud_tts(
    *,
    provider_id: str,
    text: str,
    voice_id: str,
    output_wav: Path,
    model_override: str | None = None,
    job_id: str | None = None,
    job_spent_usd: float = 0.0,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Synthesize speech using configured Cloud Voice provider (ElevenLabs or OpenAI TTS) -> 48kHz WAV."""
    import subprocess

    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None or spec.slot != "voice" or spec.mode != "cloud":
        raise ProviderConfigError(f"Geçersiz bulut ses sağlayıcısı: {provider_id}")
    enforce_cost_guard(
        provider_id=provider_id,
        estimated_cost_usd=spec.estimated_cost_per_call_usd,
        job_spent_usd=job_spent_usd,
        is_silent_fallback=False,
    )
    api_key = get_provider_api_key(provider_id, kind="api_key")
    if not api_key:
        raise ProviderConfigError(f"{spec.name} için API anahtarı kayıtlı değil.")

    state = _load_raw_state()
    voice_slot = state["slots"]["voice"]
    slot_voice_model = voice_slot.get("model") if voice_slot.get("provider") == provider_id else None
    model = (model_override or slot_voice_model or spec.default_model).strip()
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    raw_mp3 = output_wav.with_suffix(".cloud_raw.mp3")

    c = http_client if http_client is not None else httpx.Client(timeout=90.0)
    try:
        if provider_id == "elevenlabs":
            clean_vid = str(voice_id or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_\-]{2,80}", clean_vid):
                raise ProviderConfigError(f"Geçersiz ElevenLabs voice_id formatı: {clean_vid[:40]}")
            url = f"https://api.elevenlabs.io/v1/text-to-speech/{clean_vid}"
            validate_outbound_url(url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
            r = c.post(
                url,
                headers={"xi-api-key": api_key, "Accept": "audio/mpeg", "Content-Type": "application/json"},
                json={"text": text[:2500], "model_id": model, "voice_settings": {"stability": 0.48, "similarity_boost": 0.78}},
            )
            if r.status_code != 200:
                raise ProviderConfigError(f"ElevenLabs HTTP {r.status_code}: {redact_secrets(r.text[:220])}")
            raw_mp3.write_bytes(r.content)
        elif provider_id == "openai_tts":
            validate_outbound_url(spec.endpoint, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
            r = c.post(
                spec.endpoint,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"model": model, "voice": voice_id or "coral", "input": text[:2500], "response_format": "mp3"},
            )
            if r.status_code != 200:
                raise ProviderConfigError(f"OpenAI TTS HTTP {r.status_code}: {redact_secrets(r.text[:220])}")
            raw_mp3.write_bytes(r.content)
        else:
            raise ProviderConfigError(f"Desteklenmeyen bulut ses sağlayıcısı: {provider_id}")
    finally:
        if http_client is None:
            c.close()

    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    if Path(ffmpeg).is_file():
        p = subprocess.run(
            [ffmpeg, "-y", "-i", str(raw_mp3), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(output_wav)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        raw_mp3.unlink(missing_ok=True)
        if p.returncode != 0 or not output_wav.is_file():
            raise ProviderConfigError(f"Bulut ses WAV dönüşümü başarısız: {p.stderr[-250:]}")
    else:
        os.replace(raw_mp3, output_wav)

    record_cloud_spend(
        provider_id=provider_id,
        slot="voice",
        estimated_usd=spec.estimated_cost_per_call_usd,
        job_id=job_id,
        detail=f"voice={voice_id} chars={len(text)}",
    )
    return {
        "ok": True,
        "provider_id": provider_id,
        "voice_id": voice_id,
        "model": model,
        "wav_path": str(output_wav),
        "estimated_cost_usd": spec.estimated_cost_per_call_usd,
    }


def encode_image_b64(image_path: Path) -> tuple[str, str]:
    raw = image_path.read_bytes()
    ext = image_path.suffix.lower()
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/webp" if ext == ".webp" else "image/png"
    return mime, base64.b64encode(raw).decode("ascii")
