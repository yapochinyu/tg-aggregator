"""Закладки и оценки, стадия вакансий, сортировка и фильтры ленты."""

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from newsagg.config import Settings
from newsagg.services.feed import FeedService, PageView, select_pages
from newsagg.services.marks import MarkService, Reaction
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import ChannelMode, PageForm
from newsagg.storage.repositories import ChannelRepository, PageRepository, PostRepository
from tests.conftest import FakeLLM

DAY = date(2026, 9, 12)


def _add_post(db: Database, channel_id: int, msg_id: int, body: str) -> int:
    with db.session() as s:
        raw = RawPost(
            tg_msg_id=msg_id,
            posted_at=datetime(2026, 9, 12, 9, msg_id, tzinfo=UTC),
            text=body,
            url=f"u{msg_id}",
        )
        post = PostRepository(s).add_if_new(channel_id, raw, local_date=DAY, run_id=None)
        assert post is not None
        return post.id


def _view(page_id: int, score: int | None, area: str, tags: list[str]) -> PageView:
    return PageView(
        id=page_id,
        local_date=DAY,
        area=area,
        title=f"t{page_id}",
        form="post",
        status="ready",
        gist="",
        analysis_html="",
        interest_score=score,
        interest_kind="событие",
        interesting=None,
        interest_reason=None,
        tags=tags,
        sources=[],
        links=[],
        bookmarked=False,
        reaction=0,
    )


def test_select_pages_sorts_and_filters() -> None:
    views = [
        _view(1, 4, "политика", ["политика/санкции"]),
        _view(2, 9, "экономика", ["экономика/ставка", "политика/цб"]),
        _view(3, None, "экономика", ["экономика/нефть"]),
        _view(4, 7, "политика", ["политика"]),
    ]
    assert [v.id for v in select_pages(views)] == [2, 4, 1, 3], "от интересного к менее интересному"
    assert [v.id for v in select_pages(views, min_score=7)] == [2, 4]
    assert [v.id for v in select_pages(views, sort="area")] == [4, 1, 2, 3], "внутри области — по интересу"
    # Имя области выбирает все её теги; точный тег — только его
    assert [v.id for v in select_pages(views, tags=["политика"])] == [2, 4, 1]
    assert [v.id for v in select_pages(views, tags=["экономика/нефть", "политика/санкции"])] == [1, 3]
    counts = dict(FeedService.tag_counts(views))
    assert counts["политика"] == 3 and counts["экономика"] == 2 and counts["экономика/ставка"] == 1


def test_marks_toggle_and_bookmarks(db: Database, settings: Settings) -> None:
    with db.session() as s:
        channel_id = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал")).id
        page_id = (
            PageRepository(s)
            .create(DAY, title="Страница", gist="g", form=PageForm.POST, area_id=None, run_id=None)
            .id
        )
    post_id = _add_post(db, channel_id, 1, "Ищем Junior Data Scientist")
    marks = MarkService(db)

    assert marks.toggle_bookmark("page", page_id) is True
    assert marks.toggle_reaction("page", page_id, Reaction.LIKE) == Reaction.LIKE
    assert marks.toggle_reaction("page", page_id, Reaction.DISLIKE) == Reaction.DISLIKE, "оценка заменяется"
    assert marks.toggle_reaction("page", page_id, Reaction.DISLIKE) == Reaction.NONE, "повтор снимает оценку"
    assert marks.toggle_reaction("page", page_id, Reaction.LIKE) == Reaction.LIKE
    assert marks.page_states([page_id]) == {page_id: (True, 1)}
    assert marks.toggle_bookmark("post", post_id) is True

    assert marks.bookmarked_page_ids() == [page_id]
    assert marks.bookmarked_post_ids() == [post_id]
    view = FeedService(db, settings).pages_by_ids([page_id, 999])[0]
    assert view.bookmarked and view.reaction == Reaction.LIKE

    assert marks.toggle_bookmark("page", page_id) is False
    assert marks.bookmarked_page_ids() == []
    assert marks.page_states([page_id]) == {page_id: (False, 1)}, "снятие закладки не трогает оценку"


