"""MODULE_CONTRACT: services/runs.py
PURPOSE: start processing and rescoring from the UI as background jobs, and list the run history (ADR-0011).
    A job runs in its own thread with its own event loop (asyncio.run), so long LLM and Telethon calls
    do not block the UI. The UI reads progress through ProgressReporter.snapshot().
LINKS: ADR-0011, ADR-0006, DESIGN §7, pipeline.runner.PipelineRunner, processors.interest.run_rescore,
    pipeline.progress.ProgressReporter
KEYWORDS: RunService, background thread, asyncio.run, single job, progress, run history, rescore, daemon
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import date
from typing import Any

from newsagg.config import Settings
from newsagg.logging_setup import log_event
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.registry import build_day_stages
from newsagg.pipeline.runner import PipelineRunner
from newsagg.pipeline.stages import STAGE_TITLES
from newsagg.processors.interest import run_rescore
from newsagg.storage.db import Database
from newsagg.storage.repositories import DayStageRepository, RunRepository


@dataclass(frozen=True)
class RunView:
    """PURPOSE: one row of the run history for the Runs tab, with times already in the user's local time.
    INVARIANTS: finished_at is "" while the run has no finish time; period is "" unless both dates are set.
    """

    id: int
    started_at: str  # user's local time, formatted "%d.%m.%Y %H:%M"
    finished_at: str
    status: str
    trigger: str
    period: str
    error: str | None


class RunService:
    """PURPOSE: starts at most one background job at a time (processing or rescoring) and lists the runs.
    INVARIANTS: all jobs share one ProgressReporter, so the header shows the progress of the running job.
    """

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.progress = ProgressReporter()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def is_running(self) -> bool:
        """PURPOSE: True while the thread of the current background job is alive."""
        return self._thread is not None and self._thread.is_alive()

    def start(self, *, fetch: bool = True) -> bool:
        """PURPOSE: start processing in the background; False if a job is already running.
        INVARIANTS: trigger is "ui"; fetch=False skips the Telegram fetch, pending days are still processed.
        """
        runner = PipelineRunner(self.settings, self.db, self.progress)
        return self._start_background(lambda: runner.run(trigger="ui", fetch=fetch))

    def start_rescore(self, day: date | None = None) -> bool:
        """PURPOSE: start rescoring the interest of stored pages with the current criteria (DESIGN §9.3).
        INVARIANTS: trigger is "ui-rescore"; only the interest fields change (interest_kind, interest_reason,
            interest_score, interesting), title, gist and analysis stay as they are.

        Args:
            day: only the pages of this day; None - all pages.

        Returns:
            False if processing or rescoring is already running.
        """
        return self._start_background(
            lambda: run_rescore(self.settings, self.db, self.progress, day=day, trigger="ui-rescore")
        )

    def _start_background(self, job: Callable[[], Coroutine[Any, Any, object]]) -> bool:
        """PURPOSE: run `job` in a daemon thread with its own event loop; only one job at a time.
        INVARIANTS: the running check and the thread start happen under _lock; while a job thread is alive,
            returns False and starts nothing; an Exception from the job is swallowed here with a DEBUG event
            `background_job_failed` (exc_type only), because the job has already logged it and marked its run
            FAILED; BaseException is not caught;
            closing the program stops a running job. A failure is shown in the Runs tab as status failed
            with its error text (ui/tabs/runs.py).
        RATIONALE: the job runs in its own thread with its own event loop, so long LLM and Telethon calls
            stay off the UI event loop; synchronous DB and CPU work in the UI loop would hang the window
            (ADR-0011).
        LINKS: ADR-0011, DESIGN §7
        """
        with self._lock:
            if self.is_running():
                return False

            def target() -> None:
                # START_BLOCK: run_job
                try:
                    asyncio.run(job())
                except Exception as exc:  # already logged by the job; the run row holds the status
                    log_event(
                        "background_job_failed",
                        fn="_start_background",
                        block="run_job",
                        level="DEBUG",
                        exc_type=type(exc).__name__,
                    )
                # END_BLOCK: run_job

            self._thread = threading.Thread(target=target, name="pipeline", daemon=True)
            self._thread.start()
            return True

    def stage_titles(self) -> dict[str, str]:
        """PURPOSE: day stages in run order as {stage key: Russian title}, for the stage picker."""
        return {
            str(stage.name): STAGE_TITLES.get(str(stage.name), str(stage.name))
            for stage in build_day_stages()
        }

    def reset_stage(self, stage: str, day: date | None = None) -> int:
        """PURPOSE: drop stage statuses so the next processing runs the stage again (CLI: reset-stage).
        INVARIANTS: stage must be a registry stage key or "all" (every stage); day None - all days;
            returns the number of deleted status rows; one short session; stored pages and posts are
            not touched; the check against a running job and the delete are not atomic (a job started
            between them is only the UI's concern: the tab checks is_running first).

        Raises:
            RuntimeError: a background job is running.
            ValueError: unknown stage key.
        """
        # START_BLOCK: reset_stage_statuses
        if self.is_running():
            raise RuntimeError("Сейчас идёт обработка — повторить стадию можно после неё")
        if stage != "all" and stage not in self.stage_titles():
            raise ValueError(f"Неизвестная стадия: {stage}")
        with self.db.session() as s:
            removed = DayStageRepository(s).reset(None if stage == "all" else stage, day)
        log_event(
            "stage_reset",
            fn="reset_stage",
            block="reset_stage_statuses",
            level="INFO",
            stage=stage,
            day=str(day) if day else "all",
            removed=removed,
        )
        return removed
        # END_BLOCK: reset_stage_statuses

    def pending_days_count(self) -> int:
        """PURPOSE: number of days waiting for processing, as PipelineRunner.pending_days lists them.
        INVARIANTS: a synchronous DB read in the caller's thread; today is counted too when
            app.process_today is on, so the count is not only of closed days.
        """
        return len(PipelineRunner(self.settings, self.db, self.progress).pending_days())

    def recent_runs(self, limit: int = 30) -> list[RunView]:
        """PURPOSE: the latest runs, newest first (by id), for the Runs tab.
        INVARIANTS: at most `limit` rows; one session; times are formatted in the user's local time.
        """
        clock = DayClock.from_settings(self.settings)
        with self.db.session() as s:
            return [
                RunView(
                    id=r.id,
                    started_at=clock.format_local(r.started_at, "%d.%m.%Y %H:%M"),
                    finished_at=clock.format_local(r.finished_at, "%H:%M") if r.finished_at else "",
                    status=r.status.value,
                    trigger=r.trigger,
                    period=(
                        f"{r.period_from:%d.%m.%Y} – {r.period_to:%d.%m.%Y}"
                        if r.period_from and r.period_to
                        else ""
                    ),
                    error=r.error,
                )
                for r in RunRepository(s).recent(limit)
            ]
