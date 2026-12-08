"""MODULE_CONTRACT: pipeline/progress.py
PURPOSE: thread-safe progress of a pipeline run for the UI (ADR-0011): the pipeline thread writes here,
    the UI reads snapshot() once a second; all exchange goes through this object only.
LINKS: ADR-0011, services.runs.RunService, ui.layout
KEYWORDS: progress, snapshot, lock, thread, ProgressReporter, ProgressSnapshot
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from datetime import date

from newsagg.timeutil import utcnow


@dataclass(frozen=True)
class ProgressSnapshot:
    """PURPOSE: immutable view of the progress, returned by ProgressReporter.snapshot() for the UI."""

    running: bool = False
    run_id: int | None = None
    message: str = ""
    day: date | None = None
    stage: str | None = None
    current: int | None = None
    total: int | None = None
    error: str | None = None


class ProgressReporter:
    """PURPOSE: holds the current progress of one run under a lock; the pipeline thread updates it,
    the UI reads it.
    INVARIANTS: start, update and finish refresh updated_at; snapshot() does not change the state.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = ProgressSnapshot()
        self.updated_at = utcnow()

    def start(self, run_id: int) -> None:
        """PURPOSE: mark the run as running and reset the state to the starting message."""
        with self._lock:
            self._state = ProgressSnapshot(running=True, run_id=run_id, message="Запуск…")
            self.updated_at = utcnow()

    def update(
        self,
        *,
        message: str | None = None,
        day: date | None = None,
        stage: str | None = None,
        current: int | None = None,
        total: int | None = None,
    ) -> None:
        """PURPOSE: update only the fields that are passed (None keeps the old value); a change of stage
        resets current and total.
        INVARIANTS: the change is made under the lock; updated_at is refreshed on every call.
        """
        with self._lock:
            state = self._state
            if stage is not None and stage != state.stage:
                state = replace(state, current=None, total=None)
            changes = {
                k: v
                for k, v in {
                    "message": message,
                    "day": day,
                    "stage": stage,
                    "current": current,
                    "total": total,
                }.items()
                if v is not None
            }
            self._state = replace(state, **changes)  # type: ignore[arg-type]
            self.updated_at = utcnow()

    def finish(self, error: str | None = None) -> None:
        with self._lock:
            message = f"Ошибка: {error}" if error else "Готово"
            self._state = replace(self._state, running=False, message=message, error=error)
            self.updated_at = utcnow()

    def snapshot(self) -> ProgressSnapshot:
        with self._lock:
            return self._state
