"""A small JSON Schema validator for action arguments.

Supported keywords: type (a name or a list of names), properties, required,
additionalProperties (false or a schema), enum, minimum, maximum, minLength,
maxLength, items (one schema for every item), minItems, maxItems. Unknown
keywords are ignored. `bool` is not an integer or a number, as in JSON.

`validate(schema, value)` returns human-readable errors, each prefixed with the
path of the offending value (`tags[1]`, `meta.priority`); an empty list means
the value is valid. The messages are written for an LLM to act on.
"""

from __future__ import annotations

import json
import math
from typing import Any

MAX_ERRORS = 10
MAX_SHOWN = 12  # enum values / allowed property names listed in a message

_PY_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "null": (type(None),),
}


def json_type(value: Any) -> str:
    """The JSON type name of a Python value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number" if math.isfinite(value) else "non-finite number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def is_type(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return name == "boolean"
    py = _PY_TYPES.get(name)
    return py is None or isinstance(value, py)  # an unknown type name constrains nothing


def show(value: Any, limit: int = 60) -> str:
    """A short JSON rendering of a value for error messages."""
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _listing(items: list[str]) -> str:
    shown = ", ".join(items[:MAX_SHOWN])
    return shown + (f", … ({len(items)} in all)" if len(items) > MAX_SHOWN else "")


def same(a: Any, b: Any) -> bool:
    """JSON equality: booleans never equal numbers; 1 equals 1.0."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def validate(schema: dict[str, Any], value: Any, path: str = "") -> list[str]:
    """Check `value` against `schema`; return at most MAX_ERRORS messages (empty = valid)."""
    errors: list[str] = []
    _check(schema, value, path, errors)
    if len(errors) > MAX_ERRORS:
        errors = errors[:MAX_ERRORS] + [f"(and {len(errors) - MAX_ERRORS} more problems)"]
    return errors


def _at(path: str, msg: str) -> str:
    return f"{path}: {msg}" if path else msg


def _check(schema: Any, value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(schema, dict):
        return  # `true`, or a malformed schema: nothing to check
    types = schema.get("type")
    if types is not None:
        names = [types] if isinstance(types, str) else list(types)
        if not any(is_type(value, t) for t in names):
            want = " or ".join(names)
            errors.append(_at(path, f"expected {want}, got {json_type(value)} {show(value)}"))
            return  # deeper checks would only repeat the same mistake
    if "enum" in schema and isinstance(schema["enum"], list):
        options = schema["enum"]
        if not any(same(value, o) for o in options):
            errors.append(_at(path, f"expected one of {_listing([show(o) for o in options])}; got {show(value)}"))
            return
    if isinstance(value, bool):
        return
    if isinstance(value, float) and not math.isfinite(value):
        errors.append(_at(path, "numbers must be finite"))
        return
    if isinstance(value, int | float):
        lo, hi = schema.get("minimum"), schema.get("maximum")
        if isinstance(lo, int | float) and value < lo:
            errors.append(_at(path, f"{show(value)} is less than the minimum {lo}"))
        if isinstance(hi, int | float) and value > hi:
            errors.append(_at(path, f"{show(value)} is greater than the maximum {hi}"))
    elif isinstance(value, str):
        lo, hi = schema.get("minLength"), schema.get("maxLength")
        if isinstance(lo, int) and len(value) < lo:
            errors.append(_at(path, f"text is {len(value)} characters long, shorter than the minimum {lo}"))
        if isinstance(hi, int) and len(value) > hi:
            errors.append(_at(path, f"text is {len(value)} characters long, longer than the maximum {hi}"))
    elif isinstance(value, list):
        lo, hi = schema.get("minItems"), schema.get("maxItems")
        if isinstance(lo, int) and len(value) < lo:
            errors.append(_at(path, f"has {len(value)} items, fewer than the minimum {lo}"))
        if isinstance(hi, int) and len(value) > hi:
            errors.append(_at(path, f"has {len(value)} items, more than the maximum {hi}"))
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(value):
                _check(items, item, f"{path}[{i}]", errors)
    elif isinstance(value, dict):
        _check_object(schema, value, path, errors)


def _check_object(schema: dict[str, Any], value: dict[str, Any], path: str, errors: list[str]) -> None:
    props = schema.get("properties")
    props = props if isinstance(props, dict) else {}
    word = "key" if path else "argument"  # the top-level object holds an action's arguments
    for name in schema.get("required") or []:
        if name not in value:
            errors.append(_at(path, f"missing required {word} {show(name)}"))
    extra = schema.get("additionalProperties", True)
    for key, item in value.items():
        sub = f"{path}.{key}" if path else str(key)
        if key in props:
            _check(props[key], item, sub, errors)
        elif extra is False:
            allowed = _listing(list(props)) if props else "none"
            errors.append(_at(path, f"unexpected {word} {show(key)} (allowed: {allowed})"))
        elif isinstance(extra, dict):
            _check(extra, item, sub, errors)
