"""MODULE_CONTRACT: pipeline/runner.py
PURPOSE: runs processing as one launch (DESIGN §7, ADR-0006): run row, llama.cpp check, Telegram fetch,
    then unfinished days, oldest first, each through its stages in order. On a closed day, stages whose
    rows are DONE are skipped, so a launch resumes where the previous one failed; an open day (today,
    with process_today) runs its stages again.
    Steps of run(): 1) run row; 2) llama.cpp readiness; 3) new posts (fetch=False disables it);
    4) days with posts where not all stages are done, oldest first; 5) per day - stages in order.
    A stage error stops the launch (it gets status failed); the next launch continues from that stage.
LINKS: DESIGN §7, ADR-0006, ADR-0011, pipeline.registry.build_day_stages, pipeline.fetch.fetch_new_posts,
    llm.llama_cpp.prepare_models
KEYWORDS: PipelineRunner, resume, day stages, run status, catch-up, fetch error, short sessions
"""

from __future__ import annotations

import time
from datetime import date

from newsagg.config import Settings
from newsagg.llm.client import LLMClient
from newsagg.llm.llama_cpp import prepare_models
from newsagg.logging_setup import log_event
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.fetch import FetchOptions, fetch_new_posts
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.registry import build_day_stages
from newsagg.pipeline.stages import STAGE_TITLES, Stage, StageContext
from newsagg.storage.db import Database
from newsagg.storage.enums import RunStatus, StageStatus
from newsagg.storage.repositories import DayStageRepository, PostRepository, RunRepository
from newsagg.storage.repositories.llm_calls import DbCallLogger


