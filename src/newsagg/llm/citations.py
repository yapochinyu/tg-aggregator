"""MODULE_CONTRACT: llm/citations.py
PURPOSE: source links in page texts - turn the model's input labels into canonical markers and render them
    for display (DESIGN §9.3).
INVARIANTS: the model sees and writes only input labels (P1, S2, ...), never DB ids or URLs; labels are
    replaced by canonical markers {{post:ID}} / {{page:ID}}, which the stored text keeps; unknown labels
    are dropped from the text and returned to the caller.
LINKS: DESIGN §9.3, storage.models (stored analysis keeps the canonical markers)
KEYWORDS: citations, input labels, canonical markers, to_canonical, render_html, cited_refs, strip_markers
Life of a link:
1. The model writes input labels: `[P1]`, `[P1][P3]`, `[P1, P3]`, `[S2]`.
2. `to_canonical` replaces them with markers that carry real ids, and returns the unknown labels
   (the model cited something that was not in the input).
3. `render_html` turns markers into numbers `<sup>1,3</sup>` (the number is the post's position in the
   page's sources) and into references to related pages.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

_LABEL_GROUP_RE = re.compile(r"\[\s*([PS]\d+(?:\s*[,;]\s*[PS]\d+)*)\s*\]")
_LABEL_SPLIT_RE = re.compile(r"\s*[,;]\s*")
_MARKER = r"\{\{(?:post|page):\d+\}\}"
_MARKER_RE = re.compile(r"\{\{(post|page):(\d+)\}\}")
# Spaces before markers are absorbed: "text [P1]." becomes "text<sup>1</sup>."
_MARKER_RUN_RE = re.compile(rf"[ \t]*{_MARKER}(?:\s*{_MARKER})*")


@dataclass(frozen=True)
class Ref:
    """PURPOSE: a reference to a DB object (a post or a page) inside canonical text."""

    kind: Literal["post", "page"]
    id: int

    @property
    def marker(self) -> str:
        return "{{" + f"{self.kind}:{self.id}" + "}}"


def to_canonical(text: str, labels: Mapping[str, Ref]) -> tuple[str, set[str]]:
    """PURPOSE: replace bracketed input labels in model text with canonical markers.
    INVARIANTS: only bracketed groups such as [P1], [P1][P3], [P1, P3] are touched; a group keeps the
        markers of its known labels and loses its unknown ones (an all-unknown group disappears);
        the returned set holds exactly the unknown labels that were removed.

    Args:
        text: model output.
        labels: input label (`P1`, `S1`) -> reference to a DB object.

    Returns:
        The text with markers, and the set of unknown labels (removed from the text).
    """
    unknown: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        markers = []
        for label in _LABEL_SPLIT_RE.split(match.group(1)):
            ref = labels.get(label)
            if ref is None:
                unknown.add(label)
            else:
                markers.append(ref.marker)
        return "".join(markers)

    return _LABEL_GROUP_RE.sub(replace, text), unknown


def cited_refs(text: str) -> list[Ref]:
    """PURPOSE: all references in canonical text, in order of first appearance, without duplicates."""
    seen: dict[Ref, None] = {}
    for kind, raw_id in _MARKER_RE.findall(text):
        seen.setdefault(Ref(kind, int(raw_id)), None)
    return list(seen)


def strip_markers(text: str) -> str:
    """PURPOSE: text without canonical markers, for embeddings, search and export.
    INVARIANTS: removes spaces and tabs before punctuation marks (.,;:!?) in the whole text, not only
        where markers were removed, and strips the ends of the text.
    """
    return re.sub(r"[ \t]+([.,;:!?])", r"\1", _MARKER_RE.sub("", text)).strip()


def render_html(
    text: str,
    *,
    post_numbers: Mapping[int, int],
    page_titles: Mapping[int, str],
    inline: bool = True,
) -> str:
    """PURPOSE: HTML for display - paragraphs, source numbers and references to related pages.
    INVARIANTS: the text is HTML-escaped before markers are replaced; each run of markers becomes source
        numbers (sorted, unique, only for posts present in post_numbers) and a "see <title>" reference
        in guillemets (only for pages present in page_titles); inline=False hides the numbers only.
        Paragraphs are split on blank lines and wrapped in <p>; single newlines become <br>.

    Args:
        text: text with canonical markers.
        post_numbers: post id -> its number in the page's source list.
        page_titles: page id -> title (for references `{{page:ID}}`).
        inline: whether to show source numbers in the text.

    Returns:
        HTML string.
    """
    escaped = html.escape(text)

    def replace_run(match: re.Match[str]) -> str:
        refs = [Ref(kind, int(raw_id)) for kind, raw_id in _MARKER_RE.findall(match.group(0))]
        numbers = sorted({post_numbers[r.id] for r in refs if r.kind == "post" and r.id in post_numbers})
        titles = [page_titles[r.id] for r in refs if r.kind == "page" and r.id in page_titles]
        rendered = "".join(f" (см. «{html.escape(t)}»)" for t in titles)
        if inline and numbers:
            rendered += f"<sup>{','.join(map(str, numbers))}</sup>"
        return rendered

    body = _MARKER_RUN_RE.sub(replace_run, escaped)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    return "".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paragraphs)
