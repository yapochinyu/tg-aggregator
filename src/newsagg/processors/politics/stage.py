"""MODULE_CONTRACT: processors/politics/stage.py
PURPOSE: stage "politics" (DESIGN §9.7) - STUB, plan stage 7. While GRAPH_READY is False the stage
    only counts the day's political pages and changes nothing: their analysis stays from the common generation
    (processors.pages).
    TODO - implementation (DESIGN §9.7):
    1. Implement the nodes in processors/politics/graph.py.
    2. For each political page of the day (status ready): build PoliticsState (posts with labels,
       related pages) and run the graph with ainvoke.
    3. Save state["analysis"] through llm.citations.to_canonical into Page.analysis; the revision through
       PageRepository.save_revision.
    4. Set GRAPH_READY = True; then run `newsagg reset-stage politics`.
LINKS: DESIGN §9.7, processors.politics.graph, processors.pages, pipeline.registry.build_day_stages
KEYWORDS: politics stage, stub, GRAPH_READY, not_implemented, route_politics, plan stage 7
"""

from __future__ import annotations

from sqlalchemy import select

from newsagg.pipeline.stages import StageContext, StageName
from newsagg.storage.enums import PageStatus
from newsagg.storage.models import Page, PageSource, PostLabel

GRAPH_READY = False


class PoliticsStage:
    """PURPOSE: stage 'politics' (stub): counts the day's READY pages that have a politics-routed source post;
    it does not change them.
    INVARIANTS: while GRAPH_READY is False the run returns {"politics_pages": n,
        "not_implemented": 1}; the runner
        then marks the stage DONE, so the day counts as processed for politics although no analysis is made.
    With GRAPH_READY True the run raises NotImplementedError today (the graph is not wired in), so the
    stage fails instead.
    """

    name = StageName.POLITICS

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: count the day's politics pages - READY pages of ctx.day with a source post whose label has
        route_politics set.
        Returns:
            {"politics_pages": n, "not_implemented": 1} while GRAPH_READY is False.
        Raises:
            NotImplementedError: when GRAPH_READY is True - the graph is not connected to the stage yet.
        """
        # START_BLOCK: load_pending
        with ctx.db.session() as s:
            page_ids = list(
                s.scalars(
                    select(Page.id)
                    .distinct()
                    .join(PageSource, PageSource.page_id == Page.id)
                    .join(PostLabel, PostLabel.post_id == PageSource.post_id)
                    .where(
                        Page.local_date == ctx.day,
                        Page.status == PageStatus.READY,
                        PostLabel.route_politics.is_(True),
                    )
                )
            )
        # END_BLOCK: load_pending
        # START_BLOCK: stub_result
        if not GRAPH_READY:
            return {"politics_pages": len(page_ids), "not_implemented": 1}
        raise NotImplementedError("См. TODO в docstring модуля")
        # END_BLOCK: stub_result
