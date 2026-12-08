"""MODULE_CONTRACT: ui/tabs/events.py
PURPOSE: show announcements with registration links, date and type filters, and user marks.
LINKS: DESIGN §9.12, services.events, ui.tabs.bookmarks
KEYWORDS: hackathons, events, competitions, links, bookmarks
"""

from __future__ import annotations

from nicegui import ui

from newsagg.services.events import EventKind, EventService, EventView
from newsagg.services.marks import MarkService
from newsagg.ui.components import MarkButtons, empty_state

TITLES = {EventKind.HACKATHON: "Хакатон", EventKind.EVENT: "Ивент", EventKind.COMPETITION: "Соревнование"}
FILTERS = {
    "all": "Все",
    EventKind.HACKATHON.value: "Хакатоны",
    EventKind.EVENT.value: "Ивенты",
    EventKind.COMPETITION.value: "Соревнования",
}
PERIODS = {7: "Неделя", 30: "Месяц", 0: "Всё время"}
MAX_ROWS = 300


class EventsTab:
    """PURPOSE: list events by category and announcement period."""

    def __init__(self, events: EventService, marks: MarkService) -> None:
        self.events = events
        self.marks = marks
        with ui.row().classes("w-full items-center gap-3"):
            self.kind = ui.toggle(FILTERS, value="all", on_change=lambda _: self.render()).props(
                "unelevated no-caps"
            )
            self.period = ui.toggle(PERIODS, value=30, on_change=lambda _: self.render()).props(
                "unelevated no-caps"
            )
        self.container = ui.column().classes("w-full gap-0")
        self.render()

    def render(self) -> None:
        """PURPOSE: redraw the selected announcements after a filter change or processing run."""
        kind = None if self.kind.value == "all" else EventKind(self.kind.value)
        items = self.events.items(days=int(self.period.value), kind=kind, limit=MAX_ROWS + 1)
        self.container.clear()
        with self.container:
            if not items:
                empty_state("Здесь пока пусто. Нажмите «Обработать» или выберите другой период.")
                return
            if len(items) > MAX_ROWS:
                ui.label(f"Показаны {MAX_ROWS} последних анонсов").classes("na-count")
            with ui.column().classes("na-list w-full gap-0"):
                for item in items[:MAX_ROWS]:
                    event_row(item, self.marks)


def event_row(item: EventView, marks: MarkService) -> None:
    """PURPOSE: render an event link, available dates, the original post and mark buttons."""
    post = item.posts[0] if item.posts else None
    link = item.url or post
    with ui.row().classes("na-row w-full no-wrap items-start gap-3"):
        with ui.column().classes("grow gap-1").style("min-width: 0"):
            if link:
                ui.link(item.title, link, new_tab=True).classes("na-row-title")
            else:
                ui.label(item.title).classes("na-row-title")
            with ui.row().classes("gap-2 items-center"):
                ui.label(TITLES[item.kind]).classes("na-chip")
                ui.label(f"Анонс · {item.first_seen}").classes("na-muted na-small")
                if item.starts_on:
                    ui.label(f"Начало {item.starts_on:%d.%m.%Y}").classes("na-muted na-small")
                if item.registration_until:
                    ui.label(f"Запись до {item.registration_until:%d.%m.%Y}").classes("na-muted na-small")
                if post:
                    ui.link("Пост в Telegram", post, new_tab=True).classes("na-small")
        MarkButtons(marks, "event", item.id, bookmarked=item.bookmarked, reaction=item.reaction)
