"""MODULE_CONTRACT: ui/layout.py
PURPOSE: page frame - header with status dots and the start button, the tabs, and the timers
    that keep the view in step with background runs (DESIGN §3).
LINKS: ui.app.run_app, services.runs.RunService, services.status, ui.tabs.*
KEYWORDS: layout, header, tabs, refresh_content, timers, progress, status indicators, notify
"""

from __future__ import annotations

from nicegui import ui

from newsagg.config import Settings
from newsagg.services import Services
from newsagg.services.runs import RunService
from newsagg.services.status import ServiceStatus, llama_cpp_status, telegram_status
from newsagg.ui.tabs.bookmarks import BookmarksTab
from newsagg.ui.tabs.events import EventsTab
from newsagg.ui.tabs.feed import FeedTab
from newsagg.ui.tabs.originals import OriginalsTab
from newsagg.ui.tabs.runs import RunsTab
from newsagg.ui.tabs.settings import SettingsTab
from newsagg.ui.tabs.vacancies import VacanciesTab
from newsagg.ui.theme import apply_theme

# Column widths: the feed is narrow so lines are readable; tables are wider
# RATIONALE: these are layout frame sizes, kept here instead of ui/theme.py and applied with .style()
READING_WIDTH = "max-width: 860px"
TABLE_WIDTH = "max-width: 1180px"


def build_layout(settings: Settings, services: Services) -> None:
    """PURPOSE: build the page frame (header, tabs, timers); called once per page load from ui.app.
    INVARIANTS: a progress timer runs every 1.0 s and updates the header text, spinner and start button from
        RunService.progress; a status timer runs every 20.0 s (llama.cpp, Telegram), plus once 0.1 s after
        the page opens; when a run ends, refresh_content() runs and a notification says finished or failed.
    LINKS: ui.app.run_app, ui.tabs.*, services.runs.RunService
    """
    apply_theme()
    feed, runs, marks, vacancies = services.feed, services.runs, services.marks, services.vacancies

    # START_BLOCK: header
    with ui.header().classes("na-header items-center justify-between q-px-lg q-py-sm"):
        ui.label(settings.app.ui.title).classes("na-brand")
        with ui.row().classes("items-center gap-4"):
            spinner = ui.spinner(size="xs", color="primary")
            spinner.visible = False
            progress_label = ui.label("").classes("na-status")
            lm_status = _StatusIndicator("llama.cpp")
            tg_status = _StatusIndicator("Telegram")
            start_button = ui.button("Обработать", icon="play_arrow", on_click=lambda: _start(runs))
            start_button.props("unelevated color=primary").classes("na-primary")
    # END_BLOCK: header

    # START_BLOCK: tabs_and_panels
    with ui.tabs().classes("na-tabs w-full").props("align=center indicator-color=primary") as tabs:
        tab_news = ui.tab("Новости")
        tab_articles = ui.tab("Статьи")
        tab_vacancies = ui.tab("Вакансии")
        tab_events = ui.tab("События")
        tab_bookmarks = ui.tab("Закладки")
        tab_originals = ui.tab("Оригиналы")
        tab_runs = ui.tab("Запуски")
        tab_settings = ui.tab("Настройки")

    with ui.tab_panels(tabs, value=tab_news).classes("w-full").props("animated=false"):
        with ui.tab_panel(tab_news), _column(READING_WIDTH):
            feeds = [FeedTab(feed, marks, kind="news")]
        with ui.tab_panel(tab_articles), _column(READING_WIDTH):
            feeds.append(FeedTab(feed, marks, kind="articles"))
        with ui.tab_panel(tab_vacancies), _column(READING_WIDTH):
            vacancies_tab = VacanciesTab(vacancies, marks)
        with ui.tab_panel(tab_events), _column(READING_WIDTH):
            events_tab = EventsTab(services.events, marks)
        with ui.tab_panel(tab_bookmarks), _column(READING_WIDTH):
            bookmarks = BookmarksTab(feed, marks, vacancies, services.events)
        with ui.tab_panel(tab_originals), _column(TABLE_WIDTH):
            originals = OriginalsTab(feed)
        with ui.tab_panel(tab_runs), _column(TABLE_WIDTH):
            runs_tab = RunsTab(runs)
        with ui.tab_panel(tab_settings), _column(READING_WIDTH):
            settings_tab = SettingsTab(services, on_stage_reset=runs_tab.render)

    # Bookmarks are set on other tabs; the list is re-read when the Bookmarks tab is opened
    tabs.on_value_change(lambda e: bookmarks.render() if e.value == "Закладки" else None)
    # END_BLOCK: tabs_and_panels

    # START_BLOCK: refresh_and_timers
    def refresh_content() -> None:
        """PURPOSE: reload all content after a run or a rescore; no manual refresh is needed.
        INVARIANTS: reloads the two feed tabs (news, articles) with select_latest=True, then
            the Vacancies, Events, Bookmarks, Originals and Runs tabs and Settings channel table;
            the criteria text of Settings is not reloaded.
        RATIONALE: a new tab must be added here as well (CLAUDE.md rule 11), or it stays stale after a run.
        """
        for feed_tab in feeds:
            feed_tab.reload(select_latest=True)
        vacancies_tab.render()
        events_tab.render()
        bookmarks.render()
        originals.reload()
        runs_tab.render()
        settings_tab.render_channels()

    was_running = False

    async def refresh_status() -> None:
        lm_status.set(await llama_cpp_status(settings.models))
        tg_status.set(await telegram_status(settings))

    def refresh_progress() -> None:
        nonlocal was_running
        snap = runs.progress.snapshot()
        if was_running and not snap.running:
            refresh_content()
            if snap.error:
                ui.notify(
                    f"Обработка остановилась: {snap.error}", type="negative", timeout=0, close_button="OK"
                )
            else:
                ui.notify("Готово — лента обновлена", type="positive")
        was_running = snap.running
        text = snap.message
        if snap.running and snap.total:
            text += f" ({snap.current or 0}/{snap.total})"
        progress_label.text = text
        spinner.visible = snap.running
        start_button.enabled = not snap.running

    ui.timer(1.0, refresh_progress)
    ui.timer(20.0, refresh_status)
    ui.timer(0.1, refresh_status, once=True)
    # END_BLOCK: refresh_and_timers


def _column(width: str) -> ui.column:
    """PURPOSE: centred column with the given CSS width limit; the body of each tab panel."""
    return ui.column().classes("w-full mx-auto gap-4").style(width)


class _StatusIndicator:
    """PURPOSE: status dot with a label and a tooltip (llama.cpp, Telegram); set() shows a ServiceStatus."""

    def __init__(self, name: str) -> None:
        with ui.element("div").classes("na-status"):
            self.dot = ui.element("span").classes("na-dot")
            ui.label(name)
            self.tip = ui.tooltip("проверяю…")

    def set(self, status: ServiceStatus) -> None:
        self.dot.classes(remove="na-dot--ok na-dot--bad", add="na-dot--ok" if status.ok else "na-dot--bad")
        self.tip.text = status.text


def _start(runs: RunService) -> None:
    if runs.start():
        ui.notify("Обработка запущена")
    else:
        ui.notify("Обработка уже идёт", type="warning")
