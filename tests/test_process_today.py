"""Текущий (незакрытый) день обрабатывается, и его стадии прогоняются при каждом запуске (ADR-0012)."""

from datetime import UTC, datetime, timedelta

from newsagg.config import Settings
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.pipeline.stages import StageContext, StageName
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.repositories import ChannelRepository, PostRepository
from tests.conftest import FakeLLM


class CountingStage:
    name = StageName.LABEL

    def __init__(self) -> None:
        self.days: list[object] = []

    async def run(self, ctx: StageContext) -> dict[str, int]:
        self.days.append(ctx.day)
        return {}


def _add_post(db: Database, clock: DayClock, msg_id: int, when: datetime) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        raw = RawPost(tg_msg_id=msg_id, posted_at=when, text="пост", url="u")
        PostRepository(s).add_if_new(channel.id, raw, local_date=clock.local_date(when), run_id=None)


async def test_today_is_processed_every_run(db: Database, settings: Settings, fake_llm: FakeLLM) -> None:
    clock = DayClock.from_settings(settings)
    today = clock.today()
    _add_post(db, clock, 1, datetime.now(UTC))

    stage = CountingStage()
    runner = PipelineRunner(settings, db, ProgressReporter(), stages=[stage])  # type: ignore[list-item]
    assert runner.pending_days() == [today]

    await runner.process_day(today, fake_llm, run_id=None)  # type: ignore[arg-type]
    await runner.process_day(today, fake_llm, run_id=None)  # type: ignore[arg-type]
    assert stage.days == [today, today], "у открытого дня статус done не мешает повторной обработке"
    assert runner.pending_days() == [today]


async def test_today_skipped_when_disabled(db: Database, settings: Settings) -> None:
    clock = DayClock.from_settings(settings)
    _add_post(db, clock, 1, datetime.now(UTC))
    off = settings.model_copy(update={"app": settings.app.model_copy(update={"process_today": False})})
    assert PipelineRunner(off, db, ProgressReporter(), stages=[]).pending_days() == []


async def test_closed_day_reopens_when_posts_arrive_after_processing(
    db: Database, settings: Settings, fake_llm: FakeLLM
) -> None:
    clock = DayClock.from_settings(settings)
    yesterday_noon = datetime.now(UTC) - timedelta(days=1)
    yesterday = clock.local_date(yesterday_noon)
    _add_post(db, clock, 1, yesterday_noon)

    stage = CountingStage()
    runner = PipelineRunner(settings, db, ProgressReporter(), stages=[stage])  # type: ignore[list-item]
    await runner.process_day(yesterday, fake_llm, run_id=None)  # type: ignore[arg-type]
    assert yesterday not in runner.pending_days(), "обработанный закрытый день не повторяется"

    _add_post(db, clock, 2, yesterday_noon)  # загружен после полуночи, но датирован вчерашним днём
    assert yesterday in runner.pending_days(), "день с постами, пришедшими после обработки, снова в очереди"
    await runner.process_day(yesterday, fake_llm, run_id=None)  # type: ignore[arg-type]
    assert stage.days == [yesterday, yesterday]
    assert yesterday not in runner.pending_days()
