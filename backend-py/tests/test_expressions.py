"""Compares the expression engine with answers recorded from the Java engine it replaced."""

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from studio.workflow.expressions import ExpressionError, compile_expression, evaluate_expression
from studio.workflow.values import DataType, java_text, normalize

DATA = Path(__file__).parent / "data"
SETUP = json.loads((DATA / "cel_scope.json").read_text(encoding="utf-8"))
SCOPE = {name: DataType(v["type"]) for name, v in SETUP.items()}
VALUES = {name: normalize(v["value"]) for name, v in SETUP.items()}
RECORDED = json.loads((DATA / "cel_java_results.json").read_text(encoding="utf-8"))

# Intended differences. Java showed type values as its internal class text, returned unsigned
# integers as decimals and bytes as undecodable text; the documented results are used instead.
DIFFERENT_VALUES = {
    **dict.fromkeys(["type(5)", "type(i)", "int"], "int"), "type(n)": "null_type", "string": "string", "list": "list",
    "1u+2u": 3, "3u-1u": 2, "7u/2u": 3, "uint(5)": 5, "uint('5')": 5, "b'a'+b'b'": "YWI=", "bytes('abc')": "YWJj",
    r"b'\xff'": "/w==", "[b'a']": ["YQ=="], "{'k': b'ab'}": {"k": "YWI="}}
NOT_SUPPORTED = {"{l: 1}", "google.protobuf.Timestamp{}"}  # lists as map keys, message types


def evaluate(expression: str, **values: Any) -> Any:
    scope = SCOPE | dict.fromkeys(values, DataType.ANY)
    return evaluate_expression(compile_expression(expression, scope), VALUES | values)


@pytest.mark.parametrize("recorded", RECORDED, ids=lambda r: r["expr"])
def test_same_result_as_java(recorded: dict[str, Any]) -> None:
    expression = recorded["expr"]
    if expression in NOT_SUPPORTED:
        with pytest.raises(ExpressionError):
            evaluate(expression)
        return
    if "compileError" in recorded:
        with pytest.raises(ExpressionError) as error:
            compile_expression(expression, SCOPE)
        # Type errors read the same; syntax errors have their own, clearer wording.
        if any(text in recorded["compileError"] for text in ("found no matching", "expected type", "comprehension")):
            assert str(error.value) == recorded["compileError"]
        elif "undeclared" in recorded["compileError"] and "{" not in expression:
            assert str(error.value) == recorded["compileError"]
        return
    compiled = compile_expression(expression, SCOPE)
    assert compiled.result_type.kind == recorded["type"]
    if "evalError" in recorded:
        with pytest.raises(ExpressionError, match="failed: "):
            evaluate_expression(compiled, VALUES)
        return
    value = evaluate_expression(compiled, VALUES)
    if isinstance(value, float) and not math.isfinite(value):
        value = java_text(value)
    assert repr(value) == repr(DIFFERENT_VALUES.get(expression, recorded["value"]))  # repr: 1, 1.0 and true differ


@pytest.mark.parametrize("expression, expected", [
    ("' A b '.trim().lower() + '|' + 'ß é'.upper()", "a b|SS É"),
    ("'a,b,,c'.split(',')", ["a", "b", "", "c"]), ("'a,b,c'.split(',', 2)", ["a", "b,c"]),
    ("'abc'.split('')", ["a", "b", "c"]),
    ("['x', 1, 2.0, true].join('-')", "x-1-2-true"), ("[].join()", ""),
    ("'aXbXc'.replace('X', '--')", "a--b--c"), ("'aXbXc'.replace('X', '', 1)", "abXc"),
    ("'invoice INV-2041 of'.firstMatch('INV-([0-9]+)')", "2041"), ("'none'.firstMatch('[0-9]')", ""),
    ("'a1b22'.replaceMatches('[0-9]+', '$0')", "a$0b$0"),
    ("'hello'.substring(1)", "ello"), ("'hello'.substring(1, 3)", "el"), ("'hello'.indexOf('l')", 2),
    ("'hello'.indexOf('l', 3)", 3), ("'hello'.lastIndexOf('l')", 3), ("'hello'.indexOf('z')", -1),
    ("text(null) + text(2.0) + text(2.5) + text(true) + text('x')", "22.5truex"),
    ("text({'a': [1, 2.5, null]})", '{"a": [1, 2.5, null]}'),
    ("parseJson('{\"a\": [{\"b\": 5}]}').a[0].b + 1", 6), ("toJson(parseJson('[1.0, \"é\"]'))", '[1.0, "é"]'),
    ("range(1, 3).map(n, n * 2)", [2, 4, 6]), ("range(2, 1)", []),
    ("merge({'a': 1, 'b': 1}, {'b': 2})", {"a": 1, "b": 2}), ("without({'a': 1, 'b': 2}, 'a')", {"b": 2}),
    ("round(2.675, 2)", 2.68), ("round(-2.5, 0)", -3.0), ("formatNumber(1234.5, 2)", "1234.50"),
    ("formatNumber(7, 0)", "7"), ("formatNumber(-0.001, 2)", "0.00"), ("abs(-3)", 3), ("abs(-3.5)", 3.5),
    ("formatTime(timestamp('2026-02-03T14:05:09Z'), 'dd.MM.yyyy HH:mm:ss')", "03.02.2026 14:05:09"),
    ("formatTime(timestamp('2026-07-03T22:30:00Z'), \"EEEE, d MMMM yy 'at' h:mm a XXX\", 'Asia/Kolkata')",
     "Saturday, 4 July 26 at 4:00 AM +05:30"),
    ("string(parseTime('03/02/2026', 'dd/MM/yyyy'))", "2026-02-03T00:00:00Z"),
    ("string(parseTime('4 Mar 2026 1:15 pm', 'd MMM yyyy h:mm a', 'Europe/Berlin'))", "2026-03-04T12:15:00Z"),
    ("string(parseTime('2026-01-01T00:00:00+05:30', \"yyyy-MM-dd'T'HH:mm:ssXXX\"))", "2025-12-31T18:30:00Z"),
    ("formatTime(timestamp('2026-02-03T00:00:00Z'), 'HH XX', 'America/St_Johns')", "20 -0330"),
    ("string(parseTime('2026-02-03 08:00 +0530', 'yyyy-MM-dd HH:mm XX'))", "2026-02-03T02:30:00Z"),
    ("string(fromBase64(base64('grün')))", "grün")])
