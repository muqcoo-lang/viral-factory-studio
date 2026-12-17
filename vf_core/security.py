"""Zero-Trust security primitives for Viral Factory AI Studio.

Includes:
- Windows DPAPI (CryptProtectData / CryptUnprotectData) user-scoped encrypted secret store
- HMAC-SHA256 webhook / orchestrator request signing & replay window verification
- Secret redaction for logs, errors, and telemetry
- Safe path canonicalization against traversal and symlink escapes
- SSRF defense with explicit local allowlist & private/metadata IP blocking
- Untrusted external text sanitization (prompt-injection boundary tagging)
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import Fernet


class SecurityError(Exception):
    """Raised when a security boundary is violated."""


# --- Windows DPAPI Secret Vault ---


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(raw: bytes) -> bytes:
    if os.name != "nt":
        raise SecurityError("Windows DPAPI is required on Windows hosts; plaintext fallback is forbidden.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_wchar_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    blob_in = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    blob_out = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x01 (current user scope, no UI prompt)
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "ViralFactoryAI",
        None,
        None,
        None,
        0x01,
        ctypes.byref(blob_out),
    ):
        raise SecurityError("Windows DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(cipher: bytes) -> bytes:
    if os.name != "nt":
        raise SecurityError("Windows DPAPI is required on Windows hosts; plaintext fallback is forbidden.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    blob_in = _DATA_BLOB(len(cipher), ctypes.create_string_buffer(cipher, len(cipher)))
    blob_out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(blob_out),
    ):
        raise SecurityError("Windows DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


class SecretVault:
    """User-scoped encrypted secret store backed by Windows DPAPI + Fernet."""

    def __init__(self, secrets_dir: Path) -> None:
        self.secrets_dir = secrets_dir
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        self.vault_path = self.secrets_dir / "vault.dpapi"
        self.key_path = self.secrets_dir / "master.key.dpapi"

    def _get_or_create_fernet(self) -> Fernet:
        if self.key_path.exists():
            raw_key = _dpapi_unprotect(self.key_path.read_bytes())
        else:
            raw_key = Fernet.generate_key()
            tmp = self.key_path.with_suffix(".tmp")
            tmp.write_bytes(_dpapi_protect(raw_key))
            tmp.replace(self.key_path)
        return Fernet(raw_key)

    def _load_all(self) -> dict[str, str]:
        if not self.vault_path.exists():
            return {}
        fernet = self._get_or_create_fernet()
        decrypted = fernet.decrypt(self.vault_path.read_bytes())
        data = json.loads(decrypted.decode("utf-8"))
        if not isinstance(data, dict):
            raise SecurityError("Corrupted secret vault format")
        return {str(k): str(v) for k, v in data.items()}

    def _save_all(self, data: dict[str, str]) -> None:
        fernet = self._get_or_create_fernet()
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        encrypted = fernet.encrypt(payload)
        tmp = self.vault_path.with_suffix(".tmp")
        tmp.write_bytes(encrypted)
        tmp.replace(self.vault_path)

    def set_secret(self, ref_id: str, value: str) -> str:
        if not re.fullmatch(r"[a-zA-Z0-9._:-]{3,128}", ref_id):
            raise SecurityError("Invalid secret reference ID")
        data = self._load_all()
        data[ref_id] = value
        self._save_all(data)
        return ref_id

    def get_secret(self, ref_id: str) -> str | None:
        return self._load_all().get(ref_id)

    def delete_secret(self, ref_id: str) -> bool:
        data = self._load_all()
        if ref_id not in data:
            return False
        del data[ref_id]
        self._save_all(data)
        return True

    def list_refs(self) -> list[str]:
        return sorted(self._load_all().keys())


# --- Constant-Time Token & HMAC Signing with Replay Protection ---


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def verify_bearer_token(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def sign_hmac_request(
    secret: str,
    timestamp: str,
    body: bytes,
    *,
    nonce: str | None = None,
    method: str | None = None,
    path: str | None = None,
) -> str:
    """Compute HMAC-SHA256 over canonical timestamp + nonce + method + path + body."""
    if nonce is not None or method is not None or path is not None:
        canonical_prefix = f"{timestamp}.{nonce or ''}.{(method or '').upper()}.{path or ''}.".encode()
    else:
        canonical_prefix = f"{timestamp}.".encode()
    msg = canonical_prefix + body
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_hmac_request(
    secret: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    max_skew_seconds: int = 300,
    seen_nonces: set[str] | dict[str, float] | None = None,
    nonce: str | None = None,
    *,
    method: str | None = None,
    path: str | None = None,
    require_nonce: bool = False,
) -> bool:
    if not secret or not timestamp or not signature:
        return False
    if require_nonce and not (nonce and nonce.strip()):
        return False
    try:
        ts_val = int(timestamp)
    except ValueError:
        return False
    now = int(time.time())
    if abs(now - ts_val) > max_skew_seconds:
        return False
    if nonce and seen_nonces is not None:
        if nonce in seen_nonces:
            return False
    expected = sign_hmac_request(
        secret,
        timestamp,
        body,
        nonce=nonce if (method is not None or path is not None or require_nonce) else None,
        method=method,
        path=path,
    )
    valid = hmac.compare_digest(signature.lower(), expected.lower())
    if valid and nonce and seen_nonces is not None:
        if isinstance(seen_nonces, dict):
            seen_nonces[nonce] = float(now + max_skew_seconds)
        else:
            seen_nonces.add(nonce)
    return valid


# --- Secret Redaction ---

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE),
    re.compile(r"(X-VF-(?:Token|Signature|Webhook-Secret)\s*[:=]\s*)([^\s,;'\"]+)", re.IGNORECASE),
    re.compile(r"([a-z][a-z0-9+\-.]*://[^:\s/@]+:)([^@\s/]+)(@)", re.IGNORECASE),
    re.compile(r"(ya29\.[A-Za-z0-9_\-]+)"),
    re.compile(r"(EAAG[A-Za-z0-9]+|IGQ[A-Za-z0-9_\-]+)"),
    re.compile(r"(sk-(?:ant-|or-v1-|proj-)?[A-Za-z0-9_\-]{16,})"),
    re.compile(r"(sk_[A-Za-z0-9]{16,})"),
    re.compile(r"(AIza[0-9A-Za-z_\-]{20,})"),
    re.compile(r"(\b\d{6,12}:[A-Za-z0-9_\-]{20,}\b)"),
    re.compile(r"(bot\d{6,12}:[A-Za-z0-9_\-]{20,})", re.IGNORECASE),
    re.compile(
        r'("(?:access_token|refresh_token|client_secret|api_key|password|token|authorization|secret|encryption_key|webhook_secret)"\s*:\s*")([^"]+)(")',
        re.IGNORECASE,
    ),
    re.compile(
        r"('(?:access_token|refresh_token|client_secret|api_key|password|token|authorization|secret|encryption_key|webhook_secret)'\s*:\s*')([^']+)(')",
        re.IGNORECASE,
    ),
    re.compile(
        r"((?:VF_LOCAL_API_TOKEN|VF_WORKER_HMAC_SECRET|VF_PG_PASSWORD|VF_N8N_API_KEY|VF_N8N_ENCRYPTION_KEY|VF_N8N_WEBHOOK_SECRET|VF_LEMONADE_API_KEY|VF_YOUTUBE_CLIENT_SECRET|VF_INSTAGRAM_APP_SECRET|VF_TIKTOK_CLIENT_SECRET)=)([^\s\r\n]+)",
        re.IGNORECASE,
    ),
]


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    redacted = text
    for pat in _SECRET_PATTERNS:
        if pat.groups == 3:
            redacted = pat.sub(r"\1[REDACTED]\3", redacted)
        elif pat.groups == 2:
            redacted = pat.sub(r"\1[REDACTED]", redacted)
        else:
            redacted = pat.sub("[REDACTED]", redacted)
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(secret) >= 6:
                redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


# --- Path Traversal & Symlink Guard ---


def _is_link_or_junction(p: Path) -> bool:
    if p.is_symlink():
        return True
    is_junc = getattr(os.path, "isjunction", None)
    if callable(is_junc):
        try:
            return bool(is_junc(p))
        except OSError:
            return False
    return False


def safe_resolve_under(base_dir: Path, target: Path | str) -> Path:
    """Resolve target path and verify it stays strictly within base_dir without symlink/junction escape."""
    base_resolved = base_dir.resolve(strict=False)
    raw_target = Path(target)
    if raw_target.is_absolute():
        candidate = raw_target
    else:
        pre_cur = base_resolved
        for part in raw_target.parts:
            if part in ("", "."):
                continue
            if part == "..":
                raise SecurityError(f"Path traversal blocked: {target}")
            pre_cur = pre_cur / part
            if pre_cur.exists() and _is_link_or_junction(pre_cur):
                raise SecurityError(f"Symlink/junction escape blocked: {pre_cur}")
        candidate = base_resolved / raw_target
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise SecurityError(f"Path traversal blocked: {target}") from exc
    cur = base_resolved
    for part in resolved.relative_to(base_resolved).parts:
        cur = cur / part
        if cur.exists() and _is_link_or_junction(cur):
            raise SecurityError(f"Symlink/junction escape blocked: {cur}")
    return resolved


# --- SSRF Defense ---

_LOCAL_SERVICE_ALLOWLIST = {
    ("127.0.0.1", 13305),
    ("localhost", 13305),
    ("127.0.0.1", 11434),
    ("localhost", 11434),
    ("127.0.0.1", 5678),
    ("localhost", 5678),
    ("127.0.0.1", 8787),
    ("localhost", 8787),
    ("127.0.0.1", 8188),
    ("localhost", 8188),
    ("127.0.0.1", 8189),
    ("localhost", 8189),
}

_BLOCKED_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
}


def validate_outbound_url(
    url: str,
    *,
    allow_local_service: bool = False,
    allowed_hosts: set[str] | None = None,
) -> str:
    """Validate an outbound HTTP(S) URL against SSRF, metadata endpoints, CGNAT, and private networks."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SecurityError(f"Unsupported URL scheme: {parsed.scheme}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise SecurityError("URL missing hostname")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise SecurityError(f"Invalid URL port: {exc}") from exc

    if allow_local_service and (host, port) in _LOCAL_SERVICE_ALLOWLIST:
        return url

    if allowed_hosts is not None and host not in allowed_hosts:
        raise SecurityError(f"Host not in allowlist: {host}")

    if parsed.scheme != "https" and not allow_local_service:
        raise SecurityError("External outbound requests must use HTTPS")

    if host in ("localhost", "ip6-localhost", "metadata.google.internal", "metadata"):
        raise SecurityError(f"Blocked internal/metadata host: {host}")

    try:
        addr_infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SecurityError(f"DNS resolution failed for host: {host}") from exc

    for info in addr_infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        mapped = getattr(ip_obj, "ipv4_mapped", None)
        if (
            ip_obj in _BLOCKED_METADATA_IPS
            or not ip_obj.is_global
            or (mapped is not None and (mapped in _BLOCKED_METADATA_IPS or not mapped.is_global))
        ):
            raise SecurityError(f"SSRF blocked non-public IP {ip_str} for host {host}")
    return url


# --- Untrusted External Text Sanitization ---

_INJECTION_PATTERNS = [
    re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b"),
    re.compile(r"(?i)\bsystem\s*prompt\b"),
    re.compile(r"(?i)\bexecute\s+(?:shell|command|powershell|bash)\b"),
    re.compile(r"(?i)\bpublish\s+immediately\b"),
    re.compile(r"(?i)\bbypass\s+(?:qc|policy|approval|kill\s*switch)\b"),
]


def sanitize_untrusted_text(text: str, max_length: int = 2000) -> tuple[str, list[str]]:
    """Strip control characters, truncate, and flag prompt-injection patterns as untrusted data."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text or "").strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length] + "..."
    flags = [pat.pattern for pat in _INJECTION_PATTERNS if pat.search(cleaned)]
    return cleaned, flags


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 PKCE verifier and S256 code challenge."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge
