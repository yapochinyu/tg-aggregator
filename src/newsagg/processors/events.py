"""MODULE_CONTRACT: processors/events.py
PURPOSE: extract individual hackathons, events and competitions from one day's announcements.
LINKS: DESIGN §9.12, processors.vacancy_links, storage.repositories.events
KEYWORDS: events, hackathons, competitions, registration deadline, link labels
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlsplit

from newsagg.llm.client import LLMError
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import EventPostOut, event_post_schema
from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageError, StageName
from newsagg.processors.vacancy_links import MarkedPost, clean_url, mark_links, url_key
from newsagg.storage.enums import EventKind
from newsagg.storage.repositories.events import EventDraft, EventRepository


@dataclass(frozen=True)
class _Candidate:
    post_id: int
    posted_at: datetime
    marked: MarkedPost


class EventsStage:
    """PURPOSE: run one structured extraction per candidate, committing each post independently."""

    name = StageName.EVENTS

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: extract and save events; retry only unfinished posts after a failure.
        INVARIANTS: no DB session during requests; an LLM failure is counted after all posts are tried.
        """
        cfg = ctx.settings.events
        counters: Counter[str] = Counter()
        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            pending = [
                _Candidate(
                    post.id,
                    post.posted_at,
                    mark_links(
                        post.text,
                        post.link_anchors,
                        post.links or [],
                        cfg.max_post_chars,
                        allow_homepages=True,
                        hide_urls=True,
                    ),
                )
                for post in EventRepository(s).candidates(ctx.day, cfg.keywords)
            ]
        log_event(
            "stage_input",
            fn="run",
            block="load_pending",
            stage=self.name,
            day=ctx.day.isoformat(),
            pending=len(pending),
        )
        # END_BLOCK: load_pending
        # START_BLOCK: call_llm_and_save
        prompt = load_prompt(ctx.settings.prompts_dir, self.name)
        system = prompt.render()
        total = len(pending)
        ctx.progress.update(current=0, total=total)

        async def extract(post: _Candidate) -> None:
            try:
                out = await ctx.llm.structured(
                    self.name,
                    system=system,
                    user=f"Дата публикации: {ctx.day}\n\n{post.marked.text}",
                    schema=EventPostOut,
                    prompt_version=prompt.version,
                    json_schema=event_post_schema(list(post.marked.labels)),
                )
            except LLMError as exc:
                log_event(
                    "event_post_failed",
                    fn="run",
                    block="call_llm_and_save",
                    level="ERROR",
                    post_id=post.post_id,
                    exc_type=type(exc).__name__,
                )
                counters["failed"] += 1
            else:
                counters.update(_save(ctx, post, out))
                counters["posts"] += 1
            ctx.progress.update(current=counters["posts"] + counters["failed"], total=total)

        await asyncio.gather(*(extract(post) for post in pending))
        # END_BLOCK: call_llm_and_save
        # START_BLOCK: raise_on_failures
        if counters["failed"]:
            raise StageError(f"Не разобрано постов с событиями: {counters['failed']}")
        return dict(+counters)
        # END_BLOCK: raise_on_failures


def _save(ctx: StageContext, post: _Candidate, out: EventPostOut) -> Counter[str]:
    drafts = _drafts(out, post.marked.labels)
    counters: Counter[str] = Counter()
    with ctx.db.session() as s:
        repo = EventRepository(s)
        if repo.claim_post(post.post_id):
            for draft in drafts:
                created = repo.upsert(draft, post_id=post.post_id, seen_at=post.posted_at)
                counters["events_new" if created else "events_repeated"] += 1
    return counters


def _drafts(out: EventPostOut, labels: dict[str, str]) -> list[EventDraft]:
    drafts = []
    link_events: dict[str, set[str]] = defaultdict(set)
    for item in out.events:
        link_events[item.link].add(item.title.strip().casefold())
    for item in out.events:
        title = item.title.strip()[:300]
        title_key = " ".join(re.findall(r"[^\W_]+", title.casefold()))
        if not title_key:
            continue
        # A link shared by different rows probably points to a digest rather than an event.
        target = labels.get(item.link) if len(link_events[item.link]) == 1 else None
        url = _direct_url(target)
        drafts.append(
            EventDraft(
                kind=EventKind(item.kind),
                title=title,
                title_key=title_key,
                starts_on=_parse_date(item.starts_on),
                registration_until=_parse_date(item.registration_until),
                url=url,
                url_key=url_key(url, keep_fragment=True) if url else None,
            )
        )
    return list(dict.fromkeys(drafts))


def _parse_date(value: str) -> date | None:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _direct_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        url = clean_url(value, keep_fragment=True)
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            return url
    except ValueError:
        pass
    return None
