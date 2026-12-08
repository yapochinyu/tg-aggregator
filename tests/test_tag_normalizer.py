"""Нормализатор областей: синоним, частная тема, новая область, запасной путь без модели."""

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select

from newsagg.config import Settings
from newsagg.llm.client import LLMError
from newsagg.llm.schemas import TagDecisionOut, TagNormalizationOut
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.stages import StageContext
from newsagg.processors.tags import NormalizeTagsStage
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import AreaStatus, PostForm, PostKind
from newsagg.storage.models import Area, PostLabel, PostTag, Tag
from newsagg.storage.repositories import ChannelRepository, PostRepository

DAY = date(2026, 9, 28)

DECISIONS = {
    "машинное-обучение": ("map", "data-science", ""),
    "космонавтика": ("too_narrow", "технологии", ""),
    "медицина": ("new", "медицина", "здоровье, болезни, лечение"),
}


class NormalizerLLM:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    async def structured(self, stage: str, *, system: str, user: str, schema: type, **_: Any) -> Any:
        self.calls.append(user)
        assert schema is TagNormalizationOut
        if self.fail:
            raise LLMError("недоступна")
        names = [line[2:].split(":")[0] for line in user.splitlines() if line.startswith("- ")]
        return TagNormalizationOut(
            decisions=[
                TagDecisionOut(name=n, reason="тест", action=a, target=t, description=d)
                for n in names
                for a, t, d in [DECISIONS[n]]
            ]
        )


def _seed(db: Database, raw_tags: list[list[str]]) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        for n, tags in enumerate(raw_tags, start=1):
            raw = RawPost(
                tg_msg_id=n, posted_at=datetime(2026, 9, 28, 10, tzinfo=UTC), text=f"пост {n}", url="u"
            )
            post = PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)
            assert post is not None
            s.add(
                PostLabel(
                    post_id=post.id,
                    gist=f"суть {n}",
                    kind=PostKind.CONTENT,
                    form=PostForm.SHORT,
                    raw_tags=tags,
                )
            )


def _ctx(settings: Settings, db: Database, llm: Any) -> StageContext:
    return StageContext(
        settings=settings,
        db=db,
        llm=llm,
        clock=DayClock.from_settings(settings),
        progress=ProgressReporter(),
        day=DAY,
        run_id=None,
    )


def _post_tags(db: Database) -> dict[int, list[str]]:
    with db.session() as s:
        rows = s.execute(
            select(PostTag.post_id, Tag.name).join(Tag, Tag.id == PostTag.tag_id).order_by(PostTag.rank)
        ).tuples()
        result: dict[int, list[str]] = {}
        for post_id, name in rows:
            result.setdefault(post_id, []).append(name)
        return result


async def test_normalizer_maps_narrows_and_creates(db: Database, settings: Settings) -> None:
    _seed(
        db,
        [
            ["машинное-обучение/nlp", "экономика/ставки"],
            ["космонавтика/ракеты"],
            ["медицина/онкология"],
        ],
    )
    llm = NormalizerLLM()
    counters = await NormalizeTagsStage().run(_ctx(settings, db, llm))

    assert counters["new_area_names"] == 3
    assert counters["map"] == counters["too_narrow"] == counters["new"] == 1
    assert len(llm.calls) == 1, "все новые имена — одним запросом"
    assert _post_tags(db) == {
        1: ["data-science/nlp", "экономика/ставки"],
        2: ["технологии/космонавтика"],
        3: ["медицина/онкология"],
    }
    with db.session() as s:
        medicine = s.scalar(select(Area).where(Area.name == "медицина"))
        assert medicine is not None and medicine.status == AreaStatus.CANDIDATE
        assert medicine.description == "здоровье, болезни, лечение"
        assert s.scalar(select(Area).where(Area.name == "машинное-обучение")) is None

    # Те же имена на следующий день разрешаются алиасами, без модели
    _seed_next_day(db)
    llm_again = NormalizerLLM()
    counters = await NormalizeTagsStage().run(_ctx(settings, db, llm_again))
    assert llm_again.calls == []
    assert counters["new_area_names"] == 0


def _seed_next_day(db: Database) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        raw = RawPost(tg_msg_id=99, posted_at=datetime(2026, 9, 28, 20, tzinfo=UTC), text="ещё", url="u")
        post = PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)
        assert post is not None
        s.add(
            PostLabel(
                post_id=post.id,
                gist="ещё",
                kind=PostKind.CONTENT,
                form=PostForm.SHORT,
                raw_tags=["машинное-обучение/cv", "космонавтика"],
            )
        )


async def test_normalizer_falls_back_to_candidates_when_model_fails(db: Database, settings: Settings) -> None:
    _seed(db, [["космонавтика/ракеты"]])
    counters = await NormalizeTagsStage().run(_ctx(settings, db, NormalizerLLM(fail=True)))
    assert counters["fallback"] == 1
    assert _post_tags(db) == {1: ["космонавтика/ракеты"]}
    with db.session() as s:
        area = s.scalar(select(Area).where(Area.name == "космонавтика"))
        assert area is not None and area.status == AreaStatus.CANDIDATE
