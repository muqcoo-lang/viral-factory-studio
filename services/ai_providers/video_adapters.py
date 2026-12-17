"""Official Cloud Video Generation Adapters (Higgsfield, Kling AI, fal.ai) for v7.0.

Strictly produces REAL AI video clips (MP4) — NEVER photo slideshows or Ken Burns animations!
Enforces DPAPI key retrieval, SSRF HTTPS validation, and pre-flight Cost Guard budget caps.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any

import httpx

from services.ai_providers.router_v7 import (
    PROVIDER_REGISTRY,
    ProviderConfigError,
    enforce_cost_guard,
    get_provider_api_key,
    record_cloud_spend,
)
from vf_core.security import redact_secrets, validate_outbound_url


def _build_kling_jwt(access_key: str, secret_key: str) -> str:
    """Create RFC 7519 HS256 JWT token per official Kling AI API auth specification."""
    now = int(time.time())
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8")).rstrip(b"=")
    pay = base64.urlsafe_b64encode(
        json.dumps({"iss": access_key, "exp": now + 1800, "nbf": now - 5}, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=")
    signing_input = hdr + b"." + pay
    sig = base64.urlsafe_b64encode(hmac.new(secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()).rstrip(b"=")
    return (signing_input + b"." + sig).decode("ascii")


def _extract_video_url(data: Any) -> str | None:
    """Recursively locate an HTTPS video download URL in provider completion responses."""
    if isinstance(data, str) and data.startswith("https://") and (".mp4" in data.lower() or "video" in data.lower() or "fal.media" in data.lower() or "higgsfield" in data.lower() or "kling" in data.lower()):
        return data
    if isinstance(data, dict):
        for key in ("video_url", "url", "download_url", "output_url"):
            val = data.get(key)
            if isinstance(val, str) and val.startswith("https://"):
                return val
        for key in ("video", "videos", "output", "outputs", "result", "data", "task_result", "jobs", "results"):
            if key in data:
                found = _extract_video_url(data[key])
                if found:
                    return found
    if isinstance(data, list):
        for item in data:
            found = _extract_video_url(item)
            if found:
                return found
    return None


def generate_cloud_video_clip(
    *,
    provider_id: str,
    positive_prompt: str,
    negative_prompt: str,
    output_mp4: Path,
    aspect_ratio: str = "9:16",
    duration_sec: int = 5,
    model_id: str | None = None,
    job_id: str | None = None,
    job_spent_usd: float = 0.0,
    poll_timeout_sec: float = 360.0,
    poll_interval_sec: float = 4.0,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Submit a real Text-to-Video clip to Higgsfield, Kling, or fal.ai, poll, and save MP4."""
    spec = PROVIDER_REGISTRY.get(provider_id)
    if spec is None or spec.slot != "video" or spec.mode != "cloud":
        raise ProviderConfigError(f"Geçersiz bulut video sağlayıcısı: {provider_id}")

    enforce_cost_guard(
        provider_id=provider_id,
        estimated_cost_usd=spec.estimated_cost_per_call_usd,
        job_spent_usd=job_spent_usd,
        is_silent_fallback=False,
    )

    api_key = get_provider_api_key(provider_id, kind="api_key")
    secret_key = get_provider_api_key(provider_id, kind="secret_key")
    if not api_key:
        raise ProviderConfigError(f"{spec.name} için DPAPI kasasında API anahtarı bulunamadı.")

    chosen_model = (model_id or spec.default_model).strip()
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    c = http_client if http_client is not None else httpx.Client(timeout=60.0)
    try:
        video_url: str | None = None
        remote_task_id: str = ""

        if provider_id == "higgsfield":
            submit_url = "https://api.higgsfield.ai/v1/generations/text-to-video"
            validate_outbound_url(submit_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
            headers = {
                "hf-api-key": api_key,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            if secret_key:
                headers["hf-secret"] = secret_key
            r = c.post(
                submit_url,
                headers=headers,
                json={
                    "model": chosen_model,
                    "prompt": positive_prompt[:1200],
                    "negative_prompt": negative_prompt[:600],
                    "aspect_ratio": aspect_ratio,
                    "duration": max(3, min(10, int(duration_sec))),
                },
            )
            if r.status_code not in (200, 201, 202):
                raise ProviderConfigError(f"Higgsfield gönderim hatası (HTTP {r.status_code}): {redact_secrets(r.text[:240])}")
            body = r.json()
            video_url = _extract_video_url(body)
            remote_task_id = str(body.get("id") or body.get("job_id") or body.get("request_id") or "")
            status_url = str(body.get("status_url") or (f"https://api.higgsfield.ai/v1/generations/{remote_task_id}" if remote_task_id else ""))

            deadline = time.monotonic() + poll_timeout_sec
            while not video_url and status_url and time.monotonic() < deadline:
                validate_outbound_url(status_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
                pr = c.get(status_url, headers=headers)
                if pr.status_code == 200:
                    pdata = pr.json()
                    st = str(pdata.get("status") or "").lower()
                    if st in ("failed", "error", "cancelled"):
                        raise ProviderConfigError(f"Higgsfield video üretimi başarısız: {pdata.get('error') or st}")
                    video_url = _extract_video_url(pdata)
                    if video_url:
                        break
                time.sleep(poll_interval_sec)

        elif provider_id == "kling":
            token = _build_kling_jwt(api_key, secret_key) if secret_key else api_key
            submit_url = "https://api.klingai.com/v1/videos/text2video"
            validate_outbound_url(submit_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            r = c.post(
                submit_url,
                headers=headers,
                json={
                    "model_name": chosen_model,
                    "prompt": positive_prompt[:1200],
                    "negative_prompt": negative_prompt[:600],
                    "aspect_ratio": aspect_ratio,
                    "duration": "5" if duration_sec <= 6 else "10",
                },
            )
            if r.status_code not in (200, 201, 202):
                raise ProviderConfigError(f"Kling API gönderim hatası (HTTP {r.status_code}): {redact_secrets(r.text[:240])}")
            body = r.json()
            data_obj = body.get("data") if isinstance(body.get("data"), dict) else body
            remote_task_id = str(data_obj.get("task_id") or "")
            video_url = _extract_video_url(data_obj)
            poll_url = f"https://api.klingai.com/v1/videos/text2video/{remote_task_id}" if remote_task_id else ""

            deadline = time.monotonic() + poll_timeout_sec
            while not video_url and poll_url and time.monotonic() < deadline:
                validate_outbound_url(poll_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
                pr = c.get(poll_url, headers=headers)
                if pr.status_code == 200:
                    pdata = pr.json().get("data") or pr.json()
                    st = str(pdata.get("task_status") or pdata.get("status") or "").lower()
                    if st in ("failed", "error"):
                        raise ProviderConfigError(f"Kling video üretimi başarısız: {pdata.get('task_status_msg') or st}")
                    video_url = _extract_video_url(pdata)
                    if video_url:
                        break
                time.sleep(poll_interval_sec)

        elif provider_id == "fal_ai":
            submit_url = f"https://queue.fal.run/{chosen_model.lstrip('/')}"
            validate_outbound_url(submit_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
            headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}
            r = c.post(
                submit_url,
                headers=headers,
                json={
                    "prompt": positive_prompt[:1200],
                    "negative_prompt": negative_prompt[:600],
                    "aspect_ratio": aspect_ratio,
                },
            )
            if r.status_code not in (200, 201, 202):
                raise ProviderConfigError(f"fal.ai gönderim hatası (HTTP {r.status_code}): {redact_secrets(r.text[:240])}")
            body = r.json()
            remote_task_id = str(body.get("request_id") or "")
            status_url = str(body.get("status_url") or "")
            response_url = str(body.get("response_url") or "")
            video_url = _extract_video_url(body)

            deadline = time.monotonic() + poll_timeout_sec
            while not video_url and status_url and time.monotonic() < deadline:
                validate_outbound_url(status_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
                pr = c.get(status_url, headers=headers)
                if pr.status_code == 200:
                    pdata = pr.json()
                    st = str(pdata.get("status") or "").upper()
                    if st in ("FAILED", "CANCELLED"):
                        raise ProviderConfigError(f"fal.ai video üretimi başarısız: {pdata.get('error') or st}")
                    if st == "COMPLETED" and response_url:
                        validate_outbound_url(response_url, allow_local_service=False, allowed_hosts=set(spec.allowed_hosts))
                        rr = c.get(response_url, headers=headers)
                        if rr.status_code == 200:
                            video_url = _extract_video_url(rr.json())
                            break
                time.sleep(poll_interval_sec)

        if not video_url:
            raise ProviderConfigError(f"{spec.name} zaman aşımına uğradı veya video URL döndürmedi (task={remote_task_id}).")

        # Validate download URL strictly HTTPS & non-private (SSRF defense, including redirect hops)
        dl_url = video_url
        dl: httpx.Response | None = None
        for _hop in range(5):
            validate_outbound_url(dl_url, allow_local_service=False)
            dl = c.get(dl_url, follow_redirects=False)
            if dl.status_code in (301, 302, 303, 307, 308) and dl.headers.get("location"):
                dl_url = str(httpx.URL(dl_url).join(dl.headers["location"]))
                continue
            break
        if dl is None or dl.status_code != 200 or len(dl.content) < 1024:
            sc_code = dl.status_code if dl is not None else 0
            sc_len = len(dl.content) if dl is not None else 0
            raise ProviderConfigError(f"Bulut video indirilemedi (HTTP {sc_code}, {sc_len} bayt).")
        output_mp4.write_bytes(dl.content)
    finally:
        if http_client is None:
            c.close()

    record_cloud_spend(
        provider_id=provider_id,
        slot="video",
        estimated_usd=spec.estimated_cost_per_call_usd,
        job_id=job_id,
        detail=f"model={chosen_model} task={remote_task_id}",
    )
    return {
        "ok": True,
        "provider_id": provider_id,
        "model": chosen_model,
        "remote_task_id": remote_task_id,
        "output_mp4": str(output_mp4),
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "estimated_cost_usd": spec.estimated_cost_per_call_usd,
    }
