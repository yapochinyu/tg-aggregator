"""MODULE_CONTRACT: storage/repositories/marks.py
PURPOSE: user marks - bookmarks and reactions for pages, posts, vacancies and events (DESIGN §9.11)
LINKS: storage.models.PageMark, storage.models.PostMark, storage.models.Vacancy, storage.models.Event
KEYWORDS: marks, bookmark, starred, reaction, like, dislike, MarkTarget
INVARIANTS: pages and posts keep marks in their own mark tables; vacancies and events keep
    them in the item row. All share the fields `starred` and `reaction`.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from newsagg.storage.enums import Reaction
from newsagg.storage.models import Event, PageMark, PostMark, Vacancy

MarkTarget = Literal["page", "post", "vacancy", "event"]


class MarkRepository:
    """PURPOSE: reads and creates user marks for pages, posts, vacancies and events."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def get_or_create(self, target: MarkTarget, target_id: int) -> PageMark | PostMark | Vacancy | Event:
        """PURPOSE: return the object that stores a bookmark and reaction for a target.
        INVARIANTS: create missing page and post marks; raise LookupError for missing vacancies or events.
        """
        mark: PageMark | PostMark | Vacancy | Event | None
        if target == "vacancy":
            mark = self.s.get(Vacancy, target_id)
            if mark is None:
                raise LookupError(f"Вакансия {target_id} не найдена")
        elif target == "event":
            mark = self.s.get(Event, target_id)
            if mark is None:
                raise LookupError(f"Событие {target_id} не найдено")
        elif target == "page":
            mark = self.s.get(PageMark, target_id)
            if mark is None:
                mark = PageMark(page_id=target_id, starred=False, reaction=Reaction.NONE, my_tags=[])
                self.s.add(mark)
        else:
            mark = self.s.get(PostMark, target_id)
            if mark is None:
                mark = PostMark(post_id=target_id, starred=False, reaction=Reaction.NONE)
                self.s.add(mark)
        return mark

    def page_marks(self, page_ids: list[int]) -> dict[int, PageMark]:
        if not page_ids:
            return {}
        return {m.page_id: m for m in self.s.scalars(select(PageMark).where(PageMark.page_id.in_(page_ids)))}

    def post_marks(self, post_ids: list[int]) -> dict[int, PostMark]:
        if not post_ids:
            return {}
        return {m.post_id: m for m in self.s.scalars(select(PostMark).where(PostMark.post_id.in_(post_ids)))}

    def bookmarked_page_ids(self) -> list[int]:
        """PURPOSE: ids of bookmarked pages, most recently changed mark first.
        INVARIANTS: ordered by the mark row's `updated_at`, which moves on any change of the mark,
            not only when the bookmark is added.
        """
        return list(
            self.s.scalars(
                select(PageMark.page_id)
                .where(PageMark.starred.is_(True))
                .order_by(PageMark.updated_at.desc())
            )
        )

    def bookmarked_post_ids(self) -> list[int]:
        return list(
            self.s.scalars(
                select(PostMark.post_id)
                .where(PostMark.starred.is_(True))
                .order_by(PostMark.updated_at.desc())
            )
        )
