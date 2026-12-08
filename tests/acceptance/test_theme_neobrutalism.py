"""MODULE_CONTRACT: tests/acceptance/test_theme_neobrutalism.py
PURPOSE: acceptance check of the neo-brutalism sample (T-018): the theme defines the style tokens and the
    header and the feed card use them; exact colours and sizes stay free for the user's review rounds
LINKS: newsagg.ui.theme, docs/design/references, tasks/T-018-neobrutalism-sample.md
KEYWORDS: theme, neo-brutalism, border, hard shadow, radius, display font, tokens --na-*
INVARIANTS: static checks of the CSS text only; how it looks is judged by the user on screenshots.
"""

from __future__ import annotations

import re
from pathlib import Path

from newsagg.ui import theme

UI = Path(__file__).resolve().parents[2] / "src" / "newsagg" / "ui"
HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{3,8}\b")


def var(name: str) -> str:
    """PURPOSE: value of a CSS custom property declared in the theme (fails if it is not declared)."""
    match = re.search(rf"{re.escape(name)}\s*:\s*([^;]+);", theme.CSS)
    assert match, f"the theme does not declare {name}"
    return match.group(1).strip()


def rule(selector: str) -> str:
    """PURPOSE: body of the first CSS rule whose selector list contains `selector` exactly."""
    css = re.sub(r"/\*.*?\*/", "", theme.CSS, flags=re.DOTALL)  # a comment before a rule is not a selector
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if selector in [s.strip() for s in selectors.split(",")]:
            return body
    raise AssertionError(f"the theme has no rule for {selector}")


def test_tokens_describe_the_style() -> None:
    border = var("--na-border")
    assert re.fullmatch(r"[23]px solid (#000|#000000|var\(--na-ink\))", border), border
    shadow = var("--na-shadow")
    parts = shadow.split()
    assert len(parts) >= 4 and parts[2] in ("0", "0px"), f"hard shadow needs zero blur: {shadow}"
    assert parts[0] not in ("0", "0px") or parts[1] not in ("0", "0px"), f"shadow must be offset: {shadow}"
    radius = var("--na-radius")
    assert radius.endswith("px") and float(radius[:-2]) <= 6, f"almost no rounding expected: {radius}"
    assert "serif" not in var("--na-display").replace("sans-serif", ""), (
        "headings use a grotesque, not a serif"
    )


def test_card_header_and_controls_use_the_tokens() -> None:
    card = rule(".na-card")
    assert "var(--na-border)" in card and "var(--na-shadow)" in card and "var(--na-radius)" in card
    title = rule(".na-title")
    assert "var(--na-display)" in title
    weight = re.search(r"font-weight:\s*(\d+)", title)
    assert weight and int(weight.group(1)) >= 700, "bold grotesque in headings"
    header = rule(".q-header.na-header")
    assert "var(--na-border)" in header or "border-bottom" in header
    assert "blur(" not in theme.CSS, "no blurred surfaces or soft shadows in this style"
    assert "var(--na-border)" in rule(".q-btn.na-primary") and "var(--na-shadow)" in rule(".q-btn.na-primary")


def test_news_text_stays_calm() -> None:
    """PURPOSE: the reading text keeps a normal weight and line height - the style lives in the frames."""
    body = rule(".na-body")
    weight = re.search(r"font-weight:\s*(\d+)", body)
    assert weight is None or int(weight.group(1)) <= 500
    assert "text-transform" not in body


def test_colours_live_only_in_the_theme() -> None:
    """PURPOSE: guard for rule 10 of CLAUDE.md - green before and after T-018."""
    offenders = []
    for path in sorted(UI.rglob("*.py")):
        if path.name == "theme.py":
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if HEX_COLOUR.search(line) and "href" not in line:
                offenders.append(f"{path.relative_to(UI).as_posix()}:{n}: {line.strip()}")
    assert not offenders, "colours outside ui/theme.py:\n" + "\n".join(offenders)
