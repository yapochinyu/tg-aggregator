"""MODULE_CONTRACT: processors/tags.py
PURPOSE: stage "normalize_tags" - maps free-form post tags onto a small stable set of areas (DESIGN §9.2).
INVARIANTS: a tag `area/subtopic` is resolved without the model in this order: 1) alias of the whole tag
    (tag_aliases); 2) an existing area with this name (a merged one is followed to its target); 3) alias of
    the area name: 'machine-learning' -> root tag 'data-science' (synonym), or 'space' -> 'technology/space'
    (a private topic became a subtopic); 4) a start area from config/tags.yaml. Names left over go to the
    model in one request per day (chunks of up to 30 names, sent one after another; prompt
    prompts/tag_normalization.md: map / new / too_narrow). Decisions are saved as aliases, so model calls
    become rare over time.
RATIONALE: the labeling model writes tags freely (for example 'machine-learning/nlp' or 'space/rockets' in
    Russian); on the first live run one day produced 17 areas, five of them the same thing.
TODO (DESIGN §9.2): weekly consolidation of already created areas and subtopics, confirmed by the user.
LINKS: DESIGN §9.2, ADR-0007, processors.labeling (raw_tags), config.TagsConfig,
    storage.repositories.TaxonomyRepository
KEYWORDS: tags, areas, subtopics, alias, normalize_tag_string, TagResolver, tag_normalization, merge,
    candidate area
"""

from __future__ import annotations

import re
from collections import Counter

from sqlalchemy.orm import Session

from newsagg.llm.client import LLMError
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import TagDecisionOut, TagNormalizationOut, tag_normalization_schema
from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageName
from newsagg.storage.enums import AssignedBy
from newsagg.storage.models import Area, Tag
from newsagg.storage.repositories import PostRepository, TaxonomyRepository

STAGE = "tag_normalization"
MAX_NAMES_PER_CALL = 30
EXAMPLES_PER_NAME = 3

_WHITESPACE_RE = re.compile(r"[\s_]+")
_DISALLOWED_RE = re.compile(r"[^a-zа-я0-9-]+")
_DASHES_RE = re.compile(r"-{2,}")


def normalize_tag_string(raw: str) -> str | None:
    """PURPOSE: canonical form of a raw tag: `area` or `area/subtopic`.
    Lower case, the Cyrillic letter yo replaced by e, spaces and `_` -> `-`; only letters (Latin and
    Cyrillic), digits and `-` are kept; at most two levels. An empty result gives None.

    >>> normalize_tag_string("#Data Science / NLP")
    'data-science/nlp'
    """
    value = raw.strip().lower().replace("ё", "е").lstrip("#")
    parts = []
    for part in value.split("/")[:2]:
        part = _WHITESPACE_RE.sub("-", part.strip())
        part = _DASHES_RE.sub("-", _DISALLOWED_RE.sub("", part)).strip("-")
        if part:
            parts.append(part)
    return "/".join(parts) if parts else None


