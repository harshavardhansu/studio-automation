"""Static type checking: finds unknown names and type errors before an expression ever runs."""

from collections.abc import Mapping

from studio.workflow.cel.functions import FUNCTIONS, call_text, signature
from studio.workflow.cel.syntax import (
    Call,
    CompileError,
    Conditional,
    Expr,
    Has,
    Ident,
    Issue,
    ListLiteral,
    Literal,
    Logical,
    Macro,
    MapLiteral,
    Select,
)
from studio.workflow.cel.types import (
    BOOL,
    BYTES,
    DOUBLE,
    DURATION,
    DYN,
    ERROR,
    INT,
    NULL,
    STRING,
    TIMESTAMP,
    UINT,
    Inference,
    Type,
    is_dynamic,
    list_of,
    map_of,
    type_of,
)
from studio.workflow.cel.values import kind_of

_LITERALS = {t.kind: t for t in (INT, UINT, DOUBLE, BOOL, STRING, BYTES, NULL)}
TYPE_NAMES: dict[str, Type] = {
    **{t.kind: type_of(t) for t in (INT, UINT, DOUBLE, BOOL, STRING, BYTES, NULL, TIMESTAMP, DURATION)},
    "list": type_of(list_of(DYN)), "map": type_of(map_of(DYN, DYN)), "type": type_of(type_of(DYN))}


def dotted_name(expr: Expr) -> str | None:
    """``a.b.c`` when the expression is only names and dots."""
    names: list[str] = []
    while isinstance(expr, Select):
        names.append(expr.name)
        expr = expr.operand
    return ".".join([expr.name, *reversed(names)]) if isinstance(expr, Ident) else None


class _Checker:
    def __init__(self, variables: Mapping[str, Type]) -> None:
        self.variables = variables
        self.inference = Inference()
        self.locals: list[tuple[str, Type]] = []
        self.issues: list[Issue] = []

    def error(self, position: int, message: str) -> Type:
        self.issues.append(Issue(position, message))
        return ERROR

    def show(self, t: Type) -> str:
        return str(self.inference.resolve(t, final=True))

    def check(self, expr: Expr) -> Type:
        match expr:
            case Literal():
                return _LITERALS[kind_of(expr.value)]
            case Ident():
                found = self.lookup(expr.name)
                return found or self.error(expr.position, f"undeclared reference to '{expr.name}'")
            case Select():
                return self.select(expr)
            case Has():
                if self.qualified(expr.select):
                    return self.error(expr.position, "expression does not select a field")
                self.field_type(self.check(expr.operand), expr.position)
                return BOOL
            case Call():
                return self.call(expr)
            case Logical():
                valid = [self.expect_bool(operand) for operand in expr.operands]
                return BOOL if all(valid) else ERROR
            case Conditional():
                self.expect_bool(expr.condition)
                then, otherwise = self.check(expr.then), self.check(expr.otherwise)
                result = self.inference.fresh()
                if self.inference.assignable((then, otherwise), (result, result)):
                    return self.inference.resolve(result)
                return self.error(expr.position, "found no matching overload for '_?_:_' applied to "
                                  f"'(bool, {self.show(then)}, {self.show(otherwise)})' (candidates: (bool, %A0, %A0))")
            case ListLiteral():
                return list_of(self.common([self.check(item) for item in expr.items]))
            case MapLiteral():
                checked = [(self.check(key), self.check(value)) for key, value in expr.entries]
                return map_of(self.common([k for k, _ in checked]), self.common([v for _, v in checked]))
            case Macro():
                return self.macro(expr)
        raise AssertionError(f"unknown expression {expr}")

    def lookup(self, name: str) -> Type | None:
        for local, local_type in reversed(self.locals):
            if local == name:
                return local_type
        return self.variables.get(name) or TYPE_NAMES.get(name)

    def qualified(self, expr: Select) -> Type | None:
        name = dotted_name(expr)
        if not name or any(local == name.split(".")[0] for local, _ in self.locals):
            return None
        return self.variables.get(name) or TYPE_NAMES.get(name)

    def select(self, expr: Select) -> Type:
        if found := self.qualified(expr):
            expr.variable = dotted_name(expr)
            return found
        return self.field_type(self.check(expr.operand), expr.position)

    def field_type(self, target: Type, position: int) -> Type:
        target = self.inference.resolve(target)
        if target.kind == "map":
            return target.params[1]
        if is_dynamic(target) or target.kind == "param":
            return target if target.kind == "error" else DYN
        return self.error(position, f"type '{self.show(target)}' does not support field selection")

    def expect_bool(self, expr: Expr) -> bool:
        found = self.check(expr)
        if self.inference.assignable((found,), (BOOL,)):
            return True
        self.error(expr.position, f"expected type 'bool' but found '{self.show(found)}'")
        return False

    def common(self, types: list[Type]) -> Type:
        if not types:
            return self.inference.fresh()
        result = types[0]
        for t in types[1:]:
            result = self.inference.join(result, t)
        return result

    def call(self, expr: Call) -> Type:
        given = tuple([self.check(arg) for arg in expr.args])  # a list: generators nest C calls
        overloads = FUNCTIONS.get(expr.function)
        if not overloads:
            return self.error(expr.position, f"undeclared reference to '{expr.function}'")
        candidates = [o for o in overloads if o.member == expr.member]
        result: Type | None = None
        for overload in candidates:
            *wanted, returned = self.inference.instantiate((*overload.args, overload.result))
            if not self.inference.assignable(given, tuple(wanted)):
                continue
            expr.overloads.append(overload)
            returned = self.inference.resolve(returned)
            result = returned if result is None or result == returned else DYN
        if result is not None:
            return result
        shown = call_text([self.show(t) for t in given], expr.member)
        return self.error(expr.position, f"found no matching overload for '{expr.function}' applied to '{shown}' "
                          f"(candidates: {signature(candidates)})")

    def macro(self, expr: Macro) -> Type:
        source = self.inference.resolve(self.check(expr.source))
        if source.kind in ("list", "map"):
            item = source.params[0]
        elif is_dynamic(source) or source.kind == "param":
            item = DYN
        else:
            item = self.error(expr.source.position, f"expression of type '{self.show(source)}' cannot be range of a "
                              "comprehension (must be list, map, or dynamic)")
        self.locals.append((expr.variable, item))
        try:
            if expr.predicate:
                self.expect_bool(expr.predicate)
            if expr.transform:
                return list_of(self.check(expr.transform))
            return list_of(item) if expr.kind == "filter" else BOOL
        finally:
            self.locals.pop()


def check(expr: Expr, variables: Mapping[str, Type]) -> Type:
    """The static type of the expression. Raises CompileError with every problem found."""
    checker = _Checker(variables)
    result = checker.inference.resolve(checker.check(expr), final=True)
    if checker.issues:
        raise CompileError(sorted(checker.issues, key=lambda issue: issue.position))
    return result
