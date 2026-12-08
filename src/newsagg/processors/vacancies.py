"""MODULE_CONTRACT: processors/vacancies.py
PURPOSE: stage "vacancies" - splits vacancy and internship posts into single vacancies (DESIGN §9.8).
INVARIANTS: idempotent - posts that already have a vacancy_posts row are skipped. Candidates
    (candidates_for_day): CONTENT posts of channels not in mode ignore, with no vacancy_posts row, that are
    either labeled as a vacancy (form vacancy or route_vacancy) or contain an internship keyword
    (case-insensitive substring); the channel's enabled flag is not checked. Links in a post become labels
    [L1]... (processors.vacancy_links): the model never sees or writes an address; service links (channel
    invitations, site home pages, links repeated from post to post in one channel) get no label.
    One LLM call per post gives the kind of the post and its vacancies: title, company, internship or not,
    data science or not, levels, the label of the vacancy page link.
    Dedup: a vacancy whose address key matches a saved one (over all time) is merged into it, unless the
    titles are not similar; otherwise a saved vacancy with the same title and company, first seen within
    dedup_window_days, is looked for. A repeat only adds the post as a source. The analysis of the post is a
    vacancy_posts row, so the post is not analysed again; internship materials (internship_info) are shown
    in the tab straight from that table.
LINKS: DESIGN §9.8, processors.labeling, processors.vacancy_links, storage.repositories.VacancyRepository,
    config settings.vacancies
KEYWORDS: vacancies, internship, link labels [L1], dedup, vacancy_posts, is_ds, levels, save lock, StageError
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

from newsagg.llm.client import LLMError
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import VacancyItemOut, VacancyPostOut, vacancy_post_schema
from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageError, StageName
from newsagg.processors.vacancy_links import (
    MarkedPost,
    clean_url,
    mark_links,
    name_key,
    shared_link_keys,
    url_key,
)
from newsagg.storage.enums import VacancyKind, VacancyLevel
from newsagg.storage.models import VacancyPost
from newsagg.storage.repositories import MarkRepository, VacancyRepository
from newsagg.storage.repositories.vacancies import VacancyDraft

STAGE = "vacancies"
# Post kinds that yield vacancies (for the other kinds the vacancy list is ignored)
KINDS_WITH_VACANCIES = (VacancyKind.VACANCY, VacancyKind.INTERNSHIP, VacancyKind.DIGEST)


@dataclass(frozen=True)
class _Candidate:
    post_id: int
    channel_title: str
    local_date: date
    posted_at: datetime
    post_url: str
    marked: MarkedPost


class VacanciesStage:
    """PURPOSE: stage that splits the day's vacancy candidates into vacancies: one LLM call per post,
    then a save
    under a lock (the steps are in the module docstring).
    INVARIANTS: idempotent - candidates_for_day skips posts that already have a vacancy_posts row;
        the channel's enabled flag is not checked here; LLM calls run in parallel (capped by the client
        per stage), saving is
        serialized by one asyncio lock; an LLMError on one post is counted as failed and the others go on; a
        failed post gets no vacancy_posts row, so the next run retries it.
    """

    name = StageName.VACANCIES

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: analyse the day's vacancy candidates and store the vacancies they contain.
        Returns:
            Counters: posts_<kind> for each analysed post kind, vacancies_new, vacancies_repeated; a key is
            absent when its count is 0. failed is never returned - StageError is raised instead.
        """
        cfg = ctx.settings.vacancies
        prompt = load_prompt(ctx.settings.prompts_dir, STAGE)
        system = prompt.render(roles=", ".join(cfg.roles) or "data science, машинное обучение, анализ данных")
        counters: Counter[str] = Counter()

        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            repo = VacancyRepository(s)
            shared: dict[int, set[str]] = {}  # channel -> keys of its service links
            pending = []
            for post in repo.candidates_for_day(ctx.day, cfg.internship_keywords):
                if post.channel_id not in shared:
                    shared[post.channel_id] = shared_link_keys(
                        repo.recent_links(post.channel_id), cfg.shared_link_min_posts
                    )
                pending.append(
                    _Candidate(
                        post_id=post.id,
                        channel_title=post.channel.title,
                        local_date=post.local_date,
                        posted_at=post.posted_at,
                        post_url=post.url,
                        marked=mark_links(
                            post.text,
                            post.link_anchors,
                            post.links or [],
                            cfg.max_post_chars,
                            skip_keys=shared[post.channel_id],
                        ),
                    )
                )
        log_event(
            "stage_input",
            fn="run",
            block="load_pending",
            stage=STAGE,
            day=ctx.day.isoformat(),
            pending=len(pending),
        )
        # END_BLOCK: load_pending

        # START_BLOCK: call_llm_and_save
        total, done = len(pending), 0
        ctx.progress.update(current=0, total=total)
        model = ctx.llm.stage_config(STAGE).model
        # RATIONALE: lock - vacancies are merged by "find the same one or create it". Model calls run in
        # parallel, but saving runs one post at a time; otherwise two posts with the same vacancy would both
        # miss it and create it twice. _save is synchronous (no await inside), so the lock covers
        # the whole save.
        save_lock = asyncio.Lock()

        async def classify(item: _Candidate) -> None:
            nonlocal done
            try:
                out = await ctx.llm.structured(
                    STAGE,
                    system=system,
                    user=f"Канал: {item.channel_title}\n\n{item.marked.text}",
                    schema=VacancyPostOut,
                    prompt_version=prompt.version,
                    json_schema=vacancy_post_schema(list(item.marked.labels)),
                )
            except LLMError as exc:
                log_event(
                    "vacancy_post_failed",
                    fn="run",
                    block="call_llm_and_save",
                    level="ERROR",
                    post_id=item.post_id,
                    exc=exc,
                )
                counters["failed"] += 1
                return
            async with save_lock:
                created, repeated = _save(ctx, item, out, model, prompt.version)
            counters[f"posts_{out.kind}"] += 1
            counters["vacancies_new"] += created
            counters["vacancies_repeated"] += repeated
            done += 1
            ctx.progress.update(current=done, total=total)

        await asyncio.gather(*(classify(item) for item in pending))
        # END_BLOCK: call_llm_and_save

        # START_BLOCK: raise_on_failures
        if counters["failed"]:
            raise StageError(f"Не разобрано постов-вакансий: {counters['failed']}")
        return {name: count for name, count in counters.items() if count}
        # END_BLOCK: raise_on_failures


