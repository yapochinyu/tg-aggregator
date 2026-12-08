"""MODULE_CONTRACT: storage/repositories/runs.py
PURPOSE: run history and per-day stage statuses - the state that lets an interrupted run resume (ADR-0006)
LINKS: ADR-0006, storage.models.Run, storage.models.DayStage, pipeline.runner, ui.app.run_app
KEYWORDS: run, day_stages, status, resume, reset, done_days, stale_days, mark_interrupted
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from newsagg.storage.enums import RunStatus, StageStatus
from newsagg.storage.models import DayStage, Post, Run
from newsagg.timeutil import utcnow


class RunRepository:
    """PURPOSE: creates, finishes, and lists processing runs."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def create(self, trigger: str) -> Run:
        run = Run(trigger=trigger, status=RunStatus.RUNNING)
        self.s.add(run)
        self.s.flush()
        return run

    def finish(
        self,
        run_id: int,
        status: RunStatus,
        *,
        error: str | None = None,
        stats: dict[str, Any] | None = None,
        period: tuple[date, date] | None = None,
    ) -> None:
        """PURPOSE: set the final status and finish time of a run, optionally its stats and period.

        INVARIANTS: an unknown `run_id` is a no-op; `error` is always overwritten (None clears it);
            `stats` and `period` change only when passed; `finished_at` is the current UTC time;
            not committed.
        """
        run = self.s.get(Run, run_id)
        if run is None:
            return
        run.status = status
        run.finished_at = utcnow()
        run.error = error
        if stats is not None:
            run.stats = stats
        if period is not None:
            run.period_from, run.period_to = period

    def recent(self, limit: int = 50) -> list[Run]:
        return list(self.s.scalars(select(Run).order_by(Run.id.desc()).limit(limit)))

    def mark_interrupted(self) -> int:
        """PURPOSE: mark every run still in `running` as failed - called once at UI start (ui.app.run_app).

        INVARIANTS: keeps an existing `finished_at` and `error`; returns the number of runs changed;
            not committed.
        """
        runs = list(self.s.scalars(select(Run).where(Run.status == RunStatus.RUNNING)))
        for run in runs:
            run.status = RunStatus.FAILED
            run.finished_at = run.finished_at or utcnow()
            run.error = run.error or "Прервано: приложение было закрыто во время обработки"
        return len(runs)


class DayStageRepository:
    """PURPOSE: per-day stage statuses (`day_stages`) used to resume and skip finished stages."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def status(self, day: date, stage: str) -> StageStatus | None:
        row = self.s.get(DayStage, (day, stage))
        return row.status if row else None

    def set_status(
        self,
        day: date,
        stage: str,
        status: StageStatus,
        *,
        run_id: int | None,
        counters: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        """PURPOSE: create or update the status row of (day, stage).

        INVARIANTS: always overwrites `status`, `run_id` and `error`; `counters` change only when passed;
            sets `updated_at` to now (UTC); not committed.
        """
        row = self.s.get(DayStage, (day, stage))
        if row is None:
            row = DayStage(local_date=day, stage=stage, status=status)
            self.s.add(row)
        row.status = status
        row.run_id = run_id
        row.error = error
        if counters is not None:
            row.counters = counters
        row.updated_at = utcnow()

    def reset(self, stage: str | None = None, day: date | None = None) -> int:
        """PURPOSE: delete stage status rows so the next run executes those stages again.

        INVARIANTS: `stage` and `day` filter the rows; a None filter matches everything, so no arguments
            deletes all statuses; returns the number of deleted rows.
        RATIONALE: needed, for example, after a placeholder stage gets its real implementation - days where
            the placeholder "passed" empty would otherwise be skipped.
        """
        stmt = delete(DayStage)
        if stage is not None:
            stmt = stmt.where(DayStage.stage == stage)
        if day is not None:
            stmt = stmt.where(DayStage.local_date == day)
        return int(self.s.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]

    def for_day(self, day: date) -> list[DayStage]:
        return list(self.s.scalars(select(DayStage).where(DayStage.local_date == day)))

    def done_days(self, stages: list[str]) -> set[date]:
        """PURPOSE: days on which every listed stage is DONE.

        INVARIANTS: with an empty `stages` list, any day that has at least one DONE stage is returned.
        """
        rows = self.s.execute(
            select(DayStage.local_date, DayStage.stage).where(DayStage.status == StageStatus.DONE)
        ).tuples()
        by_day: dict[date, set[str]] = {}
        for day, stage in rows:
            by_day.setdefault(day, set()).add(stage)
        required = set(stages)
        return {day for day, done in by_day.items() if required <= done}

    def stale_days(self) -> set[date]:
        """PURPOSE: days that received posts after one of their stages was already DONE.
        INVARIANTS: a day is stale when its newest post `created_at` is later than the earliest
            `updated_at` among its DONE stage rows; days without DONE rows are never stale.
        RATIONALE: a run after midnight loads the rest of yesterday's posts, while yesterday's stages
            were marked DONE by the morning run (process_today) - without this check those posts were
            never processed.
        """
        first_done = (
            select(DayStage.local_date.label("day"), func.min(DayStage.updated_at).label("done_at"))
            .where(DayStage.status == StageStatus.DONE)
            .group_by(DayStage.local_date)
            .subquery()
        )
        newest_post = (
            select(Post.local_date.label("day"), func.max(Post.created_at).label("added_at"))
            .group_by(Post.local_date)
            .subquery()
        )
        rows = self.s.execute(
            select(first_done.c.day)
            .join(newest_post, newest_post.c.day == first_done.c.day)
            .where(newest_post.c.added_at > first_done.c.done_at)
        ).scalars()
        return set(rows)
