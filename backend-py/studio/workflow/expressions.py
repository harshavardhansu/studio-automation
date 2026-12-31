"""Compiles and evaluates workflow expressions, with messages meant for workflow authors."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from studio.workflow import cel
from studio.workflow.values import DataType, from_cel

MAX_EXPRESSION_LENGTH = 4000

# Words, without anything that calculates, compares or calls something.
_WORDS = re.compile(r"(?!params\.|.* - |.*\?.*:|.*&&)(?=.*[^\W\d_])(?:[\w .,;:!?@#$€&-]|(?<=\d)%|(?<=\w)['/](?=\w))+")


class ExpressionError(Exception):
    """A compile or evaluation failure with a user-facing message."""


@dataclass(frozen=True, slots=True)
class Compiled:
    source: str
    result_type: cel.Type
    program: cel.Expr


def abbreviate(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _describe(source: str, issue: cel.Issue) -> str:
    # The column within the line, counted from 1.
    column = issue.position - (source.rfind("\n", 0, issue.position) + 1) + 1
    return f"{issue.message} (at character {column})"


def text_hint(source: str) -> str:
    """What to add to a compile error when somebody has most likely written a text without its quotation marks."""
    text = source.strip()
    if len(text) > MAX_EXPRESSION_LENGTH or text.startswith("!") or not _WORDS.fullmatch(text):
        return ""
    quote = '"' if "'" in text else "'"
    return f". If this is meant as text, it needs quotation marks: {quote}{abbreviate(text, 60)}{quote}"


@lru_cache(maxsize=5000)
def _compile(source: str, scope: frozenset[tuple[str, DataType]]) -> Compiled:
    try:
        program = cel.parse(source)
        return Compiled(source, cel.check(program, {name: t.cel_type for name, t in scope}), program)
    except cel.CompileError as e:
        raise ExpressionError("; ".join(_describe(source, issue) for issue in e.issues)) from None
    except RecursionError:
        raise ExpressionError("The expression is too complex.") from None


def compile_expression(source: str | None, scope: Mapping[str, DataType]) -> Compiled:
    """Type-checks an expression. Parameters use dotted names such as ``params.limit`` in the scope."""
    if source is None or not source.strip():
        raise ExpressionError("Expression is empty.")
    if len(source) > MAX_EXPRESSION_LENGTH:
        raise ExpressionError(f"An expression may have at most {MAX_EXPRESSION_LENGTH} characters.")
    return _compile(source, frozenset(scope.items()))


def evaluate_expression(compiled: Compiled, variables: Mapping[str, Any]) -> Any:
    """Evaluates with plain variable values and returns a plain value."""
    try:
        return from_cel(cel.evaluate(compiled.program, variables))
    except cel.EvaluationError as e:
        raise ExpressionError(f"Expression '{abbreviate(compiled.source)}' failed: {e}") from None
    except RecursionError:
        raise ExpressionError(f"Expression '{abbreviate(compiled.source)}' is too complex.") from None