def _save(
    ctx: StageContext, item: _Candidate, out: VacancyPostOut, model: str, prompt_version: str
) -> tuple[int, int]:
    """PURPOSE: save one post's analysis: its vacancies (new or repeated) and the vacancy_posts row,
    in one session.
    INVARIANTS: the vacancy_posts row is written even when no vacancy is saved (kinds other than vacancy,
        internship and digest), so the post is not analysed again; the bookmark and rating of a post that has
        exactly one vacancy move to that vacancy when it is new.
    Returns:
        Tuple (new vacancies, repeats).
    """
    kind = VacancyKind(out.kind)
    drafts = (
        [to_draft(v, kind, item.marked.labels) for v in out.vacancies] if kind in KINDS_WITH_VACANCIES else []
    )
    created = repeated = 0
    with ctx.db.session() as s:
        # START_BLOCK: upsert_vacancies
        repo = VacancyRepository(s)
        for draft in drafts:
            vacancy, is_new = repo.upsert(
                draft,
                post_id=item.post_id,
                day=item.local_date,
                seen_at=item.posted_at,
                window_days=ctx.settings.vacancies.dedup_window_days,
            )
            if is_new:
                created += 1
                # RATIONALE: a bookmark or rating set on a post (before v0.12 a post was the tab row)
                # moves to the vacancy from this post
                old_mark = MarkRepository(s).post_marks([item.post_id]).get(item.post_id)
                if old_mark is not None and len(drafts) == 1:
                    vacancy.starred, vacancy.reaction = old_mark.starred, old_mark.reaction
            else:
                repeated += 1
        # END_BLOCK: upsert_vacancies
        # START_BLOCK: save_post_summary
        levels = list(dict.fromkeys(level for draft in drafts for level in draft.levels))
        s.add(
            VacancyPost(
                post_id=item.post_id,
                kind=kind,
                title=out.title.strip()[:300] or "Без названия",
                company=drafts[0].company if len(drafts) == 1 else None,
                is_ds=any(draft.is_ds for draft in drafts),
                levels=levels,
                model=model,
                prompt_version=prompt_version,
            )
        )
        # END_BLOCK: save_post_summary
    return created, repeated


def to_draft(item: VacancyItemOut, post_kind: VacancyKind, labels: dict[str, str]) -> VacancyDraft:
    """PURPOSE: turn one vacancy of the model answer into a VacancyDraft, fixing obvious
    inconsistencies; the link
    label is resolved to its address here (an unknown label or "none" means there is no link).
    """
    internship = item.internship or post_kind == VacancyKind.INTERNSHIP
    levels: list[str] = list(dict.fromkeys(item.levels))  # without duplicates, model order
    # RATIONALE: an internship is by definition the "intern" level; the model sometimes leaves the list empty
    if internship and VacancyLevel.INTERN not in levels:
        levels.insert(0, VacancyLevel.INTERN)
    title = item.title.strip()[:300] or "Без названия"
    company = item.company.strip()[:256] or None
    raw_url = labels.get(item.link)  # unknown label or "none" - there is no link
    url = clean_url(raw_url) if raw_url else None
    return VacancyDraft(
        title=title,
        company=company,
        kind=VacancyKind.INTERNSHIP if internship else VacancyKind.VACANCY,
        is_ds=item.is_data_science,
        levels=levels,
        url=url,
        url_key=url_key(url) if url else None,
        name_key=name_key(title, company),
    )