def test_functions_for_text_json_numbers_and_dates(expression: str, expected: Any) -> None:
    assert evaluate(expression) == expected


@pytest.mark.parametrize("expression, message", [
    ("'abc'.substring(2, 1)", "outside the text"), ("parseJson('{')", "not valid JSON"), ("parseJson('NaN')", "NaN"),
    ("parseJson('99999999999999999999')", "out of range"), ("range(1, 1000000)", "at most 100000"),
    ("'x'.replace('', 'y'.replace('y', '1234567890')).size() > 0 && range(1, 9).map(i, 'ab').join().size() > 1000",
     None),
    ("formatTime(timestamp('2026-02-03T14:05:09Z'), 'QQ')", "'QQ' is not a part of a date"),
    ("parseTime('31.02.2026', 'dd.MM.yyyy')", "not a valid date"), ("parseTime('x', 'dd')", "not a date like dd"),
    ("parseTime('01', 'dd', 'Mars/Base')", "time zone"), ("fromBase64('*')", "not valid Base64"),
    ("toJson(1.0 / 0.0)", "cannot be written as JSON"), ("round(1.5, 99)", "from 0 to 15"),
    ("'a'.firstMatch('(')", "regexp")])
def test_functions_explain_what_they_cannot_do(expression: str, message: str | None) -> None:
    if message is None:
        assert evaluate(expression) is False
        return
    with pytest.raises(ExpressionError, match=re.escape(message)):
        evaluate(expression)


def test_a_growing_text_is_stopped() -> None:
    with pytest.raises(ExpressionError, match="longer than 5000000 characters"):
        evaluate("t.replace('a', t)", t="a" * 3000)


def test_runaway_expressions_are_stopped() -> None:
    items = list(range(200))
    assert len(evaluate("x.map(a, a)", x=list(range(10_000)))) == 10_000
    for expression in ("x.map(a, x.map(b, a))", "x.map(a, x.map(b, a)).size() > 0 || true"):
        with pytest.raises(ExpressionError, match="Iteration budget exceeded"):
            evaluate(expression, x=items)


def test_hostile_expressions_fail_cleanly() -> None:
    for expression, message in (("(" * 1500 + "1" + ")" * 1500, "nested more than"), ("x" * 4001, "at most 4000"),
                                ("  ", "empty"), ("!" + "(" * 251 + "true" + ")" * 251, "nested more than")):
        with pytest.raises(ExpressionError, match=message):
            compile_expression(expression, SCOPE)
    assert evaluate("+".join(["1"] * 1990)) == 1990
    # A pattern that takes exponential time in backtracking engines.
    assert evaluate("x.matches('^(a+)+$')", x="a" * 5000 + "b") is False


def test_map_order_is_kept_so_replays_agree() -> None:
    keys = [f"k{i}" for i in range(50)]
    assert evaluate("x.map(k, k)", x=dict.fromkeys(keys, 1)) == keys


def test_dates_outside_the_supported_range_are_errors() -> None:
    for expression in ("timestamp(99999999999999)", "timestamp('9999-12-31T23:59:59Z') + duration('1s')",
                       "timestamp('2026-02-30T00:00:00Z')", "timestamp('0001-01-01T00:00:00Z').getHours('-08:00')"):
        with pytest.raises(ExpressionError):
            evaluate(expression)
