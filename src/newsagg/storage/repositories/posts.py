"""MODULE_CONTRACT: storage/repositories/posts.py
PURPOSE: post repository - saving fetched posts, day selections for stages, labels, and full-text search
LINKS: storage.models.Post, storage.models.PostLabel, sources.base.RawPost, DESIGN §9.1, DESIGN §9.4
KEYWORDS: posts, dedup, local_date, unlabeled, labeled, unplaced, fts_posts, PostLabel
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsagg.sources.base import RawPost
from newsagg.storage.enums import ChannelMode, PostForm, PostKind
from newsagg.storage.models import Channel, PageSource, Post, PostLabel
from newsagg.timeutil import to_naive_utc


class PostRepository:
    """PURPOSE: queries and writes for posts and their labels."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def add_if_new(
        self, channel_id: int, raw: RawPost, *, local_date: date, run_id: int | None
    ) -> Post | None:
        """PURPOSE: save a fetched post unless (channel_id, tg_msg_id) is already stored.

        Returns:
            The new Post (flushed, so `id` is set), or None for a duplicate.

        INVARIANTS: `posted_at` is converted to naive UTC; empty `link_anchors` are stored as None;
            does not commit.
        """
        exists = self.s.scalar(
            select(Post.id).where(Post.channel_id == channel_id, Post.tg_msg_id == raw.tg_msg_id)
        )
        if exists is not None:
            return None
        post = Post(
            channel_id=channel_id,
            tg_msg_id=raw.tg_msg_id,
            posted_at=to_naive_utc(raw.posted_at),
            local_date=local_date,
            text=raw.text,
            links=list(raw.links),
            link_anchors=[list(pair) for pair in raw.link_anchors] or None,
            media_type=raw.media_type,
            views=raw.views,
            forwards=raw.forwards,
            fwd_from=raw.fwd_from,
            grouped_id=raw.grouped_id,
            url=raw.url,
            fetched_run_id=run_id,
        )
        self.s.add(post)
        self.s.flush()
        return post

    def dates_with_posts(self) -> list[date]:
        """PURPOSE: every day that has posts, newest first."""
        return list(self.s.scalars(select(Post.local_date).distinct().order_by(Post.local_date.desc())))

    def for_day(self, day: date) -> list[Post]:
        return list(self.s.scalars(select(Post).where(Post.local_date == day).order_by(Post.posted_at)))

    def unlabeled_for_day(self, day: date) -> list[Post]:
        """PURPOSE: posts of the day that have no label yet, from enabled channels not in mode ignore.
        INVARIANTS: a post counts as labeled iff a PostLabel row exists; ordered by posted_at.
        """
        stmt = (
            select(Post)
            .join(Channel, Channel.id == Post.channel_id)
            .outerjoin(PostLabel, PostLabel.post_id == Post.id)
            .where(
                Post.local_date == day,
                PostLabel.post_id.is_(None),
                Channel.enabled.is_(True),
                Channel.mode != ChannelMode.IGNORE,
            )
            .order_by(Post.posted_at)
        )
        return list(self.s.scalars(stmt))

    def labeled_for_day(self, day: date) -> list[tuple[Post, PostLabel]]:
        stmt = (
            select(Post, PostLabel)
            .join(PostLabel, PostLabel.post_id == Post.id)
            .where(Post.local_date == day)
            .order_by(Post.posted_at)
        )
        return [(p, lbl) for p, lbl in self.s.execute(stmt).tuples()]

    def unplaced_content_for_day(self, day: date) -> list[tuple[Post, PostLabel]]:
        """PURPOSE: content posts of the day that are not yet attached to any page.

        INVARIANTS: kind CONTENT, form other than VACANCY (route_vacancy is not checked), and no
            PageSource row; ordered by posted_at, because matching depends on the order (DESIGN §9.4).
        RATIONALE: routes are independent flags - a post with route_vacancy and another form (a long
            article with a vacancy inside) goes both to the Vacancies tab and to a story page, by the
            user's decision of 2026-10-11.
        """
        stmt = (
            select(Post, PostLabel)
            .join(PostLabel, PostLabel.post_id == Post.id)
            .outerjoin(PageSource, PageSource.post_id == Post.id)
            .where(
                Post.local_date == day,
                PostLabel.kind == PostKind.CONTENT,
                PostLabel.form != PostForm.VACANCY,
                PageSource.post_id.is_(None),
            )
            .order_by(Post.posted_at)
        )
        return [(p, lbl) for p, lbl in self.s.execute(stmt).tuples()]

    def get_label(self, post_id: int) -> PostLabel | None:
        return self.s.get(PostLabel, post_id)

    def search_ids(self, fts_query: str, *, limit: int = 200) -> list[int]:
        """PURPOSE: full-text search over posts; `fts_query` uses FTS5 syntax.
        INVARIANTS: ordered by FTS5 `rank`, at most `limit` ids.
        """
        rows = self.s.execute(
            text("SELECT rowid FROM fts_posts WHERE fts_posts MATCH :q ORDER BY rank LIMIT :n"),
            {"q": fts_query, "n": limit},
        )
        return [int(r[0]) for r in rows]
