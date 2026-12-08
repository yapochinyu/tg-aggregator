"""MODULE_CONTRACT: processors/embeddings.py
PURPOSE: stage "embed_posts" - embeddings of the day's posts into vec_posts, needed for matching
    (DESIGN §9.4).
LINKS: DESIGN §9.4, storage.vectors.upsert_vector, llm.client.LLMClient.embed
KEYWORDS: embeddings, vec_posts, sqlite-vec, idempotent, embedding text, MAX_EMBED_CHARS
"""

from __future__ import annotations

from newsagg.logging_setup import log_event
from newsagg.pipeline.stages import StageContext, StageName
from newsagg.storage.repositories import PostRepository
from newsagg.storage.vectors import existing_ids, upsert_vector

MAX_EMBED_CHARS = 2000


def embedding_text(text: str) -> str:
    """PURPOSE: text sent to the embedding model - the start of the post, stripped and cut to MAX_EMBED_CHARS
    (the meaning is usually in the first paragraphs).
    """
    return text.strip()[:MAX_EMBED_CHARS]


class EmbedPostsStage:
    """PURPOSE: stage that embeds the day's posts that have no vector yet; posts with empty text are skipped.
    INVARIANTS: idempotent - a post that already has a row in vec_posts is not embedded again;
        all pending texts go in one llm.embed call, so an error there is not caught and fails the stage
        (no StageError).
    """

    name = StageName.EMBED_POSTS

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: embed the pending posts of ctx.day; returns {"embedded": n}, where n is the number
        of posts embedded."""
        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            posts = PostRepository(s).for_day(ctx.day)
            have = existing_ids(s, "vec_posts", [p.id for p in posts])
            todo = [(p.id, embedding_text(p.text)) for p in posts if p.id not in have and p.text.strip()]
        log_event(
            "stage_input",
            fn="run",
            block="load_pending",
            stage=str(self.name.value),
            day=ctx.day.isoformat(),
            pending=len(todo),
        )
        if not todo:
            return {"embedded": 0}
        # END_BLOCK: load_pending
        # START_BLOCK: call_llm
        ctx.progress.update(current=0, total=len(todo))
        vectors = await ctx.llm.embed([text for _, text in todo])
        # END_BLOCK: call_llm
        # START_BLOCK: save_vectors
        with ctx.db.session() as s:
            for (post_id, _), vector in zip(todo, vectors, strict=True):
                upsert_vector(s, "vec_posts", post_id, vector)
        # END_BLOCK: save_vectors
        return {"embedded": len(todo)}
