"""MODULE_CONTRACT: tests/test_window_operations_service.py
PURPOSE: unit checks of RunService.reset_stage (T-017)
KEYWORDS: reset stage, unknown stage, running job
"""

from __future__ import annotations

import threading
from datetime import date

import pytest

from newsagg.config import Settings
from newsagg.services.runs import RunService
from newsagg.storage.db import Database
from newsagg.storage.enums import StageStatus
from newsagg.storage.repositories import DayStageRepository

D1, D2 = date(2026, 9, 11), date(2026, 9, 12)


def _seed(db: Database) -> None:
    with db.session() as s:
        repo = DayStageRepository(s)
        for day in (D1, D2):
            repo.set_status(day, "label", StageStatus.DONE, run_id=None)
            repo.set_status(day, "match", StageStatus.DONE, run_id=None)


def test_reset_unknown_stage(db: Database, settings: Settings) -> None:
    with pytest.raises(ValueError):
        RunService(settings, db).reset_stage("nope", D1)


def test_reset_all_days_and_all_stages(db: Database, settings: Settings) -> None:
    _seed(db)
    service = RunService(settings, db)
    assert service.reset_stage("label") == 2
    assert service.reset_stage("all", D1) == 1


def test_reset_refused_while_running(db: Database, settings: Settings) -> None:
    _seed(db)
    service = RunService(settings, db)
    stop = threading.Event()
    service._thread = threading.Thread(target=stop.wait, daemon=True)
    service._thread.start()
    try:
        with pytest.raises(RuntimeError):
            service.reset_stage("label")
    finally:
        stop.set()
        service._thread.join()
    assert service.reset_stage("label") == 2
