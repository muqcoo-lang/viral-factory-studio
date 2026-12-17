"""Global Pytest safety guardrails for Viral Factory AI Studio.

Prevents any test run from accidentally connecting to or mutating the live
local PostgreSQL ``viralfactory`` database unless explicitly permitted with
``VF_ALLOW_LIVE_DB_TESTS=1``.
"""

from __future__ import annotations

import os
import re
import pytest


def _is_live_viralfactory_dsn(dsn: str) -> bool:
    low = (dsn or "").strip().lower()
    if not low or low.startswith("sqlite"):
        return False
    return bool(re.search(r"/viralfactory(?:\?|$)", low))


def pytest_sessionstart(session: pytest.Session) -> None:
    if os.environ.get("VF_ALLOW_LIVE_DB_TESTS", "").strip() == "1":
        return
    for var_name in ("DATABASE_URL", "VF_DATABASE_URL"):
        val = os.environ.get(var_name, "")
        if _is_live_viralfactory_dsn(val):
            pytest.exit(
                f"SAFETY LOCK: {var_name} points to the live 'viralfactory' database. "
                "Use an isolated SQLite/test DB or set VF_ALLOW_LIVE_DB_TESTS=1 intentionally.",
                returncode=4,
            )


@pytest.fixture(autouse=True, scope="session")
def _guard_live_db_engine():
    """Defense-in-depth: block vf_core.db.init_engine against live viralfactory unless allowed."""
    if os.environ.get("VF_ALLOW_LIVE_DB_TESTS", "").strip() == "1":
        yield
        return

    from vf_core import db as db_mod

    orig_init_engine = db_mod.init_engine

    def _safe_init_engine(database_url: str | None = None, **kwargs):
        target = database_url or ""
        if not target:
            from vf_core.config import get_settings

            target = get_settings().resolved_database_url
        if _is_live_viralfactory_dsn(target):
            raise RuntimeError(
                "SAFETY LOCK: Refusing to initialize engine against live 'viralfactory' DB "
                "during pytest without VF_ALLOW_LIVE_DB_TESTS=1."
            )
        return orig_init_engine(database_url, **kwargs)

    db_mod.init_engine = _safe_init_engine
    try:
        yield
    finally:
        db_mod.init_engine = orig_init_engine
