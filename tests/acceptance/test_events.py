"""PURPOSE: verify an events digest, reposts, retry and marks through the pipeline and services."""

from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy import select

from newsagg.config import Settings
from newsagg.llm.client import LLMError
from newsagg.llm.schemas import EventItemOut, EventPostOut
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.pipeline.stages import StageError
from newsagg.processors.events import EventsStage
from newsagg.services.events import EventKind, EventService
from newsagg.services.marks import MarkService, Reaction
from newsagg.storage.db import Database
from newsagg.storage.enums import ChannelMode
from newsagg.storage.models import Channel, EventPost, Post
from tests.conftest import FakeLLM


class _EventLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__()
        self.fail_once = True

    async def structured(self, stage: str, *, system: str, user: str, schema: type, **kwargs: Any) -> Any:
        assert stage == "events" and schema is EventPostOut
        self.calls.append(user)
        assert "example.com" not in user and "http://" not in user and "https://" not in user
        labels = kwargs["json_schema"]["properties"]["events"]["items"]["properties"]["link"]["enum"]
        starts_on = "2027-02-12" if "Следующий выпуск" in user else "2027-01-12"
        hackathon = EventItemOut(
            kind="hackathon",
            title="Data Jam",
            starts_on=starts_on,
            registration_until="",
            link="L1",
        )
        if "Подборка" in user:
            assert labels == ["L1", "L2", "none"]
            return EventPostOut(
                reasoning="два анонса",
                events=[
                    hackathon,
                    EventItemOut(
                        kind="competition",
                        title="ML Cup",
                        starts_on="2027-01-16",
                        registration_until="2027-01-10",
                        link="L2",
                    ),
                    EventItemOut(
                        kind="event",
                        title="Лекция",
                        starts_on="не указано",
                        registration_until="",
                        link="L9",
                    ),
                ],
            )
        if "Повтор" in user and self.fail_once:
            self.fail_once = False
            raise LLMError("test failure")
        if "Итоги" in user:
            return EventPostOut(reasoning="событие прошло", events=[])
        assert labels == ["L1", "none"]
        return EventPostOut(reasoning="анонс", events=[hackathon])


async def test_event_digest_and_retry(db: Database, settings: Settings) -> None:
    day = date(2026, 12, 8)
    jam = "https://example.com/data-jam?utm_source=test"
    cup = "https://example.org/cup#registration"
    with db.session() as s:
        channel = Channel(tg_id=501, title="Анонсы")
        jobs = Channel(tg_id=502, title="Вакансии", mode=ChannelMode.VACANCIES)
        s.add_all([channel, jobs])
        s.flush()
        for i, (text, urls, anchors) in enumerate(
            [
                (
                    f"Подборка: хакатон Data Jam {jam} и соревнование ML Cup {cup}",
                    [jam, cup],
                    [[jam, jam], [cup, cup]],
                ),
                ("Повтор: хакатон Data Jam", ["https://example.com/data-jam"], None),
                ("Следующий выпуск: хакатон Data Jam", [jam], None),
                ("Итоги соревнования", [], None),
                ("Прочий пост", [], None),
                ("Хакатон в канале с вакансиями", [], None),
            ],
            start=1,
        ):
            s.add(
                Post(
                    channel_id=jobs.id if i == 6 else channel.id,
                    tg_msg_id=i,
                    text=text,
                    links=urls,
                    link_anchors=anchors,
                    url=f"https://t.me/example/{i}",
                    local_date=day,
                    posted_at=datetime(2026, 12, 8, i),
                )
            )

    llm = _EventLLM()
    runner = PipelineRunner(settings, db, ProgressReporter(), stages=[EventsStage()])
    with pytest.raises(StageError):
        await runner.process_day(day, llm, run_id=None)
    assert len(llm.calls) == 4
    await runner.process_day(day, llm, run_id=None)
    assert len(llm.calls) == 5

    service = EventService(db, settings)
    items = service.items()
    assert len(items) == 4
    assert {item.starts_on for item in service.items(kind=EventKind.HACKATHON)} == {
        date(2027, 1, 12),
        date(2027, 2, 12),
    }
    first_jam = next(item for item in items if item.starts_on == date(2027, 1, 12))
    assert first_jam.url == "https://example.com/data-jam"
    assert first_jam.posts == ["https://t.me/example/1", "https://t.me/example/2"]
    ml_cup = next(item for item in items if item.title == "ML Cup")
    assert ml_cup.url == cup
    assert ml_cup.registration_until == date(2027, 1, 10)
    lecture = next(item for item in items if item.kind == EventKind.EVENT)
    assert lecture.url is None and lecture.posts == ["https://t.me/example/1"] and lecture.starts_on is None
    with db.session() as s:
        assert len(list(s.scalars(select(EventPost)))) == 4

    marks = MarkService(db)
    assert marks.toggle_bookmark("event", ml_cup.id)
    assert marks.toggle_reaction("event", ml_cup.id, Reaction.LIKE) == Reaction.LIKE
    (saved,) = service.items(starred=True)
    assert saved.id == ml_cup.id and saved.reaction == Reaction.LIKE
