"""MODULE_CONTRACT: processors/interest.py
PURPOSE: rescores page interest after the criteria change, without rewriting pages (DESIGN §9.3).
INVARIANTS: not a day stage - a one-off operation that also works on frozen pages of closed days. One short
    LLM call per page sets a new score and leaves title, gist and analysis untouched. Launch: the
    Save-and-rescore button in Settings, or `newsagg rescore [--day YYYY-MM-DD]`.
RATIONALE: interest is usually scored when a page is generated (processors.pages); rewriting all pages
    after every criteria change would take too long.
LINKS: DESIGN §9.3, processors.pages, processors.instructions.InstructionProvider, services.runs
KEYWORDS: rescore, interest, criteria, one short call per page, interest_score, interesting, threshold
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from newsagg.config import Settings
from newsagg.llm.citations import strip_markers
from newsagg.llm.client import LLMClient, LLMError
from newsagg.llm.llama_cpp import prepare_models
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import InterestOut
from newsagg.logging_setup import log_event
from newsagg.pipeline.progress import ProgressReporter
from newsagg.processors.instructions import InstructionProvider
from newsagg.storage.db import Database
from newsagg.storage.enums import PageStatus, RunStatus
from newsagg.storage.models import Area, Page
from newsagg.storage.repositories import PageRepository, RunRepository
from newsagg.storage.repositories.llm_calls import DbCallLogger

STAGE = "interest"
SOURCE_EXCERPT_CHARS = 1500
FORM_TITLES = {"post": "короткий пост", "story": "сюжет из нескольких постов", "article": "большой материал"}


@dataclass
class _Job:
    page_id: int
    system: str
    user: str


async def run_rescore(
    settings: Settings,
    db: Database,
    progress: ProgressReporter,
    *,
    day: date | None = None,
    trigger: str = "rescore",
) -> dict[str, int]:
    """PURPOSE: rescore as a standalone run - creates a runs row, checks llama.cpp, reports progress and
    finishes the row (DONE or FAILED).
    INVARIANTS: an exception (model preparation or rescoring) marks the run FAILED and is re-raised;
        failed page calls do not fail the run - their count goes to the run error and the run is DONE.
    Used by the Save-and-rescore button in Settings (services.runs) and by `newsagg rescore`.
    Returns:
        Counters of rescore_pages (rescored, failed); a key is absent when its count is 0.
    Raises:
        Exception: any error while preparing the model or rescoring; the run gets status failed.
    """
    # START_BLOCK: create_run
    with db.session() as s:
        run_id = RunRepository(s).create(trigger).id
    progress.start(run_id)
    # END_BLOCK: create_run
    try:
        # START_BLOCK: prepare_model_and_rescore
        progress.update(message="Проверка llama.cpp")
        await prepare_models(settings, chat_stage=STAGE)
        async with LLMClient(settings.models, call_logger=DbCallLogger(db, run_id)) as llm:
            counters = await rescore_pages(settings, db, llm, day=day, progress=progress)
        # END_BLOCK: prepare_model_and_rescore
    except Exception as exc:
        # START_BLOCK: fail_run
        log_event(
            "rescore_run_failed", fn="run_rescore", block="fail_run", level="ERROR", run_id=run_id, exc=exc
        )
        with db.session() as s:
            RunRepository(s).finish(run_id, RunStatus.FAILED, error=str(exc))
        progress.finish(error=str(exc))
        raise
        # END_BLOCK: fail_run
    # START_BLOCK: finish_run
    failed = counters.get("failed", 0)
    error = f"Не удалось переоценить страниц: {failed}" if failed else None
    with db.session() as s:
        RunRepository(s).finish(
            run_id,
            RunStatus.DONE,
            error=error,
            stats={"rescore": counters},
            period=(day, day) if day else None,
        )
    progress.finish()
    # END_BLOCK: finish_run
    return counters


async def rescore_pages(
    settings: Settings,
    db: Database,
    llm: LLMClient,
    *,
    day: date | None = None,
    progress: ProgressReporter | None = None,
) -> dict[str, int]:
    """PURPOSE: rescore the interest of stored pages by the current criteria; only the interest fields change.
    INVARIANTS: DIRTY pages are skipped (the generation stage rewrites them); FROZEN pages are
        included; all jobs are built in one short session before any LLM call; each result is saved in
        its own session and sets interest_kind, interest_reason, interest_score and interesting
        (score >= pages.interest_threshold); calls run in parallel, capped by the client per stage; an
        LLMError on one page counts as failed and the other pages go on.
    Args:
        settings: settings (interest threshold pages.interest_threshold, prompts folder).
        db: database.
        llm: model client.
        day: only the pages of this day; None - all pages.
        progress: where to report progress.
    Returns:
        Counters: rescored, failed; a key is absent when its count is 0.
    """
    prompt = load_prompt(settings.prompts_dir, STAGE)
    provider = InstructionProvider(settings)
    # START_BLOCK: load_pages
    with db.session() as s:
        stmt = select(Page).where(Page.status != PageStatus.DIRTY).order_by(Page.id)
        if day is not None:
            stmt = stmt.where(Page.local_date == day)
        jobs = []
        for page in s.scalars(stmt):
            area = s.get(Area, page.area_id) if page.area_id else None
            criteria = provider.for_area(s, area).interest_criteria
            jobs.append(_Job(page.id, prompt.render(interest_criteria=criteria), _describe(s, page)))
    log_event("stage_input", fn="rescore_pages", block="load_pages", stage=str(STAGE), pending=len(jobs))
    # END_BLOCK: load_pages

    counters: Counter[str] = Counter()
    total, done = len(jobs), 0
    if progress is not None:
        progress.update(message="Переоценка интереса", current=0, total=total)

    # START_BLOCK: call_llm_and_save
    async def rescore(job: _Job) -> None:
        nonlocal done
        try:
            out = await llm.structured(
                STAGE, system=job.system, user=job.user, schema=InterestOut, prompt_version=prompt.version
            )
        except LLMError as exc:
            log_event(
                "page_rescore_failed",
                fn="rescore_pages",
                block="call_llm_and_save",
                level="ERROR",
                page_id=job.page_id,
                exc=exc,
            )
            counters["failed"] += 1
            return
        with db.session() as s:
            page = s.get(Page, job.page_id)
            if page is not None:
                page.interest_kind = out.interest_kind
                page.interest_reason = out.interest_reason
                page.interest_score = out.interest_score
                page.interesting = out.interest_score >= settings.pages.interest_threshold
        counters["rescored"] += 1
        done += 1
        if progress is not None:
            progress.update(current=done, total=total)

    await asyncio.gather(*(rescore(job) for job in jobs))
    # END_BLOCK: call_llm_and_save
    return dict(counters)


def _describe(s: Session, page: Page) -> str:
    """PURPOSE: text the model sees for a page: form, title, gist, analysis (citation markers removed) and the
    start of the page's first source post.
    """
    parts = [
        f"Форма: {FORM_TITLES.get(page.form.value, page.form.value)}",
        f"Заголовок: {page.title}",
        f"Суть: {page.gist}",
    ]
    analysis = strip_markers(page.analysis or "").strip()
    if analysis:
        parts.append(f"Анализ: {analysis}")
    sources = PageRepository(s).sources(page.id)
    if sources:
        _, post, channel = sources[0]
        parts.append(
            f"\nНачало исходного поста (канал «{channel.title}»):\n{post.text[:SOURCE_EXCERPT_CHARS]}"
        )
    return "\n".join(parts)
