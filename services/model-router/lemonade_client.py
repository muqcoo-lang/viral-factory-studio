"""Local-only Lemonade Server HTTP client (OpenAI-compatible + Lemonade management API).

Strictly enforces loopback-only endpoints (127.0.0.1 / localhost / ::1) and NEVER falls back
to external/cloud paid LLM APIs. Supports text chat, multimodal vision (when a local VLM is
actually downloaded), honest vision capability probing, and clean VRAM model unloading.
"""

from __future__ import annotations

import base64
import io
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from PIL import Image

from vf_core.config import Settings, get_settings
from vf_core.security import redact_secrets

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_VISION_KEYWORDS = ("gemma-4", "gemma4", "-vl", "vl-", "vision", "vlm", "llava", "multimodal", "pixtral", "moondream", "minicpm-v")
_DEFAULT_LEMONADE_CLI = Path(r"F:\bin\lemonade.exe")
_DEFAULT_LEMONADE_SERVER = Path(r"F:\bin\LemonadeServer.exe")
_LEMONADE_LAUNCH_LOCK = threading.Lock()


def _find_lemonade_server_exe(cli_path: Path | None = None) -> Path | None:
    candidates: list[Path] = [_DEFAULT_LEMONADE_SERVER]
    if cli_path:
        candidates.append(cli_path.parent / "LemonadeServer.exe")
    which_srv = shutil.which("LemonadeServer") or shutil.which("LemonadeServer.exe")
    if which_srv:
        candidates.append(Path(which_srv))
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def ensure_lemonade_server_running(
    settings: Settings | None = None,
    *,
    timeout_sec: float = 25.0,
    cli_path: Path | None = None,
) -> bool:
    """Ensure local Lemonade Server (127.0.0.1:13305) is running; start LemonadeServer.exe detached if stopped."""
    cfg = settings or get_settings()
    api_url = assert_local_loopback_url(cfg.lemonade_api_url)
    health_url = f"{api_url}/health"

    def _is_up() -> bool:
        try:
            with httpx.Client(timeout=2.5, follow_redirects=False) as client:
                r = client.get(health_url)
                return r.status_code == 200
        except Exception:
            return False

    if _is_up():
        return True

    srv_exe = _find_lemonade_server_exe(cli_path)
    if srv_exe is None:
        return False

    with _LEMONADE_LAUNCH_LOCK:
        if _is_up():
            return True
        creation_flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            creation_flags |= subprocess.CREATE_NO_WINDOW
        if hasattr(subprocess, "DETACHED_PROCESS"):
            creation_flags |= subprocess.DETACHED_PROCESS
        try:
            subprocess.Popen(
                [str(srv_exe)],
                cwd=str(srv_exe.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=creation_flags,
                shell=False,
            )
        except OSError:
            return False

        deadline = time.perf_counter() + max(5.0, float(timeout_sec))
        while time.perf_counter() < deadline:
            time.sleep(0.5)
            if _is_up():
                return True
    return False


class LocalOnlyViolationError(PermissionError):
    """Raised when a non-loopback or cloud LLM endpoint is configured or requested."""


class LemonadeError(RuntimeError):
    """Raised when local Lemonade Server returns an unexpected HTTP or transport failure."""


@dataclass
class LemonadeHealthResult:
    healthy: bool
    status: str
    endpoint: str
    latency_ms: int | None = None
    loaded_models: list[str] = field(default_factory=list)
    version: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LemonadeModelInfo:
    id: str
    checkpoint: str | None = None
    recipe: str = "llamacpp"
    size_gb: float | None = None
    downloaded: bool = False
    loaded: bool = False
    supports_vision: bool = False
    supports_json: bool = True
    labels: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ChatCompletionResult:
    model_id: str
    content: str
    latency_ms: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    finish_reason: str | None = None
    cost_usd: float = 0.0
    raw_response: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UnloadResult:
    unloaded: bool
    method: str
    status_code: int | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VisionProbeResult:
    supported: bool
    status: str  # OK | BLOCKED_VLM_UNAVAILABLE | BLOCKED_VLM_UNSUPPORTED | ERROR
    model_id: str | None = None
    reason: str = ""
    latency_ms: int | None = None
    response_preview: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def assert_local_loopback_url(url: str) -> str:
    """Strictly verify that an LLM endpoint URL targets only local loopback."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise LocalOnlyViolationError(f"Unsupported LLM URL scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        raise LocalOnlyViolationError(
            f"Local-only policy violation: non-loopback LLM endpoint forbidden ({host!r}). "
            "Cloud LLM fallback is strictly disabled."
        )
    return url.rstrip("/")


def _infer_supports_vision(model_id: str, labels: list[str], raw: dict[str, Any]) -> bool:
    if raw.get("supports_vision") is True:
        return True
    lower_labels = {str(lbl).lower() for lbl in labels}
    if lower_labels & {"vision", "vlm", "multimodal", "image"}:
        return True
    mid_lower = model_id.lower()
    return any(kw in mid_lower for kw in _VISION_KEYWORDS)


def _generate_probe_png_base64() -> str:
    """Create a tiny deterministic 32x32 solid amber PNG in memory for VLM capability probing."""
    img = Image.new("RGB", (32, 32), color=(232, 168, 56))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class LemonadeClient:
    """Synchronous local-only client for Lemonade Server (`127.0.0.1:13305`)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_url: str | None = None,
        api_key: str | None = None,
        timeout_sec: float = 120.0,
        settings: Settings | None = None,
        http_client: httpx.Client | None = None,
        lemonade_cli_path: Path | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        if self._settings.allow_cloud_fallback:
            raise LocalOnlyViolationError(
                "allow_cloud_fallback=True is forbidden; Viral Factory AI Studio operates strictly local-only."
            )

        raw_base = base_url or self._settings.lemonade_base_url
        raw_api = api_url or self._settings.lemonade_api_url
        self.base_url = assert_local_loopback_url(raw_base)
        self.api_url = assert_local_loopback_url(raw_api)
        self._api_key = api_key if api_key is not None else self._settings.lemonade_api_key
        self._timeout_sec = timeout_sec
        self._external_client = http_client
        self._lemonade_cli_path = lemonade_cli_path or _DEFAULT_LEMONADE_CLI

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
    ) -> httpx.Response:
        assert_local_loopback_url(url)
        timeout = timeout_sec if timeout_sec is not None else self._timeout_sec
        if self._external_client is not None:
            return self._external_client.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=self._headers(),
                timeout=timeout,
            )
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            return client.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=self._headers(),
            )

    def health(self) -> LemonadeHealthResult:
        """Probe local Lemonade Server health and currently loaded models."""
        start = time.perf_counter()
        endpoint = f"{self.api_url}/health"
        try:
            resp = self._request("GET", endpoint, timeout_sec=10.0)
            latency_ms = int((time.perf_counter() - start) * 1000)
            if resp.status_code == 200:
                data = resp.json() if resp.content else {}
                loaded_raw = data.get("all_models_loaded") or data.get("loaded_models") or []
                loaded_models: list[str] = []
                for item in loaded_raw:
                    if isinstance(item, str):
                        loaded_models.append(item)
                    elif isinstance(item, dict) and item.get("model_name"):
                        loaded_models.append(str(item["model_name"]))
                if data.get("model_loaded") and str(data["model_loaded"]) not in loaded_models:
                    loaded_models.append(str(data["model_loaded"]))
                return LemonadeHealthResult(
                    healthy=True,
                    status=str(data.get("status") or "healthy"),
                    endpoint=endpoint,
                    latency_ms=latency_ms,
                    loaded_models=loaded_models,
                    version=str(data.get("version")) if data.get("version") else None,
                )

            # Fallback to OpenAI /v1/models check if /api/v1/health is absent
            fallback_url = f"{self.base_url}/models"
            resp2 = self._request("GET", fallback_url, timeout_sec=10.0)
            latency_ms = int((time.perf_counter() - start) * 1000)
            if resp2.status_code == 200:
                return LemonadeHealthResult(
                    healthy=True,
                    status="healthy",
                    endpoint=fallback_url,
                    latency_ms=latency_ms,
                )
            return LemonadeHealthResult(
                healthy=False,
                status="degraded",
                endpoint=endpoint,
                latency_ms=latency_ms,
                error=f"HTTP {resp.status_code} (fallback HTTP {resp2.status_code})",
            )
        except LocalOnlyViolationError:
            raise
        except (httpx.HTTPError, ValueError, OSError) as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            return LemonadeHealthResult(
                healthy=False,
                status="down",
                endpoint=endpoint,
                latency_ms=latency_ms,
                error=redact_secrets(str(exc)),
            )

    def list_models(self, *, show_all: bool = False) -> list[LemonadeModelInfo]:
        """List local Lemonade models (downloaded by default; optionally full registry)."""
        params = {"show_all": "true"} if show_all else None
        endpoints = [f"{self.api_url}/models", f"{self.base_url}/models"]
        last_err: str | None = None

        for url in endpoints:
            try:
                resp = self._request("GET", url, params=params, timeout_sec=15.0)
                if resp.status_code != 200:
                    last_err = f"HTTP {resp.status_code} from {url}"
                    continue
                payload = resp.json()
                raw_items = payload.get("data", []) if isinstance(payload, dict) else []
                models: list[LemonadeModelInfo] = []
                for item in raw_items:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    mid = str(item["id"])
                    labels_raw = item.get("labels") or []
                    labels = [str(x) for x in labels_raw] if isinstance(labels_raw, list) else []
                    # In Lemonade, GET /models without show_all returns downloaded models by default
                    if "downloaded" in item:
                        downloaded = bool(item["downloaded"])
                    else:
                        downloaded = not show_all
                    size_val = item.get("size") or item.get("size_gb")
                    size_gb = float(size_val) if isinstance(size_val, (int, float)) else None
                    models.append(
                        LemonadeModelInfo(
                            id=mid,
                            checkpoint=str(item["checkpoint"]) if item.get("checkpoint") else None,
                            recipe=str(item.get("recipe") or "llamacpp"),
                            size_gb=size_gb,
                            downloaded=downloaded,
                            loaded=bool(item.get("loaded", False)),
                            supports_vision=_infer_supports_vision(mid, labels, item),
                            supports_json=True,
                            labels=labels,
                            raw=item,
                        )
                    )
                return models
            except LocalOnlyViolationError:
                raise
            except (httpx.HTTPError, ValueError, OSError) as exc:
                last_err = redact_secrets(str(exc))

        raise LemonadeError(f"Failed to list Lemonade models: {last_err}")

    def get_downloaded_vision_models(self) -> list[LemonadeModelInfo]:
        """Return only models that are both downloaded locally and vision-capable."""
        try:
            models = self.list_models(show_all=False)
        except LemonadeError:
            return []
        return [m for m in models if m.downloaded and m.supports_vision]

    def ensure_server_running(self, timeout_sec: float = 25.0) -> bool:
        if self._external_client is not None:
            return True
        return ensure_lemonade_server_running(
            settings=self._settings,
            timeout_sec=timeout_sec,
            cli_path=self._lemonade_cli_path,
        )

    def ensure_model_loaded(
        self,
        model_name: str,
        *,
        ctx_size: int | None = None,
        unload_conflicts: bool = True,
    ) -> dict[str, Any]:
        """Ensure target local model is loaded in Lemonade with bounded context window for 8 GB VRAM."""
        if self._external_client is None:
            self.ensure_server_running()
        health = self.health()
        if not health.healthy:
            raise LemonadeError(f"Lemonade Server unreachable: {health.error or health.status}")

        loaded_lower = {m.lower() for m in health.loaded_models}
        if model_name.lower() in loaded_lower:
            return {"loaded": True, "already_loaded": True, "model_name": model_name}

        if unload_conflicts and health.loaded_models:
            self.unload_models()

        payload: dict[str, Any] = {"model_name": model_name}
        target_ctx = ctx_size if ctx_size is not None else getattr(self._settings, "lemonade_ctx_size", 8192)
        if target_ctx and "whisper" not in model_name.lower() and "sdxl" not in model_name.lower() and "sd-" not in model_name.lower():
            payload["ctx_size"] = int(target_ctx)

        resp = self._request("POST", f"{self.api_url}/load", json_body=payload, timeout_sec=120.0)
        if resp.status_code != 200:
            raise LemonadeError(f"Lemonade load failed for {model_name!r} (HTTP {resp.status_code}): {redact_secrets(resp.text[:250])}")
        return {"loaded": True, "already_loaded": False, "model_name": model_name}

    def chat_completion(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 2048,
        response_format: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
        images_b64: list[tuple[str, str]] | None = None,
        enable_thinking: bool = False,
        ctx_size: int | None = None,
    ) -> ChatCompletionResult:
        """Execute a local chat completion (text or multimodal base64 images) via Lemonade."""
        self.ensure_model_loaded(model, ctx_size=ctx_size)

        payload_messages = [dict(m) for m in messages]
        if images_b64:
            # Attach images as OpenAI-compatible image_url content parts to the last user message
            target_idx = None
            for idx in range(len(payload_messages) - 1, -1, -1):
                if payload_messages[idx].get("role") == "user":
                    target_idx = idx
                    break
            image_parts = [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64_data}"},
                }
                for mime, b64_data in images_b64
            ]
            if target_idx is None:
                payload_messages.append({"role": "user", "content": image_parts})
            else:
                existing = payload_messages[target_idx].get("content")
                if isinstance(existing, list):
                    payload_messages[target_idx]["content"] = [*existing, *image_parts]
                else:
                    payload_messages[target_idx]["content"] = [
                        {"type": "text", "text": str(existing or "")},
                        *image_parts,
                    ]

        body: dict[str, Any] = {
            "model": model,
            "messages": payload_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if not enable_thinking:
            body["enable_thinking"] = False
            body["reasoning_effort"] = "none"
            body["chat_template_kwargs"] = {"enable_thinking": False}
        if response_format is not None:
            body["response_format"] = response_format

        url = f"{self.base_url}/chat/completions"
        start = time.perf_counter()
        try:
            resp = self._request("POST", url, json_body=body, timeout_sec=timeout_sec)
            if resp.status_code == 400:
                body.pop("response_format", None)
                body.pop("enable_thinking", None)
                body.pop("reasoning_effort", None)
                body.pop("chat_template_kwargs", None)
                resp = self._request("POST", url, json_body=body, timeout_sec=timeout_sec)
        except LocalOnlyViolationError:
            raise
        except Exception as exc:
            raise LemonadeError(f"Lemonade chat_completion transport error: {redact_secrets(str(exc))}") from exc

        latency_ms = int((time.perf_counter() - start) * 1000)
        if resp.status_code != 200:
            err_preview = redact_secrets(resp.text[:400])
            raise LemonadeError(f"Lemonade chat_completion HTTP {resp.status_code}: {err_preview}")

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LemonadeError("Lemonade chat_completion returned empty choices list")

        choice0 = choices[0]
        message = choice0.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            # Join multimodal text parts if server returns structured list
            content_str = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        else:
            content_str = str(content or "")
        if not content_str.strip() and message.get("reasoning_content"):
            content_str = str(message.get("reasoning_content") or "")

        usage = data.get("usage") or {}
        return ChatCompletionResult(
            model_id=str(data.get("model") or model),
            content=content_str,
            latency_ms=latency_ms,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
            finish_reason=choice0.get("finish_reason"),
            cost_usd=0.0,  # Strictly local inference: $0 API cost
            raw_response=data,
        )

    def generate_image(
        self,
        prompt: str,
        *,
        model: str | None = None,
        size: str = "512x512",
        steps: int = 4,
        cfg_scale: float = 1.0,
        timeout_sec: float = 240.0,
        unload_llm_first: bool = True,
    ) -> dict[str, Any]:
        """Generate a local AI still image via Lemonade (`SDXL-Turbo`) respecting 8 GB VRAM."""
        if self._external_client is None:
            self.ensure_server_running()
        target_model = model or getattr(self._settings, "lemonade_image_model", "SDXL-Turbo")
        if unload_llm_first:
            try:
                health = self.health()
                for loaded_id in health.loaded_models:
                    if loaded_id.lower() != target_model.lower():
                        self.unload_models(loaded_id)
            except Exception:
                pass

        url = f"{self.api_url}/images/generations"
        payload = {
            "model": target_model,
            "prompt": prompt,
            "n": 1,
            "size": size,
            "steps": int(steps),
            "cfg_scale": float(cfg_scale),
            "response_format": "b64_json",
        }
        start = time.perf_counter()
        try:
            resp = self._request("POST", url, json_body=payload, timeout_sec=timeout_sec)
        except LocalOnlyViolationError:
            raise
        except Exception as exc:
            raise LemonadeError(f"Lemonade image generation transport error: {redact_secrets(str(exc))}") from exc

        latency_ms = int((time.perf_counter() - start) * 1000)
        if resp.status_code != 200:
            raise LemonadeError(f"Lemonade image generation HTTP {resp.status_code}: {redact_secrets(resp.text[:320])}")

        data = resp.json()
        items = data.get("data") or []
        b64_str = str(items[0].get("b64_json") or "") if items else ""
        if not b64_str:
            raise LemonadeError("Lemonade image generation returned empty b64_json")
        raw_bytes = base64.b64decode(b64_str)
        return {
            "model_id": target_model,
            "image_bytes": raw_bytes,
            "output_format": str(data.get("output_format") or "png"),
            "latency_ms": latency_ms,
        }

    def transcribe_audio(
        self,
        audio_path: Path,
        *,
        model: str | None = None,
        language: str = "tr",
        timeout_sec: float = 120.0,
    ) -> dict[str, Any]:
        """Transcribe local audio file via Lemonade `Whisper-Large-v3-Turbo`."""
        if self._external_client is None:
            self.ensure_server_running()
        target_model = model or getattr(self._settings, "lemonade_whisper_model", "Whisper-Large-v3-Turbo")
        p = Path(audio_path)
        if not p.is_file():
            raise LemonadeError(f"Audio file not found: {p}")

        url = f"{self.api_url}/audio/transcriptions"
        assert_local_loopback_url(url)
        headers: dict[str, str] = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        start = time.perf_counter()
        try:
            with p.open("rb") as f:
                if self._external_client is not None:
                    resp = self._external_client.post(
                        url,
                        files={"file": (p.name, f, "audio/wav")},
                        data={"model": target_model, "language": language, "response_format": "verbose_json"},
                        headers=headers,
                        timeout=timeout_sec,
                    )
                else:
                    with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
                        resp = client.post(
                            url,
                            files={"file": (p.name, f, "audio/wav")},
                            data={"model": target_model, "language": language, "response_format": "verbose_json"},
                            headers=headers,
                        )
        except Exception as exc:
            raise LemonadeError(f"Lemonade transcription transport error: {redact_secrets(str(exc))}") from exc

        latency_ms = int((time.perf_counter() - start) * 1000)
        if resp.status_code != 200:
            raise LemonadeError(f"Lemonade transcription HTTP {resp.status_code}: {redact_secrets(resp.text[:320])}")

        payload = resp.json()
        return {
            "model_id": target_model,
            "latency_ms": latency_ms,
            "text": str(payload.get("text") or "").strip(),
            "language": payload.get("detected_language") or payload.get("language") or language,
            "language_probability": payload.get("detected_language_probability"),
            "segments": payload.get("segments") or [],
            "raw": payload,
        }

    def unload_models(self, model_name: str | None = None) -> UnloadResult:
        """Release VRAM from Lemonade via HTTP `/api/v1/unload` with local CLI fallback."""
        url = f"{self.api_url}/unload"
        body = {"model_name": model_name} if model_name else {}
        http_err = ""
        try:
            resp = self._request("POST", url, json_body=body, timeout_sec=20.0)
            if 200 <= resp.status_code < 300:
                return UnloadResult(
                    unloaded=True,
                    method="http_api",
                    status_code=resp.status_code,
                    detail=resp.text[:240] if resp.text else "ok",
                )
            http_err = f"HTTP {resp.status_code}: {redact_secrets(resp.text[:200])}"
        except LocalOnlyViolationError:
            raise
        except (httpx.HTTPError, ValueError, OSError) as exc:
            http_err = redact_secrets(str(exc))

        # CLI fallback: F:\bin\lemonade.exe --no-discovery unload (no shell=True)
        cli_exe: str | None = None
        if self._lemonade_cli_path.exists():
            cli_exe = str(self._lemonade_cli_path)
        else:
            cli_exe = shutil.which("lemonade")

        if not cli_exe:
            return UnloadResult(
                unloaded=False,
                method="failed",
                detail=f"HTTP unload failed ({http_err}); lemonade CLI not found.",
            )

        cmd = [cli_exe, "--no-discovery", "unload"]
        if model_name:
            cmd.append(model_name)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=25,
                shell=False,
                check=False,
            )
            if proc.returncode == 0:
                return UnloadResult(
                    unloaded=True,
                    method="cli_fallback",
                    status_code=0,
                    detail=(proc.stdout or proc.stderr or "cli unload ok").strip()[:240],
                )
            return UnloadResult(
                unloaded=False,
                method="cli_fallback_failed",
                status_code=proc.returncode,
                detail=f"HTTP ({http_err}); CLI rc={proc.returncode}: {(proc.stderr or proc.stdout).strip()[:200]}",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return UnloadResult(
                unloaded=False,
                method="cli_fallback_error",
                detail=f"HTTP ({http_err}); CLI exception: {redact_secrets(str(exc))}",
            )

    def test_vision_capability(self, model_id: str | None = None) -> VisionProbeResult:
        """Honestly probe whether a downloaded local VLM can accept image_url base64 input.

        Never fabricates vision support: if no downloaded vision model exists, immediately returns
        `supported=False, status='BLOCKED_VLM_UNAVAILABLE'`.
        """
        try:
            downloaded_models = self.list_models(show_all=False)
        except LemonadeError as exc:
            return VisionProbeResult(
                supported=False,
                status="BLOCKED_VLM_UNAVAILABLE",
                model_id=model_id,
                reason=f"Unable to query local Lemonade models: {exc}",
            )

        downloaded_map = {m.id: m for m in downloaded_models if m.downloaded}
        candidate_id = model_id or (self._settings.lemonade_vision_model or None)

        if candidate_id is None:
            vlm_models = [m for m in downloaded_map.values() if m.supports_vision]
            if not vlm_models:
                return VisionProbeResult(
                    supported=False,
                    status="BLOCKED_VLM_UNAVAILABLE",
                    model_id=None,
                    reason=(
                        "No downloaded vision-capable model (VLM) found in local Lemonade Server. "
                        "Visual QC cannot inspect frames until a local VLM is installed."
                    ),
                )
            candidate = vlm_models[0]
        else:
            candidate = downloaded_map.get(candidate_id)
            if candidate is None:
                return VisionProbeResult(
                    supported=False,
                    status="BLOCKED_VLM_UNAVAILABLE",
                    model_id=candidate_id,
                    reason=f"Requested VLM {candidate_id!r} is not downloaded in local Lemonade Server.",
                )
            if not candidate.supports_vision:
                return VisionProbeResult(
                    supported=False,
                    status="BLOCKED_VLM_UNSUPPORTED",
                    model_id=candidate.id,
                    reason=f"Model {candidate.id!r} is text-only and does not advertise vision capability.",
                )

        # Send a real tiny generated PNG to verify multimodal endpoint acceptance
        png_b64 = _generate_probe_png_base64()
        try:
            res = self.chat_completion(
                model=candidate.id,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            'Respond ONLY with JSON {"color":"<dominant_color>"} describing this image.'
                        ),
                    }
                ],
                temperature=0.0,
                max_tokens=64,
                timeout_sec=30.0,
                images_b64=[("image/png", png_b64)],
            )
            return VisionProbeResult(
                supported=True,
                status="OK",
                model_id=candidate.id,
                reason="Local VLM accepted multimodal image_url payload successfully.",
                latency_ms=res.latency_ms,
                response_preview=res.content[:200],
            )
        except LemonadeError as exc:
            return VisionProbeResult(
                supported=False,
                status="BLOCKED_VLM_UNSUPPORTED",
                model_id=candidate.id,
                reason=f"Vision probe rejected by Lemonade: {exc}",
            )
