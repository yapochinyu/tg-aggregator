"""MODULE_CONTRACT: ui/tabs/feed.py
PURPOSE: feed tab (news or articles) - a day's story pages, filtered by area, score and tags, and sorted.
LINKS: services.feed.FeedService, services.feed.select_pages, services.marks.MarkService, DESIGN §3
KEYWORDS: feed, day picker, sort by interest or area, score threshold, tag filter, paged cards, PAGE_SIZE
INVARIANTS: load_day makes one feed.pages(kind=...) call per day, plus a second one with area=... only
    while an area is chosen (SQL filter); area options and tag counts are computed in memory from the pages
    of the whole day; reload first reads feed.dates(); sort, score and tag filters run in memory
    (select_pages); cards are drawn PAGE_SIZE at a time; mark states are read per chunk.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
from typing import Literal

from nicegui import ui

from newsagg.services.feed import FeedService, PageSort, PageView, select_pages
from newsagg.services.marks import MarkService
from newsagg.ui.components import empty_state, page_card

PAGE_SIZE = 30
SORT_OPTIONS: dict[str, str] = {"interest": "По интересу", "area": "По областям"}
SCORE_OPTIONS: dict[int, str] = {0: "Все", 5: "5+", 7: "7+", 9: "9+"}
ALL_AREAS = ""  # value of the "all areas" item of the select; pages without an area are reachable only here


class FeedTab:
    """PURPOSE: one feed tab of the given kind; the area is a filter the user picks in the tab."""

    def __init__(self, feed: FeedService, marks: MarkService, *, kind: Literal["news", "articles"]) -> None:
        self.feed = feed
        self.marks = marks
        self.kind = kind
        self.noun_nom, self.noun_gen = ("Новостей", "новостей") if kind == "news" else ("Статей", "статей")
        self.views: list[PageView] = []  # pages of the selected day and area
        self.shown: list[PageView] = []  # after the filters, in display order
        self.rendered = 0
        self._loading = False  # skip re-rendering while the code itself changes the filter values

        # START_BLOCK: filter_row
        with ui.row().classes("w-full items-center gap-3"):
            self.day_select = (
                ui.select({}, label="День", on_change=lambda _: self.load_day())
                .props("outlined dense")
                .classes("w-40")
            )
            self.area_select = (
                ui.select(
                    {ALL_AREAS: "Все"},
                    value=ALL_AREAS,
                    label="Область",
                    on_change=lambda _: self.load_day(),
                )
                .props("outlined dense")
                .classes("w-48")
            )
            self.sort = ui.toggle(SORT_OPTIONS, value="interest", on_change=lambda _: self.render()).props(
                "unelevated no-caps"
            )
            self.min_score = ui.toggle(SCORE_OPTIONS, value=0, on_change=lambda _: self.render()).props(
                "unelevated no-caps"
            )
            self.min_score.tooltip("Показывать страницы с оценкой интереса не ниже выбранной")
            self.tags = (
                ui.select({}, label="Теги", multiple=True, with_input=True, on_change=lambda _: self.render())
                .props("outlined dense use-chips clearable")
                .classes("grow")
                .style("min-width: 220px")
            )
            ui.button(icon="refresh", on_click=self.reload).props("flat round dense").classes(
                "na-act"
            ).tooltip("Обновить")
        # END_BLOCK: filter_row
        self.count_label = ui.label("").classes("na-count")
        self.container = ui.column().classes("w-full gap-4")
        self.more = ui.button("Показать ещё", on_click=self.render_more).props("flat no-caps color=primary")
        self.more.visible = False
        self.reload()

    def reload(self, *, select_latest: bool = False) -> None:
        """PURPOSE: refresh the day list (a run may have added days) and reload the selected day.
        INVARIANTS: keeps the selected day if it still exists (unless select_latest); else the newest day.

        Args:
            select_latest: jump to the newest day (after a run, to show the new pages).
        """
        options = {d.isoformat(): d.strftime("%d.%m.%Y") for d in self.feed.dates()}
        latest = next(iter(options), None)
        keep = self.day_select.value in options and not select_latest
        current = self.day_select.value if keep else latest
        self._loading = True
        self.day_select.set_options(options, value=current)
        self._loading = False
        self.load_day()

    def load_day(self) -> None:
        """PURPOSE: load the selected day of this feed and rebuild the area and tag options.
        INVARIANTS: area options come from the pages of the whole day (kind only); the chosen area is kept
            if the new day has it, else reset to all areas; with an area chosen, pages come from a second
            feed.pages(area=...) call (SQL filter); does nothing while _loading is set.
        """
        if self._loading:
            return
        day = self.day_select.value
        day_views = self.feed.pages(date.fromisoformat(day), kind=self.kind) if day else []
        counts = Counter(v.area for v in day_views if v.area)
        area_options = {ALL_AREAS: "Все"}
        area_options.update({n: f"{n} · {c}" for n, c in sorted(counts.items(), key=lambda i: (-i[1], i[0]))})
        area = self.area_select.value if self.area_select.value in area_options else ALL_AREAS
        self._loading = True
        self.area_select.set_options(area_options, value=area)
        self._loading = False
        if area == ALL_AREAS:
            self.views = day_views
        else:
            self.views = self.feed.pages(date.fromisoformat(day), kind=self.kind, area=area)
        options = {name: f"{name} · {count}" for name, count in self.feed.tag_counts(self.views)}
        self._loading = True
        self.tags.set_options(options, value=[t for t in (self.tags.value or []) if t in options])
        self._loading = False
        self.render()

    def add_tag(self, tag: str) -> None:
        """PURPOSE: a click on a tag chip on a card adds the tag to the tag filter, once."""
        selected = list(self.tags.value or [])
        if tag not in selected:
            self.tags.value = [*selected, tag]  # the value change calls render through on_change

    def render(self) -> None:
        """PURPOSE: apply sort and filters to the loaded day and redraw the cards from the first one.
        INVARIANTS: the "N of M" counter counts M from the pages of the chosen area, not of the whole day;
            does nothing while _loading is set; filtering is in memory (select_pages); the first
            chunk is drawn by render_more, which reads the mark states from the service.
        """
        if self._loading:
            return
        sort: PageSort = "area" if self.sort.value == "area" else "interest"
        self.shown = select_pages(
            self.views, min_score=int(self.min_score.value or 0), tags=self.tags.value or [], sort=sort
        )
        self.rendered = 0
        self.container.clear()
        if not self.day_select.value:
            self.count_label.text = ""
            with self.container:
                empty_state("Пока нет данных. Нажмите «Обработать».")
        elif not self.views:
            self.count_label.text = ""
            with self.container:
                empty_state(f"За этот день {self.noun_gen} нет (или день ещё не обработан).")
        elif not self.shown:
            self.count_label.text = (
                f"{self.noun_nom} за день: {len(self.views)}, под фильтры не подходит ни одна"
            )
        else:
            self.count_label.text = (
                f"{self.noun_nom}: {len(self.shown)}"
                if len(self.shown) == len(self.views)
                else f"{self.noun_nom}: {len(self.shown)} из {len(self.views)}"
            )
        self.render_more()

    def render_more(self) -> None:
        """PURPOSE: append the next PAGE_SIZE cards; area sort draws a section title at each area change.
        INVARIANTS: section titles only when sorting by area with no area chosen; the "more"
            button shows how many cards are left.
        """
        chunk = self.shown[self.rendered : self.rendered + PAGE_SIZE]
        by_area = self.sort.value == "area" and not self.area_select.value
        previous = self.shown[self.rendered - 1].area if self.rendered else None
        # RATIONALE: marks are read again for every chunk: the day's pages are cached in memory, but the user
        # may have changed thumbs-up/down or a bookmark after the day was loaded
        states = self.marks.page_states([page.id for page in chunk])
        with self.container:
            for index, page in enumerate(chunk):
                if by_area and (page.area != previous or (self.rendered == 0 and index == 0)):
                    ui.label(page.area or "без области").classes("na-section")
                previous = page.area
                bookmarked, reaction = states.get(page.id, (False, 0))
                page_card(
                    replace(page, bookmarked=bookmarked, reaction=reaction), self.marks, on_tag=self.add_tag
                )
        self.rendered += len(chunk)
        left = len(self.shown) - self.rendered
        self.more.visible = left > 0
        self.more.text = f"Показать ещё ({left})"
