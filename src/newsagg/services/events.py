"""MODULE_CONTRACT: services/events.py
PURPOSE: return event cards for the Events and Bookmarks tabs.
LINKS: DESIGN §9.12, storage.repositories.events, ui.tabs.events
KEYWORDS: events, bookmarks, registration, source link, local calendar
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from newsagg.config import Settings
from newsagg.pipeline.days import DayClock
from newsagg.storage.db import Database
from newsagg.storage.enums import EventKind
from newsagg.storage.repositories.events import EventRepository

__all__ = ["EventKind", "EventService", "EventView"]


@dataclass(frozen=True)
class EventView:
    """PURPOSE: detached card data, including the first Telegram source and the direct link if known."""

    id: int
    kind: EventKind
    title: str
    starts_on: date | None
    registration_until: date | None
    url: str | None
    posts: list[str]
    first_seen: str
    bookmarked: bool
    reaction: int


class EventService:
    """PURPOSE: list event cards filtered by dates and kind in a single short database session."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.clock = DayClock.from_settings(settings)

    def items(
        self, *, days: int = 0, kind: EventKind | None = None, starred: bool = False, limit: int | None = None
    ) -> list[EventView]:
        """PURPOSE: newest announcements first; a positive period includes today."""
        start = self.clock.today() - timedelta(days=days - 1)
        since = self.clock.day_start_utc(start).replace(tzinfo=None) if days else None
        with self.db.session() as s:
            repo = EventRepository(s)
            events = repo.listing(since=since, kind=kind, starred=starred, limit=limit)
            posts = repo.sources([event.id for event in events])
            return [
                EventView(
                    event.id,
                    event.kind,
                    event.title,
                    event.starts_on,
                    event.registration_until,
                    event.url,
                    posts.get(event.id, []),
                    self.clock.format_local(event.first_seen_at),
                    event.starred,
                    event.reaction,
                )
                for event in events
            ]
