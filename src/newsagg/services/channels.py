"""MODULE_CONTRACT: services/channels.py
PURPOSE: Telegram channels and their processing modes (DESIGN §5.3), used by the Settings tab and the CLI
    (`newsagg channels`, `channel-mode`, `channels-only` in cli.py).
    Modes: auto - full processing of each post; vacancies - no LLM labeling (saves labeling time), the post
    is labeled as a vacancy, so the pages stage skips it; ignore - kept in Originals, not labeled by the LLM.
LINKS: DESIGN §5.3, ADR-0012, storage.repositories.ChannelRepository, pipeline.fetch.list_channels
KEYWORDS: channels, mode, auto, vacancies, ignore, enabled, sync from Telegram, enable_only
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from newsagg.config import Settings
from newsagg.storage.db import Database
from newsagg.storage.enums import ChannelMode
from newsagg.storage.models import Channel
from newsagg.storage.repositories import ChannelRepository

# RATIONALE: ChannelMode is re-exported here, so the Settings tab does not import storage
__all__ = ["ChannelMode", "ChannelService", "ChannelView", "ModeChangeResult", "SyncResult"]

# Hints that a channel posts vacancies, matched in its title or @username. Only a suggestion:
# the user sets the mode, so false matches are acceptable.
_VACANCY_HINTS = re.compile(
    r"ваканс|стажир|карьер|оффер|нанима|найм|jobs?\b|jobs?_|_jobs?|career|intern|hiring|vakans",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ChannelView:
    """PURPOSE: one channel row for the Settings tab; `mode` is the stored value auto, vacancies or ignore."""

    id: int
    username: str | None
    title: str
    mode: str
    enabled: bool
    posts: int


@dataclass(frozen=True)
class SyncResult:
    """PURPOSE: outcome of a Telegram sync - subscriptions read, channels that were new to the DB, their ids.
    INVARIANTS: `new_ids` holds each new channel once, in subscription order; `new == len(new_ids)`."""

    total: int
    new: int
    new_ids: list[int]


@dataclass(frozen=True)
class ModeChangeResult:
    """PURPOSE: result of a change by name - `changed` holds @username or title of each channel found,
    `not_found` the names that matched no channel."""

    changed: list[str]
    not_found: list[str]


class ChannelService:
    """PURPOSE: channel list, sync from Telegram subscriptions, and mode / enabled switches.
    INVARIANTS: each method opens its own short session; Telegram is never read inside a session.
    """

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    async def sync_from_telegram(self) -> SyncResult:
        """PURPOSE: add or refresh every subscribed channel in the DB; no posts are loaded.
        INVARIANTS: `total` is the number of subscriptions read; `new` counts channels whose tg_id was not in
            the DB before this call (checked before upsert), `new_ids` are their DB ids; Telegram is read
            before the DB session opens (ADR-0011); existing channels keep mode, enabled and watermark
            (upsert changes only title and username); channels no longer subscribed are not removed.
        """
        from newsagg.pipeline.fetch import list_channels

        channels = await list_channels(self.settings)
        new_ids: list[int] = []
        with self.db.session() as s:
            repo = ChannelRepository(s)
            known = {c.tg_id for c in repo.all()}
            for info in channels:
                is_new = info.tg_id not in known
                channel = repo.upsert(info)
                if is_new:
                    known.add(info.tg_id)
                    new_ids.append(channel.id)
        return SyncResult(total=len(channels), new=len(new_ids), new_ids=new_ids)

    def all_channels(self) -> list[ChannelView]:
        """PURPOSE: every channel with its stored post count, ordered by title.
        INVARIANTS: a channel without posts has count 0.
        """
        with self.db.session() as s:
            repo = ChannelRepository(s)
            counts = repo.post_counts()
            return [
                ChannelView(c.id, c.username, c.title, c.mode.value, c.enabled, counts.get(c.id, 0))
                for c in repo.all()
            ]

    def set_mode(self, names: list[str], mode: ChannelMode) -> ModeChangeResult:
        """PURPOSE: set the mode of channels found by @username (case-insensitive) or by exact title.
        INVARIANTS: names that match no channel go to not_found; a channel already in that mode is still
            listed as changed; all changes are saved in one session.
        """
        changed, not_found = [], []
        with self.db.session() as s:
            repo = ChannelRepository(s)
            for name in names:
                channel = repo.find(name)
                if channel is None:
                    not_found.append(name)
                    continue
                channel.mode = mode
                changed.append(f"@{channel.username}" if channel.username else channel.title)
        return ModeChangeResult(changed, not_found)

    def set_mode_by_ids(self, channel_ids: list[int], mode: ChannelMode) -> int:
        """PURPOSE: set the mode of channels by id (Settings tab).
        Returns the number of channels matched by id, including those already in that mode.
        """
        return self._update(channel_ids, lambda channel: setattr(channel, "mode", mode))

    def set_enabled_by_ids(self, channel_ids: list[int], enabled: bool) -> int:
        """PURPOSE: enable or disable channels by id; returns the number of channels matched by id.
        INVARIANTS: a disabled channel is not fetched from Telegram, so it is not marked read either
            (pipeline.fetch skips it); the count includes channels already in that state.
        """
        return self._update(channel_ids, lambda channel: setattr(channel, "enabled", enabled))

    def _update(self, channel_ids: list[int], change: Callable[[Channel], None]) -> int:
        wanted = set(channel_ids)
        with self.db.session() as s:
            channels = [c for c in ChannelRepository(s).all() if c.id in wanted]
            for channel in channels:
                change(channel)
            return len(channels)

    def enable_only(self, names: list[str], *, ids: list[int] | None = None) -> tuple[ModeChangeResult, int]:
        """PURPOSE: enable the named channels and disable every other enabled channel.
        INVARIANTS: `ids` (Settings tab) are kept enabled like the names, without a name lookup;
            unknown names are only reported in not_found, but the other channels are still disabled,
            so empty `names` without `ids` (or `ids=[]`), or a fully unknown list, disables all enabled
            channels (the CLI path; the Settings tab never allows it: it refuses an empty selection);
            disabled channels are neither
            fetched nor labeled; the count is of the channels switched off by this call.
        RATIONALE: 186 subscriptions at once would take hours of model time (about 900 posts a day,
            DESIGN §8.2), so the set is narrowed first and widened later.

        Returns:
            The result for the named channels, and the number of other channels switched off.
        """
        changed: list[str] = []
        not_found: list[str] = []
        with self.db.session() as s:
            repo = ChannelRepository(s)
            keep_ids: set[int] = set(ids or [])
            for item in repo.all():
                if item.id in keep_ids:
                    item.enabled = True
            for name in names:
                found = repo.find(name)
                if found is None:
                    not_found.append(name)
                    continue
                found.enabled = True
                keep_ids.add(found.id)
                changed.append(f"@{found.username}" if found.username else found.title)
            disabled = 0
            for channel in repo.all():
                if channel.id not in keep_ids and channel.enabled:
                    channel.enabled = False
                    disabled += 1
        return ModeChangeResult(changed, not_found), disabled

    def suggest_vacancy_channels(self) -> list[ChannelView]:
        """PURPOSE: auto-mode channels whose title or @username looks like a vacancy channel (a hint only).
        INVARIANTS: matched case-insensitively against _VACANCY_HINTS; order as in all_channels (by title);
            changes no mode.
        """
        return [
            c
            for c in self.all_channels()
            if c.mode == ChannelMode.AUTO and _VACANCY_HINTS.search(f"{c.title} {c.username or ''}")
        ]
