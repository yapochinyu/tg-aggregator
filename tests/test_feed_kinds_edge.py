"""MODULE_CONTRACT: tests/test_feed_kinds_edge.py
PURPOSE: edge cases of PageRepository.for_day feed kinds: unlabeled sources, empty type lists, bad kind
LINKS: storage.repositories.pages.PageRepository.for_day, tests/acceptance/test_feed_kinds.py
KEYWORDS: feed kind, edge cases, ValueError, ordering
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import AssignedBy, PageForm, PostForm, PostKind
from newsagg.storage.models import PostLabel
from newsagg.storage.repositories import ChannelRepository, PageRepository, PostRepository

DAY = date(2026, 10, 10)
NEWS = ["новость", "анонс"]
ARTICLES = ["мнение", "обзор"]


def _add_page(s: Any, title: str, score: int | None, source: str | bool | None) -> None:
    """source: False = no source post; True = source without label; None/str = label with that type."""
    page = PageRepository(s).create(DAY, title=title, gist="g", form=PageForm.POST, area_id=None, run_id=None)
    page.interest_score = score
    if source is False:
        return
    channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="K"))
    n = page.id
    raw = RawPost(tg_msg_id=n, posted_at=datetime(2026, 10, 10, 9, 0, tzinfo=UTC), text="t", url=f"u{n}")
    post = PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)
    assert post is not None
    if source is not True:
        s.add(PostLabel(post_id=post.id, kind=PostKind.CONTENT, form=PostForm.SHORT, material_type=source))
    PageRepository(s).add_source(page.id, post.id, matched_by=AssignedBy.LLM, reason=None, run_id=None)


@pytest.fixture
def filled(db: Database) -> Database:
    with db.session() as s:
        _add_page(s, "no_sources", None, False)
        _add_page(s, "unlabeled", 3, True)
        _add_page(s, "null_type", 9, None)
        _add_page(s, "opinion", 5, "мнение")
    return db


def _titles(db: Database, **kw: Any) -> list[str]:
    with db.session() as s:
        return [p.title for p in PageRepository(s).for_day(DAY, **kw)]


def test_pages_without_article_sources_are_news(filled: Database) -> None:
    news = _titles(filled, kind="news", news_types=NEWS, article_types=ARTICLES)
    assert set(news) == {"no_sources", "unlabeled", "null_type"}
    assert _titles(filled, kind="articles", news_types=NEWS, article_types=ARTICLES) == ["opinion"]


def test_empty_article_types(filled: Database) -> None:
    assert _titles(filled, kind="articles", news_types=NEWS) == []
    assert len(_titles(filled, kind="news", news_types=NEWS)) == 4


def test_unknown_kind_raises(filled: Database) -> None:
    with pytest.raises(ValueError, match="foo"):
        _titles(filled, kind="foo")


def test_default_order(filled: Database) -> None:
    assert _titles(filled) == ["null_type", "opinion", "unlabeled", "no_sources"]
