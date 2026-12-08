"""MODULE_CONTRACT: tests/test_source_links.py
PURPOSE: unit checks of the link pairs shown in the card's originals section (services.feed._source_links)
LINKS: newsagg.services.feed._source_links, tasks/T-013-card-originals.md
KEYWORDS: link_anchors, links, fallback, blank text, malformed JSON
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from newsagg.services.feed import _source_links


def _post(links: Any, link_anchors: Any) -> Any:
    return SimpleNamespace(links=links, link_anchors=link_anchors)


def test_anchors_give_text_and_address() -> None:
    post = _post(["https://a.example"], [["ссылкой", "https://a.example"]])
    assert _source_links(post) == [("ссылкой", "https://a.example")]


def test_no_anchors_address_is_its_own_text() -> None:
    assert _source_links(_post(["https://b.example/y"], None)) == [
        ("https://b.example/y", "https://b.example/y")
    ]


def test_empty_anchor_list_falls_back_to_links() -> None:
    assert _source_links(_post(["https://c.example"], [])) == [("https://c.example", "https://c.example")]


def test_empty_or_blank_anchor_text_becomes_address() -> None:
    post = _post([], [["", "https://d.example"], ["   ", "https://e.example"]])
    assert _source_links(post) == [
        ("https://d.example", "https://d.example"),
        ("https://e.example", "https://e.example"),
    ]


def test_malformed_anchor_items_are_skipped() -> None:
    anchors = [["одна"], "ab", ["t", "https://x.example"], ["a", "  "], [1, "https://n.example"], None]
    assert _source_links(_post([], anchors)) == [("t", "https://x.example")]


def test_only_malformed_anchors_fall_back_to_links() -> None:
    assert _source_links(_post(["https://f.example"], [["bad"]])) == [
        ("https://f.example", "https://f.example")
    ]


def test_none_links_and_none_anchors_give_empty_list() -> None:
    assert _source_links(_post(None, None)) == []
