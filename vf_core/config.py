"""Centralized typed configuration for Viral Factory AI Studio.

All secrets are loaded from environment or the Windows DPAPI encrypted vault;
never hardcoded in source code or logs.
"""

from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_app_root() -> Path:
    explicit = os.environ.get("VF_APP_ROOT")
    if explicit:
        return Path(explicit)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "ViralFactoryAI"
    return Path(__file__).resolve().parent.parent


def _resolve_env_file() -> str:
    explicit_env = os.environ.get("VF_ENV_FILE")
    if explicit_env:
        return explicit_env
    return str(_default_app_root() / ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VF_",
        env_file=_resolve_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "production"
    app_root: Path = Field(default_factory=_default_app_root)
    media_root: Path | None = None
    timezone: str = "Europe/Istanbul"

    # Control Plane API (strictly loopback by default)
    api_host: str = "127.0.0.1"
    api_port: int = 8787
    studio_origin: str = "http://127.0.0.1:8787"

    # Auth & signing
    local_api_token: str = ""
    worker_hmac_secret: str = ""
    secrets_key_ref: str = "dpapi:viralfactory-master"

    # PostgreSQL (isolated local port 5435)
    database_url: str = ""
    pg_host: str = "127.0.0.1"
    pg_port: int = 5435
    pg_db: str = "viralfactory"
    pg_user: str = "viralfactory"
    pg_password: str = ""

    # n8n self-hosted orchestrator
    n8n_url: str = "http://127.0.0.1:5678"
    n8n_api_key: str = ""
    n8n_encryption_key: str = ""
    n8n_webhook_secret: str = ""

    # Existing Lemonade Server (read-only consumption; cloud fallback strictly disabled)
    lemonade_base_url: str = "http://127.0.0.1:13305/v1"
    lemonade_api_url: str = "http://127.0.0.1:13305/api/v1"
    lemonade_api_key: str = ""
    lemonade_default_model: str = "Gemma-4-12B-it-GGUF"
    lemonade_vision_model: str = "Gemma-4-12B-it-GGUF"
    lemonade_whisper_model: str = "Whisper-Large-v3-Turbo"
    lemonade_image_model: str = "SDXL-Turbo"
    lemonade_upscale_model: str = "RealESRGAN-x4plus"
    lemonade_ctx_size: int = 8192
    allow_cloud_fallback: bool = False

    # Portable media engines
    blender_bin: str = ""
    ffmpeg_bin: str = ""
    ffprobe_bin: str = ""
    comfyui_url: str = ""

    # Hardware guardrails (RTX 3060 Ti 8 GB VRAM)
    gpu_max_vram_mb: int = 7400
    gpu_max_temp_c: int = 83
    min_free_disk_gb: float = 10.0

    # Publishing safety defaults (LIVE PUBLISHING OFF BY DEFAULT)
    global_publish_kill_switch: bool = True
    default_publish_mode: str = "LOCAL_DRAFT"
    publish_transport: str = "real"  # "real" | "fake"
    block_outbound_publish_network: bool = False

    # Optional official OAuth client configuration (user-provided)
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    youtube_redirect_uri: str = "http://127.0.0.1:8787/api/v1/accounts/youtube/callback"

    instagram_app_id: str = ""
    instagram_app_secret: str = ""
    instagram_redirect_uri: str = "http://127.0.0.1:8787/api/v1/accounts/instagram/callback"

    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_redirect_uri: str = "http://127.0.0.1:8787/api/v1/accounts/tiktok/callback"

    @property
    def resolved_media_root(self) -> Path:
        if self.media_root:
            return Path(self.media_root)
        return self.app_root / "media"

    @property
    def data_root(self) -> Path:
        return self.app_root / "data"

    @property
    def secrets_dir(self) -> Path:
        return self.data_root / "secrets"

    @property
    def resolved_secrets_dir(self) -> Path:
        return self.secrets_dir

    @property
    def logs_dir(self) -> Path:
        return self.data_root / "logs"

    @property
    def backups_dir(self) -> Path:
        return self.data_root / "backups"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        pw = f":{self.pg_password}" if self.pg_password else ""
        return f"postgresql+psycopg://{self.pg_user}{pw}@{self.pg_host}:{self.pg_port}/{self.pg_db}"

    @property
    def resolved_blender_bin(self) -> Path:
        if self.blender_bin:
            return Path(self.blender_bin)
        portable = self.app_root / "runtime" / "blender" / "blender.exe"
        if portable.is_file():
            return portable
        if os.name == "nt":
            local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
            for folder in (local / "ViralFactoryAI/runtime/blender", local / "Microsoft/WinGet/Links", Path("C:/ffmpeg/bin"), Path("C:/Program Files/ffmpeg/bin")):
                found = folder / "blender.exe"
                if found.is_file():
                    return found
        which = shutil.which("blender")
        if which:
            return Path(which)
        if os.name == "nt":
            base = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation"
            for folder in sorted(base.glob("Blender *"), reverse=True):
                if (folder / "blender.exe").is_file():
                    return folder / "blender.exe"
            for ver in ("4.5", "4.4", "4.3", "4.2"):
                cand = Path(rf"C:\Program Files\Blender Foundation\Blender {ver}\blender.exe")
                if cand.is_file():
                    return cand
        return portable

    @property
    def resolved_ffmpeg_bin(self) -> Path:
        if self.ffmpeg_bin:
            return Path(self.ffmpeg_bin)
        portable = self.app_root / "runtime" / "ffmpeg" / "bin" / "ffmpeg.exe"
        if portable.is_file():
            return portable
        if os.name == "nt":
            local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
            for folder in (local / "ViralFactoryAI/runtime/ffmpeg/bin", local / "Microsoft/WinGet/Links", Path("C:/ffmpeg/bin"), Path("C:/Program Files/ffmpeg/bin")):
                found = folder / "ffmpeg.exe"
                if found.is_file():
                    return found
        which = shutil.which("ffmpeg")
        if which:
            return Path(which)
        return portable

    @property
    def resolved_ffprobe_bin(self) -> Path:
        if self.ffprobe_bin:
            return Path(self.ffprobe_bin)
        portable = self.app_root / "runtime" / "ffmpeg" / "bin" / "ffprobe.exe"
        if portable.is_file():
            return portable
        if os.name == "nt":
            local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
            for folder in (local / "ViralFactoryAI/runtime/ffmpeg/bin", local / "Microsoft/WinGet/Links", Path("C:/ffmpeg/bin"), Path("C:/Program Files/ffmpeg/bin")):
                found = folder / "ffprobe.exe"
                if found.is_file():
                    return found
        which = shutil.which("ffprobe")
        if which:
            return Path(which)
        return portable


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
