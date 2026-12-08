"""MODULE_CONTRACT: processors/close_day.py
PURPOSE: stage "close_day" - freezes the READY pages of a closed day, so the pipeline no longer rewrites them;
    new information about an old story gets a new page with links (DESIGN §7, ADR-0010).
LINKS: DESIGN §7, ADR-0010, storage.repositories.PageRepository.freeze_day
KEYWORDS: close day, freeze, FROZEN, READY, closed day, idempotent, StageName.CLOSE_DAY
"""

from __future__ import annotations

from newsagg.pipeline.stages import StageContext, StageName
from newsagg.storage.repositories import PageRepository


class CloseDayStage:
    """PURPOSE: stage that freezes the READY pages of a day once the day is closed; open days are left alone.
    INVARIANTS: idempotent; only READY pages change (to FROZEN) - DIRTY pages stay DIRTY (freeze_day);
        does not raise StageError.
    """

    name = StageName.CLOSE_DAY

    async def run(self, ctx: StageContext) -> dict[str, int]:
        """PURPOSE: freeze the pages of ctx.day; returns {"frozen": n} where n is the number of pages changed.
        INVARIANTS: an open day returns {"frozen": 0} without touching the database.
        """
        # START_BLOCK: check_closed
        if not ctx.clock.is_closed(ctx.day):
            return {"frozen": 0}
        # END_BLOCK: check_closed
        # START_BLOCK: freeze_pages
        with ctx.db.session() as s:
            return {"frozen": PageRepository(s).freeze_day(ctx.day)}
        # END_BLOCK: freeze_pages
