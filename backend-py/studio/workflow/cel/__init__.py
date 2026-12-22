"""The Common Expression Language (CEL): parser, static type checker and evaluator.

The platform's own implementation (ADR-0009). It follows the Java engine it replaced, including
rejecting type errors before an expression runs, and it is deterministic: maps keep their order,
so replaying an execution always gives the same result.
"""

from studio.workflow.cel.checker import check
from studio.workflow.cel.runtime import MAX_ITERATIONS, evaluate
from studio.workflow.cel.syntax import CompileError, Expr, Issue, parse
from studio.workflow.cel.types import Type
from studio.workflow.cel.values import EvaluationError

__all__ = ["MAX_ITERATIONS", "CompileError", "EvaluationError", "Expr", "Issue", "Type", "check", "evaluate", "parse"]
