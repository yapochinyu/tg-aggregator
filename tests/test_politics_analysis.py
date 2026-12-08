"""Проверка ответа модели по политическому анализу: цитаты, дубли, стиль, лимит."""

import pytest

from newsagg.config import PoliticsConfig, load_settings
from newsagg.llm.schemas import PoliticsTechniqueOut, politics_analysis_schema
from newsagg.processors.politics.analysis import clean_techniques, quote_in_text
from newsagg.processors.politics.techniques import CATALOG, enabled_specs, is_style, render_catalog

TEXT = "Эксперты отмечают рост цен на 40%. Как сообщают источники, знакомые с ситуацией, удар будет сильным!"


def tech(id_: str, quote: str) -> PoliticsTechniqueOut:
    return PoliticsTechniqueOut(id=id_, quote=quote, comment="Пояснение для теста")


def test_quote_must_occur_in_text() -> None:
    assert quote_in_text("Эксперты отмечают", TEXT)
    assert quote_in_text("эксперты   ОТМЕЧАЮТ", TEXT)  # регистр и пробелы не важны
    assert quote_in_text("«Эксперты отмечают»", TEXT)  # кавычки не важны
    assert not quote_in_text("Аналитики утверждают", TEXT)
    assert not quote_in_text("рост", TEXT)  # слишком короткая «цитата»
    assert not quote_in_text("", TEXT)


def test_quote_with_ellipsis_checks_each_piece() -> None:
    assert quote_in_text("Эксперты отмечают рост... удар будет сильным", TEXT)
    assert quote_in_text("Эксперты отмечают…", TEXT)
    assert not quote_in_text("Эксперты отмечают... удар будет слабым", TEXT)


def test_clean_drops_unverified_and_merges_duplicates() -> None:
    cfg = PoliticsConfig(max_techniques=4)
    raw = [
        tech("nameless_expertise", "Эксперты отмечают"),
        tech("unsourced_number", "на 40%"),
        tech("unsourced_number", "рост цен на 40%"),  # дубль id — остаётся более длинная цитата
        tech("anonymous_source", "Как сообщают инсайдеры"),  # цитаты нет в тексте
    ]
    substantive, style, dropped_quotes, dropped_duplicates = clean_techniques(raw, TEXT, cfg)
    assert [t.id for t in substantive] == ["nameless_expertise", "unsourced_number"]
    assert substantive[1].quote == "рост цен на 40%"
    assert style == []
    assert (dropped_quotes, dropped_duplicates) == (1, 1)


def test_style_techniques_are_separated_and_limit_applies() -> None:
    cfg = PoliticsConfig(style_techniques=["evaluative_label"], max_techniques=1)
    raw = [
        tech("evaluative_label", "удар будет сильным"),
        tech("nameless_expertise", "Эксперты отмечают"),
        tech("unsourced_number", "на 40%"),
    ]
    substantive, style, _, _ = clean_techniques(raw, TEXT, cfg)
    assert [t.id for t in style] == ["evaluative_label"]
    assert [t.id for t in substantive] == ["nameless_expertise"]  # лимит 1, порядок ответа модели


def test_opinion_marked_as_opinion_is_not_a_technique() -> None:
    text = "Думаю, по большинству стран будет то же самое. Это точно приведёт к катастрофе для всех."
    raw = [
        tech("forecast_as_fact", "Думаю, по большинству стран будет то же самое"),  # автор оговорился
        tech("forecast_as_fact", "Это точно приведёт к катастрофе для всех"),  # без оговорки — остаётся
        tech("unsourced_number", "Думаю, по большинству"),  # правило только для мнений и прогнозов
    ]
    substantive, _, dropped_quotes, _ = clean_techniques(raw, text, PoliticsConfig())
    assert [(t.id, t.quote) for t in substantive] == [
        ("forecast_as_fact", "Это точно приведёт к катастрофе для всех"),
        ("unsourced_number", "Думаю, по большинству"),
    ]
    assert dropped_quotes == 0


def test_comment_and_quote_are_required() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PoliticsTechniqueOut(id="hyperbole", quote="беспрецедентный", comment="")
    with pytest.raises(ValidationError):
        PoliticsTechniqueOut(id="hyperbole", quote="", comment="Превосходная степень без сравнения")


def test_config_controls_catalog_and_schema() -> None:
    cfg = load_settings().politics
    ids = [t.id for t in enabled_specs(cfg)]
    assert "emotional_wording" not in ids  # отключён в config/politics.yaml
    assert "anonymous_source" in ids
    assert is_style("evaluative_label", cfg)
    assert not is_style("anonymous_source", cfg)
    assert "emotional_wording" not in render_catalog(enabled_specs(cfg))

    schema = politics_analysis_schema(ids)
    assert schema["properties"]["techniques"]["items"]["properties"]["id"]["enum"] == ids
    assert schema["properties"]["sources"]["properties"]["chain_length"]["enum"] == [0, 1, 2, 3]
    assert "severity" not in schema["properties"]["techniques"]["items"]["properties"]


def test_unknown_technique_in_config_is_an_error() -> None:
    with pytest.raises(ValueError, match="nope"):
        enabled_specs(PoliticsConfig(disabled_techniques=["nope"]))
    assert len({t.id for t in CATALOG}) == len(CATALOG)
