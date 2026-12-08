"""Правила обработчиков, поправляющие ответы модели (найдены на прогоне демо-данных)."""

from datetime import date
from types import SimpleNamespace
from typing import Any

from newsagg.config import PagesConfig
from newsagg.llm.schemas import PostLabelOut, RoutesOut
from newsagg.processors.labeling import _to_label
from newsagg.processors.matching import _humanize_labels, group_posts
from newsagg.storage.enums import PostForm, PostKind


def _out(form: str, kind: str = "content", vacancy: bool = False) -> PostLabelOut:
    return PostLabelOut(
        gist="g",
        kind=kind,  # type: ignore[arg-type]
        form=form,  # type: ignore[arg-type]
        routes=RoutesOut(politics=False, data_science=False, vacancy=vacancy),
        tags=["Экономика"],
        material_type="новость",
    )


def test_short_and_long_are_decided_by_length() -> None:
    cfg = PagesConfig(long_post_chars=100)
    assert _to_label(1, "x" * 50, _out("long"), cfg, "m", "1").form == PostForm.SHORT
    assert _to_label(1, "x" * 150, _out("short"), cfg, "m", "1").form == PostForm.LONG
    assert _to_label(1, "x" * 50, _out("article_link"), cfg, "m", "1").form == PostForm.ARTICLE_LINK


def test_vacancy_is_never_noise() -> None:
    label = _to_label(1, "Вакансия", _out("vacancy", kind="noise"), PagesConfig(), "m", "1")
    assert label.kind == PostKind.CONTENT


def test_humanize_candidate_labels() -> None:
    page = SimpleNamespace(title="ЕС обсуждает пакет", local_date=date(2026, 9, 14))
    labels: dict[str, Any] = {"C1": SimpleNamespace(page=page)}
    text = _humanize_labels("Итог переговоров, начатых в странице C1; см. [C1], а C7 неизвестна", labels)
    title = "«ЕС обсуждает пакет»"
    assert text == f"Итог переговоров, начатых в странице {title}; см. {title}, а C7 неизвестна"


def test_group_posts_links_similar_posts_transitively() -> None:
    a = [1.0, 0.0, 0.0]
    a2 = [0.8, 0.6, 0.0]  # похож на a (косинус 0.8)
    a3 = [0.2, 1.0, 0.0]  # похож на a2 (0.75), но не на a (0.2) — попадает в группу через цепочку
    b = [0.0, 0.0, 1.0]  # непохож ни на кого
    groups = group_posts([a, b, a2, None, a3], threshold=0.7)
    assert groups == [[0, 2, 4], [1], [3]]


def test_group_posts_edge_cases() -> None:
    assert group_posts([], 0.5) == []
    assert group_posts([None], 0.5) == [[0]]
    assert group_posts([[0.0, 0.0], [1.0, 0.0]], 0.5) == [[0], [1]]  # нулевой вектор не ломает расчёт
