"""Evaluates checked expressions. Evaluation has no side effects and always ends."""

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from studio.workflow.cel.checker import TYPE_NAMES
from studio.workflow.cel.functions import field, key_value, map_key
from studio.workflow.cel.syntax import (
    Call,
    Conditional,
    Expr,
    Has,
    Ident,
    ListLiteral,
    Literal,
    Logical,
    Macro,
    MapLiteral,
    Select,
)
from studio.workflow.cel.values import EvaluationError, TypeValue, double_text, kind_of

MAX_ITERATIONS = 10_000


class _NotBoolean(EvaluationError):
    """A condition that is not true or false. Unlike other errors, ``||`` and ``&&`` never hide it."""


class _Evaluator:
    def __init__(self, variables: Mapping[str, Any]) -> None:
        self.variables = dict(variables)
        self.iterations = 0

    def boolean(self, expr: Expr) -> bool:
        value = self.eval(expr)
        if not isinstance(value, bool):
            shown = double_text(value) if isinstance(value, float) else "null" if value is None else value
            raise _NotBoolean(f"expected boolean value, found: {shown}")
        return value

    def variable(self, name: str) -> Any:
        if name in self.variables:
            return self.variables[name]
        if name in TYPE_NAMES:
            return TypeValue(name)
        raise EvaluationError(f"variable '{name}' has no value")

    def eval(self, expr: Expr) -> Any:
        match expr:
            case Literal():
                return expr.value
            case Ident():
                return self.variable(expr.name)
            case Select():
                return self.variable(expr.variable) if expr.variable else field(self.eval(expr.operand), expr.name)
            case Call():
                return self.call(expr)
            case Logical():
                return self.first(expr.any_of, (lambda o=o: self.boolean(o) for o in expr.operands))
            case Conditional():
                return self.eval(expr.then if self.boolean(expr.condition) else expr.otherwise)
            case Has():
                target = self.eval(expr.operand)
                return expr.name in target if isinstance(target, dict) else field(target, expr.name)
            case ListLiteral():
                return [self.eval(item) for item in expr.items]
            case MapLiteral():
                entries: dict[Any, Any] = {}
                for key_expr, value_expr in expr.entries:
                    value = self.eval(key_expr)
                    key = map_key(value)
                    if key in entries:
                        raise EvaluationError(f"duplicate map key [{value}]")
                    entries[key] = self.eval(value_expr)
                return entries
            case Macro():
                return self.macro(expr)
        raise AssertionError(f"unknown expression {expr}")

    @staticmethod
    def first(decisive: bool, conditions: Iterator[Callable[[], bool]]) -> bool:
        """Whether any (or all) conditions hold. An error counts only when no other condition decides the result."""
        failure: EvaluationError | None = None
        for condition in conditions:
            try:
                if condition() is decisive:
                    return decisive
            except _NotBoolean:
                raise
            except EvaluationError as e:
                failure = failure or e
        if failure:
            raise failure
        return not decisive

    def call(self, expr: Call) -> Any:
        args = [self.eval(arg) for arg in expr.args]
        kinds = [kind_of(arg) for arg in args]
        for overload in expr.overloads:
            if overload.accepts(kinds):
                return overload.apply(*args)
        raise EvaluationError(f"No matching overload for function '{expr.function}'. Overload candidates: "
                              + ",".join(o.id for o in expr.overloads))

    def items(self, source: Any, variable: str) -> Iterator[Any]:
        """Binds the loop variable to each list item or map key in turn."""
        if not isinstance(source, list | dict):
            raise EvaluationError(f"expected a list or a map but found: {kind_of(source)}")
        missing = object()
        outer = self.variables.get(variable, missing)
        try:
            for item in source:
                self.iterations += 1
                if self.iterations > MAX_ITERATIONS:
                    raise _IterationLimit(f"Iteration budget exceeded: {MAX_ITERATIONS}")
                value = key_value(item)
                self.variables[variable] = value
                yield value
        finally:
            if outer is missing:
                self.variables.pop(variable, None)
            else:
                self.variables[variable] = outer

    def macro(self, expr: Macro) -> Any:
        items = self.items(self.eval(expr.source), expr.variable)
        predicate, transform = expr.predicate, expr.transform
        try:
            match expr.kind:
                case "map":
                    assert transform
                    return [self.eval(transform) for _ in items if predicate is None or self.boolean(predicate)]
                case "filter":
                    assert predicate
                    return [item for item in items if self.boolean(predicate)]
                case "exists_one":
                    assert predicate
                    return sum(self.boolean(predicate) for _ in items) == 1
            assert predicate
            return self.first(expr.kind == "exists", (lambda: self.boolean(predicate) for _ in items))
        finally:
            items.close()  # type: ignore[attr-defined]


class _IterationLimit(_NotBoolean):
    """Stops the whole expression; ``||`` and ``&&`` must not hide it."""


def evaluate(expr: Expr, variables: Mapping[str, Any]) -> Any:
    """The value of a checked expression. Raises EvaluationError."""
    return _Evaluator(variables).eval(expr)
