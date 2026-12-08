"""MODULE_CONTRACT: sources/base.py
PURPOSE: common interface of post sources (DESIGN §5.1) - a source returns ChannelInfo and RawPost, and the
    pipeline (`pipeline.fetch`) saves them; a new source is a new implementation of `Source`.
LINKS: DESIGN §5.1, pipeline.fetch, sources.telegram.TelegramSource
INVARIANTS: a source knows nothing about the database; `RawPost.posted_at` is a timezone-aware datetime.
KEYWORDS: source protocol, ChannelInfo, RawPost, watermark, after_id, unread state, mark_read
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class ChannelInfo:
    """PURPOSE: a channel as the source reports it, including its read state inside the source."""

    tg_id: int
    title: str
    username: str | None = None
    # Read state kept by the source itself (Telegram); None - the source does not know it
    unread_count: int | None = None
    read_max_id: int | None = None  # id of the last read message


@dataclass(frozen=True)
class RawPost:
    """PURPOSE: one post as the source delivered it; `posted_at` is a timezone-aware datetime."""

    tg_msg_id: int
    posted_at: datetime
    text: str
    url: str
    # Largest message id in the post (for an album - the last message); the channel watermark
    last_msg_id: int | None = None
    links: tuple[str, ...] = field(default_factory=tuple)
    # Links together with the text they sit on, in order of appearance: (text, url).
    # Needed to tell which link belongs to which line of the post (vacancies, DESIGN §9.8).
    link_anchors: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    media_type: str | None = None
    views: int | None = None
    forwards: int | None = None
    fwd_from: str | None = None
    grouped_id: int | None = None
    n_messages: int = 1  # how many source messages were merged into this post (album > 1)


class Source(Protocol):
    """PURPOSE: the contract every post source implements - list channels, fetch posts, mark them read.
    INVARIANTS: the protocol cannot enforce these; implementations must keep them. `fetch` yields posts
        from oldest to newest.
    """

    name: str

    async def list_channels(self) -> list[ChannelInfo]:
        """PURPOSE: channels to read from."""
        ...

    def fetch(
        self,
        channel: ChannelInfo,
        *,
        after_id: int | None,
        since: datetime,
        newest: int | None = None,
    ) -> AsyncIterator[RawPost]:
        """PURPOSE: stream a channel's posts from oldest to newest.
        INVARIANTS: the protocol intends `since` to bound the first read when `after_id` is None, and
            `newest` to cap the read at the newest messages. Implementations may differ: the Telegram
            implementation ignores `since` when `newest` is set, and the pipeline passes `newest` only in
            unread_only mode (see TelegramSource.fetch).

        Args:
            channel: the channel.
            after_id: take messages newer than this id; if None - start from `since`.
            since: lower time bound for the first read of the channel.
            newest: if set - at most this many **newest** messages.
        """
        ...

    async def mark_read(self, channel: ChannelInfo, max_id: int) -> None:
        """PURPOSE: mark the channel's messages up to `max_id` (inclusive) as read in the source itself."""
        ...
