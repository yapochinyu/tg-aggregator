"""MODULE_CONTRACT: storage/repositories/events.py
PURPOSE: select event candidates and link announcements to individual events.
LINKS: DESIGN §9.12, storage.models.Event, processors.events
KEYWORDS: event candidates, deduplication, event sources, registration
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import or_, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from newsagg.storage.enums import ChannelMode, EventKind
from newsagg.storage.models import Channel, Event, EventPost, EventSource, Post, PostLabel


@dataclass(frozen=True)
class EventDraft:
    """PURPOSE: extracted event fields with normalized keys for matching other announcements."""

    kind: EventKind
    title: str
    title_key: str
    starts_on: date | None
    registration_until: date | None
    url: str | None
    url_key: str | None


class EventRepository:
    """PURPOSE: query candidates and persist event announcements inside the caller's transaction."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def candidates(self, day: date, keywords: list[str]) -> list[Post]:
        """PURPOSE: find unprocessed announcements or keyword hits in enabled ordinary channels.
        RATIONALE: keyword hits can include registrations the generic labeling stage classifies as ads.
        """
        stmt = (
            select(Post, PostLabel.material_type)
            .join(Channel)
            .outerjoin(PostLabel, PostLabel.post_id == Post.id)
            .outerjoin(EventPost, EventPost.post_id == Post.id)
            .where(
                Post.local_date == day,
                Channel.enabled.is_(True),
                Channel.mode == ChannelMode.AUTO,
                EventPost.post_id.is_(None),
            )
            .order_by(Post.posted_at, Post.id)
        )
        words = tuple(word.casefold() for word in keywords if word.strip())
        pending = []
        for post, material in self.s.execute(stmt):
            text = post.text.casefold()
            if material == "анонс" or any(word in text for word in words):
                pending.append(post)
        return pending

    def claim_post(self, post_id: int) -> bool:
        """PURPOSE: mark a post done in the same transaction as its events.
        INVARIANTS: write first, so SQLite serializes concurrent extractions before they deduplicate.
        """
        stmt = insert(EventPost).values(post_id=post_id).on_conflict_do_nothing().returning(EventPost.post_id)
        return self.s.scalar(stmt) is not None

    def _find_same(self, draft: EventDraft) -> Event | None:
        stmt = select(Event).where(Event.kind == draft.kind, Event.title_key == draft.title_key)
        if draft.starts_on is not None:
            dated = self.s.scalar(stmt.where(Event.starts_on == draft.starts_on).order_by(Event.id).limit(1))
            if dated is not None:
                return dated
            stmt = stmt.where(Event.starts_on.is_(None))
        if draft.url_key is None:
            return None
        matches = list(self.s.scalars(stmt.where(Event.url_key == draft.url_key).limit(2)))
        # RATIONALE: an undated repost of a recurring event may match more than one edition.
        return matches[0] if len(matches) == 1 else None

    def upsert(self, draft: EventDraft, *, post_id: int, seen_at: datetime) -> bool:
        """PURPOSE: attach a source and return whether this was a new event.
        INVARIANTS: called only after claiming the post; repetitions fill missing link and date fields.
        """
        event = self._find_same(draft)
        created = event is None
        if event is None:
            event = Event(
                title=draft.title,
                kind=draft.kind,
                title_key=draft.title_key,
                first_seen_at=seen_at,
                starts_on=draft.starts_on,
                registration_until=draft.registration_until,
                url=draft.url,
                url_key=draft.url_key,
            )
            self.s.add(event)
            self.s.flush()
        else:
            event.starts_on = event.starts_on or draft.starts_on
            event.registration_until = event.registration_until or draft.registration_until
            if event.url is None:
                event.url, event.url_key = draft.url, draft.url_key
            event.first_seen_at = min(event.first_seen_at, seen_at)
        self.s.execute(
            insert(EventSource).values(event_id=event.id, post_id=post_id).on_conflict_do_nothing()
        )
        return created

    def listing(
        self, *, since: datetime | None, kind: EventKind | None, starred: bool, limit: int | None
    ) -> list[Event]:
        """PURPOSE: list visible events by first announcement, most recent first."""
        sources = select(EventSource.event_id).where(EventSource.event_id == Event.id).exists()
        stmt = select(Event).order_by(Event.first_seen_at.desc(), Event.id.desc())
        stmt = stmt.where(or_(sources, Event.url.is_not(None)))
        if since is not None:
            stmt = stmt.where(Event.first_seen_at >= since)
        if kind is not None:
            stmt = stmt.where(Event.kind == kind)
        if starred:
            stmt = stmt.where(Event.starred.is_(True))
        return list(self.s.scalars(stmt.limit(limit)))

    def sources(self, event_ids: list[int]) -> dict[int, list[str]]:
        """PURPOSE: return each event's Telegram post URLs, oldest first."""
        stmt = (
            select(EventSource.event_id, Post.url)
            .join(Post, Post.id == EventSource.post_id)
            .where(EventSource.event_id.in_(event_ids))
            .order_by(Post.posted_at, Post.id)
        )
        result: dict[int, list[str]] = {}
        for event_id, url in self.s.execute(stmt):
            result.setdefault(event_id, []).append(url)
        return result
