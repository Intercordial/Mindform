"""The JSON Schema subset used to type-check action arguments."""

import pytest

from mindform.schema_check import MAX_ERRORS, validate

NOTE = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 20},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "meta": {
            "type": "object",
            "properties": {"priority": {"type": "integer", "minimum": 1, "maximum": 5}, "due": {"type": "string"}},
            "required": ["priority"],
            "additionalProperties": False,
        },
        "mood": {"type": "string", "enum": ["calm", "busy"]},
        "ratio": {"type": "number"},
        "flag": {"type": ["boolean", "null"]},
    },
    "required": ["title", "tags"],
    "additionalProperties": False,
}


def test_valid_values_have_no_errors():
    ok = {"title": "Groceries", "tags": ["a"], "meta": {"priority": 2}, "mood": "calm", "ratio": 1, "flag": None}
    assert validate(NOTE, ok) == []
    assert validate(NOTE, {"title": "x", "tags": ["a", "b"], "ratio": 0.5, "flag": True}) == []


@pytest.mark.spec("T-2")
def test_errors_name_the_path_and_what_was_expected():
    errs = validate(NOTE, {"title": 5, "tags": ["a", 3], "meta": {"priority": 9, "x": 1}, "mood": "sad", "zz": 1})
    assert "title: expected string, got integer 5" in errs
    assert "tags[1]: expected string, got integer 3" in errs
    assert "meta.priority: 9 is greater than the maximum 5" in errs
    assert any(e.startswith('meta: unexpected key "x"') for e in errs)
    assert 'mood: expected one of "calm", "busy"; got "sad"' in errs
    assert any(e.startswith('unexpected argument "zz" (allowed: title, tags, meta') for e in errs)
    assert validate(NOTE, {"tags": ["a"]}) == ['missing required argument "title"']
    assert validate(NOTE, {"title": "t", "tags": ["a"], "meta": {}}) == ['meta: missing required key "priority"']


def test_booleans_are_not_numbers_and_floats_are_not_integers():
    s = {"type": "object", "properties": {"n": {"type": "integer"}, "x": {"type": "number"}}}
    assert validate(s, {"n": True}) == ["n: expected integer, got boolean true"]
    assert validate(s, {"x": False}) == ["x: expected number, got boolean false"]
    assert validate(s, {"n": 2.5}) == ["n: expected integer, got number 2.5"]
    assert validate(s, {"n": 3, "x": 3}) == []
    assert validate({"enum": [1, 2]}, True) != []  # True == 1 in Python, not in JSON
    assert validate({"enum": [True]}, 1) != []
    assert validate({"enum": [1]}, 1.0) == []


def test_bounds_on_numbers_strings_and_arrays():
    assert validate(NOTE["properties"]["meta"], {"priority": 0}) == ["priority: 0 is less than the minimum 1"]
    assert validate(NOTE, {"title": "", "tags": []}) == [
        "title: text is 0 characters long, shorter than the minimum 1",
        "tags: has 0 items, fewer than the minimum 1",
    ]
    long = validate(NOTE, {"title": "x" * 21, "tags": ["a"] * 4})
    assert "title: text is 21 characters long, longer than the maximum 20" in long
    assert "tags: has 4 items, more than the maximum 3" in long


def test_type_lists_null_and_unknown_keywords():
    assert validate({"type": ["string", "null"]}, None) == []
    assert validate({"type": ["string", "null"]}, 3) == ["expected string or null, got integer 3"]
    assert validate({"type": "string", "pattern": "^a", "format": "email", "x-custom": 1}, "zzz") == []
    assert validate({}, {"anything": [1, 2]}) == []
    extra = {"type": "object", "additionalProperties": {"type": "integer"}}
    assert validate(extra, {"a": 1, "b": "2"}) == ['b: expected integer, got string "2"']


def test_the_number_of_errors_is_capped():
    s = {"type": "array", "items": {"type": "string"}}
    errs = validate(s, list(range(30)))
    assert len(errs) == MAX_ERRORS + 1 and errs[-1] == "(and 20 more problems)"
