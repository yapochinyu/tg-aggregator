"""Сквозной прогон стадий дня на фальшивой LLM: разметка → теги → сопоставление → страницы."""

from datetime import UTC, date, datetime

from sqlalchemy import select

from newsagg.config import Settings
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.processors.embeddings import EmbedPostsStage
from newsagg.processors.labeling import LabelPostsStage
from newsagg.processors.matching import MatchPostsStage
from newsagg.processors.pages import GeneratePagesStage
from newsagg.processors.tags import NormalizeTagsStage
from newsagg.services.feed import FeedService
from newsagg.services.runs import RunService
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import PageForm, PageStatus, StageStatus
from newsagg.storage.models import Page, PageSource, Tag
from newsagg.storage.repositories import ChannelRepository, DayStageRepository, PostRepository
from tests.conftest import FakeLLM

DAY = date(2026, 9, 12)
TEXTS = [
    (9, "Банк России оставил ключевую ставку 16 процентов, инфляция остаётся устойчивой"),
    (
        11,
        "Банк России ключевую ставку 16 процентов оставил: Набиуллина говорит, инфляция устойчивой остаётся",
    ),
    (13, "Открылась выставка импрессионистов из частных коллекций в Пушкинском музее"),
]


async def test_day_stages_with_fake_llm(db: Database, settings: Settings, fake_llm: FakeLLM) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        for n, (hour, text) in enumerate(TEXTS, start=1):
            raw = RawPost(
                tg_msg_id=n, posted_at=datetime(2026, 9, 12, hour, tzinfo=UTC), text=text, url=f"u{n}"
            )
            PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)

    stages = [
        EmbedPostsStage(),
        LabelPostsStage(),
        NormalizeTagsStage(),
        MatchPostsStage(),
        GeneratePagesStage(),
    ]
    runner = PipelineRunner(settings, db, ProgressReporter(), stages=stages)
    await runner.process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]

    with db.session() as s:
        pages = list(s.scalars(select(Page).order_by(Page.id)))
        assert len(pages) == 2, "два поста о ставке — одна страница, выставка — другая"
        story, exhibition = pages
        assert story.form == PageForm.STORY
        assert len(list(s.scalars(select(PageSource).where(PageSource.page_id == story.id)))) == 2
        assert exhibition.form == PageForm.POST
        assert all(p.status == PageStatus.READY for p in pages)
        assert "{{post:" in story.analysis and "[P9]" not in story.analysis  # выдуманная метка отброшена
        assert s.scalar(select(Tag.name)) == "экономика/ставка"
        assert DayStageRepository(s).status(DAY, "generate_pages") == StageStatus.DONE

    # Повторный прогон ничего не делает: все стадии дня завершены
    calls_before = len(fake_llm.calls)
    await runner.process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]
    assert len(fake_llm.calls) == calls_before

    # Сервис ленты (то, что видит UI) собирает страницы и оригиналы без ошибок
    feed = FeedService(db, settings)
    assert DAY in feed.dates()
    views = feed.pages(DAY)
    assert len(views) == 2
    story_view = next(v for v in views if v.form == "story")
    assert "<sup>1</sup>" in story_view.analysis_html
    assert [src.number for src in story_view.sources] == [1, 2]
    rows = feed.posts(DAY)
    assert len(rows) == 3 and all(r.page_id is not None for r in rows)
    assert feed.posts(None, query="ставку")

    runs = RunService(settings, db)
    assert runs.recent_runs() == []
    # Полный набор стадий (8) не выполнен — тест прогнал только 5, день остаётся в очереди
    assert runs.pending_days_count() == 1


async def test_rerun_after_embed_failure_only_embeds(
    db: Database, settings: Settings, fake_llm: FakeLLM
) -> None:
    """Сбой эмбеддинга страниц: повтор не вызывает генерацию страниц заново, а только строит векторы."""
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        for n, (hour, text) in enumerate(TEXTS, start=1):
            raw = RawPost(
                tg_msg_id=n, posted_at=datetime(2026, 9, 12, hour, tzinfo=UTC), text=text, url=f"u{n}"
            )
            PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)
    before = [EmbedPostsStage(), LabelPostsStage(), NormalizeTagsStage(), MatchPostsStage()]
    progress = ProgressReporter()
    await PipelineRunner(settings, db, progress, stages=before).process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]
    runner = PipelineRunner(settings, db, progress, stages=[*before, GeneratePagesStage()])

    real_embed = fake_llm.embed
    page_calls = 0
    real_structured = fake_llm.structured

    async def failing_embed(texts: list[str]) -> list[list[float]]:
        raise RuntimeError("Model is unloaded")

    async def counting_structured(stage: str, **kw: object) -> object:
        nonlocal page_calls
        if stage == "page_generation":
            page_calls += 1
        return await real_structured(stage, **kw)  # type: ignore[arg-type]

    fake_llm.structured = counting_structured  # type: ignore[method-assign,assignment]
    fake_llm.embed = failing_embed  # type: ignore[method-assign]
    try:
        await runner.process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]
    except RuntimeError:
        pass
    else:
        raise AssertionError("embedding failure must fail the stage")
    assert page_calls == 2
    fake_llm.embed = real_embed  # type: ignore[method-assign]
    await runner.process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]
    assert page_calls == 2, "страницы не должны генерироваться повторно"
    with db.session() as s:
        from newsagg.storage.vectors import existing_ids

        ready = [p.id for p in s.scalars(select(Page)) if p.status == PageStatus.READY]
        assert ready and existing_ids(s, "vec_pages", ready) == set(ready)
