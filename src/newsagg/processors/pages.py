"""MODULE_CONTRACT: processors/pages.py
PURPOSE: stage "generate_pages" - writes the DIRTY pages of the day from their sources (DESIGN §9.3).
INVARIANTS: form: 1 source -> post, or article (if the post is long or article_link); more sources -> story.
    Model input: posts [P1]..., related pages [S1]... (continues / same subject / contradicts), the area
    instruction, interest criteria, the length limit of the form. Sources beyond max_sources_full
    (config/pages.yaml) are passed as their gist only when the post has a label, otherwise as text. An article
    gets only the first 600 characters of its post and up to 5 links; other posts up to 3000 characters.
    The page is written anew from all sources; [Pn]/[Sn] references become canonical markers, unknown labels
    are dropped. The embedding "title. gist" is a separate block that runs after the pages are saved.
    Final vector marker (no schema change): saving a page deletes its row in vec_pages (the provisional
    vector from matching or the old one); a READY page without a row in vec_pages therefore has no final
    vector yet, and every run embeds exactly those pages (T-014).
LINKS: DESIGN §9.3, DESIGN §9.5, llm.citations.to_canonical, processors.instructions.InstructionProvider,
    storage.repositories.PageRepository
KEYWORDS: generate pages, dirty, page form, post/story/article, citations, revision, page tags, page embedding
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from newsagg.llm.citations import Ref, to_canonical
from newsagg.llm.client import LLMError
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import PageOut
from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageError, StageName
from newsagg.processors.instructions import InstructionProvider
from newsagg.storage.enums import LinkRelation, PageForm, PageStatus, PostForm
from newsagg.storage.models import Area, Page
from newsagg.storage.repositories import PageRepository, PostRepository
from newsagg.storage.vectors import delete_vector, existing_ids, upsert_vector

STAGE = "page_generation"
MAX_POST_CHARS = 3000
ARTICLE_EXCERPT_CHARS = 600

FORM_LIMITS: dict[PageForm, str] = {
    PageForm.POST: (
        "Источник — один короткий пост. gist — 1 предложение. analysis — не больше 2 предложений "
        "(пустая строка, если анализировать нечего)."
    ),
    PageForm.STORY: ("Несколько источников. gist — 1–2 предложения. analysis — не больше 3 абзацев."),
    PageForm.ARTICLE: (
        "Источник — большой материал. НЕ пересказывай его. gist — одно предложение: о чём материал. "
        "analysis — пустая строка."
    ),
}

CONTEXT_RELATIONS = {LinkRelation.CONTINUES, LinkRelation.SAME_SUBJECT, LinkRelation.CONTRADICTS}


@dataclass
class _Job:
    page_id: int
    form: PageForm
    system: str
    user: str
    labels: dict[str, Ref]
    post_ids: list[int]
    instruction_ref: str
    result: PageOut | None = field(default=None)


class GeneratePagesStage:
    """PURPOSE: stage that generates or rewrites every DIRTY page of the day from all of its sources.
    INVARIANTS: only DIRTY pages are collected; a page whose call failed stays DIRTY and the stage raises
        StageError at the end; an LLMError on one page does not block the others; each result is saved in
        its own short session; LLM calls run in parallel (capped by the client per stage); unknown citation
        labels are dropped and counted in unknown_citations.
        Idempotent for vectors: a page is saved READY with its vec_pages row deleted; if llm.embed then
        fails, the page stays READY without a vector and the next run embeds it (no regeneration, one
        llm.embed call for all such pages of the day).
    """

    name = StageName.GENERATE_PAGES

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: generate or rewrite the day's DIRTY pages, then build vectors for READY pages without one.
        INVARIANTS: the embedding is one llm.embed call for all READY pages of the day that have no vector
        (just generated ones and those left by an earlier failed embedding); an error there is not caught.
        If the day stage is already DONE the runner skips it, so pages without a vector left by old failures
        of a closed day are rebuilt only after `reset-stage`.
        Returns:
            Counters: generated and unknown_citations (present once a page is saved); failed is never
            returned - StageError is raised instead.
        """
        prompt = load_prompt(ctx.settings.prompts_dir, STAGE)
        provider = InstructionProvider(ctx.settings)
        counters: Counter[str] = Counter()

        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            jobs = [
                _collect(ctx, s, page, provider, prompt.render)
                for page in PageRepository(s).dirty_for_day(ctx.day)
            ]
        log_event(
            "stage_input",
            fn="run",
            block="load_pending",
            stage=str(self.name.value),
            day=ctx.day.isoformat(),
            pending=len(jobs),
        )
        # END_BLOCK: load_pending

        # START_BLOCK: call_llm_and_save
        total, done = len(jobs), 0
        ctx.progress.update(current=0, total=total)

        async def generate(job: _Job) -> None:
            nonlocal done
            try:
                job.result = await ctx.llm.structured(
                    STAGE, system=job.system, user=job.user, schema=PageOut, prompt_version=prompt.version
                )
            except LLMError as exc:
                log_event(
                    "page_generate_failed",
                    fn="run",
                    block="call_llm_and_save",
                    level="ERROR",
                    page_id=job.page_id,
                    exc=exc,
                )
                counters["failed"] += 1
                return
            unknown = _save(ctx, job, prompt.version)
            counters["unknown_citations"] += unknown
            counters["generated"] += 1
            done += 1
            ctx.progress.update(current=done, total=total)

        await asyncio.gather(*(generate(job) for job in jobs))
        # END_BLOCK: call_llm_and_save

        # START_BLOCK: embed_pages
        with ctx.db.session() as s:
            ready = PageRepository(s).ready_for_day(ctx.day)
            have = existing_ids(s, "vec_pages", [p.id for p in ready])
            todo = [(p.id, f"{p.title}. {p.gist}") for p in ready if p.id not in have]
        if todo:
            vectors = await ctx.llm.embed([text for _, text in todo])
            with ctx.db.session() as s:
                for (page_id, _), vector in zip(todo, vectors, strict=True):
                    upsert_vector(s, "vec_pages", page_id, vector)
            log_event(
                "page_vectors_built",
                fn="run",
                block="embed_pages",
                day=ctx.day.isoformat(),
                pages=len(todo),
                regenerated=counters["generated"],
            )
        # END_BLOCK: embed_pages

        # START_BLOCK: raise_on_failures
        if counters["failed"]:
            raise StageError(f"Не сгенерировано страниц: {counters['failed']}")
        return dict(counters)
        # END_BLOCK: raise_on_failures


