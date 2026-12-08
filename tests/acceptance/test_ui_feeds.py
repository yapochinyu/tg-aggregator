"""MODULE_CONTRACT: tests/acceptance/test_ui_feeds.py
PURPOSE: acceptance check of the window layout after the feed split - tabs "Новости" and "Статьи" replace
    the full feed and the Politics / Data Science tabs; areas become a filter inside a feed (task T-012)
LINKS: newsagg.ui.layout.build_layout, newsagg.ui.tabs.feed.FeedTab, tasks/T-012-ui-two-feeds-area-filter.md
KEYWORDS: tabs, news feed, articles feed, area filter, layout
INVARIANTS: static checks only - the window is not started here (the tester opens it by hand).
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "newsagg"
EXPECTED_TABS = ["Новости", "Статьи", "Вакансии", "События", "Закладки", "Оригиналы", "Запуски", "Настройки"]


def tab_titles() -> list[str]:
    """PURPOSE: titles passed to `ui.tab("...")` in ui/layout.py, in source order."""
    tree = ast.parse((SRC / "ui" / "layout.py").read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        is_tab = (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "tab"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        )
        if is_tab:
            found.append((node.lineno, node.args[0].value))  # type: ignore[union-attr]
    return [title for _, title in sorted(found)]


def test_tabs_are_news_and_articles() -> None:
    assert tab_titles() == EXPECTED_TABS


def test_feed_tab_takes_kind_and_filters_by_area() -> None:
    from newsagg.ui.tabs.feed import FeedTab

    params = inspect.signature(FeedTab.__init__).parameters
    assert "kind" in params, "FeedTab is created once per feed: kind='news' and kind='articles'"
    assert "area" not in params, "the area is a filter chosen by the user, not a constructor argument"
    source = inspect.getsource(FeedTab)
    assert "self.feed.pages(" in source and "kind=" in source and "area=" in source
