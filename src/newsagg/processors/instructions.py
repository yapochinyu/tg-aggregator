"""MODULE_CONTRACT: processors/instructions.py
PURPOSE: analysis instructions and interest criteria per area (DESIGN §9.6); decides which text applies and
    returns where it came from.
    Analysis instruction search order for an area: 1) latest DB version for the area (instructions.area_id);
    2) file config/instructions/<area name>.md; 3) latest general DB version (area_id IS NULL);
    4) file config/instructions/default.md; if none exists, a built-in fallback text.
    Interest criteria: DB (area) -> DB (general) -> config/instructions/interest.md, else a built-in fallback.
    The criteria come from the user; the model does not invent its own.
LINKS: DESIGN §9.6, storage.models.Instruction, config.Settings.instructions_dir, processors.pages
KEYWORDS: instructions, interest criteria, area, DB override, file fallback, instruction_ref
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from newsagg.config import Settings
from newsagg.storage.models import Area, Instruction


@dataclass(frozen=True)
class ResolvedInstruction:
    """PURPOSE: the analysis instruction and interest criteria that apply to one area, with their source.
    INVARIANTS: ref is one of db:<area>@<version>, file:<area>, db:default@<version> or file:default;
        file:default is also the ref when config/instructions/default.md is missing and the built-in
        fallback text is used.
    """

    analysis: str
    interest_criteria: str
    ref: str  # source of the analysis text, see the class docstring; stored in pages.instruction_ref


class InstructionProvider:
    """PURPOSE: resolves the analysis instruction and interest criteria for an area from the DB
    and config files.
    INVARIANTS: reads only through the session it is given; config files are read on every call
        (no cache); an empty file counts as missing. Interest criteria use only the latest DB version of the
        area; if that version has empty criteria, the general DB row is used (earlier versions are never
        checked).
    """

    def __init__(self, settings: Settings) -> None:
        self._dir = settings.instructions_dir

    def for_area(self, session: Session, area: Area | None) -> ResolvedInstruction:
        """PURPOSE: instructions for an area; area None means the general (non-area) instructions."""
        analysis, ref = self._analysis(session, area)
        return ResolvedInstruction(
            analysis=analysis, interest_criteria=self._interest(session, area), ref=ref
        )

    def _analysis(self, session: Session, area: Area | None) -> tuple[str, str]:
        if area is not None:
            row = _latest(session, area.id)
            if row is not None:
                return row.analysis, f"db:{area.name}@{row.version}"
            text = _read(self._dir / f"{area.name}.md")
            if text:
                return text, f"file:{area.name}"
        row = _latest(session, None)
        if row is not None:
            return row.analysis, f"db:default@{row.version}"
        return _read(self._dir / "default.md") or "Кратко объясни, почему это важно.", "file:default"

    def _interest(self, session: Session, area: Area | None) -> str:
        for area_id in ([area.id] if area else []) + [None]:
            row = _latest(session, area_id)
            if row is not None and row.interest_criteria:
                return row.interest_criteria
        return _read(self._dir / "interest.md") or "10 — очень интересно, 1 — неинтересно."


def _latest(session: Session, area_id: int | None) -> Instruction | None:
    condition = Instruction.area_id.is_(None) if area_id is None else Instruction.area_id == area_id
    return session.scalar(select(Instruction).where(condition).order_by(Instruction.version.desc()).limit(1))


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""
