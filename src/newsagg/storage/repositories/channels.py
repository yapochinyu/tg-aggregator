"""MODULE_CONTRACT: storage/repositories/channels.py
PURPOSE: channel repository - upsert from Telegram subscriptions, lookup by name, post counts, watermark
LINKS: storage.models.Channel, sources.base.ChannelInfo, DESIGN §5.2
KEYWORDS: channel, upsert, username, watermark, last_message_id, post_counts
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from newsagg.sources.base import ChannelInfo
from newsagg.storage.models import Channel, Post


class ChannelRepository:
    """PURPOSE: queries and writes for Telegram channels (`channels` table)."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def upsert(self, info: ChannelInfo) -> Channel:
        """PURPOSE: create the channel, or refresh its title and username if it exists.
        INVARIANTS: matches by tg_id; never changes mode, enabled or last_message_id;
            flushes, does not commit.
        """
        channel = self.s.scalar(select(Channel).where(Channel.tg_id == info.tg_id))
        if channel is None:
            channel = Channel(tg_id=info.tg_id, username=info.username, title=info.title)
            self.s.add(channel)
        else:
            channel.username = info.username
            channel.title = info.title
        self.s.flush()
        return channel

    def all(self) -> list[Channel]:
        return list(self.s.scalars(select(Channel).order_by(Channel.title)))

    def find(self, name: str) -> Channel | None:
        """PURPOSE: find a channel by @username (case-insensitive, `@` optional), else by exact title.
        INVARIANTS: returns None when neither matches.
        """
        username = name.strip().lstrip("@").lower()
        channel = self.s.scalar(select(Channel).where(func.lower(Channel.username) == username))
        if channel is None:
            channel = self.s.scalar(select(Channel).where(Channel.title == name.strip()))
        return channel

    def post_counts(self) -> dict[int, int]:
        """PURPOSE: number of stored posts per channel id (channels without posts are absent)."""
        rows = self.s.execute(select(Post.channel_id, func.count()).group_by(Post.channel_id)).tuples()
        return {channel_id: count for channel_id, count in rows}

    def set_watermark(self, channel_id: int, last_message_id: int) -> None:
        """PURPOSE: advance the channel's read watermark (`last_message_id`).
        INVARIANTS: never moves the watermark backwards; does nothing for an unknown channel.
        """
        channel = self.s.get(Channel, channel_id)
        if channel is not None and (channel.last_message_id or 0) < last_message_id:
            channel.last_message_id = last_message_id
