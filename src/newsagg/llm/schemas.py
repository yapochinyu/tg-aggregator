"""MODULE_CONTRACT: llm/schemas.py
PURPOSE: pydantic response models of LLM calls, per stage (labeling, matching, pages, politics, tags,
    vacancies), plus schema helpers that restrict ids and labels for a single call (DESIGN §8.3, §9).
INVARIANTS: a model class docstring is copied by pydantic into the JSON Schema `description`, and that
    schema is sent to the LLM, so it is program text: existing class docstrings are not translated,
    edited or removed, and no new ones are added; the contract of a schema class is a `#` comment above
    the class; the snapshot guard is tests/acceptance/test_contracts.py::test_llm_schemas_match_snapshot;
    the description of every Field(description=...) is part of the model's instruction, is written in
    Russian on purpose and must not be edited as contract text;
    where a schema has a free-text reasoning or gist field (PostLabelOut.gist, MatchDecisionOut.reasoning),
    it is declared first (DESIGN §8.3); other schemas start with a plain field; the model never outputs
    a DB id or a URL - only short input labels (C2, P1, S1, L3); the code resolves them (citations via
    llm.citations.to_canonical, vacancy links via processors.vacancy_links).
LINKS: DESIGN §8.3, §9.1, §9.2, §9.3, §9.4, §9.5, §9.7, §9.8, llm.schema.strict_json_schema,
    llm.citations, processors.vacancy_links
KEYWORDS: pydantic schemas, Field description, response schema, labels, enum restriction, json_schema,
    prompt leakage
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from newsagg.llm.schema import strict_json_schema

MaterialTypeLiteral = Literal[
    "новость", "разбор", "исследование", "обзор", "мнение", "туториал", "вакансия", "анонс"
]
LinkRelationLiteral = Literal["продолжение-события", "тот-же-предмет", "по-теме", "противоречит"]


# --- Post labeling (DESIGN §9.1) ---


# Contract: labeling stage - routes of one post (nested in PostLabelOut).
class RoutesOut(BaseModel):
    politics: bool = Field(
        description="Политика, международные отношения, война, санкции, заявления государств и политиков"
    )
    data_science: bool = Field(
        description="Исследования, модели, инструменты, туториалы по ML, DS, AI, анализу данных"
    )
    vacancy: bool = Field(description="Объявление о найме: есть должность и условия или контакт")


# Contract: labeling stage - one post's label (DESIGN §9.1).
class PostLabelOut(BaseModel):
    gist: str = Field(description="Суть поста одним предложением, не длиннее 15 слов")
    kind: Literal["content", "noise"] = Field(
        description="content — содержательный пост; noise — быт, личное, реклама, самопиар"
    )
    form: Literal["short", "long", "article_link", "vacancy"] = Field(
        description="short — обычный пост; long — лонгрид; article_link — подводка к внешнему материалу; "
        "vacancy — объявление о найме"
    )
    routes: RoutesOut
    tags: list[str] = Field(
        max_length=3, description="1–3 тега «область/подтема» строчными буквами через дефис; для noise пусто"
    )
    material_type: MaterialTypeLiteral = Field(description="Тип материала")


# --- Matching and links (DESIGN §9.4) ---


# Contract: matching stage - one link from today's post to a candidate page (DESIGN §9.4).
class MatchLinkOut(BaseModel):
    page: str = Field(description="Метка страницы-кандидата, например C2")
    relation: LinkRelationLiteral = Field(description="Тип связи")
    why: str = Field(description="Одно предложение: в чём связь")


# Contract: matching stage - merge decision and links for one post (DESIGN §9.4).
class MatchDecisionOut(BaseModel):
    reasoning: str = Field(description="Кратко: о чём пост и как он соотносится с кандидатами")
    merge_into: str = Field(description='Метка сегодняшней страницы о том же событии или "none"')
    links: list[MatchLinkOut] = Field(description="Связи с другими кандидатами; может быть пустым")


def match_decision_schema(candidate_labels: list[str], today_labels: list[str]) -> dict[str, Any]:
    """PURPOSE: MatchDecisionOut schema with the allowed labels enumerated for one post.
    INVARIANTS: `merge_into` is limited to `today_labels` plus "none", `links[].page` to `candidate_labels`;
        so pages of past days cannot be picked for merging - the model cannot choose them at all.
    """
    schema = strict_json_schema(MatchDecisionOut)
    schema["properties"]["merge_into"]["enum"] = [*today_labels, "none"]
    schema["properties"]["links"]["items"]["properties"]["page"]["enum"] = candidate_labels
    return schema


# --- Page generation (DESIGN §9.3, §9.5) ---


# Contract: pages stage - full text of a new page with its interest score (DESIGN §9.3, §9.5).
class PageOut(BaseModel):
    title: str = Field(description="Короткий заголовок сюжета")
    gist: str = Field(description="Суть понятным языком, без жаргона")
    analysis: str = Field(
        description="Анализ по инструкции со ссылками [P1] на посты и [S1] на связанные страницы"
    )
    interest_kind: Literal["событие", "материал"] = Field(
        description="событие — новость о случившемся; материал — статья, лонгрид, авторский пост"
    )
    interest_reason: str = Field(description="Одно предложение: чем это интересно по критериям пользователя")
    interest_score: Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10] = Field(
        description="Оценка по шкале из критериев: событие — по важности, материал — по необычности взгляда"
    )


# Contract: re-scoring of an existing page's interest without rewriting it.
class InterestOut(BaseModel):
    """Переоценка интереса готовой страницы без её переписывания (`processors.interest`)."""

    interest_kind: Literal["событие", "материал"] = Field(
        description="событие — новость о случившемся; материал — статья, лонгрид, авторский пост"
    )
    interest_reason: str = Field(description="Одно предложение: чем это интересно по критериям пользователя")
    interest_score: Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10] = Field(
        description="Оценка по шкале из критериев: событие — по важности, материал — по необычности взгляда"
    )


# --- Political analysis of framing (DESIGN §9.7) ---


# Contract: politics stage - one checkable claim of a post (DESIGN §9.7).
class PoliticsClaimOut(BaseModel):
    text: str = Field(description="Проверяемое утверждение: кто, что, когда, где")
    type: Literal["fact", "opinion", "forecast"]
    checkable: bool = Field(description="Можно ли проверить по открытым источникам")


# Contract: politics stage - attribution of a post's claims (DESIGN §9.7).
class PoliticsSourcesOut(BaseModel):
    primary: str = Field(description="Первоисточник или «не указан»")
    attribution: Literal["named", "anonymous", "none"] = Field(
        description="named — источник назван (издание, человек, организация), даже без ссылки"
    )
    chain_length: Literal[0, 1, 2, 3] = Field(
        description="Звеньев пересказа до первоисточника; 0 — автор сам первоисточник"
    )


# Contract: politics stage - one framing technique with a verbatim quote (DESIGN §9.7).
class PoliticsTechniqueOut(BaseModel):
    id: str = Field(description="Идентификатор приёма из каталога")
    quote: str = Field(min_length=6, description="ДОСЛОВНЫЙ фрагмент поста без сокращений и многоточий")
    # RATIONALE: min_length - in the v2 measurement about half of the techniques came back with an empty
    # comment; LLMClient retries the request when the answer fails validation
    comment: str = Field(min_length=10, description="Одно предложение: почему это приём")


# Contract: politics stage - full analysis of one post's framing (DESIGN §9.7).
class PoliticsAnalysisOut(BaseModel):
    claims: list[PoliticsClaimOut] = Field(max_length=3)
    sources: PoliticsSourcesOut
    techniques: list[PoliticsTechniqueOut] = Field(description="Пустой список, если приёмов нет")
    missing: list[str] = Field(max_length=4, description="Чего не хватает; может быть пустым")
    summary: str = Field(description="2–3 фразы без вердикта «правда/ложь»")


def politics_analysis_schema(technique_ids: list[str]) -> dict[str, Any]:
    """PURPOSE: PoliticsAnalysisOut schema with `techniques[].id` limited to the given technique ids.
    INVARIANTS: only the `id` enum is changed; every other field keeps the generated schema.
    """
    schema = strict_json_schema(PoliticsAnalysisOut)
    schema["properties"]["techniques"]["items"]["properties"]["id"]["enum"] = technique_ids
    return schema


# --- Tag normalization (DESIGN §9.2) and vacancies (DESIGN §9.8) ---


# Contract: normalizer decision for one new area name (DESIGN §9.2).
class TagDecisionOut(BaseModel):
    """Решение нормализатора по одному новому имени области (DESIGN §9.2)."""

    name: str = Field(description="Новое имя области из входа")
    reason: str = Field(description="Кратко: к чему относится это имя и есть ли подходящая область")
    action: Literal["map", "new", "too_narrow"] = Field(
        description="map — синоним существующей области; new — действительно новая широкая область; "
        "too_narrow — частная тема, станет подтемой существующей области"
    )
    target: str = Field(description="map и too_narrow — имя существующей области; new — имя новой области")
    description: str = Field(description="Для new — короткое описание области, иначе пустая строка")


# Contract: tags stage - normalizer decisions for new area names (DESIGN §9.2).
class TagNormalizationOut(BaseModel):
    decisions: list[TagDecisionOut]


def tag_normalization_schema(new_names: list[str]) -> dict[str, Any]:
    """PURPOSE: TagNormalizationOut schema with `decisions[].name` limited to the given new area names."""
    schema = strict_json_schema(TagNormalizationOut)
    schema["properties"]["decisions"]["items"]["properties"]["name"]["enum"] = new_names
    return schema


# Contract: one vacancy from a post.
class VacancyItemOut(BaseModel):
    """Одна вакансия из поста."""

    title: str = Field(description="Должность, как в тексте, без названия компании")
    company: str = Field(description="Компания-работодатель или пустая строка")
    internship: bool = Field(description="true — это стажировка или программа для студентов")
    is_data_science: bool = Field(description="Относится ли к data science, ML, анализу данных")
    levels: list[Literal["intern", "junior", "middle", "senior", "lead"]] = Field(
        max_length=5, description="Уровни, на которые ищут; пустой список, если понять нельзя"
    )
    link: str = Field(description='Метка ссылки на страницу этой вакансии, например L3, или "none"')


# Contract: parsed post for the Vacancies tab (DESIGN §9.8).
class VacancyPostOut(BaseModel):
    """Разбор поста для вкладки «Вакансии» (DESIGN §9.8)."""

    title: str = Field(description="О чём пост, до 12 слов")
    kind: Literal["vacancy", "internship", "internship_info", "digest", "other"] = Field(
        description="vacancy — одна вакансия; internship — набор на стажировку; internship_info — "
        "полезное о стажировках; digest — подборка вакансий; other — не о найме"
    )
    vacancies: list[VacancyItemOut] = Field(
        max_length=40, description="Все вакансии поста по порядку; пусто для internship_info и other"
    )


def vacancy_post_schema(link_labels: list[str]) -> dict[str, Any]:
    """PURPOSE: VacancyPostOut schema with `vacancies[].link` limited to this post's labels plus "none"."""
    schema = strict_json_schema(VacancyPostOut)
    schema["properties"]["vacancies"]["items"]["properties"]["link"]["enum"] = [*link_labels, "none"]
    return schema


# Contract: one concrete opportunity to attend or participate (DESIGN §9.12).
class EventItemOut(BaseModel):
    title: str = Field(description="Название конкретного события, как в посте")
    kind: Literal["hackathon", "event", "competition"] = Field(
        description="hackathon — хакатон; competition — конкурс или соревнование; event — иное мероприятие"
    )
    starts_on: str = Field(description="Дата начала ГГГГ-ММ-ДД или пустая строка")
    registration_until: str = Field(description="Крайний день записи ГГГГ-ММ-ДД или пустая строка")
    link: str = Field(description='Метка ссылки на регистрацию или страницу события, либо "none"')


# Contract: the structured extraction for the events stage.
class EventPostOut(BaseModel):
    reasoning: str = Field(description="Кратко: какие возможности участвовать объявлены в посте")
    events: list[EventItemOut] = Field(
        max_length=30, description="Конкретные события в порядке из поста. Пустой список, если их нет."
    )


def event_post_schema(link_labels: list[str]) -> dict[str, Any]:
    """PURPOSE: constrain the event links to the marks assigned to this post."""
    schema = strict_json_schema(EventPostOut)
    schema["properties"]["events"]["items"]["properties"]["link"]["enum"] = [*link_labels, "none"]
    return schema
