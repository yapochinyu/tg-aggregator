"""MODULE_CONTRACT: storage/repositories/pages.py
PURPOSE: page repository - pages, sources, links, revisions, tags, day freezing (DESIGN §9.3-9.5)
LINKS: DESIGN §9.3, DESIGN §9.4, DESIGN §9.5, storage.enums.PageStatus, storage.models.Page
KEYWORDS: page, source, page_sources, page_links, revision, dirty, frozen, bm25, fts_pages
INVARIANTS: add_source marks the page DIRTY unless it is FROZEN; the repository flushes but never commits.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date
from typing import Literal

from sqlalchemy import and_, delete, exists, func, not_, or_, select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from newsagg.storage.enums import AssignedBy, LinkRelation, PageForm, PageStatus
from newsagg.storage.models import (
    Channel,
    Page,
    PageLink,
    PageRevision,
    PageSource,
    PageTag,
    Post,
    PostLabel,
    PostTag,
)


def _has_source_type(types: Iterable[str]) -> ColumnElement[bool]:
    """Correlated EXISTS: some source post of the page has a material type from `types`."""
    return exists().where(
        PageSource.page_id == Page.id,
        PostLabel.post_id == PageSource.post_id,
        PostLabel.material_type.in_(list(types)),
    )


class PageRepository:
    """PURPOSE: pages, page sources, page links, revisions, page tags, and day freezing."""

    def __init__(self, session: Session) -> None:
        self.s = session

    # --- creation and sources ---

    def create(
        self,
        day: date,
        *,
        title: str,
        gist: str,
        form: PageForm,
        area_id: int | None,
        run_id: int | None,
    ) -> Page:
        """PURPOSE: create a new page for a day, in status DIRTY.

        INVARIANTS: `created_run_id` and `updated_run_id` are both set to `run_id`; flushes, does not commit.
        """
        page = Page(
            local_date=day,
            title=title,
            gist=gist,
            form=form,
            area_id=area_id,
            status=PageStatus.DIRTY,
            created_run_id=run_id,
            updated_run_id=run_id,
        )
        self.s.add(page)
        self.s.flush()
        return page

    def add_source(
        self,
        page_id: int,
        post_id: int,
        *,
        matched_by: AssignedBy,
        reason: str | None,
        run_id: int | None,
    ) -> None:
        """PURPOSE: attach a post to a page as its next source and mark the page DIRTY.

        INVARIANTS: `ord` is the next free position on the page; the page becomes DIRTY unless it is FROZEN
            (a frozen page keeps its status); a post belongs to one page at most (post_id is unique), so
            attaching an already attached post raises IntegrityError on flush; flushes, does not commit.
        """
        next_ord = self.s.scalar(
            select(func.coalesce(func.max(PageSource.ord), -1) + 1).where(PageSource.page_id == page_id)
        )
        self.s.add(
            PageSource(
                page_id=page_id,
                post_id=post_id,
                ord=int(next_ord or 0),
                matched_by=matched_by,
                match_reason=reason,
                added_run_id=run_id,
            )
        )
        self.s.execute(
            update(Page)
            .where(Page.id == page_id, Page.status != PageStatus.FROZEN)
            .values(status=PageStatus.DIRTY, updated_run_id=run_id)
        )
        self.s.flush()

    def sources(self, page_id: int) -> list[tuple[PageSource, Post, Channel]]:
        stmt = (
            select(PageSource, Post, Channel)
            .join(Post, Post.id == PageSource.post_id)
            .join(Channel, Channel.id == Post.channel_id)
            .where(PageSource.page_id == page_id)
            .order_by(PageSource.ord)
        )
        return [(ps, p, c) for ps, p, c in self.s.execute(stmt).tuples()]

    # --- links ---

    def add_link(
        self,
        from_page_id: int,
        to_page_id: int,
        relation: LinkRelation,
        *,
        why: str | None,
        source: AssignedBy,
        run_id: int | None,
    ) -> bool:
        """PURPOSE: add a link between two pages, unless they already have one in either direction.

        Returns:
            True if the link was added; False for a self-link or for a pair that is already linked.

        RATIONALE: one link per pair. On live data the model linked two pages twice:
            A->B "related" and B->A "same subject". The first link found stays and the second is dropped;
            the UI still shows the link on both pages (outgoing and incoming). Flushes, does not commit.
        """
        # START_BLOCK: check_existing
        if from_page_id == to_page_id:
            return False
        exists = self.s.scalar(
            select(PageLink.id)
            .where(
                or_(
                    and_(PageLink.from_page_id == from_page_id, PageLink.to_page_id == to_page_id),
                    and_(PageLink.from_page_id == to_page_id, PageLink.to_page_id == from_page_id),
                )
            )
            .limit(1)
        )
        if exists is not None:
            return False
        # END_BLOCK: check_existing
        # START_BLOCK: insert_link
        self.s.add(
            PageLink(
                from_page_id=from_page_id,
                to_page_id=to_page_id,
                relation=relation,
                why=why,
                source=source,
                created_run_id=run_id,
            )
        )
        self.s.flush()
        # END_BLOCK: insert_link
        return True

    def links_from(self, page_id: int) -> list[tuple[PageLink, Page]]:
        stmt = (
            select(PageLink, Page)
            .join(Page, Page.id == PageLink.to_page_id)
            .where(PageLink.from_page_id == page_id)
        )
        return [(link, page) for link, page in self.s.execute(stmt).tuples()]

    def links_to(self, page_id: int) -> list[tuple[PageLink, Page]]:
        stmt = (
            select(PageLink, Page)
            .join(Page, Page.id == PageLink.from_page_id)
            .where(PageLink.to_page_id == page_id)
        )
        return [(link, page) for link, page in self.s.execute(stmt).tuples()]

    # --- queries ---

    def get(self, page_id: int) -> Page | None:
        return self.s.get(Page, page_id)

    def by_ids(self, ids: list[int]) -> dict[int, Page]:
        if not ids:
            return {}
        return {p.id: p for p in self.s.scalars(select(Page).where(Page.id.in_(ids)))}

    def for_day(
        self,
        day: date,
        *,
        area_id: int | None = None,
        kind: Literal["news", "articles"] | None = None,
        news_types: Iterable[str] = (),
        article_types: Iterable[str] = (),
    ) -> list[Page]:
        """PURPOSE: pages of one day, optionally of one area and one feed kind, highest interest first.
        INVARIANTS: ordered by interest_score descending with NULLs last, then by id; without `kind` the
        result is the whole day. The kind is computed, never stored: "articles" = some source post has a
        material type from `article_types`; "news" = some source has a type from `news_types` OR no source
        has an article type (unlabeled posts, other types, no sources), so every page is in a feed and a
        mixed page is in both. The filter is SQL (EXISTS over page_sources and post_labels); the type
        lists are passed in by the caller (the repository reads no settings); an empty `article_types`
        means every page is news.
        Raises ValueError for a `kind` other than None, "news" or "articles".
        LINKS: DESIGN §3, ADR-0010
        """
        if kind not in (None, "news", "articles"):
            raise ValueError(f"unknown feed kind {kind!r}: expected None, 'news' or 'articles'")
        stmt = select(Page).where(Page.local_date == day)
        if area_id is not None:
            stmt = stmt.where(Page.area_id == area_id)
        if kind is not None:
            is_article = _has_source_type(article_types)
            stmt = stmt.where(
                is_article if kind == "articles" else or_(_has_source_type(news_types), not_(is_article))
            )
        return list(self.s.scalars(stmt.order_by(Page.interest_score.desc().nulls_last(), Page.id)))

    def dirty_for_day(self, day: date) -> list[Page]:
        return list(
            self.s.scalars(select(Page).where(Page.local_date == day, Page.status == PageStatus.DIRTY))
        )

    def ready_for_day(self, day: date) -> list[Page]:
        """PURPOSE: READY pages of the day (FROZEN and DIRTY are not included)."""
        return list(
            self.s.scalars(select(Page).where(Page.local_date == day, Page.status == PageStatus.READY))
        )

    def dates_with_pages(self) -> list[date]:
        return list(self.s.scalars(select(Page.local_date).distinct().order_by(Page.local_date.desc())))

    def search_ids(self, fts_query: str, *, limit: int = 50) -> list[int]:
        """PURPOSE: full-text search over pages, most relevant first.

        INVARIANTS: ordered by FTS5 `rank` (bm25 by default); at most `limit` ids.
        """
        rows = self.s.execute(
            text("SELECT rowid FROM fts_pages WHERE fts_pages MATCH :q ORDER BY rank LIMIT :n"),
            {"q": fts_query, "n": limit},
        )
        return [int(r[0]) for r in rows]

    # --- revisions, tags, day close ---

    def save_revision(self, page: Page, source_post_ids: list[int]) -> None:
        """PURPOSE: store the page's current title, gist and analysis as its next revision.

        INVARIANTS: `rev` is the next number for the page, starting from 1; `source_post_ids` is stored as
            given; does not call flush or commit itself (the SELECT for the next number may
            autoflush pending objects).
        """
        rev = self.s.scalar(
            select(func.coalesce(func.max(PageRevision.rev), 0) + 1).where(PageRevision.page_id == page.id)
        )
        self.s.add(
            PageRevision(
                page_id=page.id,
                rev=int(rev or 1),
                title=page.title,
                gist=page.gist,
                analysis=page.analysis,
                source_post_ids=source_post_ids,
                model=page.model,
            )
        )

    def rebuild_tags(self, page_id: int) -> None:
        """PURPOSE: rebuild the page's tags as the aggregate of its posts' tags (DESIGN §9.2).

        INVARIANTS: deletes the page's existing PageTag rows first; `weight` is the number of the page's
            posts that carry the tag; the new rows are not flushed.
        """
        post_ids = select(PageSource.post_id).where(PageSource.page_id == page_id)
        counts = Counter(self.s.scalars(select(PostTag.tag_id).where(PostTag.post_id.in_(post_ids))))
        self.s.execute(delete(PageTag).where(PageTag.page_id == page_id))
        for tag_id, weight in counts.items():
            self.s.add(PageTag(page_id=page_id, tag_id=tag_id, weight=weight))

    def freeze_day(self, day: date) -> int:
        """PURPOSE: freeze the READY pages of a closed day.

        INVARIANTS: only READY pages change (to FROZEN); DIRTY pages stay DIRTY. Returns the number of
            pages changed.
        """
        result = self.s.execute(
            update(Page)
            .where(Page.local_date == day, Page.status == PageStatus.READY)
            .values(status=PageStatus.FROZEN)
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]
