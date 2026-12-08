"""MODULE_CONTRACT: tests/acceptance/test_page_vectors_rebuilt.py
PURPOSE: acceptance check that a page whose embedding failed gets its final vector on the next run (T-014)
LINKS: newsagg.processors.pages.GeneratePagesStage, newsagg.storage.vectors, tasks/T-014
KEYWORDS: page vector, embed failure, rerun, vec_pages, title and gist, matching candidates
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from newsagg.config import Settings
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.processors.embeddings import EmbedPostsStage
from newsagg.processors.labeling import LabelPostsStage
from newsagg.processors.matching import MatchPostsStage
from newsagg.processors.pages import GeneratePagesStage
from newsagg.processors.tags import NormalizeTagsStage
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import PageStatus
from newsagg.storage.models import Page
from newsagg.storage.repositories import ChannelRepository, PostRepository
from newsagg.storage.vectors import get_vector
from tests.conftest import FakeLLM

DAY = date(2026, 9, 12)
TEXTS = [
    "Банк России оставил ключевую ставку 16 процентов, инфляция остаётся устойчивой",
    "Открылась выставка импрессионистов из частных коллекций в Пушкинском музее",
]


class FlakyEmbedLLM(FakeLLM):
    """PURPOSE: FakeLLM whose embedding call can be switched to fail, as an unloaded model would."""

    fail_embed = False

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if self.fail_embed:
            raise RuntimeError("Model is unloaded")
        return await super().embed(texts)


async def test_failed_page_embedding_is_repaired_on_next_run(db: Database, settings: Settings) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        for n, body in enumerate(TEXTS, start=1):
            raw = RawPost(
                tg_msg_id=n, posted_at=datetime(2026, 9, 12, 9 + n, tzinfo=UTC), text=body, url=f"u{n}"
            )
            PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)

    llm = FlakyEmbedLLM()
    before_pages = [EmbedPostsStage(), LabelPostsStage(), NormalizeTagsStage(), MatchPostsStage()]
    progress = ProgressReporter()
    await PipelineRunner(settings, db, progress, stages=before_pages).process_day(DAY, llm, run_id=None)  # type: ignore[arg-type]

    # START_BLOCK: fail_then_rerun
    runner = PipelineRunner(settings, db, progress, stages=[*before_pages, GeneratePagesStage()])
    llm.fail_embed = True
    with pytest.raises(RuntimeError):
        await runner.process_day(DAY, llm, run_id=None)  # type: ignore[arg-type]
    llm.fail_embed = False
    await runner.process_day(DAY, llm, run_id=None)  # type: ignore[arg-type]
    # END_BLOCK: fail_then_rerun

    with db.session() as s:
        pages = list(s.scalars(select(Page).order_by(Page.id)))
        assert len(pages) == 2 and all(p.status == PageStatus.READY for p in pages)
        for page in pages:
            (expected,) = await FakeLLM().embed([f"{page.title}. {page.gist}"])
            stored = get_vector(s, "vec_pages", page.id)
            assert stored is not None, f"page {page.id} has no vector"
            assert stored == pytest.approx(expected, abs=1e-5), (
                f"page {page.id} keeps the provisional vector: the rerun did not embed its title and gist"
            )
