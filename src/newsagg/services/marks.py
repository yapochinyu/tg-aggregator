"""MODULE_CONTRACT: services/marks.py
PURPOSE: bookmarks and like / dislike reactions on pages, posts, vacancies and events (DESIGN §9.11).
    Reactions are only collected for now - data for a future simple recommender.
LINKS: DESIGN §9.11, storage.repositories.marks.MarkRepository, storage.enums.Reaction
KEYWORDS: bookmark, starred, reaction, like, dislike, toggle, MarkTarget
"""

from __future__ import annotations

from newsagg.storage.db import Database
from newsagg.storage.enums import Reaction
from newsagg.storage.repositories import MarkRepository
from newsagg.storage.repositories.marks import MarkTarget

# RATIONALE: MarkTarget and Reaction are re-exported here, so UI components do not import storage
__all__ = ["MarkService", "MarkTarget", "Reaction"]


class MarkService:
    """PURPOSE: toggles bookmarks and reactions and reads mark states for the UI.
    INVARIANTS: each call runs in one short session that commits on success.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def toggle_bookmark(self, target: MarkTarget, target_id: int) -> bool:
        """PURPOSE: flip the bookmark and return the new state.
        INVARIANTS: a missing page or post mark row is created without checking that the page or post
            exists; an unknown vacancy or event id raises LookupError.
        """
        with self.db.session() as s:
            mark = MarkRepository(s).get_or_create(target, target_id)
            mark.starred = not mark.starred
            return mark.starred

    def toggle_reaction(self, target: MarkTarget, target_id: int, reaction: Reaction) -> Reaction:
        """PURPOSE: set a reaction; pressing the same reaction again clears it. Returns the new reaction.
        INVARIANTS: stored as -1 / 0 / 1 (Reaction.DISLIKE / NONE / LIKE); a different reaction replaces the
            old one; an unknown vacancy or event id raises LookupError, as in toggle_bookmark.
        """
        with self.db.session() as s:
            mark = MarkRepository(s).get_or_create(target, target_id)
            new = Reaction.NONE if mark.reaction == reaction else reaction
            mark.reaction = int(new)
            return new

    def page_states(self, page_ids: list[int]) -> dict[int, tuple[bool, int]]:
        """PURPOSE: current marks of pages as page id -> (bookmarked, reaction).
        INVARIANTS: only pages that have a mark row appear; a cleared mark (not bookmarked, reaction 0)
            still appears, so being in the dict does not mean the page is marked.
        """
        with self.db.session() as s:
            return {
                page_id: (mark.starred, mark.reaction)
                for page_id, mark in MarkRepository(s).page_marks(page_ids).items()
            }

    def bookmarked_page_ids(self) -> list[int]:
        """PURPOSE: ids of bookmarked pages, most recently changed mark first.
        INVARIANTS: ordered by the mark row's updated_at, which moves on any change of the mark
            (reactions too), not only when the bookmark is added.
        """
        with self.db.session() as s:
            return MarkRepository(s).bookmarked_page_ids()

    def bookmarked_post_ids(self) -> list[int]:
        """PURPOSE: ids of bookmarked posts, most recently changed mark first (same order rule as pages)."""
        with self.db.session() as s:
            return MarkRepository(s).bookmarked_post_ids()