class TagResolver:
    """PURPOSE: resolves normalized tags to DB tags without the model (steps 1-4 of the module
    docstring); creates
    tags and aliases on the way.
    INVARIANTS: works inside the session it is given; the caller owns the session.
    """

    def __init__(self, session: Session, start_areas: set[str], descriptions: dict[str, str]) -> None:
        self.tax = TaxonomyRepository(session)
        self.start_areas = start_areas
        self.descriptions = descriptions

    def ensure_start_areas(self) -> None:
        """PURPOSE: make sure the start areas exist (missing ones are created as active), so that the
        normalizer
        sees them in its list.
        """
        for name in self.start_areas:
            self.tax.get_or_create_area(name, active=True, description=self.descriptions.get(name))

    def resolve(self, norm: str) -> Tag | None:
        """PURPOSE: DB tag for a normalized tag, or None when its area is unknown (steps 1-4 of the module
        docstring).
        INVARIANTS: when a tag is created through an area, the alias of the whole tag is saved as well.
        """
        tag = self.tax.tag_by_alias(norm)
        if tag is not None:
            return tag
        area_name, _, sub = norm.partition("/")
        area = self._area(area_name)
        if area is None:
            alias_tag = self.tax.tag_by_alias(area_name)
            if alias_tag is not None and "/" in alias_tag.name:
                # The area is known as a subtopic: the whole tag becomes that subtopic
                self.tax.add_alias(norm, alias_tag, AssignedBy.AUTO)
                return alias_tag
            if alias_tag is not None:
                area = self.tax.area_of(alias_tag)
        if area is None:
            return None
        tag = self.tax.get_or_create_tag(f"{area.name}/{sub}" if sub else area.name, area)
        self.tax.add_alias(norm, tag, AssignedBy.AUTO)
        return tag

    def apply(self, decision: TagDecisionOut) -> str:
        """PURPOSE: apply one decision of the normalizer; returns what was done: map, too_narrow or new.
        INVARIANTS: map and too_narrow with a missing target area fall back to new, which creates an inactive
            candidate area.
        """
        name = decision.name
        target_name = normalize_tag_string(decision.target) or name
        target_name = target_name.split("/", 1)[0]
        target = self._area(target_name)

        if decision.action == "map" and target is not None:
            self.tax.add_alias(name, self.tax.root_tag(target), AssignedBy.LLM)
            return "map"
        if decision.action == "too_narrow" and target is not None:
            subtopic = self.tax.get_or_create_tag(f"{target.name}/{name}", target)
            self.tax.add_alias(name, subtopic, AssignedBy.LLM)
            return "too_narrow"
        # new, or map/too_narrow with a missing target area: create a candidate area
        new_name = target_name if decision.action == "new" else name
        area = self.tax.get_or_create_area(new_name, active=False, description=decision.description or None)
        if new_name != name:
            self.tax.add_alias(name, self.tax.root_tag(area), AssignedBy.LLM)
        return "new"

    def create_candidate(self, name: str) -> None:
        """PURPOSE: fallback without the model: the unknown name becomes an inactive candidate area."""
        self.tax.get_or_create_area(name, active=False)

    def _area(self, name: str) -> Area | None:
        area = self.tax.area_by_name(name)
        return self.tax.live_area(area) if area is not None else None


