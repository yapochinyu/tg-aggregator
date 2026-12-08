"""MODULE_CONTRACT: storage/db.py
PURPOSE: SQLite connection - sqlite-vec extension, PRAGMAs, sessions, migrations (ADR-0009)
LINKS: ADR-0009, ADR-0011, storage.migrations.env, storage.virtual
KEYWORDS: engine, sqlite, WAL, foreign_keys, session, commit, rollback, alembic, sqlite-vec
INVARIANTS: synchronous SQLAlchemy with short sessions (`with db.session() as s:`); never hold a
    session open across an `await` (LLM call): read, close the session, call the model, then open a new
    one to write.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import sqlite_vec
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",  # UI reads while the pipeline writes
    "PRAGMA synchronous=NORMAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=10000",
)


def on_connect(dbapi_connection: Any, _connection_record: Any) -> None:
    """PURPOSE: per-connection setup - load sqlite-vec and apply the PRAGMAs from `_PRAGMAS`.
    INVARIANTS: runs for every new DBAPI connection (engine "connect" event); raises RuntimeError
        when the Python build cannot load SQLite extensions.
    """
    try:
        dbapi_connection.enable_load_extension(True)
    except AttributeError as exc:  # Python built without SQLite extension support
        raise RuntimeError(
            "Этот Python собран без поддержки расширений SQLite — sqlite-vec не загрузится"
        ) from exc
    sqlite_vec.load(dbapi_connection)
    dbapi_connection.enable_load_extension(False)
    cursor = dbapi_connection.cursor()
    for pragma in _PRAGMAS:
        cursor.execute(pragma)
    cursor.close()


def make_engine(path: Path, *, echo: bool = False) -> Engine:
    """PURPOSE: SQLAlchemy engine for the SQLite file, with `on_connect` attached.
    INVARIANTS: creates the parent directory of `path` if it is missing.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path.as_posix()}", echo=echo)
    event.listen(engine, "connect", on_connect)
    return engine


class Database:
    """PURPOSE: database entry point (engine and session factory); create once per process."""

    def __init__(self, path: Path, *, echo: bool = False) -> None:
        self.path = path
        self.engine = make_engine(path, echo=echo)
        self._sessionmaker = sessionmaker(self.engine, expire_on_commit=False)

    @property
    def url(self) -> str:
        return f"sqlite:///{self.path.as_posix()}"

    @contextmanager
    def session(self) -> Iterator[Session]:
        """PURPOSE: unit-of-work session - commit on success, rollback on any exception.
        INVARIANTS: commit runs after the `with` body finishes without an exception; any BaseException
            (including KeyboardInterrupt) rolls back and is re-raised; the session is always closed;
            repositories never commit themselves.
        RATIONALE: sessions must stay short and must not be open across an `await` (ADR-0011).
        LINKS: ADR-0011
        """
        session = self._sessionmaker()
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def migrate(self) -> None:
        """PURPOSE: upgrade the database to the latest Alembic revision (called at application start).
        INVARIANTS: runs on one connection from `engine.begin()`, handed to env.py via config attributes.
        """
        from alembic import command
        from alembic.config import Config

        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", self.url)
        with self.engine.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "head")

    def dispose(self) -> None:
        self.engine.dispose()
