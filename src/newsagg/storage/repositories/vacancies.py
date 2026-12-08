"""MODULE_CONTRACT: storage/repositories/vacancies.py
PURPOSE: vacancies repository - deduplicated vacancies, sources, post analysis, internship info (DESIGN §9.8)
LINKS: DESIGN §9.8, storage.models.Vacancy, storage.models.VacancyPost, storage.models.VacancySource
KEYWORDS: vacancy, dedup, dedup_key, name_key, similar_titles, internship, candidates, VacancyDraft
INVARIANTS: the repository flushes but never commits; the caller owns the transaction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from newsagg.storage.enums import ChannelMode, PostForm, PostKind, VacancyKind
from newsagg.storage.models import Channel, Post, PostLabel, Vacancy, VacancyPost, VacancySource


@dataclass(frozen=True)
class VacancyDraft:
    """PURPOSE: a vacancy extracted from a post, before it is saved; a plain value object."""

    title: str
    company: str | None
    kind: VacancyKind  # vacancy or internship
    is_ds: bool
    levels: list[str]
    url: str | None  # vacancy page without ad parameters
    url_key: str | None  # key that decides whether two addresses are the same
    name_key: str | None  # key: title + company


_NOT_WORD_RE = re.compile(r"[^\w]+", re.UNICODE)


def similar_titles(a: str, b: str) -> bool:
    """PURPOSE: whether two job titles are close enough to count as one vacancy.

    The model and the channels write one job differently (for example "QA Engineer Java (trainee)" and
    "QA Engineer Java/Test Engineer Java (trainee)"), so the word sets are compared.

    INVARIANTS: case-insensitive; returns False if either title has no words; true when all words of one
        title are contained in the other, or the shared words are at least half of all distinct words.
    """
    words_a = set(_NOT_WORD_RE.sub(" ", a.casefold()).split())
    words_b = set(_NOT_WORD_RE.sub(" ", b.casefold()).split())
    if not words_a or not words_b:
        return False
    common = words_a & words_b
    return common in (words_a, words_b) or len(common) * 2 >= len(words_a | words_b)


class VacancyRepository:
    """PURPOSE: vacancies, their sources, and the per-post analysis of the vacancies stage."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def recent_links(self, channel_id: int, *, limit: int = 300) -> list[list[str]]:
        """PURPOSE: link lists of a channel's latest posts (one list per post), to find service links.

        INVARIANTS: newest posts first (by id), at most `limit` of them.
        """
        stmt = select(Post.links).where(Post.channel_id == channel_id).order_by(Post.id.desc()).limit(limit)
        return [list(links or []) for links in self.s.scalars(stmt)]

    def candidates_for_day(self, day: date, keywords: list[str]) -> list[Post]:
        """PURPOSE: posts of the day not yet analysed by the vacancies stage, as its candidates.

        INVARIANTS: a candidate is a CONTENT post from a channel not in mode ignore, with no VacancyPost row,
            that is either labeled as a vacancy (form `vacancy` or route `vacancy`) or contains one of
            `keywords` (case-insensitive substring); ordered by posted_at. The channel's `enabled` flag is
            not checked here.
        RATIONALE: `keywords` are needed because internship posts also appear in ordinary channels, not only
            in those labeled as vacancies.
        """
        stmt = (
            select(Post, PostLabel)
            .join(PostLabel, PostLabel.post_id == Post.id)
            .join(Channel, Channel.id == Post.channel_id)
            .outerjoin(VacancyPost, VacancyPost.post_id == Post.id)
            .where(
                Post.local_date == day,
                VacancyPost.post_id.is_(None),
                PostLabel.kind == PostKind.CONTENT,
                Channel.mode != ChannelMode.IGNORE,
            )
            .order_by(Post.posted_at)
        )
        # RATIONALE: keywords are matched in Python, not SQL: SQLite LIKE is not case-insensitive
        # for Cyrillic, so a capitalised keyword would miss the lowercase text.
        words = [w.lower() for w in keywords]
        result = []
        for post, label in self.s.execute(stmt).tuples():
            is_vacancy = label.form == PostForm.VACANCY or label.route_vacancy
            text = post.text.lower()
            if is_vacancy or any(w in text for w in words):
                result.append(post)
        return result

    # --- vacancies ---

    def find_same(self, draft: VacancyDraft, *, day: date, window_days: int) -> Vacancy | None:
        """PURPOSE: find an already saved vacancy that is the same one - by URL key, else title and company.

        INVARIANTS: the URL key is matched against `dedup_key` over all time; the title-and-company match
            only considers vacancies first seen no earlier than `window_days` before `day` (no upper bound),
            because a company may reopen the same vacancy later.
        """
        if draft.url_key:
            found = self.s.scalar(select(Vacancy).where(Vacancy.dedup_key == draft.url_key).limit(1))
            if found is not None:
                return found
        return self.find_by_name(draft, day=day, window_days=window_days)

    def find_by_name(self, draft: VacancyDraft, *, day: date, window_days: int) -> Vacancy | None:
        """PURPOSE: find a saved vacancy with the same title-and-company key, first seen recently.

        INVARIANTS: returns None when the draft has no name_key or nothing matches; otherwise the match with
            the lowest id among vacancies with first_seen >= day - window_days (no upper bound on `day`).
        """
        if draft.name_key:
            return self.s.scalar(
                select(Vacancy)
                .where(
                    Vacancy.name_key == draft.name_key,
                    Vacancy.first_seen >= day - timedelta(days=window_days),
                )
                .order_by(Vacancy.id)
                .limit(1)
            )
        return None

    def upsert(
        self, draft: VacancyDraft, *, post_id: int, day: date, seen_at: datetime, window_days: int
    ) -> tuple[Vacancy, bool]:
        """PURPOSE: save a vacancy, or attach the post as a source of a vacancy already known.

        Returns:
            The vacancy, and a flag that is True when it was created by this call.

        INVARIANTS: a repeat is matched to the saved vacancy by find_same (URL key, else title and company)
            and fills in a missing URL, takes the union of levels and the OR of is_ds; `dedup_key` is not
            unique in the DB, so the match is by code only; each post is linked at most once via
            VacancySource; flushes, no commit.
        """
        # START_BLOCK: find_existing
        vacancy = self.find_same(draft, day=day, window_days=window_days)
        if (
            vacancy is not None
            and draft.url_key == vacancy.dedup_key
            and not similar_titles(vacancy.title, draft.title)
        ):
            # RATIONALE: one address shared by two different titles means the link is common (a channel's
            # service link, or a wrong attachment), not this vacancy's page. So do not merge on it, and do
            # not trust the new vacancy's address: its row will point to the post instead.
            draft = replace(draft, url=None, url_key=None)
            vacancy = self.find_by_name(draft, day=day, window_days=window_days)
        # END_BLOCK: find_existing
        # START_BLOCK: create_or_merge
        created = vacancy is None
        if vacancy is None:
            vacancy = Vacancy(
                title=draft.title,
                company=draft.company,
                kind=draft.kind.value,
                url=draft.url,
                is_ds=draft.is_ds,
                levels=list(draft.levels),
                # RATIONALE: the key is always set because the column is required. Without an address
                # a vacancy is told apart only by title and company, or else by the post itself.
                dedup_key=draft.url_key or draft.name_key or f"post:{post_id}:{draft.title}"[:512],
                name_key=draft.name_key,
                first_seen=day,
                first_seen_at=seen_at,
                stack=[],
            )
            self.s.add(vacancy)
            self.s.flush()
        else:
            # A repeat can know more than the first post: the address, the levels, the data-science flag.
            if vacancy.url is None and draft.url:
                vacancy.url = draft.url
                if draft.url_key:
                    vacancy.dedup_key = draft.url_key
            vacancy.levels = list(dict.fromkeys([*vacancy.levels, *draft.levels]))
            vacancy.is_ds = vacancy.is_ds or draft.is_ds
        # END_BLOCK: create_or_merge
        # START_BLOCK: link_post
        if self.s.get(VacancySource, (vacancy.id, post_id)) is None:
            self.s.add(VacancySource(vacancy_id=vacancy.id, post_id=post_id))
            self.s.flush()
        # END_BLOCK: link_post
        return vacancy, created

    def listing(self, *, since: date | None = None, starred_only: bool = False) -> list[Vacancy]:
        """PURPOSE: vacancies, newest first by first appearance.

        INVARIANTS: ordered by first_seen_at descending, then id; `since` keeps vacancies with
            first_seen >= since (a date); `starred_only` keeps only bookmarked ones.
        """
        stmt = select(Vacancy).order_by(Vacancy.first_seen_at.desc(), Vacancy.id.desc())
        if since is not None:
            stmt = stmt.where(Vacancy.first_seen >= since)
        if starred_only:
            stmt = stmt.where(Vacancy.starred.is_(True))
        return list(self.s.scalars(stmt))

    def sources(self, vacancy_ids: list[int]) -> dict[int, list[tuple[Post, Channel]]]:
        """PURPOSE: posts in which each vacancy was seen, oldest first.

        INVARIANTS: a vacancy without sources is absent from the result; empty input returns {}.
        """
        if not vacancy_ids:
            return {}
        stmt = (
            select(VacancySource.vacancy_id, Post, Channel)
            .join(Post, Post.id == VacancySource.post_id)
            .join(Channel, Channel.id == Post.channel_id)
            .where(VacancySource.vacancy_id.in_(vacancy_ids))
            .order_by(Post.posted_at)
        )
        result: dict[int, list[tuple[Post, Channel]]] = {}
        for vacancy_id, post, channel in self.s.execute(stmt).tuples():
            result.setdefault(vacancy_id, []).append((post, channel))
        return result

    # --- internship materials ---

    def info_posts(self, *, since: date | None = None) -> list[tuple[VacancyPost, Post, Channel]]:
        """PURPOSE: posts classified as useful internship information, newest first.

        INVARIANTS: `since` compares the post's local_date (not its publication time).
        """
        stmt = (
            select(VacancyPost, Post, Channel)
            .join(Post, Post.id == VacancyPost.post_id)
            .join(Channel, Channel.id == Post.channel_id)
            .where(VacancyPost.kind == VacancyKind.INTERNSHIP_INFO)
            .order_by(Post.posted_at.desc())
        )
        if since is not None:
            stmt = stmt.where(Post.local_date >= since)
        return [(v, p, c) for v, p, c in self.s.execute(stmt).tuples()]
