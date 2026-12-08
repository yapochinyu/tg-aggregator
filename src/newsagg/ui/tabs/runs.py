"""MODULE_CONTRACT: ui/tabs/runs.py
PURPOSE: Runs tab - history of processing and rescore runs, and the count of days waiting for processing.
LINKS: services.runs.RunService
KEYWORDS: runs, history, status, pending days, rescore
"""

from __future__ import annotations

from typing import Any

from nicegui import ui

from newsagg.services.runs import RunService

STATUS_TITLES = {"running": "идёт", "done": "готово", "failed": "ошибка"}

COLUMNS: list[dict[str, Any]] = [
    {"name": "id", "label": "№", "field": "id", "align": "left"},
    {"name": "started_at", "label": "Начат", "field": "started_at", "align": "left"},
    {"name": "finished_at", "label": "Завершён", "field": "finished_at", "align": "left"},
    {"name": "kind", "label": "Что", "field": "kind", "align": "left"},
    {"name": "status", "label": "Статус", "field": "status", "align": "left"},
    {"name": "period", "label": "Обработанные дни", "field": "period", "align": "left"},
    {"name": "error", "label": "Ошибка", "field": "error", "align": "left", "style": "white-space: normal"},
]


class RunsTab:
    """PURPOSE: the Runs tab - recent runs table, rebuilt by render()."""

    def __init__(self, runs: RunService) -> None:
        self.runs = runs
        with ui.row().classes("items-center gap-4"):
            self.pending_label = ui.label("").classes("na-count")
            ui.button(icon="refresh", on_click=self.render).props("flat round dense").classes(
                "na-act"
            ).tooltip("Обновить")
        self.table = (
            ui.table(columns=COLUMNS, rows=[], row_key="id", pagination=20).props("flat").classes("w-full")
        )
        self.render()

    def render(self) -> None:
        """PURPOSE: rebuild the pending-days line and the runs table (the 30 latest runs from RunService).
        INVARIANTS: a run is a rescore when its trigger contains "rescore", otherwise it is processing.
        """
        self.pending_label.text = f"Необработанных дней: {self.runs.pending_days_count()}"
        self.table.rows = [
            {
                "id": r.id,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "kind": "переоценка интереса" if "rescore" in r.trigger else "обработка",
                "status": STATUS_TITLES.get(r.status, r.status),
                "period": r.period,
                "error": r.error or "",
            }
            for r in self.runs.recent_runs()
        ]
        self.table.update()
