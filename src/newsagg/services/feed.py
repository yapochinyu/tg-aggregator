"""MODULE_CONTRACT: services/feed.py
PURPOSE: data for the story-page feed and the Originals tab (DESIGN §3): page lists with filters and sort,
    post rows, and filter options. Returns frozen view objects, so the UI never holds ORM objects.
LINKS: DESIGN §3, ADR-0010, ADR-0001, llm.citations.render_html, retrieval.hybrid.build_fts_query
KEYWORDS: feed, PageView, select_pages, sort by interest or area, tag filter, analysis HTML,
    source numbers, full-text search, Originals
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from newsagg.config import Settings
from newsagg.llm.citations import cited_refs, render_html
from newsagg.pipeline.days import DayClock
from newsagg.retrieval.hybrid import build_fts_query
from newsagg.storage.db import Database
from newsagg.storage.models import Area, Page, PageMark, PageSource, PageTag, Post, PostLabel, Tag
from newsagg.storage.repositories import MarkRepository, PageRepository, PostRepository, TaxonomyRepository


@dataclass(frozen=True)
class SourceView:
    """PURPOSE: one numbered source of a page: post id, channel title, local time, post link, original text.
    INVARIANTS: number is 1-based and follows the page's source order (ord); the analysis HTML uses it;
        text is the stored post text, not escaped (the card escapes it); links are (link text, address)
        pairs, the address is kept as stored - the card decides which schemes are clickable.
    """

    number: int
    post_id: int
    channel: str
    posted_at: str
    url: str
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class LinkView:
    """PURPOSE: one link between two pages, seen from this page.
    INVARIANTS: direction "out" means this page links to the other page; "in" means the other links here.
    """

    page_id: int
    title: str
    local_date: date
    relation: str
    direction: Literal["out", "in"]
    why: str | None


@dataclass(frozen=True)
class PageView:
    """PURPOSE: one story page ready for display.
    INVARIANTS: tags are sorted by weight descending, then by name; links are outgoing then incoming, in
        database order (not sorted); bookmarked and reaction come from the page's mark row (False and 0 when
        there is none).
    """

    id: int
    local_date: date
    area: str | None
    title: str
    form: str
    status: str
    gist: str
    analysis_html: str
    interest_score: int | None  # 1–10
    # two kinds (see llm.schemas.InterestOut.interest_kind): an event, scored by importance, and a
    # material, scored by unusualness; the stored values are the Russian words from that Literal
    interest_kind: str | None
    interesting: bool | None
    interest_reason: str | None
    tags: list[str]
    sources: list[SourceView]
    links: list[LinkView]
    bookmarked: bool
    reaction: int  # enums.Reaction

    def has_tag(self, selected: Iterable[str]) -> bool:
        """PURPOSE: whether the page has at least one of the selected tags.
        INVARIANTS: a selected name also matches the tags under it: "x" matches "x" and "x/...",
            so an area name selects all of the area's tags.
        """
        return any(tag == sel or tag.startswith(f"{sel}/") for sel in selected for tag in self.tags)


PageSort = Literal["interest", "area"]


def _source_links(post: Post) -> list[tuple[str, str]]:
    """PURPOSE: (link text, address) pairs of a post for the card's originals section.
    INVARIANTS: a usable anchor is a list or tuple of exactly 2 items with a non-empty address after
        stripping; other items of link_anchors are skipped, so bad JSON never breaks the feed; a blank
        link text is replaced by the address; link_anchors win when they give at least one pair, otherwise
        each non-empty address in links is its own text (also when link_anchors is None or empty).
    """
    pairs: list[tuple[str, str]] = []
    for anchor in post.link_anchors or []:
        if not isinstance(anchor, (list, tuple)) or len(anchor) != 2:
            continue
        text, url = anchor
        if not isinstance(text, str) or not isinstance(url, str) or not url.strip():
            continue
        address = url.strip()
        pairs.append((text.strip() or address, address))
    if pairs:
        return pairs
    return [(url, url) for url in post.links or [] if url]


def select_pages(
    views: Iterable[PageView], *, min_score: int = 0, tags: Iterable[str] = (), sort: PageSort = "interest"
) -> list[PageView]:
    """PURPOSE: filter and sort already loaded pages in memory (the feed re-filters without a DB call).
    INVARIANTS: keeps pages with score >= min_score (no score counts as 0) that have a selected tag
        (no tags selected means no tag filter); order is score descending, then id ascending;
        sort "area" re-sorts stably by area name, so the interest order holds inside each area.
    """
    selected = list(tags)
    result = [
        v for v in views if (v.interest_score or 0) >= min_score and (not selected or v.has_tag(selected))
    ]
    # Pages without a score (not generated yet) count as 0, so they sort last
    result.sort(key=lambda v: (-(v.interest_score or 0), v.id))
    if sort == "area":
        # RATIONALE: pages without an area sort by a Cyrillic sentinel string that comes after almost all
        # area names, so they go last. The sort is stable, so interest order holds inside an area.
        # A name starting with the letter yo (U+0451) sorts after the sentinel.
        result.sort(key=lambda v: v.area or "яя")
    return result


@dataclass(frozen=True)
class PostRow:
    """PURPOSE: one row of the Originals tab - a post with its label kind, tags, gist and page id."""

    id: int
    local_date: date
    posted_at: str
    channel: str
    kind: str
    tags: str
    gist: str
    text: str
    url: str
    page_id: int | None


class FeedService:
    """PURPOSE: read side of the feed, the Originals tab and the bookmarks lists.
    INVARIANTS: read-only; each method that reads the DB opens its own short session and returns plain
        views, not ORM objects.
    """

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.clock = DayClock.from_settings(settings)

    def dates(self) -> list[date]:
        """PURPOSE: days that have pages or posts (union of both), newest first."""
        with self.db.session() as s:
            days = set(PageRepository(s).dates_with_pages()) | set(PostRepository(s).dates_with_posts())
        return sorted(days, reverse=True)

    def areas(self) -> list[str]:
        """PURPOSE: names of all areas, sorted by name.
        INVARIANTS: merged areas are included - there is no status filter here.
        """
        with self.db.session() as s:
            return [a.name for a in TaxonomyRepository(s).areas()]

    def pages(
        self,
        day: date,
        *,
        area: str | None = None,
        min_score: int = 0,
        tags: Iterable[str] = (),
        sort: PageSort = "interest",
        kind: Literal["news", "articles"] | None = None,
    ) -> list[PageView]:
        """PURPOSE: story pages of one day for the feed, filtered and sorted.
        INVARIANTS: the area filter is SQL (PageRepository.for_day, by area id); an unknown area
            name returns []; `kind` is SQL too (type lists from settings.pages, rule in
            PageRepository.for_day), None means no kind filter; the other filters and the sort are applied
            in memory by select_pages;
            the repository orders by interest_score descending with NULLs last, then by id.

        Args:
            day: the user's local day.
            area: only this area (the area filter inside the feeds).
            min_score: only pages with interest score >= this; 0 keeps all, including unscored pages.
            tags: only pages with at least one of these tags; an area name selects all of its tags.
            sort: `interest` - most interesting first; `area` - grouped by area, interest order
                inside each area.
            kind: `news` or `articles` feed, computed from the material types of the page's sources
                (a mixed page is in both); None - all pages of the day.
        """
        pages_cfg = self.settings.pages
        with self.db.session() as s:
            # START_BLOCK: resolve_area
            area_id = None
            if area is not None:
                area_obj = TaxonomyRepository(s).area_by_name(area)
                if area_obj is None:
                    return []
                area_id = area_obj.id
            # END_BLOCK: resolve_area
            # START_BLOCK: load_views
            views = self._page_views(
                s,
                PageRepository(s).for_day(
                    day,
                    area_id=area_id,
                    kind=kind,
                    news_types=pages_cfg.news_material_types,
                    article_types=pages_cfg.article_material_types,
                ),
            )
            # END_BLOCK: load_views
        return select_pages(views, min_score=min_score, tags=tags, sort=sort)

    def pages_by_ids(self, page_ids: list[int]) -> list[PageView]:
        """PURPOSE: pages for the given ids, in the given order (bookmarks); unknown ids are skipped.
        INVARIANTS: no filter or sort is applied; a repeated id is returned twice.
        """
        with self.db.session() as s:
            found = PageRepository(s).by_ids(page_ids)
            return self._page_views(s, [found[i] for i in page_ids if i in found])

    @staticmethod
    def tag_counts(views: Iterable[PageView]) -> list[tuple[str, int]]:
        """PURPOSE: tag and area names of a page set with the number of pages carrying each (filter options).
        INVARIANTS: a tag "x/y" also counts as "x" for its page (once per page); sorted by count descending,
            then by name.
        """
        counts: Counter[str] = Counter()
        for view in views:
            names = set(view.tags) | {tag.split("/", 1)[0] for tag in view.tags}
            counts.update(names)
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    def posts(self, day: date | None, *, query: str | None = None, limit: int = 500) -> list[PostRow]:
        """PURPOSE: posts for the Originals tab - a full-text search over all days, or one day's posts.
        INVARIANTS: a non-empty query wins over `day` and searches all days: at most `limit` hits by FTS rank,
            then newest first by posted_at; a query with no search terms returns []; without a query the
            day's posts come oldest first with no limit; no query and no day return [].
            Rows of unlabeled posts have kind "—" and an empty gist.
        """
        with self.db.session() as s:
            repo = PostRepository(s)
            if query:
                fts = build_fts_query(query)
                ids = repo.search_ids(fts, limit=limit) if fts else []
                posts = list(s.scalars(select(Post).where(Post.id.in_(ids)))) if ids else []
                posts.sort(key=lambda p: p.posted_at, reverse=True)
            elif day is not None:
                posts = repo.for_day(day)
            else:
                posts = []
            return self._post_rows(s, posts)

    # --- internal ---

    def _page_views(self, s: Session, pages: list[Page]) -> list[PageView]:
        area_names = {a.id: a.name for a in s.scalars(select(Area))}
        marks = MarkRepository(s).page_marks([p.id for p in pages])
        return [self._page_view(s, p, area_names, marks.get(p.id)) for p in pages]

    def _page_view(
        self, s: Session, page: Page, area_names: dict[int, str], mark: PageMark | None
    ) -> PageView:
        """PURPOSE: build one PageView; source numbers follow the page's source order (ord).
        INVARIANTS: source texts and links come from the rows already read by repo.sources (no extra query).
        """
        # START_BLOCK: load_relations
        repo = PageRepository(s)
        sources = repo.sources(page.id)
        post_numbers = {post.id: n for n, (_, post, _) in enumerate(sources, start=1)}

        links = [
            LinkView(other.id, other.title, other.local_date, link.relation.value, "out", link.why)
            for link, other in repo.links_from(page.id)
        ] + [
            LinkView(other.id, other.title, other.local_date, link.relation.value, "in", link.why)
            for link, other in repo.links_to(page.id)
        ]
        cited_pages = [r.id for r in cited_refs(page.analysis) if r.kind == "page"]
        page_titles = {pid: p.title for pid, p in repo.by_ids(cited_pages).items()}
        # END_BLOCK: load_relations

        # START_BLOCK: load_tags
        tags = list(
            s.scalars(
                select(Tag.name)
                .join(PageTag, PageTag.tag_id == Tag.id)
                .where(PageTag.page_id == page.id)
                .order_by(PageTag.weight.desc(), Tag.name)
            )
        )
        # END_BLOCK: load_tags

        # START_BLOCK: build_view
        return PageView(
            id=page.id,
            local_date=page.local_date,
            area=area_names.get(page.area_id) if page.area_id else None,
            title=page.title,
            form=page.form.value,
            status=page.status.value,
            gist=page.gist,
            analysis_html=render_html(
                page.analysis,
                post_numbers=post_numbers,
                page_titles=page_titles,
                inline=self.settings.pages.inline_citations,
            ),
            interest_score=page.interest_score,
            interest_kind=page.interest_kind,
            interesting=page.interesting,
            interest_reason=page.interest_reason,
            tags=tags,
            sources=[
                SourceView(
                    n,
                    post.id,
                    channel.title,
                    self.clock.format_local(post.posted_at),
                    post.url,
                    post.text,
                    _source_links(post),
                )
                for n, (_, post, channel) in enumerate(sources, start=1)
            ],
            links=links,
            bookmarked=bool(mark and mark.starred),
            reaction=mark.reaction if mark else 0,
        )
        # END_BLOCK: build_view

    def _post_rows(self, s: Session, posts: Iterable[Post]) -> list[PostRow]:
        posts = list(posts)
        ids = [p.id for p in posts]
        labels = {lbl.post_id: lbl for lbl in s.scalars(select(PostLabel).where(PostLabel.post_id.in_(ids)))}
        # RATIONALE: not dict(result) - a Result has keys(), so dict() would treat it as a mapping
        page_ids = {
            post_id: page_id
            for post_id, page_id in s.execute(
                select(PageSource.post_id, PageSource.page_id).where(PageSource.post_id.in_(ids))
            ).tuples()
        }
        tags = TaxonomyRepository(s).tag_names_for_posts(ids)
        rows = []
        for post in posts:
            label = labels.get(post.id)
            rows.append(
                PostRow(
                    id=post.id,
                    local_date=post.local_date,
                    posted_at=self.clock.format_local(post.posted_at),
                    channel=post.channel.title,
                    kind=label.kind.value if label else "—",
                    tags=", ".join(tags.get(post.id, [])),
                    gist=label.gist if label else "",
                    text=post.text,
                    url=post.url,
                    page_id=page_ids.get(post.id),
                )
            )
        return rows
