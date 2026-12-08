"""MODULE_CONTRACT: tests/acceptance/test_feed_kinds.py
PURPOSE: acceptance check that the feed splits pages into "news" and "articles" by the material types of
    their source posts, and that a mixed page is shown in both (task T-011)
LINKS: newsagg.services.feed.FeedService.pages, tasks/T-011-feed-kinds-news-articles.md
KEYWORDS: feed kind, news, articles, material_type, mixed page, area filter
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from newsagg.config import Settings
from newsagg.services.feed import FeedService
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import AssignedBy, PageForm, PostForm, PostKind
from newsagg.storage.models import Area, PostLabel
from newsagg.storage.repositories import ChannelRepository, PageRepository, PostRepository

DAY = date(2026, 10, 10)
# title -> material types of the page's source posts (None = a post labeled without the LLM)
PAGES: dict[str, list[str | None]] = {
    "news_only": ["новость"],
    "announce_only": ["анонс"],
    "opinion_only": ["мнение"],
    "research_and_review": ["исследование", "обзор"],
    "mixed": ["новость", "мнение"],
    "untyped": [None],
    "vacancy_typed": ["вакансия"],
}


@pytest.fixture
def feed(db: Database, settings: Settings) -> FeedService:
    """PURPOSE: a day with one page per case in PAGES; "mixed" and "opinion_only" belong to area politics."""
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        area = Area(name="политика")
        s.add(area)
        s.flush()
        msg_id = 0
        for title, types in PAGES.items():
            in_area = title in ("mixed", "opinion_only")
            page = PageRepository(s).create(
                DAY,
                title=title,
                gist="g",
                form=PageForm.POST,
                area_id=area.id if in_area else None,
                run_id=None,
            )
            for material_type in types:
                msg_id += 1
                raw = RawPost(
                    tg_msg_id=msg_id,
                    posted_at=datetime(2026, 10, 10, 9, msg_id, tzinfo=UTC),
                    text=f"text {msg_id}",
                    url=f"u{msg_id}",
                )
                post = PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)
                assert post is not None
                s.add(
                    PostLabel(
                        post_id=post.id,
                        kind=PostKind.CONTENT,
                        form=PostForm.SHORT,
                        material_type=material_type,
                    )
                )
                PageRepository(s).add_source(
                    page.id, post.id, matched_by=AssignedBy.LLM, reason=None, run_id=None
                )
    return FeedService(db, settings)


def titles(feed: FeedService, **kwargs: object) -> set[str]:
    return {view.title for view in feed.pages(DAY, **kwargs)}  # type: ignore[arg-type]


def test_news_feed(feed: FeedService) -> None:
    assert titles(feed, kind="news") == {"news_only", "announce_only", "mixed", "untyped", "vacancy_typed"}


def test_articles_feed(feed: FeedService) -> None:
    assert titles(feed, kind="articles") == {"opinion_only", "research_and_review", "mixed"}


def test_every_page_is_in_some_feed_and_mixed_is_in_both(feed: FeedService) -> None:
    news, articles = titles(feed, kind="news"), titles(feed, kind="articles")
    assert news | articles == set(PAGES), "no page may fall out of both feeds"
    assert news & articles == {"mixed"}
    assert titles(feed) == set(PAGES), "without `kind` the full day is returned as before"


def test_kind_combines_with_area_filter(feed: FeedService) -> None:
    assert titles(feed, kind="news", area="политика") == {"mixed"}
    assert titles(feed, kind="articles", area="политика") == {"opinion_only", "mixed"}
