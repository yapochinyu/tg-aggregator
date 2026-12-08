"""MODULE_CONTRACT: ui/tabs/settings.py
PURPOSE: Settings tab - interest criteria with rescore, channel modes and operations, Telegram sync,
    running a day stage again.
LINKS: services.preferences, services.runs.RunService.start_rescore, services.channels, DESIGN §3
KEYWORDS: interest criteria, rescore, channel mode, enable disable, Telegram sync, channels table
INVARIANTS: the tab covers criteria, rescore, channel mode, enable/disable, sync, "keep only selected"
    (channels-only), the vacancy-channel hint (--suggest-vacancies) and stage repeat (reset-stage, card
    "run again"); rescore here runs for the newest day or for all days, not for an arbitrary --day;
    not in this tab yet: areas and instructions (CLAUDE.md queue, task 1).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from nicegui import ui

from newsagg.logging_setup import log_event
from newsagg.services import Services
from newsagg.services.channels import ChannelMode

MODE_TITLES: dict[str, str] = {
    ChannelMode.AUTO: "обычный",
    ChannelMode.VACANCIES: "вакансии",
    ChannelMode.IGNORE: "не обрабатывать",
}
SCOPES: dict[str, str] = {"last": "за последний день", "all": "за все дни"}

ALL_DAYS = "all"

CHANNEL_COLUMNS: list[dict[str, Any]] = [
    {"name": "title", "label": "Канал", "field": "title", "align": "left", "sortable": True},
    {"name": "username", "label": "Имя", "field": "username", "align": "left", "sortable": True},
    {"name": "mode", "label": "Режим", "field": "mode", "align": "left", "sortable": True},
    {"name": "state", "label": "Состояние", "field": "state", "align": "left", "sortable": True},
    {"name": "posts", "label": "Постов", "field": "posts", "align": "right", "sortable": True},
]


class SettingsTab:
    """PURPOSE: the Settings tab - criteria card and channels card; actions call services and notify."""

    def __init__(self, services: Services, on_stage_reset: Callable[[], None] | None = None) -> None:
        """PURPOSE: build the cards; `on_stage_reset` is called after a stage reset (the Runs tab refreshes
        its pending-days counter)."""
        self.services = services
        self.on_stage_reset = on_stage_reset
        self._interest_card()
        self._channels_card()
        self._reset_card()

    # --- interest criteria ---

    def _interest_card(self) -> None:
        with ui.element("div").classes("na-card w-full"):
            ui.label("Что считать интересным").classes("na-title")
            ui.label(
                "По этому тексту модель ставит страницам оценку от 1 до 10. Пишите обычными словами. "
                "Новые страницы оцениваются по сохранённому тексту сразу; чтобы пересчитать уже готовые, "
                "нажмите «Сохранить и переоценить» — тексты страниц при этом не меняются."
            ).classes("na-muted na-small q-mt-xs")
            self.criteria = (
                ui.textarea(value=self.services.preferences.interest_criteria())
                .props("outlined autogrow")
                .classes("w-full q-mt-md na-editor")
            )
            with ui.row().classes("items-center gap-3 q-mt-md"):
                ui.button("Сохранить", on_click=self.save_criteria).props("outline color=primary").classes(
                    "na-primary"
                )
                ui.button("Сохранить и переоценить", on_click=self.save_and_rescore).props(
                    "unelevated color=primary"
                ).classes("na-primary")
                self.scope = ui.toggle(SCOPES, value="last").props("unelevated no-caps")
            ui.label("Переоценка занимает примерно 3 секунды на страницу; ход виден вверху окна.").classes(
                "na-muted na-small q-mt-sm"
            )

    def save_criteria(self) -> bool:
        """PURPOSE: save the criteria text; returns False, with a warning, when the service rejects it.
        INVARIANTS: saving never rescores; an empty text is refused by PreferenceService (ValueError);
            the notification tells whether the text changed.
        """
        try:
            changed = self.services.preferences.save_interest_criteria(self.criteria.value or "")
        except ValueError as exc:
            ui.notify(str(exc), type="warning")
            return False
        ui.notify("Критерии сохранены" if changed else "Текст не менялся")
        return True

    def save_and_rescore(self) -> None:
        """PURPOSE: save the criteria, then start a rescore of the newest day or of all days.
        INVARIANTS: nothing starts if the save fails; scope "last" uses feed.dates()[0] (the newest day),
            scope "all" passes day=None; with no pages a warning is shown; while a run is active start_rescore
            returns False and a warning is shown instead.
        """
        if not self.save_criteria():
            return
        day = None
        if self.scope.value == "last":
            days = self.services.feed.dates()
            if not days:
                ui.notify("Страниц пока нет — переоценивать нечего", type="warning")
                return
            day = days[0]
        if self.services.runs.start_rescore(day):
            ui.notify("Переоценка запущена")
        else:
            ui.notify("Сейчас идёт обработка — переоценку можно запустить после неё", type="warning")

    # --- channels ---

    def _channels_card(self) -> None:
        # START_BLOCK: build_channels_card
        with ui.element("div").classes("na-card w-full"):
            ui.label("Каналы").classes("na-title")
            ui.label(
                "Обычный — посты попадают в ленту. Вакансии — посты идут только во вкладку «Вакансии». "
                "Не обрабатывать — посты видны только в «Оригиналах». Выключенный канал не загружается "
                "вовсе и остаётся непрочитанным в Telegram."
            ).classes("na-muted na-small q-mt-xs")
            with ui.row().classes("w-full items-center gap-3 q-mt-md"):
                self.search = ui.input("Найти канал").props("outlined dense clearable").classes("w-64")
                ui.space()
                self.sync_button = ui.button(
                    "Обновить список из Telegram", icon="sync", on_click=self.sync_channels
                ).props("flat no-caps color=primary")
            self.table = (
                ui.table(
                    columns=CHANNEL_COLUMNS,
                    rows=[],
                    row_key="id",
                    selection="multiple",
                    pagination={"rowsPerPage": 12, "sortBy": "posts", "descending": True},
                )
                .props("flat dense")
                .classes("w-full q-mt-sm")
            )
            self.table.bind_filter_from(self.search, "value")
            with ui.row().classes("items-center gap-2 q-mt-md"):
                ui.label("Отмеченным каналам:").classes("na-muted na-small")
                for mode, title in MODE_TITLES.items():
                    ui.button(title, on_click=lambda _, m=mode: self.set_mode(ChannelMode(m))).props(
                        "outline dense no-caps color=primary"
                    ).classes("na-primary")
                ui.label("·").classes("na-muted")
                ui.button("включить", on_click=lambda: self.set_enabled(True)).props(
                    "outline dense no-caps color=primary"
                ).classes("na-primary")
                ui.button("выключить", on_click=lambda: self.set_enabled(False)).props(
                    "outline dense no-caps color=primary"
                ).classes("na-primary")
            with ui.row().classes("items-center gap-2 q-mt-sm"):
                ui.label("Все каналы:").classes("na-muted na-small")
                ui.button("Оставить только выбранные", on_click=self.enable_only_selected).props(
                    "outline dense no-caps color=primary"
                ).classes("na-primary")
                ui.button("Подсказать каналы с вакансиями", on_click=self.suggest_vacancies).props(
                    "outline dense no-caps color=primary"
                ).classes("na-primary")
        # END_BLOCK: build_channels_card
        self.render_channels()

    def render_channels(self, new_ids: list[int] | None = None) -> None:
        """PURPOSE: reload the channel table from ChannelService.all_channels and clear the row selection.
        INVARIANTS: channels in `new_ids` (just added by a sync) come first; the rest keep the default order
            (posts, descending); with `new_ids` the table is sorted by the hidden `rank` column, so the
            new rows stay on top until the user sorts by another column.
        RATIONALE: a Quasar table re-sorts rows by its sortBy, so the order of `rows` alone would not
            keep new channels on top.
        """
        new = set(new_ids or [])
        views = sorted(self.services.channels.all_channels(), key=lambda c: (c.id not in new, -c.posts))
        self.table.rows = [
            {
                "id": c.id,
                "title": c.title,
                "username": f"@{c.username}" if c.username else "закрытый",
                "mode": MODE_TITLES.get(c.mode, c.mode),
                "state": "включён" if c.enabled else "выключен",
                "posts": c.posts,
                "rank": rank,
            }
            for rank, c in enumerate(views)
        ]
        if new:
            self.table.pagination = {"rowsPerPage": 12, "sortBy": "rank", "descending": False}
        self.table.selected = []
        self.table.update()

    def _selected_ids(self) -> list[int]:
        ids = [int(row["id"]) for row in self.table.selected]
        if not ids:
            ui.notify("Сначала отметьте каналы галочками", type="warning")
        return ids

    def set_mode(self, mode: ChannelMode) -> None:
        ids = self._selected_ids()
        if ids:
            count = self.services.channels.set_mode_by_ids(ids, mode)
            ui.notify(f"Режим «{MODE_TITLES[mode]}» — каналов: {count}. Действует на новые посты.")
            self.render_channels()

    def set_enabled(self, enabled: bool) -> None:
        ids = self._selected_ids()
        if ids:
            count = self.services.channels.set_enabled_by_ids(ids, enabled)
            ui.notify(f"{'Включено' if enabled else 'Выключено'} каналов: {count}")
            self.render_channels()

    def enable_only_selected(self) -> None:
        """PURPOSE: ask for confirmation, then keep only the selected channels enabled.
        INVARIANTS: an empty selection only shows a warning - enable_only with nothing would switch off
            every channel; the confirmation dialog states that the others stop loading.
        """
        ids = self._selected_ids()
        if not ids:
            return
        with ui.dialog() as dialog, ui.element("div").classes("na-card"):
            ui.label("Выключить все остальные каналы? Они перестанут загружаться.").classes("na-title")
            ui.label(
                f"Отмечено каналов: {len(ids)} (включая отмеченные на других страницах и скрытые поиском). "
                "Все остальные каналы будут выключены и перестанут загружаться."
            ).classes("na-muted na-small")
            with ui.row().classes("items-center gap-3 q-mt-md"):
                ui.button("Оставить только выбранные", on_click=lambda: self._enable_only(dialog, ids)).props(
                    "unelevated color=primary"
                ).classes("na-primary")
                ui.button("Отмена", on_click=dialog.close).props("outline color=primary").classes(
                    "na-primary"
                )
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _enable_only(self, dialog: ui.dialog, ids: list[int]) -> None:
        dialog.close()
        if not ids:
            return
        # START_BLOCK: enable_only
        _, disabled = self.services.channels.enable_only([], ids=ids)
        log_event(
            "channels_enable_only",
            fn="_enable_only",
            block="enable_only",
            level="INFO",
            kept=len(ids),
            disabled=disabled,
        )
        # END_BLOCK: enable_only
        ui.notify(f"Оставлено каналов: {len(ids)}, выключено остальных: {disabled}")
        self.render_channels()

    def suggest_vacancies(self) -> None:
        """PURPOSE: show channels that look like vacancy channels and let the user switch chosen ones to the
        mode "vacancies".
        INVARIANTS: nothing changes until the button in the dialog is pressed; no found channels - a notice.
        """
        # START_BLOCK: suggest_vacancies
        found = self.services.channels.suggest_vacancy_channels()
        log_event(
            "vacancy_modes_suggested",
            fn="suggest_vacancies",
            block="suggest_vacancies",
            level="INFO",
            found=len(found),
        )
        # END_BLOCK: suggest_vacancies
        if not found:
            ui.notify("Похожих на вакансионные каналов не нашлось")
            return
        boxes: dict[int, ui.checkbox] = {}
        with ui.dialog() as dialog, ui.element("div").classes("na-card"):
            ui.label("Похоже на каналы с вакансиями").classes("na-title")
            ui.label("Отметьте те, что действительно публикуют вакансии.").classes("na-muted na-small")
            for channel in found:
                name = f"@{channel.username}" if channel.username else "закрытый"
                boxes[channel.id] = ui.checkbox(f"{channel.title} · {name}", value=True)
            with ui.row().classes("items-center gap-3 q-mt-md"):
                ui.button(
                    "Перевести в режим «вакансии»", on_click=lambda: self._set_vacancy_mode(dialog, boxes)
                ).props("unelevated color=primary").classes("na-primary")
                ui.button("Отмена", on_click=dialog.close).props("outline color=primary").classes(
                    "na-primary"
                )
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _set_vacancy_mode(self, dialog: ui.dialog, boxes: dict[int, ui.checkbox]) -> None:
        dialog.close()
        ids = [cid for cid, box in boxes.items() if box.value]
        if not ids:
            ui.notify("Ничего не отмечено", type="warning")
            return
        # START_BLOCK: set_vacancy_mode
        count = self.services.channels.set_mode_by_ids(ids, ChannelMode.VACANCIES)
        log_event(
            "vacancy_modes_set", fn="_set_vacancy_mode", block="set_vacancy_mode", level="INFO", count=count
        )
        # END_BLOCK: set_vacancy_mode
        ui.notify(f"Режим «вакансии» — каналов: {count}. Действует на новые посты.")
        self.render_channels()

    # --- run a stage again ---

    def _reset_card(self) -> None:
        with ui.element("div").classes("na-card w-full"):
            ui.label("Обработка заново").classes("na-title")
            ui.label(
                "Нужна после смены промпта или критериев и после сбоя: статус выбранной стадии сбрасывается, "
                "и при следующем нажатии «Обработать» она выполнится заново. "
                "Уже готовые страницы не удаляются."
            ).classes("na-muted na-small q-mt-xs")
            days = {ALL_DAYS: "все дни"} | {
                d.isoformat(): d.strftime("%d.%m.%Y") for d in self.services.feed.dates()
            }
            with ui.row().classes("items-center gap-3 q-mt-md"):
                self.stage_select = (
                    ui.select(self.services.runs.stage_titles(), label="Стадия")
                    .props("outlined dense")
                    .classes("w-64")
                )
                self.day_select = (
                    ui.select(days, value=next(iter(days)), label="День")
                    .props("outlined dense")
                    .classes("w-48")
                )
                ui.button("Выполнить заново", on_click=self.confirm_reset_stage).props(
                    "outline color=primary"
                ).classes("na-primary")

    def confirm_reset_stage(self) -> None:
        """PURPOSE: validate the choice and ask for confirmation before resetting a stage.
        INVARIANTS: refused while a run is active and when no stage is chosen.
        """
        if self.services.runs.is_running():
            ui.notify("Сейчас идёт обработка — повторить стадию можно после неё", type="warning")
            return
        stage = self.stage_select.value
        if not stage:
            ui.notify("Сначала выберите стадию", type="warning")
            return
        title = self.services.runs.stage_titles().get(stage, stage)
        with ui.dialog() as dialog, ui.element("div").classes("na-card"):
            ui.label(f"Выполнить заново: {title}?").classes("na-title")
            if self.day_select.value == ALL_DAYS:
                count = len(self.day_select.options) - 1
                ui.label(
                    f"Стадия будет выполнена заново для ВСЕХ дней ({count} дней) — "
                    "это может занять много времени при следующей обработке."
                ).classes("na-muted na-small")
            else:
                ui.label(f"День: {self.day_select.options[self.day_select.value]}.").classes(
                    "na-muted na-small"
                )
            with ui.row().classes("items-center gap-3 q-mt-md"):
                ui.button("Выполнить заново", on_click=lambda: self._reset_stage(dialog, stage)).props(
                    "unelevated color=primary"
                ).classes("na-primary")
                ui.button("Отмена", on_click=dialog.close).props("outline color=primary").classes(
                    "na-primary"
                )
        dialog.on("hide", dialog.delete)
        dialog.open()

    def _reset_stage(self, dialog: ui.dialog, stage: str) -> None:
        dialog.close()
        chosen = self.day_select.value
        day = None if chosen == ALL_DAYS else date.fromisoformat(chosen)
        try:
            removed = self.services.runs.reset_stage(stage, day)
        except RuntimeError as exc:
            ui.notify(str(exc), type="warning")
            return
        ui.notify(f"Сброшено статусов: {removed}. Нажмите «Обработать», чтобы выполнить стадию заново.")
        if self.on_stage_reset is not None:
            self.on_stage_reset()

    async def sync_channels(self) -> None:
        """PURPOSE: add the Telegram subscriptions to the DB; posts are not read.
        INVARIANTS: refused while a run is active; on success logs `channels_synced` (counts only) and
            shows the new channels first; any exception is shown as a negative notification
            with the exception type name, and is written as ERROR event `channels_sync_failed` with
            exc_text=False (Telethon text may hold the proxy address or channel names; only exc_type goes
            to events.jsonl); the button shows loading during the call.
        """
        if self.services.runs.is_running():
            ui.notify("Сейчас идёт обработка — обновите список после неё", type="warning")
            return
        self.sync_button.props("loading")
        # START_BLOCK: sync_telegram
        try:
            result = await self.services.channels.sync_from_telegram()
        except Exception as exc:
            log_event(
                "channels_sync_failed",
                fn="sync_channels",
                block="sync_telegram",
                level="ERROR",
                exc=exc,
                exc_text=False,
            )
            ui.notify(
                f"Не удалось связаться с Telegram ({type(exc).__name__}). Проверьте, что VPN включён.",
                type="negative",
            )
        else:
            log_event(
                "channels_synced",
                fn="sync_channels",
                block="sync_telegram",
                level="INFO",
                total=result.total,
                new=result.new,
            )
            if result.new:
                ui.notify(f"Каналов в подписках: {result.total}, новых: {result.new}")
            else:
                ui.notify(f"Каналов в подписках: {result.total}, новых нет")
            self.render_channels(new_ids=result.new_ids)
        finally:
            self.sync_button.props(remove="loading")
        # END_BLOCK: sync_telegram