def test_migration_rescales_interest_and_resets_vacancies(settings: Settings) -> None:
    from alembic import command
    from alembic.config import Config

    from newsagg.storage.db import MIGRATIONS_DIR

    database = Database(settings.db_path)
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", database.url)
    with database.engine.begin() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "fbd04d95f9d7")  # схема до изменений
        connection.execute(
            text(
                "INSERT INTO pages (local_date, title, form, gist, analysis, interest_score, interesting, "
                "status, created_at, updated_at) VALUES ('2026-09-12', 't', 'post', '', '', 4, 1, 'ready', "
                "'2026-09-12', '2026-09-12')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO day_stages (local_date, stage, status, counters, updated_at) VALUES "
                "('2026-09-12', 'vacancies', 'done', '{}', '2026-09-12'), "
                "('2026-09-12', 'label', 'done', '{}', '2026-09-12')"
            )
        )
    database.migrate()
    with database.session() as s:
        assert s.execute(text("SELECT interest_score, interesting FROM pages")).one() == (8, 1)
        assert [r[0] for r in s.execute(text("SELECT stage FROM day_stages"))] == ["label"]
        assert s.execute(text("SELECT count(*) FROM vacancy_posts")).scalar() == 0
    database.dispose()


async def test_rescore_updates_only_interest(db: Database, settings: Settings, fake_llm: FakeLLM) -> None:
    from newsagg.processors.interest import rescore_pages
    from newsagg.storage.enums import PageStatus

    with db.session() as s:
        pages = PageRepository(s)
        ready = pages.create(DAY, title="Готовая", gist="суть", form=PageForm.POST, area_id=None, run_id=None)
        ready.status = PageStatus.FROZEN
        ready.analysis = "Анализ {{post:1}}."
        ready.interest_score, ready.interesting = 10, True
        dirty_id = pages.create(
            DAY, title="Черновик", gist="", form=PageForm.POST, area_id=None, run_id=None
        ).id
        ready_id = ready.id

    counters = await rescore_pages(settings, db, fake_llm, day=DAY)  # type: ignore[arg-type]
    assert counters == {"rescored": 1}, "несгенерированная страница не оценивается"
    with db.session() as s:
        page = PageRepository(s).get(ready_id)
        assert page is not None
        assert (page.interest_score, page.interest_kind, page.interesting) == (3, "материал", False)
        assert page.title == "Готовая" and page.status == PageStatus.FROZEN, "страница не переписана"
        draft = PageRepository(s).get(dirty_id)
        assert draft is not None and draft.interest_score is None


def test_preferences_save_interest_criteria(settings: Settings, tmp_path: Path) -> None:
    from newsagg.services.preferences import PreferenceService

    prefs = PreferenceService(settings.model_copy(update={"root": tmp_path}))
    assert prefs.interest_criteria() == ""
    assert prefs.save_interest_criteria("  10 — важно\n1 — пусто  ") is True
    assert prefs.interest_criteria() == "10 — важно\n1 — пусто"
    assert prefs.save_interest_criteria("10 — важно\n1 — пусто") is False, "текст не менялся"
    with pytest.raises(ValueError):
        prefs.save_interest_criteria("   ")
    assert (tmp_path / "config" / "instructions" / "interest.md").exists()


def test_channel_modes_by_ids(db: Database, settings: Settings) -> None:
    from newsagg.services.channels import ChannelService

    with db.session() as s:
        ids = [ChannelRepository(s).upsert(ChannelInfo(tg_id=n, title=f"Канал {n}")).id for n in (1, 2, 3)]
    service = ChannelService(db, settings)
    assert service.set_mode_by_ids(ids[:2], ChannelMode.VACANCIES) == 2
    assert service.set_enabled_by_ids([ids[2], 999], False) == 1, "несуществующий id пропущен"
    views = {c.id: c for c in service.all_channels()}
    assert [views[i].mode for i in ids] == ["vacancies", "vacancies", "auto"]
    assert [views[i].enabled for i in ids] == [True, True, False]


def test_page_view_is_frozen_copyable() -> None:
    view = replace(_view(1, 5, "a", []), bookmarked=True, reaction=-1)
    assert view.bookmarked and view.reaction == -1
