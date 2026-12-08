"""MODULE_CONTRACT: services/preferences.py
PURPOSE: user settings edited in the Settings tab; for now only the general interest criteria
    (DESIGN §9.3), stored in config/instructions/interest.md.
    processors.instructions.InstructionProvider reads that file last: DB rows in `instructions` (per area
    first, then general) take priority, so the saved file is not used while such a row has criteria.
    Editing the file by hand and saving in the window are equivalent only when no DB row exists.
LINKS: DESIGN §9.3, DESIGN §9.6, processors.instructions.InstructionProvider,
    config.Settings.instructions_dir
KEYWORDS: interest criteria, interest.md, settings, fallback, DB override, criteria file
"""

from __future__ import annotations

from pathlib import Path

from newsagg.config import Settings


class PreferenceService:
    """PURPOSE: read and save the general interest criteria file.
    INVARIANTS: the file is settings.instructions_dir / "interest.md", fixed at construction; no DB access.
    """

    def __init__(self, settings: Settings) -> None:
        self._interest_file: Path = settings.instructions_dir / "interest.md"

    def interest_criteria(self) -> str:
        """PURPOSE: current text of the general interest criteria, stripped.
        INVARIANTS: returns an empty string when the file is missing.
        """
        if not self._interest_file.exists():
            return ""
        return self._interest_file.read_text(encoding="utf-8").strip()

    def save_interest_criteria(self, text: str) -> bool:
        """PURPOSE: save the general criteria; returns False when the text is unchanged (nothing written).
        INVARIANTS: the text is stripped and stored with one trailing newline; saving changes no page -
            re-scoring is a separate step (RunService.start_rescore).

        Raises:
            ValueError: if the text is empty - without criteria the model would score at random.
        """
        text = text.strip()
        if not text:
            raise ValueError("Критерии интереса не могут быть пустыми")
        if text == self.interest_criteria():
            return False
        self._interest_file.parent.mkdir(parents=True, exist_ok=True)
        self._interest_file.write_text(text + "\n", encoding="utf-8")
        return True
