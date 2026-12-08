"""MODULE_CONTRACT: storage/repositories/taxonomy.py
PURPOSE: areas, tags, tag aliases and post-tag links - the topic taxonomy (DESIGN §9.2, ADR-0007)
LINKS: DESIGN §9.2, ADR-0007, storage.models.Area, storage.models.Tag, storage.models.TagAlias
KEYWORDS: area, tag, alias, merged, candidate, active, root tag, post tags, primary area
INVARIANTS: a tag's name is globally unique and its area is set only when the tag is created.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from newsagg.storage.enums import AreaStatus, AssignedBy
from newsagg.storage.models import Area, PostTag, Tag, TagAlias
from newsagg.timeutil import utcnow


class TaxonomyRepository:
    """PURPOSE: areas, tags, aliases and post-tag links in the caller's session."""

    def __init__(self, session: Session) -> None:
        self.s = session

    def area_by_name(self, name: str) -> Area | None:
        return self.s.scalar(select(Area).where(Area.name == name))

    def live_area(self, area: Area) -> Area:
        """PURPOSE: follow the merge chain of an area to the live area it was merged into.

        INVARIANTS: returns `area` itself when it is not merged; stops at a missing target or at a cycle,
            returning the last area reached.
        """
        seen: set[int] = set()
        while area.status == AreaStatus.MERGED and area.merged_into_id and area.id not in seen:
            seen.add(area.id)
            target = self.s.get(Area, area.merged_into_id)
            if target is None:
                break
            area = target
        return area

    def get_or_create_area(self, name: str, *, active: bool, description: str | None = None) -> Area:
        """PURPOSE: area by name, created when missing.

        INVARIANTS: `active` applies only at creation (ACTIVE, else CANDIDATE); an existing area keeps its
            status; `description` fills an empty description only; a new area is flushed,
            nothing is committed.
        """
        area = self.area_by_name(name)
        if area is None:
            status = AreaStatus.ACTIVE if active else AreaStatus.CANDIDATE
            area = Area(
                name=name,
                description=description,
                status=status,
                activated_at=utcnow() if active else None,
            )
            self.s.add(area)
            self.s.flush()
        elif description and not area.description:
            area.description = description
        return area

    def area_of(self, tag: Tag) -> Area:
        """PURPOSE: live area of a tag, following merges.

        INVARIANTS: the tag's area must exist; otherwise an AssertionError is raised.
        """
        area = self.s.get(Area, tag.area_id)
        assert area is not None
        return self.live_area(area)

    def root_tag(self, area: Area) -> Tag:
        """PURPOSE: root tag of an area - a tag named like the area, created when missing."""
        return self.get_or_create_tag(area.name, area)

    def areas_for_prompt(self) -> list[Area]:
        """PURPOSE: areas the tag normalizer sees - every area except merged ones, sorted by name."""
        return list(self.s.scalars(select(Area).where(Area.status != AreaStatus.MERGED).order_by(Area.name)))

    def get_or_create_tag(self, name: str, area: Area) -> Tag:
        tag = self.s.scalar(select(Tag).where(Tag.name == name))
        if tag is None:
            tag = Tag(name=name, area_id=area.id)
            self.s.add(tag)
            self.s.flush()
        return tag

    def tag_by_alias(self, alias_norm: str) -> Tag | None:
        alias = self.s.get(TagAlias, alias_norm)
        return self.s.get(Tag, alias.tag_id) if alias else None

    def add_alias(self, alias_norm: str, tag: Tag, source: AssignedBy) -> None:
        """PURPOSE: register an alias for a tag.

        INVARIANTS: the first alias wins - an existing alias is never repointed.
        """
        if self.s.get(TagAlias, alias_norm) is None:
            self.s.add(TagAlias(alias_norm=alias_norm, tag_id=tag.id, source=source))

    def set_post_tags(self, post_id: int, tags: list[tuple[Tag, str]]) -> None:
        """PURPOSE: attach tags to a post in order of importance; `tags` are (tag, raw name) pairs.

        INVARIANTS: a repeated tag is skipped (its first occurrence wins); `rank` is the position in the
            input, so ranks may have gaps; only adds rows and never removes earlier PostTag rows; not flushed.
        """
        seen: set[int] = set()
        for rank, (tag, raw) in enumerate(tags):
            if tag.id in seen:
                continue
            seen.add(tag.id)
            self.s.add(PostTag(post_id=post_id, tag_id=tag.id, rank=rank, raw_name=raw))

    def primary_area_id(self, post_id: int) -> int | None:
        """PURPOSE: area of the post's main tag (lowest rank); None when the post has no tags."""
        return self.s.scalar(
            select(Tag.area_id)
            .join(PostTag, PostTag.tag_id == Tag.id)
            .where(PostTag.post_id == post_id)
            .order_by(PostTag.rank)
            .limit(1)
        )

    def activate_candidates(self, min_posts: int) -> list[str]:
        """PURPOSE: promote candidate areas with at least `min_posts` distinct posts to ACTIVE.

        INVARIANTS: posts are counted through the area's tags; sets `activated_at` as well; the changes are
            ORM edits saved with the caller's session; returns the names of the activated areas.
        """
        counts = self.s.execute(
            select(Area, func.count(func.distinct(PostTag.post_id)))
            .join(Tag, Tag.area_id == Area.id)
            .join(PostTag, PostTag.tag_id == Tag.id)
            .where(Area.status == AreaStatus.CANDIDATE)
            .group_by(Area.id)
        ).tuples()
        activated = []
        for area, n in counts:
            if n >= min_posts:
                area.status = AreaStatus.ACTIVE
                area.activated_at = utcnow()
                activated.append(area.name)
        return activated

    def areas(self) -> list[Area]:
        return list(self.s.scalars(select(Area).order_by(Area.name)))

    def tag_names_for_posts(self, post_ids: list[int]) -> dict[int, list[str]]:
        """PURPOSE: tag names of each post, in rank order.

        INVARIANTS: posts without tags are absent from the result; empty input returns {} without a query.
        """
        if not post_ids:
            return {}
        rows = self.s.execute(
            select(PostTag.post_id, Tag.name)
            .join(Tag, Tag.id == PostTag.tag_id)
            .where(PostTag.post_id.in_(post_ids))
            .order_by(PostTag.post_id, PostTag.rank)
        ).tuples()
        result: dict[int, list[str]] = {}
        for post_id, name in rows:
            result.setdefault(post_id, []).append(name)
        return result
