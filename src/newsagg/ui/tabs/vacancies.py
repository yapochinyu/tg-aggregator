"""MODULE_CONTRACT: ui/tabs/vacancies.py
PURPOSE: Vacancies tab - vacancy rows with links to the vacancy page or to the Telegram post (DESIGN §9.8).
LINKS: services.vacancies (VacancyService, VacancyView), ui.components.vacancy_row, DESIGN §9.8
KEYWORDS: vacancies, internships, data science filter, level filter, period, sections, deduplicated rows
INVARIANTS: one row per vacancy (repeats across posts merged upstream); sections: "ds" - rows with is_ds and
    target "vacancy" (vacancies, internship vacancies included) and at least one checked level among intern /
    junior / middle; rows without a level pass only while the no-level box is on; "internships" - internship
    items and info posts (about internships), any area; "all" - vacancies only (target "vacancy").
"""

from __future__ import annotations

from nicegui import ui

from newsagg.services.marks import MarkService
from newsagg.services.vacancies import TARGET_LEVELS, VacancyService, VacancyView
from newsagg.ui.components import LEVEL_PALETTE, LEVEL_TITLES, empty_state, vacancy_row

SECTIONS: dict[str, str] = {"ds": "Data Science", "internships": "Стажировки", "all": "Все"}
PERIODS: dict[int, str] = {3: "3 дня", 7: "Неделя", 30: "Месяц", 0: "Всё время"}
MAX_ROWS = 300


class VacanciesTab:
    """PURPOSE: the Vacancies tab - section toggle, period toggle (3 days .. all time), level checkboxes."""

    def __init__(self, vacancies: VacancyService, marks: MarkService) -> None:
        self.vacancies = vacancies
        self.marks = marks
        with ui.row().classes("w-full items-center gap-3"):
            self.section = ui.toggle(SECTIONS, value="ds", on_change=lambda _: self.render()).props(
                "unelevated no-caps"
            )
            self.period = ui.toggle(PERIODS, value=7, on_change=lambda _: self.render()).props(
                "unelevated no-caps"
            )
            ui.space()
            ui.button(icon="refresh", on_click=self.render).props("flat round dense").classes(
                "na-act"
            ).tooltip("Обновить")
        with ui.row().classes("items-center gap-4") as self.level_row:
            ui.label("Уровень:").classes("na-muted na-small")
            self.levels = {
                level.value: ui.checkbox(
                    LEVEL_TITLES[level.value], value=True, on_change=lambda _: self.render()
                ).props(f"color={LEVEL_PALETTE[level.value]}")
                for level in TARGET_LEVELS
            }
            self.unknown_level = ui.checkbox(
                "не указан", value=True, on_change=lambda _: self.render()
            ).props("color=dark")
        self.count_label = ui.label("").classes("na-count")
        self.container = ui.column().classes("w-full gap-0")
        self.render()

    def select(self, items: list[VacancyView]) -> list[VacancyView]:
        """PURPOSE: keep the items of the chosen section; "ds" also applies the level checkboxes.
        INVARIANTS: "internships" keeps about_internship items; "ds" keeps is_ds vacancies (target "vacancy")
            that match the checked levels (no-level ones only while the unknown-level box is on); any other
            section keeps target "vacancy" items.
        """
        section = self.section.value
        if section == "internships":
            return [item for item in items if item.about_internship]
        if section == "ds":
            chosen = {level for level, box in self.levels.items() if box.value}
            unknown = bool(self.unknown_level.value)
            return [
                item
                for item in items
                if item.is_ds
                and item.target == "vacancy"
                and item.matches_levels(chosen, include_unknown=unknown)
            ]
        return [item for item in items if item.target == "vacancy"]

    def render(self) -> None:
        """PURPOSE: reload the items for the chosen period and redraw the list.
        INVARIANTS: period 0 means all time; the level row shows only for section "ds"; at most
            MAX_ROWS rows are drawn, and the count line says so when there are more.
        """
        self.level_row.visible = self.section.value == "ds"
        items = self.select(self.vacancies.items(days=int(self.period.value) or None))
        self.count_label.text = f"Вакансий: {len(items)}" + (
            f" (показаны первые {MAX_ROWS})" if len(items) > MAX_ROWS else ""
        )
        self.container.clear()
        with self.container:
            if not items:
                empty_state(
                    "Здесь пока пусто. Вакансии разбираются при обработке: нажмите «Обработать» "
                    "или выберите период побольше."
                )
                return
            with ui.column().classes("na-list w-full gap-0"):
                for item in items[:MAX_ROWS]:
                    vacancy_row(item, self.marks)
