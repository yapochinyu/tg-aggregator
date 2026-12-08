"""Общие фикстуры: настройки с временной БД, мигрированная БД, фальшивая LLM."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from newsagg.config import ResolvedStageConfig, Settings, load_settings
from newsagg.llm.schemas import (
    EventPostOut,
    InterestOut,
    MatchDecisionOut,
    PageOut,
    PostLabelOut,
    RoutesOut,
    VacancyItemOut,
    VacancyPostOut,
)
from newsagg.storage.db import Database


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = load_settings()
    app = base.app.model_copy(update={"database_path": tmp_path / "test.db", "logs_dir": tmp_path / "logs"})
    return base.model_copy(update={"app": app})


@pytest.fixture
def db(settings: Settings) -> Iterator[Database]:
    database = Database(settings.db_path)
    database.migrate()
    yield database
    database.dispose()


class FakeLLM:
    """Детерминированная замена LLMClient для тестов пайплайна без llama.cpp.

    - embed: мешок слов, захешированный в `dim` измерений (похожие тексты — близкие векторы);
    - structured: простые правила по типу схемы.
    """

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim
        self.calls: list[str] = []

    def stage_config(self, stage: str) -> ResolvedStageConfig:
        return ResolvedStageConfig(
            model="fake", reasoning_effort=None, temperature=0, max_tokens=1, concurrency=1
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec = [0.0] * self.dim
            for word in re.findall(r"\w+", text.lower()):
                vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors

    async def structured(self, stage: str, *, system: str, user: str, schema: type, **_: Any) -> Any:
        self.calls.append(stage)
        if schema is PostLabelOut:
            text = user.split("\n\n", 1)[-1]
            return PostLabelOut(
                gist=text[:200],
                kind="content",
                form="short",
                routes=RoutesOut(politics=False, data_science=False, vacancy=False),
                tags=["Экономика/Ставка"],
                material_type="новость",
            )
        if schema is MatchDecisionOut:
            today = re.search(r"\[(C\d+)\] сегодня", user)
            return MatchDecisionOut(
                reasoning="тест", merge_into=today.group(1) if today else "none", links=[]
            )
        if schema is PageOut:
            return PageOut(
                title="Заголовок",
                gist="Суть",
                analysis="Факт [P1]. Выдумка [P9].",
                interest_kind="событие",
                interest_reason="тест",
                interest_score=8,
            )
        if schema is InterestOut:
            return InterestOut(interest_kind="материал", interest_reason="переоценка", interest_score=3)
        if schema is VacancyPostOut:
            return _fake_vacancy_post(user.split("\n\n", 1)[-1])
        if schema is EventPostOut:
            return EventPostOut(reasoning="тест", events=[])
        raise AssertionError(f"FakeLLM: неожиданная схема {schema}")


_LINK_LABEL_RE = re.compile(r"\s*\[(L\d+)\]")


def _fake_vacancy_item(line: str, link: str, *, internship: bool) -> VacancyItemOut:
    """Строка вида «Должность в Компания …» → вакансия."""
    line = _LINK_LABEL_RE.sub("", line).removeprefix("- ").removeprefix("Ищем: ")
    title, _, rest = line.partition(" в ")
    company = re.match(r"[\w-]+", rest)
    lowered = line.lower()
    return VacancyItemOut(
        title=title,
        company=company.group(0) if company else "",
        internship=internship,
        is_data_science="data scientist" in lowered or "ml" in lowered or "аналитик данных" in lowered,
        levels=["junior"] if "junior" in lowered else [],
        link=link,
    )


def _fake_vacancy_post(body: str) -> VacancyPostOut:
    """Правила FakeLLM для стадии вакансий: вид поста — по словам, вакансии — по строкам."""
    lines = body.splitlines()
    title = _LINK_LABEL_RE.sub("", lines[0])
    lowered = body.lower()
    if "курс" in lowered:
        return VacancyPostOut(title=title, kind="other", vacancies=[])
    if "советы" in lowered:
        return VacancyPostOut(title=title, kind="internship_info", vacancies=[])
    if lowered.startswith("подборка"):
        items = []
        for line in lines:
            if line.startswith("- "):
                label = _LINK_LABEL_RE.search(line)
                items.append(_fake_vacancy_item(line, label.group(1) if label else "none", internship=False))
        return VacancyPostOut(title=title, kind="digest", vacancies=items)
    internship = "стажиров" in lowered
    first_label = _LINK_LABEL_RE.search(body)
    item = _fake_vacancy_item(
        lines[0], first_label.group(1) if first_label else "none", internship=internship
    )
    return VacancyPostOut(title=title, kind="internship" if internship else "vacancy", vacancies=[item])


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()
