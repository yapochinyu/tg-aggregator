"""MODULE_CONTRACT: tests/acceptance/test_theme_controls.py
PURPOSE: acceptance check of the neo-brutalism repeat (T-019): the remaining controls of the other tabs -
    secondary buttons, checkboxes, table footers, dialogs - use the theme tokens too
LINKS: newsagg.ui.theme, tests/acceptance/test_theme_neobrutalism.py, tasks/T-019-neobrutalism-controls.md
KEYWORDS: theme, neo-brutalism, outline button, checkbox, table pagination, dialog, tokens
INVARIANTS: static checks of the CSS text only; the look is judged on screenshots by the orchestrator.
"""

from __future__ import annotations

import pytest

from newsagg.ui import theme
from tests.acceptance.test_theme_neobrutalism import rule


@pytest.mark.parametrize("selector", [".q-btn--outline", ".q-btn--unelevated"])
def test_secondary_buttons_have_frame_and_hard_shadow(selector: str) -> None:
    body = rule(selector)
    assert "var(--na-border)" in body, f"{selector}: black frame from the token, not the button colour"
    assert "var(--na-shadow" in body, f"{selector}: hard offset shadow from the token"
    assert "var(--na-radius)" in body


def test_checkbox_dialog_and_table_footer_follow_the_style() -> None:
    assert "var(--na-radius)" in rule(".q-checkbox__bg") and "var(--na-ink)" in rule(".q-checkbox__bg")
    dialog = rule(".q-dialog .q-card")
    assert "var(--na-border)" in dialog and "var(--na-shadow)" in dialog
    assert "var(--na-border)" in rule(".q-table__bottom") or "border-top" in rule(".q-table__bottom")


def test_no_soft_shadows_or_large_radii_left() -> None:
    css = theme.CSS
    assert "rgba(" not in css, "soft translucent shadows do not belong to this style"
    assert "border-radius: 999px" not in css and "border-radius: 50%" not in css
