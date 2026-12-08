"""MODULE_CONTRACT: pipeline/stages.py
PURPOSE: day-stage names, titles, the stage context and the Stage interface (DESIGN §7). The stage contract is
    in the Stage docstring: one day per run, idempotent, StageError at the end on partial failure.
LINKS: DESIGN §7, pipeline.runner.PipelineRunner, pipeline.registry.build_day_stages, ADR-0011
KEYWORDS: stage contract, StageName, StageContext, StageError, idempotent, resumable, short sessions
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from newsagg.config import Settings
from newsagg.llm.client import LLMClient
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.progress import ProgressReporter
from newsagg.storage.db import Database


class StageName(StrEnum):
    """PURPOSE: stable names of the day stages; the value is the stage key stored in the day stage rows."""

    EMBED_POSTS = "embed_posts"
    LABEL = "label"
    NORMALIZE_TAGS = "normalize_tags"
    VACANCIES = "vacancies"
    EVENTS = "events"
    MATCH = "match"
    GENERATE_PAGES = "generate_pages"
    POLITICS = "politics"
    CLOSE_DAY = "close_day"


STAGE_TITLES: dict[str, str] = {
    StageName.EMBED_POSTS: "эмбеддинги постов",
    StageName.LABEL: "разметка постов",
    StageName.NORMALIZE_TAGS: "нормализация тегов",
    StageName.VACANCIES: "вакансии",
    StageName.EVENTS: "события",
    StageName.MATCH: "сопоставление и связи",
    StageName.GENERATE_PAGES: "генерация страниц",
    StageName.POLITICS: "политический анализ",
    StageName.CLOSE_DAY: "закрытие дня",
}


class StageError(RuntimeError):
    """PURPOSE: raised by a stage at the end when part of its work failed; the runner marks the stage failed
    and the next run finishes the rest.
    """


@dataclass
class StageContext:
    """PURPOSE: everything a stage receives for one run: settings, database, LLM client, day clock, progress,
    the day to process and the id of the current run (typed as optional).
    """

    settings: Settings
    db: Database
    llm: LLMClient
    clock: DayClock
    progress: ProgressReporter
    day: date
    run_id: int | None


class Stage(Protocol):
    """PURPOSE: interface of one day stage: a name and an async run(ctx) that returns counters.
    INVARIANTS: run processes ONE day (ctx.day); the stage is idempotent - a rerun does only the
        unfinished work (posts without a label, pages in status dirty, ...); if part of the work failed,
        the stage raises StageError at the end and the runner marks it failed; DB sessions are short and
        never held across an LLM await (ADR-0011).
    """

    name: StageName

    async def run(self, ctx: StageContext) -> dict[str, int]: ...
