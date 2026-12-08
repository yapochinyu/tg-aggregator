"""MODULE_CONTRACT: services/vacancies.py
PURPOSE: data for the Vacancies tab (DESIGN §9.8). A row is one concrete vacancy linking to its page
    (target "vacancy"); the exception is internship material - a post without separate vacancies
    (target "post").
LINKS: DESIGN §9.8, processors.vacancy_links.clean_url, processors.vacancy_links.is_navigation,
    storage.repositories.VacancyRepository
KEYWORDS: vacancies, internship, internship_info, target, levels, data science flag, bookmarks, direct link
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from newsagg.config import Settings
from newsagg.pipeline.days import DayClock
from newsagg.processors.vacancy_links import clean_url, is_navigation
from newsagg.storage.db import Database
from newsagg.storage.enums import VacancyKind, VacancyLevel
from newsagg.storage.models import Channel, Post, PostMark, Vacancy, VacancyPost
from newsagg.storage.repositories import MarkRepository, VacancyRepository
from newsagg.storage.repositories.marks import MarkTarget

# Levels the user searches data-science jobs by (DESIGN §9.8);
# the Vacancies tab builds its level filter from this tuple.
TARGET_LEVELS = (VacancyLevel.INTERN, VacancyLevel.JUNIOR, VacancyLevel.MIDDLE)


@dataclass(frozen=True)
class VacancyView:
    """PURPOSE: one row of the Vacancies tab or of the bookmarks, ready for display; a plain value object."""

    target: MarkTarget  # "vacancy" = a vacancy; "post" = internship material
    target_id: int
    local_date: date
    seen_at: datetime  # first appearance, UTC; the list is sorted by it
    posted_at: str
    title: str
    company: str | None
    kind: str  # vacancy | internship | internship_info
    is_ds: bool
    levels: list[str]
    url: str  # where the row leads: the vacancy page, or the Telegram post if there is none
    direct: bool  # True: link to the vacancy page; False: link to the post
    site: str  # site of the link for its caption (e.g. "h.careers"); empty when the link is the post
    post_url: str  # post where the vacancy first appeared
    channels: list[str]  # channels where it appeared
    bookmarked: bool
    reaction: int

    @property
    def about_internship(self) -> bool:
        """PURPOSE: True when kind is not "vacancy" (internship, internship_info, digest, other),
        or when the levels include intern.
        """
        return self.kind != VacancyKind.VACANCY or VacancyLevel.INTERN in self.levels

    def matches_levels(self, levels: set[str], *, include_unknown: bool) -> bool:
        """PURPOSE: whether the row matches the chosen levels.
        INVARIANTS: a row without levels matches only when include_unknown is True; otherwise any shared
            level is enough.
        """
        if not self.levels:
            return include_unknown
        return bool(levels & set(self.levels))


class VacancyService:
    """PURPOSE: lists vacancies and internship material for the Vacancies tab and the bookmarks.
    INVARIANTS: read-only; each public method runs in one short session.
    """

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.clock = DayClock.from_settings(settings)

    def items(self, *, days: int | None = None) -> list[VacancyView]:
        """PURPOSE: vacancies and internship material, newest first by seen_at.
        INVARIANTS: days=N keeps the last N days counting today - a vacancy by first_seen, a material by
            its local_date; days None or 0 means all time; both kinds are merged and sorted together
            by seen_at (UTC), descending.

        Args:
            days: how many last days to keep (None or 0 - all).
        """
        since = self.clock.today() - timedelta(days=days - 1) if days else None
        with self.db.session() as s:
            repo = VacancyRepository(s)
            views = self._vacancy_views(repo, repo.listing(since=since))
            info = repo.info_posts(since=since)
            marks = MarkRepository(s).post_marks([post.id for _, post, _ in info])
            views += [self._info_view(v, post, channel, marks.get(post.id)) for v, post, channel in info]
        return sorted(views, key=lambda view: view.seen_at, reverse=True)

    def bookmarked(self) -> list[VacancyView]:
        """PURPOSE: bookmarked vacancies and internship material, in two groups.
        INVARIANTS: vacancies come first (first appearance, newest first), then materials (post time, newest
            first) - the groups are not merged or re-sorted; the `days` filter is not applied.
        """
        with self.db.session() as s:
            repo = VacancyRepository(s)
            views = self._vacancy_views(repo, repo.listing(starred_only=True))
            starred = set(MarkRepository(s).bookmarked_post_ids())
            marks = MarkRepository(s).post_marks(list(starred))
            views += [
                self._info_view(v, post, channel, marks.get(post.id))
                for v, post, channel in repo.info_posts()
                if post.id in starred
            ]
        return views

    def _vacancy_views(self, repo: VacancyRepository, vacancies: list[Vacancy]) -> list[VacancyView]:
        """PURPOSE: rows for vacancies; the link is the vacancy page when known, else its oldest post."""
        sources = repo.sources([v.id for v in vacancies])
        views = []
        for vacancy in vacancies:
            posts = sources.get(vacancy.id, [])
            post_url = posts[0][0].url if posts else ""
            seen_at = vacancy.first_seen_at or vacancy.created_at
            view = VacancyView(
                target="vacancy",
                target_id=vacancy.id,
                local_date=vacancy.first_seen,
                seen_at=seen_at,
                posted_at=self.clock.format_local(seen_at, "%d.%m %H:%M"),
                title=vacancy.title,
                company=vacancy.company,
                kind=vacancy.kind,
                is_ds=vacancy.is_ds,
                levels=list(vacancy.levels or []),
                url=vacancy.url or post_url,
                direct=vacancy.url is not None,
                site=_site(vacancy.url),
                post_url=post_url,
                channels=list(dict.fromkeys(channel.title for _, channel in posts)),
                bookmarked=vacancy.starred,
                reaction=vacancy.reaction,
            )
            views.append(view)
        return views

    def _info_view(self, v: VacancyPost, post: Post, channel: Channel, mark: PostMark | None) -> VacancyView:
        # A material's link leads to what it describes: the post's first non-navigation link, else the post
        link = next((clean_url(url) for url in post.links or [] if not is_navigation(url)), None)
        return VacancyView(
            target="post",
            target_id=post.id,
            local_date=post.local_date,
            seen_at=post.posted_at,
            posted_at=self.clock.format_local(post.posted_at, "%d.%m %H:%M"),
            title=v.title,
            company=v.company,
            kind=v.kind.value,
            is_ds=v.is_ds,
            levels=[],
            url=link or post.url,
            direct=link is not None,
            site=_site(link),
            post_url=post.url,
            channels=[channel.title],
            bookmarked=bool(mark and mark.starred),
            reaction=mark.reaction if mark else 0,
        )


def _site(url: str | None) -> str:
    return urlsplit(url).netloc.removeprefix("www.") if url else ""
