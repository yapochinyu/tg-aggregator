"""MODULE_CONTRACT: ui/app.py
PURPOSE: UI entry point - opens the DB, builds the services and starts NiceGUI (ADR-0001).
LINKS: cli._run_ui, ui.layout.build_layout, storage.db.Database, storage.repositories.RunRepository, ADR-0001
KEYWORDS: NiceGUI, pywebview, native window, browser fallback, start-up, migrate, interrupted, on_shutdown
INVARIANTS: the only module under ui/ that imports storage (Database, RunRepository); the other UI modules
    get data through services. The native window needs `uv sync --extra native` (pywebview); without it the
    page opens in a browser tab, and only if ui.open_browser is set.
"""

from __future__ import annotations

import importlib.util

from nicegui import ui

from newsagg import winutil
from newsagg.config import Settings
from newsagg.logging_setup import log_event
from newsagg.services import Services
from newsagg.services.channels import ChannelService
from newsagg.services.events import EventService
from newsagg.services.feed import FeedService
from newsagg.services.marks import MarkService
from newsagg.services.preferences import PreferenceService
from newsagg.services.runs import RunService
from newsagg.services.vacancies import VacancyService
from newsagg.storage.db import Database
from newsagg.storage.repositories import RunRepository
from newsagg.ui.layout import build_layout


def run_app(settings: Settings) -> None:
    """PURPOSE: start the UI - migrate DB, mark runs left running as FAILED, build services, run NiceGUI.
    INVARIANTS: mark_interrupted keeps the finished_at and error of those runs, and an event
        `interrupted_runs_marked` is written when there were any; `app_started` is written before ui.run
        (host, port, native); host, port and title come from
        settings.app.ui; the native window is used only when ui.native is set and `webview` is importable, and
        its size is 1400x900; otherwise a browser tab opens only if ui.open_browser is set; in native mode the
        window icon is set by winutil.set_window_icon.
    RATIONALE: native mode starts the window in a child process, so __main__ must keep its guard.
    LINKS: ui.layout.build_layout, cli._run_ui, winutil, ADR-0001
    """
    # START_BLOCK: open_db_and_services
    db = Database(settings.db_path)
    db.migrate()
    with db.session() as s:
        interrupted = RunRepository(s).mark_interrupted()
    if interrupted:
        log_event("interrupted_runs_marked", fn="run_app", block="open_db_and_services", count=interrupted)

    services = Services(
        feed=FeedService(db, settings),
        runs=RunService(settings, db),
        marks=MarkService(db),
        vacancies=VacancyService(db, settings),
        events=EventService(db, settings),
        channels=ChannelService(db, settings),
        preferences=PreferenceService(settings),
    )
    # END_BLOCK: open_db_and_services

    # START_BLOCK: register_page_and_shutdown
    @ui.page("/")
    def index() -> None:
        build_layout(settings, services)

    # END_BLOCK: register_page_and_shutdown

    # START_BLOCK: start_server
    ui_cfg = settings.app.ui
    native = ui_cfg.native and importlib.util.find_spec("webview") is not None
    if ui_cfg.native and not native:
        log_event(
            "pywebview_missing",
            fn="run_app",
            block="start_server",
            level="WARNING",
            expect="native window requested",
            hint="uv sync --extra native",
        )
    log_event(
        "app_started", fn="run_app", block="start_server", host=ui_cfg.host, port=ui_cfg.port, native=native
    )
    if native:
        winutil.set_window_icon(ui_cfg.title)
    ui.run(
        host=ui_cfg.host,
        port=ui_cfg.port,
        title=ui_cfg.title,
        native=native,
        window_size=(1400, 900) if native else None,
        show=not native and ui_cfg.open_browser,
        reload=False,
        favicon=winutil.ICON_PATH.with_suffix(".png"),
        dark=False,  # always light: the styling in ui/theme.py is made for the light theme
        language="ru",
    )
    # END_BLOCK: start_server