def _collect(
    ctx: StageContext,
    s: Session,
    page: Page,
    provider: InstructionProvider,
    render: Callable[..., str],
) -> _Job:
    """PURPOSE: build the generation job of one DIRTY page: its form, the post and related-page inputs
    with their labels, and the rendered system prompt.
    INVARIANTS: runs inside the session it is given (sources and labels are read there); makes no LLM call.
    """
    pages = PageRepository(s)
    posts = PostRepository(s)
    sources = pages.sources(page.id)
    post_labels = {post.id: posts.get_label(post.id) for _, post, _ in sources}

    # START_BLOCK: choose_form
    if len(sources) > 1:
        form = PageForm.STORY
    else:
        first_label = post_labels.get(sources[0][1].id) if sources else None
        is_big = first_label is not None and first_label.form in (PostForm.LONG, PostForm.ARTICLE_LINK)
        form = PageForm.ARTICLE if is_big else PageForm.POST
    # END_BLOCK: choose_form

    # START_BLOCK: build_post_inputs
    labels: dict[str, Ref] = {}
    blocks: list[str] = []
    for index, (_, post, channel) in enumerate(sources, start=1):
        label = f"P{index}"  # number = position among the sources (the UI numbers them the same way)
        labels[label] = Ref("post", post.id)
        post_label = post_labels.get(post.id)
        if form == PageForm.ARTICLE:
            body = post.text[:ARTICLE_EXCERPT_CHARS]
            if post.links:
                body += "\nСсылки: " + ", ".join(post.links[:5])
        elif index > ctx.settings.pages.max_sources_full and post_label is not None:
            body = f"Суть: {post_label.gist}"
        else:
            body = post.text[:MAX_POST_CHARS]
        blocks.append(f"[{label}] {channel.title}, {ctx.clock.format_local(post.posted_at)}\n{body}")
    # END_BLOCK: build_post_inputs

    # START_BLOCK: build_related_inputs
    related = [
        (link, other) for link, other in pages.links_from(page.id) if link.relation in CONTEXT_RELATIONS
    ]
    related_blocks = []
    for index, (link, other) in enumerate(related, start=1):
        label = f"S{index}"
        labels[label] = Ref("page", other.id)
        related_blocks.append(
            f"[{label}] {other.local_date:%d.%m.%Y}, связь «{link.relation}»: {other.title}. {other.gist}"
        )
    # END_BLOCK: build_related_inputs

    # START_BLOCK: build_prompt
    area = s.get(Area, page.area_id) if page.area_id else None
    instruction = provider.for_area(s, area)
    system = render(
        instruction=instruction.analysis,
        interest_criteria=instruction.interest_criteria,
        limits=FORM_LIMITS[form],
    )
    user = "Посты:\n\n" + "\n\n".join(blocks)
    if related_blocks:
        user += "\n\nСвязанные страницы прошлых дней:\n" + "\n".join(related_blocks)
    # END_BLOCK: build_prompt

    return _Job(
        page_id=page.id,
        form=form,
        system=system,
        user=user,
        labels=labels,
        post_ids=[post.id for _, post, _ in sources],
        instruction_ref=instruction.ref,
    )


def _save(ctx: StageContext, job: _Job, prompt_version: str) -> int:
    """PURPOSE: save one generated page: canonical analysis and fields, READY status, revision and tags,
    in one session.
    INVARIANTS: the page's vec_pages row is deleted (rebuilt by embed_pages);
        for ARTICLE pages the analysis is saved empty; if the page no longer exists nothing
        is written.
    Returns:
        Number of unknown citation labels in the answer.
    """
    out = job.result
    assert out is not None
    analysis = "" if job.form == PageForm.ARTICLE else out.analysis
    canonical, unknown = to_canonical(analysis, job.labels)
    # START_BLOCK: check_citations
    if unknown:
        log_event(
            "unknown_citation_labels",
            fn="_save",
            block="check_citations",
            level="WARNING",
            page_id=job.page_id,
            unknown_count=len(unknown),
            expect="model cites only labels from the input",
        )
    # END_BLOCK: check_citations
    with ctx.db.session() as s:
        repo = PageRepository(s)
        page = repo.get(job.page_id)
        if page is None:
            return len(unknown)
        page.title = out.title[:300]
        page.gist = out.gist
        page.analysis = canonical
        page.form = job.form
        page.interest_score = out.interest_score
        page.interest_kind = out.interest_kind
        page.interesting = out.interest_score >= ctx.settings.pages.interest_threshold
        page.interest_reason = out.interest_reason
        page.status = PageStatus.READY
        delete_vector(s, "vec_pages", page.id)  # marker: no row = final vector not built yet
        page.instruction_ref = job.instruction_ref
        page.model = ctx.llm.stage_config(STAGE).model
        page.prompt_version = prompt_version
        page.updated_run_id = ctx.run_id
        repo.save_revision(page, job.post_ids)
        repo.rebuild_tags(page.id)
    return len(unknown)
