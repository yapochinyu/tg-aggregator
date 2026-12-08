"""MODULE_CONTRACT: storage/migrations/env.py
PURPOSE: Alembic environment - runs migrations for the app and for the alembic CLI
LINKS: storage.db.Database.migrate, storage.models.Base, storage.virtual.is_virtual_table_name
KEYWORDS: alembic, env, autogenerate, batch, sqlite, connection, migrations
INVARIANTS: when started from the app (`Database.migrate`) the connection comes in
    `config.attributes["connection"]`; the CLI takes the URL from `sqlalchemy.url` or app settings;
    virtual tables (FTS5, sqlite-vec) are excluded from autogenerate (storage.virtual).
"""

from __future__ import annotations

from typing import Any

from alembic import context
from sqlalchemy import Connection

from newsagg.storage.db import make_engine
from newsagg.storage.models import Base
from newsagg.storage.virtual import is_virtual_table_name

config = context.config
target_metadata = Base.metadata


def include_name(name: str | None, type_: Any, parent_names: Any) -> bool:
    """PURPOSE: autogenerate filter - skips virtual tables and their shadow tables."""
    return not (type_ == "table" and name is not None and is_virtual_table_name(name))


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # SQLite cannot ALTER most things, so batch mode recreates the table
        include_name=include_name,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """PURPOSE: run all migrations online, on the injected connection or on a fresh engine.
    INVARIANTS: uses `config.attributes["connection"]` when present (app start); otherwise the URL from
        `sqlalchemy.url`, else the app's db_path; the fresh engine is disposed after the run (not on error).
    """
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return

    url = config.get_main_option("sqlalchemy.url")
    if url:
        from pathlib import Path

        path = Path(url.removeprefix("sqlite:///"))
    else:
        from newsagg.config import get_settings

        path = get_settings().db_path
    engine = make_engine(path)
    with engine.begin() as conn:
        _run(conn)
    engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Offline-режим миграций не поддерживается")
run_migrations_online()
