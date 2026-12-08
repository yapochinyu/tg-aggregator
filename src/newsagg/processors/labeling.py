"""MODULE_CONTRACT: processors/labeling.py
PURPOSE: pipeline stage "labeling" - classifies each post of a day (kind, form, material type, routes,
raw tags, gist) with one LLM call per post; reference implementation of the "mass LLM stage" template.
LINKS: DESIGN §9.1, DESIGN §8.2, llm.client.LLMClient.structured, pipeline.stages.StageContext
KEYWORDS: labeling, mass LLM stage, template, post label, routes, channel mode, StageError
"""

from __future__ import annotations

import asyncio
from collections import Counter

from newsagg.config import PagesConfig
from newsagg.llm.client import LLMError
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import PostLabelOut
from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageError, StageName
from newsagg.processors.tags import normalize_tag_string
from newsagg.storage.enums import ChannelMode, PostForm, PostKind
from newsagg.storage.models import PostLabel
from newsagg.storage.repositories import PostRepository

STAGE = "labeling"
# RATIONALE: why 2000 - median post is ~700 chars; the start of the text is enough for labeling, and a
# short input plus a short gist made the stage 1.8x faster with no quality loss (DESIGN §8.2).
# Batches of several posts per request were tried and rejected: faster, but they mix up routes.
MAX_POST_CHARS = 2000


class LabelPostsStage:
    """PURPOSE: stage that labels all not-yet-labeled posts of one day.
    INVARIANTS: idempotent (only unlabeled posts of enabled, non-ignore channels are read);
    LLM results are saved one short session each.
    LINKS: DESIGN §9.1
    """

    name = StageName.LABEL

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: label the day's unlabeled posts, with the LLM only where the decision is not obvious.
        INVARIANTS: idempotent - only posts without a label are read, so a rerun finishes the failed ones;
        posts of disabled channels and of channels in mode ignore are skipped; posts of channels in mode
        vacancies, and posts shorter than min_post_chars, are labeled without the LLM;
        no DB session is held across an await; an LLMError on one post never blocks the others,
        any other exception propagates as is.
        Returns {"auto": n, "labeled": n} - counts of posts labeled without / with the LLM (a key is
        absent when its count is 0); "failed" is never returned: failures raise StageError instead.
        Raises StageError after all posts were tried, if at least one LLM call ended in LLMError;
        the message holds the failed count, successfully labeled posts stay saved.
        RATIONALE: template to copy for new mass LLM stages (DESIGN §9.1):
        1) a short session reads the unprocessed posts;
        2) cheap decisions without the LLM (channel mode, too-short posts), saved in that same session;
        3) parallel `llm.structured` calls (the client caps concurrency);
        4) each LLM result is saved at once by its own short session;
        5) if anything failed, raise StageError at the very end.
        LINKS: DESIGN §9.1, ADR-0011
        """
        prompt = load_prompt(ctx.settings.prompts_dir, STAGE)
        cfg = ctx.settings.pages
        counters: Counter[str] = Counter()

        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            posts = PostRepository(s).unlabeled_for_day(ctx.day)
            pending: list[tuple[int, str, str]] = []
            for post in posts:
                auto = _label_without_llm(post.id, post.text, post.channel.mode, cfg)
                if auto is not None:
                    s.add(auto)
                    counters["auto"] += 1
                else:
                    pending.append((post.id, post.text, post.channel.title))
        log_event(
            "stage_input",
            fn="run",
            block="load_pending",
            stage=str(self.name.value),
            day=ctx.day.isoformat(),
            pending=len(pending),
            auto=counters["auto"],
        )
        # END_BLOCK: load_pending

        # START_BLOCK: call_llm_and_save
        total, done = len(pending), 0
        ctx.progress.update(current=0, total=total)

        async def label_one(post_id: int, text: str, channel_title: str) -> None:
            nonlocal done
            try:
                out = await ctx.llm.structured(
                    STAGE,
                    system=prompt.template,
                    user=f"Канал: {channel_title}\n\n{text[:MAX_POST_CHARS]}",
                    schema=PostLabelOut,
                    prompt_version=prompt.version,
                )
            except LLMError as exc:
                log_event(
                    "post_label_failed",
                    fn="run",
                    block="call_llm_and_save",
                    level="ERROR",
                    post_id=post_id,
                    exc=exc,
                )
                counters["failed"] += 1
                return
            with ctx.db.session() as s:
                s.add(_to_label(post_id, text, out, cfg, ctx.llm.stage_config(STAGE).model, prompt.version))
            counters["labeled"] += 1
            done += 1
            ctx.progress.update(current=done, total=total)

        await asyncio.gather(*(label_one(*item) for item in pending))
        # END_BLOCK: call_llm_and_save

        # START_BLOCK: raise_on_failures
        if counters["failed"]:
            raise StageError(f"Не размечено постов: {counters['failed']}")
        return dict(counters)
        # END_BLOCK: raise_on_failures


def _label_without_llm(post_id: int, text: str, mode: ChannelMode, cfg: PagesConfig) -> PostLabel | None:
    """PURPOSE: label without the LLM where the decision is obvious (vacancy channel, too short); else None.
    INVARIANTS: pure function, no DB access.
    """
    if mode == ChannelMode.VACANCIES:
        return PostLabel(
            post_id=post_id,
            gist=text.strip()[:200],
            kind=PostKind.CONTENT,
            form=PostForm.VACANCY,
            material_type="вакансия",
            route_vacancy=True,
            raw_tags=[],
            prompt_version="auto",
        )
    if len(text.strip()) < cfg.min_post_chars:
        return PostLabel(
            post_id=post_id,
            gist=text.strip(),
            kind=PostKind.NOISE,
            form=PostForm.SHORT,
            raw_tags=[],
            prompt_version="auto",
        )
    return None


def _to_label(
    post_id: int, text: str, out: PostLabelOut, cfg: PagesConfig, model: str, prompt_version: str
) -> PostLabel:
    form = PostForm(out.form)
    # RATIONALE: in measurements the model confused short/long both ways (a 160-char post called a
    # "longread"). Length is an objective feature, so code decides short/long; the model decides
    # article_link and vacancy.
    if form in (PostForm.SHORT, PostForm.LONG):
        form = PostForm.LONG if len(text) > cfg.long_post_chars else PostForm.SHORT
    kind = PostKind(out.kind)
    # RATIONALE: the model may call a vacancy "advertising", but for the vacancies stage it is content
    if form == PostForm.VACANCY or out.routes.vacancy:
        kind = PostKind.CONTENT
    tags = [] if kind == PostKind.NOISE else [t for t in map(normalize_tag_string, out.tags) if t]
    return PostLabel(
        post_id=post_id,
        gist=out.gist,
        kind=kind,
        form=form,
        material_type=out.material_type,
        route_politics=out.routes.politics,
        route_ds=out.routes.data_science,
        route_vacancy=out.routes.vacancy,
        raw_tags=tags,
        model=model,
        prompt_version=prompt_version,
    )
