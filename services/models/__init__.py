"""Automatic AI Model & Storage Manager package."""

from services.models.model_manager import (
    MODEL_CATALOG,
    analyze_system_and_recommend,
    download_model,
    get_catalog_status,
    get_storage_root,
    scan_storage_drives,
    set_storage_root,
    verify_model_file,
)

__all__ = [
    "MODEL_CATALOG",
    "analyze_system_and_recommend",
    "download_model",
    "get_catalog_status",
    "get_storage_root",
    "scan_storage_drives",
    "set_storage_root",
    "verify_model_file",
]
