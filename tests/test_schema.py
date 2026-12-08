from collections.abc import Iterator
from typing import Any

from newsagg.llm.schema import strict_json_schema
from newsagg.llm.schemas import (
    MatchDecisionOut,
    PageOut,
    PostLabelOut,
    TagNormalizationOut,
    VacancyPostOut,
    match_decision_schema,
)


def _walk(node: Any) -> Iterator[Any]:
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def test_schemas_are_strict_and_self_contained() -> None:
    for model in (PostLabelOut, MatchDecisionOut, PageOut, VacancyPostOut, TagNormalizationOut):
        schema = strict_json_schema(model)
        assert "$defs" not in schema
        for node in _walk(schema):
            if not isinstance(node, dict):
                continue
            assert "$ref" not in node
            if node.get("type") == "object" and "properties" in node:
                assert node["additionalProperties"] is False
                assert node["required"] == list(node["properties"])


def test_reasoning_fields_come_first() -> None:
    assert next(iter(strict_json_schema(MatchDecisionOut)["properties"])) == "reasoning"
    assert next(iter(strict_json_schema(PostLabelOut)["properties"])) == "gist"


def test_property_named_title_is_kept() -> None:
    assert "title" in strict_json_schema(PageOut)["properties"]


def test_match_schema_restricts_labels() -> None:
    schema = match_decision_schema(["C1", "C2"], ["C2"])
    assert schema["properties"]["merge_into"]["enum"] == ["C2", "none"]
    assert schema["properties"]["links"]["items"]["properties"]["page"]["enum"] == ["C1", "C2"]