class PipelineRunner:
    """PURPOSE: runs one processing launch (run) or processes one day (process_day); owns the stage order
    and the day clock.
    INVARIANTS: no DB session is held across an await (ADR-0011) - sessions are opened only around reads and
        writes of run and stage statuses; a stage exception marks the stage FAILED and is re-raised.
    """

    def __init__(
        self,
        settings: Settings,
        db: Database,
        progress: ProgressReporter,
        *,
        stages: list[Stage] | None = None,
        fetch_options: FetchOptions | None = None,
    ) -> None:
        self.fetch_options = fetch_options
        self.settings = settings
        self.db = db
        self.progress = progress
        self.stages = stages if stages is not None else build_day_stages()
        self.clock = DayClock.from_settings(settings)

    def pending_days(self) -> list[date]:
        """PURPOSE: days with posts where not all stages are DONE, oldest first.
        INVARIANTS: a closed day is included when not all of its stages are DONE, or when it is stale (posts
            arrived after a stage was DONE, `DayStageRepository.stale_days`); today is included only if
            app.process_today is on, and then always (even when its stages are DONE - stages are idempotent).
        RATIONALE: process_today (ADR-0012): when reading unread messages in the morning, night posts after
            midnight belong to today; without this they would appear in the feed only tomorrow.
        """
        today = self.clock.today()
        with self.db.session() as s:
            days = PostRepository(s).dates_with_posts()
            stages = DayStageRepository(s)
            done = stages.done_days([st.name for st in self.stages]) - stages.stale_days()
        pending = [d for d in days if d < today and d not in done]
        if self.settings.app.process_today and today in days:
            pending.append(today)
        return sorted(pending)

    async def run(self, *, trigger: str = "manual", fetch: bool = True) -> int:
        """PURPOSE: run one processing launch end to end; returns the id of its runs row.
        INVARIANTS: a Telegram fetch error does not stop the launch - the run still ends with status DONE,
            the error text is stored in the run's error field, the fetch counter is {"failed": 1}, and the
            posts already loaded are still processed; any other exception
            (llama.cpp, a stage) marks the run FAILED, is logged and re-raised; stage statuses persist, so the
            next launch continues from the failed stage.
        RATIONALE: a fetch error is not fatal, because the already downloaded posts can be processed
        without network.
        Days above app.max_catch_up_days only trigger a warning; all pending days are still processed.
        """
        # START_BLOCK: create_run
        with self.db.session() as s:
            run_id = RunRepository(s).create(trigger).id
        self.progress.start(run_id)
        # END_BLOCK: create_run
        processed: list[date] = []
        try:
            # START_BLOCK: prepare_models
            self.progress.update(message="Проверка llama.cpp")
            await prepare_models(self.settings)
            # END_BLOCK: prepare_models
            # START_BLOCK: fetch_telegram
            stats: dict[str, object] = {}
            fetch_error: str | None = None
            if fetch:
                self.progress.update(message="Загрузка постов из Telegram")
                try:
                    stats["fetch"] = await fetch_new_posts(
                        self.settings, self.db, self.clock, self.progress, run_id, self.fetch_options
                    )
                except Exception as exc:
                    # RATIONALE: we do not fail - already downloaded posts can be processed without network.
                    # RATIONALE: route failures do not invalidate posts already stored locally.
                    log_event(
                        "telegram_fetch_failed",
                        fn="run",
                        block="fetch_telegram",
                        level="ERROR",
                        run_id=run_id,
                        exc=exc,
                        exc_text=False,
                        expect="already loaded posts are processed anyway",
                    )
                    fetch_error = f"Загрузка из Telegram не удалась ({type(exc).__name__}: {exc}). "
                    fetch_error += "Обработаны только уже загруженные посты."
                    stats["fetch"] = {"failed": 1}
                    self.progress.update(message="Telegram недоступен — обрабатываю загруженное")
            # END_BLOCK: fetch_telegram

            # START_BLOCK: load_pending_days
            days = self.pending_days()
            if len(days) > self.settings.app.max_catch_up_days:
                # TODO(DESIGN §7): ask the user in the UI - process day by day, or show a compact summary
                log_event(
                    "catch_up_days_exceeded",
                    fn="run",
                    block="load_pending_days",
                    level="WARNING",
                    days=len(days),
                    max_days=self.settings.app.max_catch_up_days,
                )
            # END_BLOCK: load_pending_days
            # START_BLOCK: process_days
            call_logger = DbCallLogger(self.db, run_id)
            async with LLMClient(self.settings.models, call_logger=call_logger) as llm:
                for day in days:
                    stats[day.isoformat()] = await self.process_day(day, llm, run_id)
                    processed.append(day)
            # END_BLOCK: process_days

            # START_BLOCK: finish_run
            with self.db.session() as s:
                RunRepository(s).finish(
                    run_id,
                    RunStatus.DONE,
                    error=fetch_error,
                    stats=_jsonable(stats),
                    period=_period(processed),
                )
            self.progress.finish()
            # END_BLOCK: finish_run
            return run_id
        except Exception as exc:
            # START_BLOCK: fail_run
            log_event("run_failed", fn="run", block="fail_run", level="ERROR", run_id=run_id, exc=exc)
            with self.db.session() as s:
                RunRepository(s).finish(run_id, RunStatus.FAILED, error=str(exc), period=_period(processed))
            self.progress.finish(error=str(exc))
            raise
            # END_BLOCK: fail_run

    async def process_day(self, day: date, llm: LLMClient, run_id: int | None) -> dict[str, dict[str, int]]:
        """PURPOSE: run the unfinished stages of one day in order; public so tests can drive it with
        a fake LLM.
        INVARIANTS: a stage whose status is DONE is skipped only for a closed day that is not stale; an open
            (today) day and a stale day (posts added after a stage was DONE) run all stages again.
            Each stage status is written in a short session, never across stage.run (ADR-0011). On a stage
            exception the stage is marked FAILED and the exception is re-raised, so the later stages of
            the day do not run. Returns {stage name: counters} for the stages that ran in this call.
        RATIONALE: an open day still receives posts; stages are idempotent (they take only unprocessed work),
            so a DONE status does not stop them from running again for an open day.
        """
        results: dict[str, dict[str, int]] = {}
        with self.db.session() as s:
            stale = day in DayStageRepository(s).stale_days()
        day_is_open = not self.clock.is_closed(day) or stale
        for stage in self.stages:
            stage_name = str(getattr(stage.name, "value", stage.name))
            # START_BLOCK: skip_or_mark_running
            with self.db.session() as s:
                repo = DayStageRepository(s)
                if repo.status(day, stage.name) == StageStatus.DONE and not day_is_open:
                    log_event(
                        "stage_skipped",
                        fn="process_day",
                        block="skip_or_mark_running",
                        stage=stage_name,
                        day=day.isoformat(),
                        status=str(StageStatus.DONE.value),
                        expect="stage already done for a closed day",
                    )
                    continue
                repo.set_status(day, stage.name, StageStatus.RUNNING, run_id=run_id)
            # END_BLOCK: skip_or_mark_running
            # START_BLOCK: run_stage
            self.progress.update(
                day=day,
                stage=stage.name,
                message=f"{day:%d.%m.%Y}: {STAGE_TITLES.get(stage.name, stage.name)}",
            )
            ctx = StageContext(
                settings=self.settings,
                db=self.db,
                llm=llm,
                clock=self.clock,
                progress=self.progress,
                day=day,
                run_id=run_id,
            )
            started = time.monotonic()
            log_event(
                "stage_started", fn="process_day", block="run_stage", stage=stage_name, day=day.isoformat()
            )
            try:
                counters = await stage.run(ctx)
            except Exception as exc:
                log_event(
                    "stage_failed",
                    fn="process_day",
                    block="run_stage",
                    level="ERROR",
                    stage=stage_name,
                    day=day.isoformat(),
                    seconds=round(time.monotonic() - started, 2),
                    exc=exc,
                )
                with self.db.session() as s:
                    DayStageRepository(s).set_status(
                        day, stage.name, StageStatus.FAILED, run_id=run_id, error=str(exc)
                    )
                raise
            except BaseException as exc:
                log_event(
                    "stage_aborted",
                    fn="process_day",
                    block="run_stage",
                    level="WARNING",
                    stage=stage_name,
                    day=day.isoformat(),
                    seconds=round(time.monotonic() - started, 2),
                    exc=exc,
                    exc_text=False,
                )
                raise
            # END_BLOCK: run_stage
            # START_BLOCK: save_done
            with self.db.session() as s:
                DayStageRepository(s).set_status(
                    day, stage.name, StageStatus.DONE, run_id=run_id, counters=counters
                )
            log_event(
                "stage_finished",
                fn="process_day",
                block="save_done",
                stage=stage_name,
                day=day.isoformat(),
                counters=counters,
                seconds=round(time.monotonic() - started, 2),
            )
            results[stage.name] = counters
            # END_BLOCK: save_done
        return results


def _period(days: list[date]) -> tuple[date, date] | None:
    return (min(days), max(days)) if days else None


def _jsonable(stats: dict[str, object]) -> dict[str, object]:
    return {str(k): v for k, v in stats.items()}
