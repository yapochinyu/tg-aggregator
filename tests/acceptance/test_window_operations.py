"""MODULE_CONTRACT: tests/acceptance/test_window_operations.py
PURPOSE: acceptance checks of things the user must be able to do from the window, not only from the CLI:
    the pending-days label (T-016) and channel / stage operations in the Settings tab (T-017)
LINKS: newsagg.ui.tabs.runs, newsagg.ui.tabs.settings, newsagg.services.runs.RunService, CLAUDE.md rule 11
KEYWORDS: window, settings tab, reset stage, enable only, suggest vacancy channels, pending days label
INVARIANTS: the window is not started here; UI checks are static (source text), service checks use the DB.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from newsagg.config import Settings
from newsagg.services.runs import RunService
from newsagg.storage.db import Database
from newsagg.storage.enums import StageStatus
from newsagg.storage.repositories import DayStageRepository

UI = Path(__file__).resolve().parents[2] / "src" / "newsagg" / "ui" / "tabs"
DAY = date(2026, 9, 12)


def test_pending_days_label_does_not_say_closed() -> None:
    """PURPOSE: T-016 - the count includes today when process_today is on; the label must not say "closed"."""
    source = (UI / "runs.py").read_text(encoding="utf-8")
    assert "Необработанных закрытых дней" not in source
    assert "Необработанных дней" in source


def test_run_service_resets_a_stage(db: Database, settings: Settings) -> None:
    """PURPOSE: T-017 - the service the window calls to run a stage again (CLI: `newsagg reset-stage`)."""
    with db.session() as s:
        repo = DayStageRepository(s)
        repo.set_status(DAY, "label", StageStatus.DONE, run_id=None)
        repo.set_status(DAY, "match", StageStatus.DONE, run_id=None)
    service = RunService(settings, db)
    assert service.reset_stage("label", DAY) == 1
    with db.session() as s:
        repo = DayStageRepository(s)
        assert repo.status(DAY, "label") is None, "the stage will run again on the next processing"
        assert repo.status(DAY, "match") == StageStatus.DONE, "other stages are untouched"


def test_settings_tab_offers_cli_only_operations() -> None:
    """PURPOSE: T-017 - the Settings tab calls the services behind the three CLI-only commands."""
    source = (UI / "settings.py").read_text(encoding="utf-8")
    for call in ("enable_only(", "suggest_vacancy_channels(", "reset_stage("):
        assert call in source, f"the Settings tab does not call {call}...)"
