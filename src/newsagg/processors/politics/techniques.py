"""MODULE_CONTRACT: processors/politics/techniques.py
PURPOSE: catalog of persuasion techniques for the political analysis (DESIGN §9.7). Each technique
    has an id (the
    model returns it), a description for the prompt, and a kind:
    - `substantive` - a substantive technique (anonymous source, a number without a source, ...);
    - `style` - style: shown separately, not among the techniques. On live data evaluative labels
      and emotional
      wording gave 37% of all hits, and many of them were false: the model took the author's conversational
      style for manipulation.
    Which techniques are enabled and which count as style is set in config/politics.yaml.
LINKS: DESIGN §9.7, config.PoliticsConfig, processors.politics.analysis
KEYWORDS: techniques, catalog, substantive, style, disabled_techniques, style_techniques
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from newsagg.config import PoliticsConfig


@dataclass(frozen=True)
class TechniqueSpec:
    """PURPOSE: one technique of the catalog: its id, the description for the prompt, and its kind
    ('substantive' or 'style').
    """

    id: str
    description: str
    kind: Literal["substantive", "style"] = "substantive"


CATALOG: tuple[TechniqueSpec, ...] = (
    TechniqueSpec(
        "anonymous_source", "источник не назван или назван неопределённо («источники», «инсайдеры»)"
    ),
    TechniqueSpec("nameless_expertise", "«эксперты считают», «аналитики указывают» без имён"),
    TechniqueSpec("retelling_chain", "пересказ через несколько звеньев («СМИ со ссылкой на СМИ»)"),
    TechniqueSpec("headline_mismatch", "заголовок или первая фраза сильнее, чем подтверждает текст"),
    TechniqueSpec("opinion_as_fact", "оценка или догадка подана как установленный факт"),
    TechniqueSpec("motive_attribution", "приписывание мотивов и чувств («вынуждены признать», «в панике»)"),
    TechniqueSpec("unsourced_number", "число без указания, откуда оно"),
    TechniqueSpec("number_without_base", "проценты без периода, базы или географии"),
    TechniqueSpec("false_causality", "«после» выдано за «вследствие»"),
    TechniqueSpec(
        "evaluative_label",
        "оценочный ярлык вместо нейтрального названия (назови нейтральную замену в comment)",
        kind="style",
    ),
    TechniqueSpec("hyperbole", "превосходные степени без сравнения («беспрецедентный», «рекордный»)"),
    TechniqueSpec("insinuating_question", "вопрос-намёк без данных"),
    TechniqueSpec("forecast_as_fact", "прогноз без оговорок («приведёт к», «обернётся»)"),
    TechniqueSpec(
        "subject_substitution", "подмена или сокрытие субъекта действия («Россия» вместо ведомства)"
    ),
    TechniqueSpec("whataboutism", "уход в «а у них» вместо ответа по существу"),
    TechniqueSpec("out_of_context_quote", "подозрение на вырванную цитату (только как подозрение)"),
    TechniqueSpec(
        "emotional_wording",
        "эмоциональная лексика в авторском тексте, не в прямой речи",
        kind="style",
    ),
)

_BY_ID = {t.id: t for t in CATALOG}


def enabled_specs(cfg: PoliticsConfig) -> list[TechniqueSpec]:
    """PURPOSE: the techniques to check - the catalog without those disabled in the config.
    Raises:
        ValueError: when the config names an unknown technique id in disabled_techniques or style_techniques.
    """
    unknown = (set(cfg.disabled_techniques) | set(cfg.style_techniques)) - set(_BY_ID)
    if unknown:
        raise ValueError(f"В config/politics.yaml неизвестные приёмы: {sorted(unknown)}")
    return [t for t in CATALOG if t.id not in cfg.disabled_techniques]


def is_style(technique_id: str, cfg: PoliticsConfig) -> bool:
    """PURPOSE: True when the technique counts as style. A technique listed in style_techniques is
    style; otherwise the catalog kind decides, unless the technique is listed in
    substantive_techniques (the config overrides the catalog).
    """
    if technique_id in cfg.style_techniques:
        return True
    spec = _BY_ID.get(technique_id)
    return bool(spec and spec.kind == "style" and technique_id not in cfg.substantive_techniques)


def render_catalog(specs: list[TechniqueSpec]) -> str:
    """PURPOSE: catalog text for the prompt: one line `- id — description` per technique."""
    return "\n".join(f"- {t.id} — {t.description}" for t in specs)
