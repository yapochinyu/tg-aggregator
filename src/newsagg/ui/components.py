"""MODULE_CONTRACT: ui/components.py
PURPOSE: reusable UI pieces - page card with its original posts, mark buttons, vacancy row, empty-state text;
    styled by na-* classes.
LINKS: ui/theme.py, services.feed.PageView, services.feed.SourceView, services.marks.MarkService,
    services.vacancies, DESIGN §1.1, DESIGN §3
KEYWORDS: page card, score badge, mark buttons, bookmark, vacancy row, originals, html escaping
"""

from __future__ import annotations

import html
from collections.abc import Callable

from nicegui import ui

from newsagg.services.feed import PageView
from newsagg.services.marks import MarkService, MarkTarget, Reaction
from newsagg.services.vacancies import VacancyView

FORM_TITLES = {"post": "пост", "story": "сюжет", "article": "статья"}
INTEREST_KIND_TITLES = {"событие": "Важность события", "материал": "Необычность взгляда"}
VACANCY_KIND_TITLES = {
    "vacancy": "вакансия",
    "internship": "стажировка",
    "internship_info": "о стажировках",
}
LEVEL_TITLES = {
    "intern": "стажёр",
    "junior": "junior",
    "middle": "middle",
    "senior": "senior",
    "lead": "lead",
}
# Quasar palette name per level: the level checkbox of the Vacancies tab is filled with the same colour
# as the level chip (theme classes na-level--<level>); the colour values themselves live in ui/theme.py
LEVEL_PALETTE = {
    "intern": "secondary",
    "junior": "positive",
    "middle": "primary",
    "senior": "accent",
    "lead": "dark",
}


def score_class(score: int) -> str:
    """PURPOSE: CSS class of the interest badge - the higher the score, the more prominent.
    INVARIANTS: score >= 9 top, >= 7 high, >= 5 mid, anything lower is low.
    """
    if score >= 9:
        return "na-score--top"
    if score >= 7:
        return "na-score--high"
    if score >= 5:
        return "na-score--mid"
    return "na-score--low"


class MarkButtons:
    """PURPOSE: thumbs-up, thumbs-down and bookmark buttons for one target (a page or a post).
    INVARIANTS: a click is saved at once through MarkService and only this button row is refreshed; a bookmark
        click also calls on_bookmark if one was given; the shown state is the value the service returns.
    """

    def __init__(
        self,
        marks: MarkService,
        target: MarkTarget,
        target_id: int,
        *,
        bookmarked: bool,
        reaction: int,
        on_bookmark: Callable[[bool], None] | None = None,
    ) -> None:
        self.marks = marks
        self.target: MarkTarget = target
        self.target_id = target_id
        self.bookmarked = bookmarked
        self.reaction = Reaction(reaction)
        self.on_bookmark = on_bookmark
        with ui.row().classes("no-wrap items-center gap-0"):
            self.like = self._button(lambda: self._react(Reaction.LIKE), "Нравится")
            self.dislike = self._button(lambda: self._react(Reaction.DISLIKE), "Не нравится")
            self.bookmark = self._button(self._toggle_bookmark, "В закладки")
        self._refresh()

    @staticmethod
    def _button(on_click: Callable[[], None], tooltip: str) -> ui.button:
        # RATIONALE: color=None - otherwise Quasar adds text-primary with !important and the theme
        # cannot tell the "on" state (accent) from the "off" state (ink) of the mark buttons
        button = ui.button(on_click=on_click, color=None).props("flat round dense size=sm").classes("na-act")
        button.tooltip(tooltip)
        return button

    def _react(self, reaction: Reaction) -> None:
        self.reaction = self.marks.toggle_reaction(self.target, self.target_id, reaction)
        self._refresh()

    def _toggle_bookmark(self) -> None:
        self.bookmarked = self.marks.toggle_bookmark(self.target, self.target_id)
        self._refresh()
        if self.on_bookmark is not None:
            self.on_bookmark(self.bookmarked)

    def _refresh(self) -> None:
        states = (
            (self.like, self.reaction == Reaction.LIKE, "thumb_up", "thumb_up_off_alt"),
            (self.dislike, self.reaction == Reaction.DISLIKE, "thumb_down", "thumb_down_off_alt"),
            (self.bookmark, self.bookmarked, "bookmark", "bookmark_border"),
        )
        for button, active, icon_on, icon_off in states:
            button.props(f"icon={icon_on if active else icon_off}")
            if active:
                button.classes(add="na-act--on")
            else:
                button.classes(remove="na-act--on")


