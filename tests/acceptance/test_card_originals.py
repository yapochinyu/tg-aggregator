"""MODULE_CONTRACT: tests/acceptance/test_card_originals.py
PURPOSE: acceptance check that a page view carries the original text and the links of every source post,
    so the card can show the originals without opening Telegram (task T-013)
LINKS: newsagg.services.feed.SourceView, newsagg.ui.components.page_card, tasks/T-013-card-originals.md
KEYWORDS: originals, source text, links, link_anchors, page card
"""

from __future__ import annotations

import inspect
from datetime import UTC, date, datetime

from newsagg.config import Settings
from newsagg.services.feed import FeedService
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import AssignedBy, PageForm
from newsagg.storage.repositories import ChannelRepository, PageRepository, PostRepository

DAY = date(2026, 10, 10)
FIRST = "Первый пост.\nВторая строка с <тегом> и ссылкой."
SECOND = "Второй пост, загружен до v0.12."


def test_page_view_carries_original_text_and_links(db: Database, settings: Settings) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        page = PageRepository(s).create(
            DAY, title="t", gist="g", form=PageForm.STORY, area_id=None, run_id=None
        )
        posts = [
            RawPost(
                tg_msg_id=1,
                posted_at=datetime(2026, 10, 10, 9, tzinfo=UTC),
                text=FIRST,
                url="https://t.me/c/1",
                links=("https://a.example/x",),
                link_anchors=(("ссылкой", "https://a.example/x"),),
            ),
            # a post loaded before v0.12: plain link list, no anchors
            RawPost(
                tg_msg_id=2,
                posted_at=datetime(2026, 10, 10, 10, tzinfo=UTC),
                text=SECOND,
                url="https://t.me/c/2",
                links=("https://b.example/y",),
            ),
        ]
        for raw in posts:
            post = PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)
            assert post is not None
            PageRepository(s).add_source(
                page.id, post.id, matched_by=AssignedBy.LLM, reason=None, run_id=None
            )

    (view,) = FeedService(db, settings).pages(DAY)
    first, second = view.sources
    assert first.text == FIRST, "the text is passed as stored; escaping is the card's job"
    assert second.text == SECOND
    assert first.links == [("ссылкой", "https://a.example/x")], "anchors: (link text, address)"
    assert second.links == [("https://b.example/y", "https://b.example/y")], "no anchors: address as text"
    assert first.url == "https://t.me/c/1", "the link to the Telegram post stays"


def test_page_card_shows_originals() -> None:
    """PURPOSE: static check - the card has an "Оригиналы" section built from source.text."""
    from newsagg.ui import components

    source = inspect.getsource(components.page_card)
    assert "Оригинал" in source, "the card needs an expandable originals section"
    assert ".text" in source and "html.escape" in source, "post text must be escaped before ui.html"
