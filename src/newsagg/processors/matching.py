"""MODULE_CONTRACT: processors/matching.py
PURPOSE: stage "match" - attaches each content post of the day to a page or creates one (DESIGN §9.4).
INVARIANTS: per post, candidates come from retrieval.hybrid.PageRetriever (vectors + FTS, limited by
    lookback_days or the whole history, never pages later than the day). If the best candidate similarity is
    below min_similarity, the post becomes a new page without an LLM call; otherwise one LLM call decides:
    reasoning -> merge_into -> links. Candidate labels C1..Cn; a merge is allowed only into a page of the
    current day that is not frozen (limited by an enum in the JSON schema). A merge adds the post to
    the page's sources and marks the page dirty. Links are written after the post is attached; a pair
    already linked in
    either direction is not added again. Posts of form vacancy are not read (unplaced_content_for_day); a post
    with route_vacancy and another form is read.
    Parallelism (ADR-0011): a page created by a post must be a candidate for the next posts about the same
    event, so posts of one group run one after another. Groups come from text similarity (group_posts) and
    run in parallel, because dissimilar posts cannot merge. On live data one post took about 5 s, the slowest
    stage.
    A new page's vector is built from its gist only; the pages stage later overwrites it with "title. gist".
LINKS: DESIGN §9.4, ADR-0010, ADR-0011, retrieval.hybrid.PageRetriever, llm.schemas.MatchDecisionOut,
    llm.schemas.match_decision_schema
KEYWORDS: matching, merge, new page, candidates C1..Cn, links, group_posts, cosine threshold,
    parallel groups, StageError
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from newsagg.llm.client import LLMError
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import MatchDecisionOut, match_decision_schema
from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageError, StageName
from newsagg.retrieval.hybrid import PageCandidate, PageRetriever
from newsagg.storage.enums import AssignedBy, LinkRelation, PageForm, PageStatus, PostForm
from newsagg.storage.repositories import PageRepository, PostRepository, TaxonomyRepository
from newsagg.storage.vectors import get_vector, upsert_vector

STAGE = "matching"
MAX_POST_CHARS = 1500


@dataclass(frozen=True)
class _Item:
    post_id: int
    text: str
    gist: str
    form: PostForm
    channel_title: str


def group_posts(vectors: Sequence[Sequence[float] | None], threshold: float) -> list[list[int]]:
    """PURPOSE: split posts into groups: two posts are linked when their cosine similarity is >= threshold,
    directly or through a chain of such pairs (union-find).
    INVARIANTS: a post without a vector (None) forms a group of its own; inside a group the input order is
        kept; groups are sorted by their first index.
    Args:
        vectors: embeddings of the posts in input (publication) order; None - the post has no vector.
        threshold: cosine similarity threshold.
    Returns:
        Groups of indices.
    """
    n = len(vectors)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    present = [i for i, v in enumerate(vectors) if v is not None]
    if len(present) > 1:
        matrix = np.asarray([vectors[i] for i in present], dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        matrix /= norms
        similar = np.triu(matrix @ matrix.T >= threshold, k=1)
        for a, b in np.argwhere(similar):
            root_a, root_b = find(present[int(a)]), find(present[int(b)])
            if root_a != root_b:
                parent[max(root_a, root_b)] = min(root_a, root_b)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


class MatchPostsStage:
    """PURPOSE: stage that matches the day's content posts with pages (steps are in the module docstring).
    INVARIANTS: idempotent - only posts without a page source are read; the LLM concurrency is capped by the
        client, not by this stage. StageError is raised at the end only for LLMError failures; any other
        exception propagates and stops the stage.
    """

    name = StageName.MATCH

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: match the day's unattached content posts, group by group.
        INVARIANTS: posts of one group run one after another, groups run in parallel; an LLMError on a post
            is counted as failed and the other posts go on; after all posts are tried, StageError is raised
            if any failed.
        Returns:
            Counters: groups (always present), and new_without_llm, merged, new_pages, links
            (each absent when 0).
        """
        prompt = load_prompt(ctx.settings.prompts_dir, STAGE)
        system = prompt.render(today=ctx.day.isoformat())
        counters: Counter[str] = Counter()

        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            items = [
                _Item(post.id, post.text, label.gist, label.form, post.channel.title)
                for post, label in PostRepository(s).unplaced_content_for_day(ctx.day)
            ]
            vectors = [get_vector(s, "vec_posts", item.post_id) for item in items]
        log_event(
            "stage_input",
            fn="run",
            block="load_pending",
            stage=str(self.name.value),
            day=ctx.day.isoformat(),
            pending=len(items),
        )
        # END_BLOCK: load_pending

        # START_BLOCK: group_posts
        groups = group_posts(vectors, ctx.settings.pages.group_similarity)
        counters["groups"] = len(groups)
        # END_BLOCK: group_posts

        # START_BLOCK: call_llm_and_save
        total, done = len(items), 0
        ctx.progress.update(current=0, total=total)

        async def process_group(indices: list[int]) -> None:
            nonlocal done
            for i in indices:
                await _match_one(ctx, items[i], vectors[i], system, prompt.version, counters)
                done += 1
                ctx.progress.update(current=done, total=total)

        await asyncio.gather(*(process_group(g) for g in groups))
        # END_BLOCK: call_llm_and_save

        # START_BLOCK: raise_on_failures
        if counters["failed"]:
            raise StageError(f"Не сопоставлено постов: {counters['failed']}")
        return dict(counters)
        # END_BLOCK: raise_on_failures