class NormalizeTagsStage:
    """PURPOSE: stage that normalizes the raw tags of labeled posts and attaches the resolved tags.
    INVARIANTS: idempotent - only labels with tags_normalized False are processed, and each one is marked
        True. The model is asked only about area names that do not resolve without it. An LLMError from that
        call makes those names candidate areas, and the stage does not fail (no StageError is raised); any
        other exception propagates and stops the stage. Candidate areas are activated when they have at least
        settings.tags.min_posts distinct posts (counted through their tags).
    """

    name = StageName.NORMALIZE_TAGS

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: normalize the day's tags in two passes: collect unresolved area names and ask the
        model for them, then apply the decisions and attach the tags to the posts.
        Returns:
            Counters: new_area_names and activated_areas (always present), map, new, too_narrow, fallback,
            posts
            (each absent when 0).
        """
        cfg = ctx.settings.tags
        start_areas = {a for a in map(normalize_tag_string, cfg.start_areas) if a}
        descriptions = {normalize_tag_string(k) or k: v for k, v in cfg.descriptions.items()}
        counters: Counter[str] = Counter()

        # START_BLOCK: collect_unknown_names
        # Pass 1: which area names do not resolve without the model (with example posts)
        unknown: dict[str, list[str]] = {}
        with ctx.db.session() as s:
            resolver = TagResolver(s, start_areas, descriptions)
            resolver.ensure_start_areas()
            for _, label in PostRepository(s).labeled_for_day(ctx.day):
                if label.tags_normalized:
                    continue
                for raw in label.raw_tags:
                    norm = normalize_tag_string(raw)
                    if norm and resolver.resolve(norm) is None:
                        examples = unknown.setdefault(norm.split("/", 1)[0], [])
                        if len(examples) < EXAMPLES_PER_NAME and label.gist:
                            examples.append(label.gist)
            areas_text = _areas_for_prompt(TaxonomyRepository(s).areas_for_prompt())
        log_event(
            "stage_input",
            fn="run",
            block="collect_unknown_names",
            stage=str(self.name.value),
            day=ctx.day.isoformat(),
            pending=len(unknown),
        )
        # END_BLOCK: collect_unknown_names

        # START_BLOCK: ask_model
        # The model sorts new names in chunks (usually one request is enough)
        decisions: dict[str, TagDecisionOut] = {}
        names = sorted(unknown)
        for start in range(0, len(names), MAX_NAMES_PER_CALL):
            chunk = names[start : start + MAX_NAMES_PER_CALL]
            decisions.update(await _ask_model(ctx, chunk, unknown, areas_text))
        counters["new_area_names"] = len(names)
        # END_BLOCK: ask_model

        # Pass 2: apply the decisions and attach the tags to posts
        with ctx.db.session() as s:
            resolver = TagResolver(s, start_areas, descriptions)
            # START_BLOCK: apply_decisions
            for name in names:
                decision = decisions.get(name)
                if decision is None:
                    resolver.create_candidate(name)
                    counters["fallback"] += 1
                else:
                    counters[resolver.apply(decision)] += 1
            s.flush()
            # END_BLOCK: apply_decisions

            tax = resolver.tax
            # START_BLOCK: attach_tags
            for post, label in PostRepository(s).labeled_for_day(ctx.day):
                if label.tags_normalized:
                    continue
                resolved: list[tuple[Tag, str]] = []
                for raw in label.raw_tags:
                    norm = normalize_tag_string(raw)
                    tag = resolver.resolve(norm) if norm else None
                    if tag is not None:
                        resolved.append((tag, raw))
                tax.set_post_tags(post.id, resolved)
                label.tags_normalized = True
                counters["posts"] += 1
            s.flush()
            # END_BLOCK: attach_tags
            # START_BLOCK: activate_areas
            counters["activated_areas"] = len(tax.activate_candidates(cfg.min_posts))
            # END_BLOCK: activate_areas
        return dict(counters)


def _areas_for_prompt(areas: list[Area]) -> str:
    lines = []
    for area in areas:
        suffix = f" — {area.description}" if area.description else ""
        lines.append(f"- {area.name}{suffix}")
    return "\n".join(lines) or "(пока нет)"


async def _ask_model(
    ctx: StageContext, names: list[str], examples: dict[str, list[str]], areas_text: str
) -> dict[str, TagDecisionOut]:
    """PURPOSE: one model call for a chunk of unknown area names; on LLMError returns an empty dict,
    so the caller
    creates candidate areas instead.
    Returns:
        Decisions by name, only for the names that were asked.
    """
    prompt = load_prompt(ctx.settings.prompts_dir, STAGE)
    user_lines = ["Новые имена областей и примеры постов с ними:"]
    for name in names:
        shown = "; ".join(examples.get(name, [])) or "примеров нет"
        user_lines.append(f"- {name}: {shown}")
    # START_BLOCK: call_normalizer
    try:
        out = await ctx.llm.structured(
            STAGE,
            system=prompt.render(areas=areas_text),
            user="\n".join(user_lines),
            schema=TagNormalizationOut,
            prompt_version=prompt.version,
            json_schema=tag_normalization_schema(names),
        )
    except LLMError as exc:
        log_event(
            "area_normalizer_failed",
            fn="_ask_model",
            block="call_normalizer",
            level="ERROR",
            names=len(names),
            exc=exc,
            expect="new names become candidate areas",
        )
        return {}
    # END_BLOCK: call_normalizer
    return {d.name: d for d in out.decisions if d.name in names}
