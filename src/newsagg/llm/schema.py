"""MODULE_CONTRACT: llm/schema.py
PURPOSE: turn a pydantic model into the strict JSON Schema sent as `response_format` (DESIGN §8.3).
INVARIANTS: the result has no `$ref` or `$defs` (nested models are inlined); every object with `properties`
    gets `required` = all of them and `additionalProperties: false`; `title` and `default` are removed;
    an `allOf` with exactly one member is flattened into its parent; property order is the field
    declaration order.
RATIONALE: a flat schema keeps the constraints explicit for the server and compatible with strict mode.
KEYWORDS: json schema, strict, response_format, $ref, $defs, required, additionalProperties, property order
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """PURPOSE: strict JSON Schema of a response model.

    Args:
        model: pydantic model class of the answer.

    Returns:
        A dict schema with the invariants listed in the module contract.
    """
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})
    result = _strictify(raw, defs)
    assert isinstance(result, dict)
    return result


def _strictify(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_strictify(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        target = defs[node["$ref"].rsplit("/", 1)[-1]]
        extra = {k: v for k, v in node.items() if k != "$ref"}
        return _strictify({**target, **extra}, defs)
    if "allOf" in node and len(node["allOf"]) == 1:
        extra = {k: v for k, v in node.items() if k != "allOf"}
        return _strictify({**node["allOf"][0], **extra}, defs)

    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("title", "default"):
            continue
        if key == "properties":
            out[key] = {name: _strictify(sub, defs) for name, sub in value.items()}
        else:
            out[key] = _strictify(value, defs)
    if out.get("type") == "object" and "properties" in out:
        out["required"] = list(out["properties"])
        out["additionalProperties"] = False
    return out