async def _match_one(
    ctx: StageContext,
    item: _Item,
    vector: list[float] | None,
    system: str,
    prompt_version: str,
    counters: Counter[str],
) -> None:
    """PURPOSE: decide one post - merge it into a candidate page, or create a new page - then save its links.
    INVARIANTS: retrieval and the LLM call run outside the DB session; only an LLMError from the
        decision call is counted as failed (counters["failed"]); other errors propagate, including an error
        of the embedding call inside _create_page (not caught here). Candidates found only by full-text
        search, and every candidate of a post without a vector (no KNN), have similarity 0.0; if the best
        similarity is below min_similarity, the post becomes a new page without an LLM call.
    """
    cfg = ctx.settings.pages
    # START_BLOCK: retrieve_candidates
    with ctx.db.session() as s:
        candidates = PageRetriever(s, cfg).candidates(
            vector=vector, text=f"{item.gist}\n{item.text[:1000]}", day=ctx.day
        )
    # END_BLOCK: retrieve_candidates

    best_similarity = max((c.similarity for c in candidates), default=0.0)
    # START_BLOCK: new_page_without_llm
    if best_similarity < cfg.min_similarity:
        await _create_page(ctx, item.post_id, item.gist, item.form, reason=None)
        counters["new_without_llm"] += 1
        return
    # END_BLOCK: new_page_without_llm

    # START_BLOCK: build_labels
    labels = {f"C{n}": c for n, c in enumerate(candidates, start=1)}
    today_labels = [
        lbl
        for lbl, c in labels.items()
        if c.page.local_date == ctx.day and c.page.status != PageStatus.FROZEN
    ]
    # END_BLOCK: build_labels
    # START_BLOCK: call_llm
    try:
        decision = await ctx.llm.structured(
            STAGE,
            system=system,
            user=_user_message(labels, ctx.day, item.channel_title, item.text),
            schema=MatchDecisionOut,
            prompt_version=prompt_version,
            json_schema=match_decision_schema(list(labels), today_labels),
        )
    except LLMError as exc:
        log_event(
            "post_match_failed",
            fn="_match_one",
            block="call_llm",
            level="ERROR",
            post_id=item.post_id,
            exc=exc,
        )
        counters["failed"] += 1
        return
    # END_BLOCK: call_llm

    # START_BLOCK: attach_or_create
    if decision.merge_into in today_labels:
        target_id = labels[decision.merge_into].page.id
        with ctx.db.session() as s:
            PageRepository(s).add_source(
                target_id,
                item.post_id,
                matched_by=AssignedBy.LLM,
                reason=decision.reasoning,
                run_id=ctx.run_id,
            )
        counters["merged"] += 1
    else:
        target_id = await _create_page(ctx, item.post_id, item.gist, item.form, reason=decision.reasoning)
        counters["new_pages"] += 1
    # END_BLOCK: attach_or_create

    # START_BLOCK: save_links
    with ctx.db.session() as s:
        repo = PageRepository(s)
        for link in decision.links:
            candidate = labels.get(link.page)
            if candidate is None:
                continue
            if repo.add_link(
                target_id,
                candidate.page.id,
                LinkRelation(link.relation),
                why=_humanize_labels(link.why, labels),
                source=AssignedBy.LLM,
                run_id=ctx.run_id,
            ):
                counters["links"] += 1
    # END_BLOCK: save_links


async def _create_page(
    ctx: StageContext, post_id: int, gist: str, form: PostForm, *, reason: str | None
) -> int:
    """PURPOSE: create a new page from a post: a provisional title from the gist, the post as its
    first source;
    then embed the gist, so that later posts can find the page.
    INVARIANTS: the page form is ARTICLE for long and article_link posts, POST otherwise; the area
        is the post's primary area; the DB session is closed before the embedding await.
    """
    page_form = PageForm.ARTICLE if form in (PostForm.LONG, PostForm.ARTICLE_LINK) else PageForm.POST
    with ctx.db.session() as s:
        area_id = TaxonomyRepository(s).primary_area_id(post_id)
        repo = PageRepository(s)
        page = repo.create(
            ctx.day,
            title=_provisional_title(gist),
            gist=gist,
            form=page_form,
            area_id=area_id,
            run_id=ctx.run_id,
        )
        repo.add_source(page.id, post_id, matched_by=AssignedBy.AUTO, reason=reason, run_id=ctx.run_id)
        page_id = page.id
    [vector] = await ctx.llm.embed([gist])
    with ctx.db.session() as s:
        upsert_vector(s, "vec_pages", page_id, vector)
    return page_id


_CANDIDATE_LABEL_RE = re.compile(r"\[?\b(C\d+)\b\]?")


def _humanize_labels(text: str, labels: dict[str, PageCandidate]) -> str:
    """PURPOSE: replace candidate labels (C1) in the model's link reasons with the page titles, for the user;
    unknown labels are left as they are.
    """

    def replace(match: re.Match[str]) -> str:
        candidate = labels.get(match.group(1))
        return f"«{candidate.page.title}»" if candidate else match.group(0)

    return _CANDIDATE_LABEL_RE.sub(replace, text)


def _provisional_title(gist: str, limit: int = 120) -> str:
    """PURPOSE: provisional page title until the page is generated: the gist, cut to limit characters
    with an ellipsis."""
    return gist if len(gist) <= limit else gist[: limit - 1].rstrip() + "…"


def _user_message(labels: dict[str, PageCandidate], day: date, channel_title: str, text: str) -> str:
    lines = ["Страницы-кандидаты:"]
    for label, candidate in labels.items():
        page = candidate.page
        when = "сегодня" if page.local_date == day else page.local_date.strftime("%d.%m.%Y")
        lines.append(f"[{label}] {when} — {page.title}: {page.gist}")
    lines += ["", f"Новый пост (канал «{channel_title}»):", text[:MAX_POST_CHARS]]
    return "\n".join(lines)
