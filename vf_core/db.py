"""SQLAlchemy 2 engine, session lifecycle, and declarative base."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from vf_core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def ensure_schema_columns(engine: Engine | None = None) -> list[str]:
    """Idempotently create missing tables and add missing columns on existing v3.0 databases.

    Never drops tables, never drops columns, and never modifies existing rows.
    """
    import vf_core.models  # noqa: F401 — ensure all tables are registered on Base.metadata

    eng = engine or get_engine()
    Base.metadata.create_all(bind=eng)
    insp = inspect(eng)
    existing_tables = set(insp.get_table_names())
    dialect = eng.dialect.name
    added: list[str] = []

    with eng.begin() as conn:
        for tname, table in Base.metadata.tables.items():
            if tname not in existing_tables:
                continue
            existing_cols = {c["name"] for c in insp.get_columns(tname)}
            for col in table.columns:
                if col.name in existing_cols:
                    continue
                col_type = col.type.compile(dialect=eng.dialect)
                default_sql = ""
                if col.default is not None and getattr(col.default, "is_scalar", False):
                    arg = col.default.arg
                    if isinstance(arg, bool):
                        default_sql = f" DEFAULT {'TRUE' if arg else 'FALSE'}" if dialect == "postgresql" else f" DEFAULT {1 if arg else 0}"
                    elif isinstance(arg, (int, float)):
                        default_sql = f" DEFAULT {arg}"
                    elif isinstance(arg, str):
                        safe_val = arg.replace("'", "''")
                        default_sql = f" DEFAULT '{safe_val}'"
                elif not col.nullable:
                    upper_t = col_type.upper()
                    if "JSON" in upper_t:
                        is_list_def = getattr(col.default, "arg", None) is list
                        default_sql = " DEFAULT '[]'" if is_list_def else " DEFAULT '{}'"
                    elif "INT" in upper_t or "NUM" in upper_t or "FLOAT" in upper_t or "DOUBLE" in upper_t:
                        default_sql = " DEFAULT 1" if "version" in col.name else " DEFAULT 0"
                    elif "BOOL" in upper_t:
                        default_sql = " DEFAULT FALSE" if dialect == "postgresql" else " DEFAULT 0"
                    else:
                        default_sql = " DEFAULT ''"

                if dialect == "postgresql":
                    stmt = f'ALTER TABLE "{tname}" ADD COLUMN IF NOT EXISTS "{col.name}" {col_type}{default_sql}'
                else:
                    stmt = f'ALTER TABLE "{tname}" ADD COLUMN "{col.name}" {col_type}{default_sql}'
                conn.execute(text(stmt))
                added.append(f"{tname}.{col.name}")
    return added


def init_engine(database_url: str | None = None) -> Engine:
    global _engine, _session_factory
    url = database_url or get_settings().resolved_database_url
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
    _engine = create_engine(
        url,
        pool_pre_ping=True,
        future=True,
        connect_args=connect_args,
    )
    _session_factory = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        return init_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        init_engine()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def db_session() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
