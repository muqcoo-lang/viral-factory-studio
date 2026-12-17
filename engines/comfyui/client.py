"""Local-only ComfyUI HTTP & WebSocket Client with Zero-Trust Node Allowlist and Safetensors-Only Guard (VID-07).

Security invariants:
1. Loopback-only: strictly requires ``127.0.0.1`` or ``localhost`` (default port 8188); blocks any cloud/LAN endpoint.
2. Default-deny node allowlist: only explicitly audited offline ComfyUI core nodes may execute; any paid,
   partner, cloud API, HTTP, download, or arbitrary-code-exec node is rejected with ``ComfyUISecurityError``.
3. Safetensors-only weight policy: every checkpoint, LoRA, VAE, UNet, or ControlNet file input MUST end with
   ``.safetensors`` and contain no traversal/absolute path tokens (blocks pickle-based ``.ckpt``/``.pt``/``.bin`` RCE).
4. Honest availability reporting: raises ``ComfyUIUnavailableError`` (``blocker_code="BLK-03"``) when ComfyUI
   is unconfigured or not running locally — never mocks outputs.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from vf_core.config import get_settings
from vf_core.security import SecurityError, safe_resolve_under, validate_outbound_url

MAX_WORKFLOW_NODES = 64

ALLOWED_COMFYUI_NODE_TYPES: frozenset[str] = frozenset(
    {
        "CheckpointLoaderSimple",
        "UNETLoader",
        "CLIPLoader",
        "DualCLIPLoader",
        "VAELoader",
        "LoraLoader",
        "LoraLoaderModelOnly",
        "ControlNetLoader",
        "ControlNetApply",
        "ControlNetApplyAdvanced",
        "CLIPTextEncode",
        "CLIPSetLastLayer",
        "ConditioningCombine",
        "ConditioningAverage",
        "ConditioningConcat",
        "ConditioningSetArea",
        "EmptyLatentImage",
        "EmptySD3LatentImage",
        "LatentUpscale",
        "LatentUpscaleBy",
        "KSampler",
        "KSamplerAdvanced",
        "SamplerCustom",
        "VAEDecode",
        "VAEEncode",
        "VAEDecodeTiled",
        "VAEEncodeTiled",
        "LoadImage",
        "SaveImage",
        "PreviewImage",
        "ImageScale",
        "ImageScaleBy",
        "ImageCrop",
        "ImageBlend",
        "ImageSharpen",
        "ImageBatch",
        "ADE_LoadAnimateDiffModel",
        "ADE_ApplyAnimateDiffModelSimple",
        "ADE_UseEvolvedSampling",
        "VHS_VideoCombine",
    }
)

_DENIED_NODE_TOKENS = (
    "openai",
    "anthropic",
    "claude",
    "gemini",
    "google",
    "runway",
    "kling",
    "luma",
    "pika",
    "midjourney",
    "stabilityapi",
    "replicate",
    "fal",
    "bfl",
    "partner",
    "cloud",
    "api",
    "eval",
    "exec",
    "python",
    "shell",
    "bash",
    "cmd",
    "subprocess",
    "powershell",
    "download",
    "http",
    "webhook",
    "url",
    "pickle",
    "remote",
    "billing",
    "paid",
)

_MODEL_INPUT_KEYS: frozenset[str] = frozenset(
    {
        "ckpt_name",
        "lora_name",
        "vae_name",
        "unet_name",
        "clip_name",
        "clip_name1",
        "clip_name2",
        "model_name",
        "control_net_name",
        "upscale_model",
    }
)

BLOCKED_MODEL_EXTENSIONS: frozenset[str] = frozenset(
    {".ckpt", ".pt", ".pth", ".bin", ".pkl", ".pickle", ".joblib", ".py", ".exe", ".dll", ".ps1", ".bat"}
)

_SAFE_MODEL_REL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/]{0,190}\.safetensors$", re.IGNORECASE)


class ComfyUIError(RuntimeError):
    """Base error for local ComfyUI operations."""


class ComfyUISecurityError(ComfyUIError, SecurityError):
    """Raised when a workflow violates node allowlist, safetensors-only, or loopback security rules."""


class ComfyUIUnavailableError(ComfyUIError):
    """Raised honestly when local ComfyUI is not configured or not reachable (BLK-03)."""

    def __init__(self, message: str, *, blocker_code: str = "BLK-03") -> None:
        super().__init__(message)
        self.blocker_code = blocker_code


def validate_safetensors_filename(value: str, *, field_name: str = "model") -> str:
    """Strictly validate that a model weight filename is a relative ``.safetensors`` file without traversal."""
    if not isinstance(value, str) or not value.strip():
        raise ComfyUISecurityError(f"{field_name} filename must be a non-empty string")
    raw = value.strip()
    if "\\" in raw or ".." in raw or raw.startswith("/") or ":" in raw or "\x00" in raw:
        raise ComfyUISecurityError(f"Path traversal or absolute path blocked in {field_name}: {raw!r}")
    lowered = raw.lower()
    for bad_ext in BLOCKED_MODEL_EXTENSIONS:
        if lowered.endswith(bad_ext):
            raise ComfyUISecurityError(
                f"Unsafe model format blocked for {field_name} ({bad_ext}): only .safetensors weights are permitted"
            )
    if not _SAFE_MODEL_REL_RE.fullmatch(raw):
        raise ComfyUISecurityError(
            f"Model weight {raw!r} for {field_name} must be a safe relative .safetensors filename"
        )
    return raw


def validate_comfyui_workflow(workflow: dict[str, Any]) -> None:
    """Audit a ComfyUI API prompt graph against default-deny node allowlist & safetensors policy."""
    if not isinstance(workflow, dict) or not workflow:
        raise ComfyUISecurityError("ComfyUI workflow must be a non-empty JSON object mapping node IDs to specs")
    if len(workflow) > MAX_WORKFLOW_NODES:
        raise ComfyUISecurityError(
            f"ComfyUI workflow has {len(workflow)} nodes, exceeding safe maximum {MAX_WORKFLOW_NODES}"
        )

    for node_id, node_spec in workflow.items():
        if not isinstance(node_spec, dict):
            raise ComfyUISecurityError(f"Node '{node_id}' must be a JSON object")
        class_type = node_spec.get("class_type")
        if not isinstance(class_type, str) or not class_type.strip():
            raise ComfyUISecurityError(f"Node '{node_id}' missing string class_type")

        ct_clean = class_type.strip()
        ct_lower = ct_clean.lower()
        for bad_tok in _DENIED_NODE_TOKENS:
            if bad_tok in ct_lower:
                raise ComfyUISecurityError(
                    f"Blocked forbidden/cloud/exec ComfyUI node '{ct_clean}' (matched token {bad_tok!r})"
                )
        if ct_clean not in ALLOWED_COMFYUI_NODE_TYPES:
            raise ComfyUISecurityError(
                f"ComfyUI node type '{ct_clean}' is not in the audited local-only allowlist"
            )

        inputs = node_spec.get("inputs", {})
        if not isinstance(inputs, dict):
            raise ComfyUISecurityError(f"Node '{node_id}' inputs must be an object")

        for k, v in inputs.items():
            key_lower = str(k).lower()
            if isinstance(v, str):
                # Explicitly validate known model/weight keys
                if key_lower in _MODEL_INPUT_KEYS:
                    validate_safetensors_filename(v, field_name=f"{node_id}.{k}")
                else:
                    # Also block unsafe model extensions smuggled in arbitrary string inputs
                    v_low = v.strip().lower()
                    for bad_ext in BLOCKED_MODEL_EXTENSIONS:
                        if v_low.endswith(bad_ext):
                            raise ComfyUISecurityError(
                                f"Disallowed binary/pickle weight reference {v!r} in {node_id}.{k}"
                            )
                    if "http://" in v_low or "https://" in v_low or "file://" in v_low:
                        raise ComfyUISecurityError(
                            f"External URL reference blocked inside ComfyUI node input {node_id}.{k}"
                        )


def _validate_loopback_comfyui_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        raise ComfyUIUnavailableError(
            "ComfyUI URL is not configured (set VF_COMFYUI_URL=http://127.0.0.1:8188 after installing local ComfyUI)."
        )
    parsed = urlparse(cleaned)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
        raise ComfyUISecurityError(
            f"ComfyUI client strictly requires a local loopback HTTP endpoint (127.0.0.1/localhost), got: {cleaned!r}"
        )
    try:
        validate_outbound_url(cleaned, allow_local_service=True)
    except SecurityError as exc:
        raise ComfyUISecurityError(str(exc)) from exc
    return cleaned


class ComfyUIClient:
    """Hardened loopback-only ComfyUI HTTP & WebSocket client."""

    def __init__(self, base_url: str | None = None, *, timeout_sec: float = 15.0) -> None:
        raw = base_url if base_url is not None else get_settings().comfyui_url
        self._raw_url = (raw or "").strip()
        self.base_url: str | None = _validate_loopback_comfyui_url(self._raw_url) if self._raw_url else None
        self.timeout_sec = float(timeout_sec)

    def _require_configured_url(self) -> str:
        if not self.base_url:
            raise ComfyUIUnavailableError(
                "Local ComfyUI is not configured or installed (BLK-03). Procedural Blender 3D and 2D engines remain active."
            )
        return self.base_url

    def health_check(self) -> dict[str, Any]:
        """Non-throwing health check against ``GET /system_stats``."""
        if not self.base_url:
            return {
                "available": False,
                "status": "unconfigured",
                "blocker_code": "BLK-03",
                "endpoint": None,
                "error": "ComfyUI URL not configured",
            }
        try:
            with httpx.Client(timeout=min(5.0, self.timeout_sec)) as client:
                resp = client.get(f"{self.base_url}/system_stats")
                if resp.status_code == 200:
                    return {
                        "available": True,
                        "status": "healthy",
                        "blocker_code": None,
                        "endpoint": self.base_url,
                        "system_stats": resp.json(),
                    }
                return {
                    "available": False,
                    "status": "down",
                    "blocker_code": "BLK-03",
                    "endpoint": self.base_url,
                    "error": f"HTTP {resp.status_code}",
                }
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return {
                "available": False,
                "status": "unavailable",
                "blocker_code": "BLK-03",
                "endpoint": self.base_url,
                "error": str(exc),
            }

    def require_available(self) -> dict[str, Any]:
        """Verify local ComfyUI is alive or raise ``ComfyUIUnavailableError``."""
        health = self.health_check()
        if not health["available"]:
            raise ComfyUIUnavailableError(
                f"Local ComfyUI is unavailable at {health.get('endpoint') or '<unconfigured>'}: "
                f"{health.get('error') or 'not running'}",
                blocker_code="BLK-03",
            )
        return health

    def validate_workflow(self, workflow: dict[str, Any]) -> None:
        validate_comfyui_workflow(workflow)

    def queue_prompt(
        self,
        workflow: dict[str, Any],
        *,
        client_id: str | None = None,
    ) -> tuple[str, str]:
        """Validate workflow strictly and submit to local ComfyUI ``POST /prompt``."""
        validate_comfyui_workflow(workflow)
        url = self._require_configured_url()
        cid = client_id or str(uuid.uuid4())
        payload = {"prompt": workflow, "client_id": cid}
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.post(f"{url}/prompt", json=payload)
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPError as exc:
            raise ComfyUIUnavailableError(f"Failed to submit prompt to local ComfyUI at {url}: {exc}") from exc

        prompt_id = str(body.get("prompt_id") or "")
        if not prompt_id:
            raise ComfyUIError(f"ComfyUI /prompt response missing prompt_id: {body}")
        return prompt_id, cid

    def get_queue(self) -> dict[str, Any]:
        """Fetch live queue state from ``GET /queue``."""
        url = self._require_configured_url()
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.get(f"{url}/queue")
                resp.raise_for_status()
                return dict(resp.json())
        except httpx.HTTPError as exc:
            raise ComfyUIUnavailableError(f"Failed to query ComfyUI /queue at {url}: {exc}") from exc

    def get_history(self, prompt_id: str) -> dict[str, Any]:
        """Fetch execution history & output descriptors from ``GET /history/{prompt_id}``."""
        if not re.fullmatch(r"[A-Za-z0-9_\-]{4,128}", prompt_id):
            raise ComfyUISecurityError(f"Invalid prompt_id: {prompt_id!r}")
        url = self._require_configured_url()
        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.get(f"{url}/history/{prompt_id}")
                resp.raise_for_status()
                return dict(resp.json())
        except httpx.HTTPError as exc:
            raise ComfyUIUnavailableError(f"Failed to query ComfyUI /history/{prompt_id}: {exc}") from exc

    def wait_for_completion(
        self,
        prompt_id: str,
        *,
        client_id: str,
        timeout_sec: float = 300.0,
        progress_cb: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Listen on ComfyUI WebSocket ``/ws`` for real-time progress and return final history entry."""
        url = self._require_configured_url()
        ws_url = url.replace("http://", "ws://", 1) + f"/ws?clientId={client_id}"
        deadline = time.monotonic() + timeout_sec

        try:
            from websockets.sync.client import connect as ws_connect

            with ws_connect(ws_url, open_timeout=10, close_timeout=5) as ws:
                while time.monotonic() < deadline:
                    try:
                        raw_msg = ws.recv(timeout=2.0)
                    except TimeoutError:
                        hist = self.get_history(prompt_id)
                        if prompt_id in hist:
                            return dict(hist[prompt_id])
                        continue
                    if isinstance(raw_msg, bytes):
                        continue
                    msg = json.loads(raw_msg)
                    m_type = msg.get("type")
                    data = msg.get("data", {})
                    if m_type == "progress" and progress_cb is not None:
                        progress_cb(
                            {
                                "value": data.get("value"),
                                "max": data.get("max"),
                                "node": data.get("node"),
                            }
                        )
                    elif m_type == "execution_error" and data.get("prompt_id") == prompt_id:
                        raise ComfyUIError(f"ComfyUI execution error: {data.get('exception_message')}")
                    elif m_type == "executing" and data.get("prompt_id") == prompt_id and data.get("node") is None:
                        hist = self.get_history(prompt_id)
                        if prompt_id in hist:
                            return dict(hist[prompt_id])
        except ComfyUIError:
            raise
        except (ImportError, OSError, ValueError, RuntimeError):
            # Clean HTTP history polling fallback if WS library or connection drops mid-run
            while time.monotonic() < deadline:
                hist = self.get_history(prompt_id)
                if prompt_id in hist:
                    return dict(hist[prompt_id])
                time.sleep(1.5)

        raise ComfyUIError(f"Timed out waiting for ComfyUI prompt {prompt_id} after {timeout_sec}s")

    def download_output(
        self,
        *,
        filename: str,
        dest_dir: Path,
        subfolder: str = "",
        folder_type: str = "output",
    ) -> Path:
        """Download a generated image/video safely from local ComfyUI ``GET /view``."""
        url = self._require_configured_url()
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            raise ComfyUISecurityError(f"Unsafe ComfyUI output filename blocked: {filename!r}")
        if folder_type not in ("output", "temp", "input"):
            raise ComfyUISecurityError(f"Invalid ComfyUI folder_type: {folder_type!r}")

        dest_dir = Path(dest_dir).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = safe_resolve_under(dest_dir, filename)
        tmp_path = dest_path.with_name(dest_path.name + ".tmp")

        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                resp = client.get(
                    f"{url}/view",
                    params={"filename": filename, "subfolder": subfolder, "type": folder_type},
                )
                resp.raise_for_status()
                tmp_path.write_bytes(resp.content)
        except httpx.HTTPError as exc:
            raise ComfyUIUnavailableError(f"Failed downloading ComfyUI output {filename}: {exc}") from exc

        os.replace(tmp_path, dest_path)
        return dest_path