def page_card(
    page: PageView,
    marks: MarkService,
    *,
    on_tag: Callable[[str], None] | None = None,
    on_bookmark: Callable[[bool], None] | None = None,
    show_date: bool = False,
) -> None:
    """PURPOSE: story-page card (DESIGN §1.1) - score, title, tags, gist, analysis, links, originals, sources.
    INVARIANTS: the gist and the source texts are HTML-escaped here; analysis_html is inserted without
        sanitizing, it is already escaped upstream by llm.citations.render_html; source links are clickable
        only for http:// and https:// addresses, others show as plain text; the originals section is shown
        only when some source has text, and starts collapsed; no caller passes on_bookmark yet.

    Args:
        page: page to show.
        marks: mark service for the thumbs-up, thumbs-down and bookmark buttons.
        on_tag: called with the tag when a tag chip is clicked (the feed adds it to its filter).
        on_bookmark: optional callback after a bookmark change.
        show_date: show the page's day (the Bookmarks tab mixes pages from several days).
    """
    with ui.element("div").classes("na-card w-full"):
        # START_BLOCK: card_header
        with ui.row().classes("w-full no-wrap items-start gap-4"):
            if page.interest_score is not None:
                badge = ui.label(str(page.interest_score)).classes(
                    f"na-score {score_class(page.interest_score)}"
                )
                kind = INTEREST_KIND_TITLES.get(page.interest_kind or "", "Интерес")
                badge.tooltip(f"{kind}: {page.interest_score} из 10")
            with ui.column().classes("grow gap-2").style("min-width: 0"):
                ui.label(page.title).classes("na-title")
                with ui.row().classes("gap-1 items-center"):
                    if show_date:
                        ui.label(f"{page.local_date:%d.%m.%Y}").classes("na-chip na-chip--plain")
                    ui.label(FORM_TITLES.get(page.form, page.form)).classes("na-chip na-chip--plain")
                    for tag in page.tags:
                        chip = ui.label(tag).classes("na-chip")
                        if on_tag is not None:
                            chip.classes("na-chip--tag").on("click", lambda _, t=tag: on_tag(t))
                    if page.status == "dirty":
                        ui.label("ещё не сгенерирована").classes("na-chip na-chip--accent")
            MarkButtons(
                marks,
                "page",
                page.id,
                bookmarked=page.bookmarked,
                reaction=page.reaction,
                on_bookmark=on_bookmark,
            )
        # END_BLOCK: card_header

        # START_BLOCK: card_body
        with ui.column().classes("w-full gap-2 mt-3"):
            if page.interest_reason:
                ui.label(page.interest_reason).classes("na-reason")
            if page.gist:
                caption = "О чём." if page.form == "article" else "Суть."
                ui.html(f"<b>{caption}</b> {html.escape(page.gist)}", sanitize=False).classes("na-body")
            if page.analysis_html:
                ui.html(page.analysis_html, sanitize=False).classes("na-body w-full")
        # END_BLOCK: card_body

        # START_BLOCK: card_links_sources
        with ui.column().classes("w-full gap-0 na-divider mt-3"):
            if page.links:
                with ui.expansion(f"Связи · {len(page.links)}", icon="hub").props("dense").classes("w-full"):
                    for link in page.links:
                        arrow = "→" if link.direction == "out" else "← позже:"
                        label = ui.label(
                            f"{arrow} {link.relation}: «{link.title}» ({link.local_date:%d.%m.%Y})"
                        ).classes("na-small")
                        if link.why:
                            label.tooltip(link.why)
            # RATIONALE: original post texts are foreign input - escaped before ui.html, shown with
            # pre-wrap (line breaks kept by CSS); only http/https addresses become links.
            if any(source.text for source in page.sources):
                originals = ui.expansion(f"Оригиналы · {len(page.sources)}", icon="article")
                originals.props("dense").classes("w-full")
                with originals:
                    for source in page.sources:
                        prefix = f"{source.number}. " if len(page.sources) > 1 else ""
                        with ui.column().classes("w-full gap-1 na-original-item"):
                            ui.link(
                                f"{prefix}{source.channel} · {source.posted_at}", source.url, new_tab=True
                            ).classes("na-small")
                            if source.text:
                                ui.html(html.escape(source.text), sanitize=False).classes("na-original")
                            if source.links:
                                with ui.row().classes("gap-x-4 gap-y-0 items-center na-small"):
                                    for link_text, link_url in source.links:
                                        if link_url.lower().startswith(("http://", "https://")):
                                            ui.link(link_text, link_url, new_tab=True)
                                        else:
                                            ui.label(link_text).classes("na-muted")
            with ui.row().classes("w-full gap-x-4 gap-y-0 items-center na-small"):
                for source in page.sources:
                    prefix = f"{source.number}. " if len(page.sources) > 1 else ""
                    ui.link(f"{prefix}{source.channel} · {source.posted_at}", source.url, new_tab=True)
        # END_BLOCK: card_links_sources


def vacancy_row(
    item: VacancyView, marks: MarkService, *, on_bookmark: Callable[[bool], None] | None = None
) -> None:
    """PURPOSE: one vacancy row - title link, company, level and kind chips, source and mark buttons.
    INVARIANTS: the title links to item.url - the vacancy page if item.direct, else the Telegram post
        (the source column then shows the post label instead of the site); channels where the vacancy was
        seen go into a tooltip; a short link to the post is added only for direct vacancies.
    """
    with ui.row().classes("na-row w-full no-wrap items-start gap-3"):
        with ui.column().classes("grow gap-1").style("min-width: 0"):
            title = f"{item.title} — {item.company}" if item.company else item.title
            ui.link(title, item.url, new_tab=True).classes("na-row-title")
            with ui.row().classes("gap-1 items-center"):
                for level in item.levels:
                    ui.label(LEVEL_TITLES.get(level, level)).classes(f"na-chip na-level na-level--{level}")
                if item.kind != "vacancy":
                    ui.label(VACANCY_KIND_TITLES.get(item.kind, item.kind)).classes("na-chip na-chip--sage")
                if item.is_ds:
                    ui.label("data science").classes("na-chip")
                where = item.site if item.direct else "пост в Telegram"
                details = ui.label(f"{where} · {item.posted_at}").classes("na-muted na-small ml-1")
                if item.channels:
                    details.tooltip("Из каналов: " + ", ".join(item.channels))
                if item.direct and item.post_url:
                    ui.link("пост", item.post_url, new_tab=True).classes("na-small")
        MarkButtons(
            marks,
            item.target,
            item.target_id,
            bookmarked=item.bookmarked,
            reaction=item.reaction,
            on_bookmark=on_bookmark,
        )


def empty_state(text: str) -> None:
    ui.label(text).classes("na-muted q-py-lg")
