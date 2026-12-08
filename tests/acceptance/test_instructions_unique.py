"""MODULE_CONTRACT: tests/acceptance/test_instructions_unique.py
PURPOSE: acceptance check that the DB rejects duplicate versions of an instruction, including the common
    one with area_id = NULL (task T-009)
LINKS: newsagg.storage.models.Instruction, tasks/T-009-instructions-unique-common-version.md
KEYWORDS: instructions, unique, area_id NULL, partial index, sqlite, migration
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from newsagg.storage.db import Database
from newsagg.storage.models import Area, Instruction


def _add(db: Database, *, area_id: int | None, version: int) -> None:
    with db.session() as s:
        s.add(Instruction(area_id=area_id, version=version, analysis="text"))


def test_common_instruction_version_is_unique(db: Database) -> None:
    _add(db, area_id=None, version=1)
    with pytest.raises(IntegrityError):
        _add(db, area_id=None, version=1)
    with db.session() as s:
        rows = list(s.scalars(select(Instruction).where(Instruction.area_id.is_(None))))
    assert [r.version for r in rows] == [1], "the duplicate must not be stored"


def test_other_combinations_still_work(db: Database) -> None:
    """PURPOSE: guard — the fix must not forbid legitimate rows; green before and after T-009."""
    with db.session() as s:
        area = Area(name="экономика")
        s.add(area)
        s.flush()
        area_id = area.id
    _add(db, area_id=None, version=1)
    _add(db, area_id=None, version=2)
    _add(db, area_id=area_id, version=1)
    _add(db, area_id=area_id, version=2)
    with pytest.raises(IntegrityError):
        _add(db, area_id=area_id, version=1)
    with db.session() as s:
        assert len(list(s.scalars(select(Instruction)))) == 4


def test_migrated_schema_matches_models(db: Database) -> None:
    """PURPOSE: the constraint comes from an Alembic migration, and models.py declares the same index."""
    with db.session() as s:
        sql = s.execute(
            text("SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'instructions'")
        ).scalars()
        partial = [q for q in sql if q and "area_id IS NULL" in q and "UNIQUE" in q.upper()]
    assert len(partial) == 1, "expected one partial unique index on instructions for area_id IS NULL"
    declared = [i for i in Instruction.__table__.indexes if i.unique]
    assert declared, "models.py must declare the same unique index (keeps alembic autogenerate quiet)"
