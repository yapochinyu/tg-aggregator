"""MODULE_CONTRACT: ui/tabs/originals.py
PURPOSE: Originals tab - raw posts of the chosen day, or a full-text search across all days.
LINKS: services.feed.FeedService.posts
KEYWORDS: originals, raw posts, full-text search, FTS, day picker
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Any

from nicegui import ui

from newsagg.services.feed import FeedService

PREVIEW_CHARS = 300

COLUMNS: list[dict[str, Any]] = [
    {"name": "posted_at", "label": "Время", "field": "posted_at", "align": "left", "sortable": True},
    {"name": "channel", "label": "Канал", "field": "channel", "align": "left", "sortable": True},
    {"name": "kind", "label": "Тип", "field": "kind", "align": "left"},
    {"name": "tags", "label": "Теги", "field": "tags", "align": "left"},
    {
        "name": "preview",
        "label": "Текст",
        "field": "preview",
        "align": "left",
        "style": "white-space: normal; min-width: 400px",
    },
    {"name": "url", "label": "", "field": "url"},
]


class OriginalsTab:
    """PURPOSE: Originals tab - a day's posts; a non-empty search query searches all days."""

    def __init__(self, feed: FeedService) -> None:
        self.feed = feed
        with ui.row().classes("items-center gap-3"):
            self.day_select = (
                ui.select({}, label="День", on_change=lambda _: self.render())
                .props("outlined dense")
                .classes("w-40")
            )
            self.search = ui.input("Поиск по всем дням").props("outlined dense clearable").classes("w-80")
            self.search.on("keydown.enter", lambda _: self.render())
            self.search.on("clear", lambda _: self.render())
            ui.button(icon="refresh", on_click=self.reload).props("flat round dense").classes(
                "na-act"
            ).tooltip("Обновить")
        self.table = (
            ui.table(columns=COLUMNS, rows=[], row_key="id", pagination=50).props("flat").classes("w-full")
        )
        self.table.add_slot(
            "body-cell-url",
            '<q-td :props="props"><a :href="props.value" target="_blank">открыть</a></q-td>',
        )
        self.reload()

    def reload(self) -> None:
        options = {d.isoformat(): d.strftime("%d.%m.%Y") for d in self.feed.dates()}
        current = self.day_select.value if self.day_select.value in options else next(iter(options), None)
        self.day_select.set_options(options, value=current)
        self.render()

    def render(self) -> None:
        query = (self.search.value or "").strip()
        day = date.fromisoformat(self.day_select.value) if self.day_select.value else None
        rows = []
        for row in self.feed.posts(day, query=query or None):
            data = asdict(row)
            data["preview"] = row.gist or row.text[:PREVIEW_CHARS]
            data["local_date"] = row.local_date.isoformat()
            rows.append(data)
        self.table.rows = rows
        self.table.update()
