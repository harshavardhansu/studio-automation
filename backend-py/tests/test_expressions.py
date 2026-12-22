"""Compares the expression engine with answers recorded from the Java engine it replaced."""

import json
import math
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
