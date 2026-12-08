"""MODULE_CONTRACT: tests/acceptance/test_unread_limit_boundary.py
PURPOSE: acceptance check of the unread-limit boundary: a channel with exactly max_unread_per_channel unread
    messages is fully loaded and must be marked read; only a channel with more is partial (T-015)
LINKS: newsagg.pipeline.fetch._fetch_unread, ADR-0012, tasks/T-015-unread-limit-boundary.md
KEYWORDS: unread only, mark read, max_unread_per_channel, boundary, channels_partial
"""

from __future__ import annotations

from newsagg.config import Settings
from newsagg.sources.base import ChannelInfo
from newsagg.storage.db import Database
from tests.test_fetch_unread import FakeSource, _posts, _run, _settings

LIMIT = 3


def _source(unread_ids: list[int]) -> FakeSource:
    info = ChannelInfo(tg_id=1, title="A", username="a", unread_count=len(unread_ids), read_max_id=10)
    return FakeSource(channels=[info], messages={1: [9, 10, *unread_ids]})


async def test_exactly_limit_unread_is_complete_and_marked_read(db: Database, settings: Settings) -> None:
    source = _source([11, 12, 13])
    counters = await _run(source, _settings(settings, max_unread_per_channel=LIMIT), db)
    assert _posts(db) == {1: [11, 12, 13]}
    assert source.marked == [(1, 13)], "everything unread was loaded, so the channel is marked read"
    assert counters.get("channels_partial", 0) == 0
    assert counters["channels_marked_read"] == 1


async def test_more_than_limit_unread_is_partial_and_not_marked(db: Database, settings: Settings) -> None:
    source = _source([11, 12, 13, 14])
    counters = await _run(source, _settings(settings, max_unread_per_channel=LIMIT), db)
    saved = _posts(db)[1]
    assert len(saved) == LIMIT and max(saved) == 14, "only the newest LIMIT messages are stored"
    assert source.marked == [], "older unread messages were not loaded - the channel stays unread"
    assert counters["channels_partial"] == 1
    assert counters.get("channels_marked_read", 0) == 0
