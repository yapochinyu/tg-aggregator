"""MODULE_CONTRACT: ui/tabs/bookmarks.py
PURPOSE: Bookmarks tab - saved story pages, vacancies and events (DESIGN §9.11).
LINKS: services.feed.FeedService.pages_by_ids, services.marks.MarkService, services.vacancies, services.events
KEYWORDS: bookmarks, saved pages, saved vacancies, refresh, unbookmark
INVARIANTS: pages are ordered by the mark's updated_at, newest first (reactions move it too);
    vacancy items first, then info posts (about internships). The card stays on screen after its bookmark
    is removed; it disappears on the next render (refresh button, tab switch or layout.refresh_content).
RATIONALE: keeping the card on screen lets a misclick be undone with the same click.
"""

from __future__ import annotations

from nicegui import ui

from newsagg.services.events import EventService
from newsagg.services.feed import FeedService
from newsagg.services.marks import MarkService
from newsagg.services.vacancies import VacancyService
from newsagg.ui.components import empty_state, page_card, vacancy_row
from newsagg.ui.tabs.events import event_row


class BookmarksTab:
    """PURPOSE: the Bookmarks tab; render() rebuilds the whole list from the services."""

    def __init__(
        self, feed: FeedService, marks: MarkService, vacancies: VacancyService, events: EventService
    ) -> None:
        self.feed = feed
        self.marks = marks
        self.vacancies = vacancies
        self.events = events
        with ui.row().classes("w-full items-center gap-3"):
            self.count_label = ui.label("").classes("na-count")
            ui.space()
            ui.button(icon="refresh", on_click=self.render).props("flat round dense").classes(
                "na-act"
            ).tooltip("Обновить")
        self.container = ui.column().classes("w-full gap-4")
        self.render()

    def render(self) -> None:
        """PURPOSE: display saved vacancies, events and pages in that order."""
        pages = self.feed.pages_by_ids(self.marks.bookmarked_page_ids())
        posts = self.vacancies.bookmarked()
        events = self.events.items(starred=True)
        self.count_label.text = f"Страниц: {len(pages)} · вакансий: {len(posts)} · событий: {len(events)}"
        self.container.clear()
        with self.container:
            if not pages and not posts and not events:
                empty_state("Закладок пока нет. Нажмите на значок закладки в нужной карточке.")
                return
            if posts:
                ui.label("Вакансии и стажировки").classes("na-section")
                with ui.column().classes("na-list w-full gap-0"):
                    for item in posts:
                        vacancy_row(item, self.marks)
            if events:
                ui.label("События").classes("na-section")
                with ui.column().classes("na-list w-full gap-0"):
                    for event in events:
                        event_row(event, self.marks)
            if pages:
                if posts or events:
                    ui.label("Страницы").classes("na-section")
                for page in pages:
                    page_card(page, self.marks, show_date=True)
