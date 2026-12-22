"""CEL syntax: turns expression text into a syntax tree. Macros (has, all, exists, map ...) are recognised here."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from studio.workflow.cel.functions import Overload

MAX_NESTING = 250
RESERVED = frozenset(["as", "break", "const", "continue", "else", "for", "function", "if", "import", "let", "loop",
                      "package", "namespace", "return", "var", "void", "while"])
KEYWORDS = frozenset(["in", "true", "false", "null"])
INT_MIN, INT_MAX, UINT_MAX = -2**63, 2**63 - 1, 2**64 - 1


class Uint(int):
    """An unsigned integer; a separate type in CEL."""


@dataclass(frozen=True)
class Issue:
    position: int
    message: str


class CompileError(Exception):
    def __init__(self, issues: list[Issue]) -> None:
        super().__init__("; ".join(i.message for i in issues))
        self.issues = issues


@dataclass(slots=True, eq=False)
class Expr:
    """``position`` is the offset an error about this expression points to (for calls, the operator)."""

    position: int


@dataclass(slots=True, eq=False)
class Literal(Expr):
    value: Any


@dataclass(slots=True, eq=False)
class Ident(Expr):
    name: str


@dataclass(slots=True, eq=False)
class Select(Expr):
    operand: Expr
    name: str
    # Set by the checker when the whole chain names one variable, such as params.limit.
    variable: str | None = None


@dataclass(slots=True, eq=False)
class Has(Expr):
    operand: Expr
    name: str
    select: Select


@dataclass(slots=True, eq=False)
class Call(Expr):
    function: str
    args: list[Expr]
    member: bool = False
    # Chosen by the checker from the static types; the evaluator picks one of them by the actual values.
    overloads: list["Overload"] = field(default_factory=list)


@dataclass(slots=True, eq=False)
class Logical(Expr):
    """A chain of ``&&`` or ``||``."""

    any_of: bool
    operands: list[Expr]


@dataclass(slots=True, eq=False)
class Conditional(Expr):
    condition: Expr
    then: Expr
    otherwise: Expr


@dataclass(slots=True, eq=False)
class ListLiteral(Expr):
    items: list[Expr]


@dataclass(slots=True, eq=False)
class MapLiteral(Expr):
    entries: list[tuple[Expr, Expr]]


@dataclass(slots=True, eq=False)
class Macro(Expr):
    """``kind``: all, exists, exists_one, map or filter. ``transform`` is set for map only."""

    kind: str
    source: Expr
    variable: str
    predicate: Expr | None
    transform: Expr | None


@dataclass(frozen=True, slots=True)
class Token:
    kind: str  # int, uint, double, string, bytes, ident, op, end
    text: str
    position: int
    value: Any = None


_TOKEN = re.compile(r"""
    (?P<space>(?:[ \t\r\n\f]+|//[^\n]*)+)
  | (?P<double>(?:[0-9]+\.[0-9]+|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+)
  | (?P<int>0x[0-9a-fA-F]+|[0-9]+)(?P<unsigned>[uU])?
  | (?P<prefix>[rR]|[bB][rR]?|)(?P<quote>\"\"\"|'''|"|')
  | (?P<ident>[_a-zA-Z][_a-zA-Z0-9]*)
  | (?P<op>==|!=|<=|>=|&&|\|\||[-+*/%<>!?:.,()\[\]{}])
""", re.VERBOSE)
_ESCAPE = re.compile(r"\\(?:([abfnrtv\\?\"'`])|[xX]([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})"
                     r"|U([0-9a-fA-F]{8})|([0-3][0-7]{2}))")
_SIMPLE = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def _fail(position: int, message: str) -> CompileError:
    return CompileError([Issue(position, message)])


def _unescape(raw: str, position: int, as_bytes: bool) -> str | bytes:
    """Decodes escapes. In bytes, \\x and octal escapes are single bytes and other text is UTF-8."""
    out: list[str] = []
    data = bytearray()
    at = 0
    while at < len(raw):
        if raw[at] != "\\":
            end = raw.find("\\", at)
            end = len(raw) if end < 0 else end
            out.append(raw[at:end])
            data += raw[at:end].encode("utf-8", "surrogatepass")
            at = end
            continue
        match = _ESCAPE.match(raw, at)
        if not match or (as_bytes and (match[3] or match[4])):
            raise _fail(position, f"invalid escape sequence '{raw[at:at + 2]}' in text")
        simple, hexadecimal, short, long, octal = match.groups()
        if simple:
            char = _SIMPLE.get(simple, simple)
            data += char.encode()
        else:
            code = int(octal, 8) if octal else int(hexadecimal or short or long, 16)
            if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                raise _fail(position, f"invalid character code in '{match[0]}'")
            char = chr(code)
            if as_bytes:
                data.append(code)
        out.append(char)
        at = match.end()
    return bytes(data) if as_bytes else "".join(out)


def tokenize(source: str) -> list[Token]:
    tokens: list[Token] = []
    at = 0
    while at < len(source):
        match = _TOKEN.match(source, at)
        if not match:
            raise _fail(at, f"unexpected character '{source[at]}'")
        start, at = at, match.end()
        if match["space"]:
            continue
        if match["double"]:
            tokens.append(Token("double", match[0], start, float(match[0])))
        elif match["int"]:
            digits = match["int"]
            value = int(digits, 16) if digits.startswith("0x") else int(digits)
            tokens.append(Token("uint" if match["unsigned"] else "int", match[0], start, value))
        elif match["quote"]:
            quote, prefix = match["quote"], match["prefix"].lower()
            raw_text = "r" in prefix
            end = at
            while not source.startswith(quote, end):
                if end >= len(source) or (len(quote) == 1 and source[end] in "\r\n"):
                    raise _fail(start, "text is not closed with a matching quote")
                end += 2 if source[end] == "\\" and not raw_text else 1
            body, at = source[at:end], end + len(quote)
            text: str | bytes
            if raw_text:
                text = body.encode() if "b" in prefix else body
            else:
                text = _unescape(body, start, "b" in prefix)
            tokens.append(Token("bytes" if "b" in prefix else "string", source[start:at], start, text))
        else:
            tokens.append(Token("ident" if match["ident"] else "op", match[0], start))
    tokens.append(Token("end", "", len(source)))
    return tokens


_RELATIONS = frozenset(["<", "<=", ">", ">=", "==", "!=", "in"])
_MACROS = {("all", 2), ("exists", 2), ("exists_one", 2), ("map", 2), ("map", 3), ("filter", 2)}


class _Parser:
    def __init__(self, source: str) -> None:
        self.tokens = tokenize(source)
        self.at = 0
        self.nesting = 0

    @property
    def token(self) -> Token:
        return self.tokens[self.at]

    def advance(self) -> Token:
        token = self.token
        self.at += 1
        return token

    def is_op(self, *texts: str) -> bool:
        token = self.token
        return (token.kind == "op" or (token.text == "in" and token.kind == "ident")) and token.text in texts

    def accept(self, text: str) -> Token | None:
        return self.advance() if self.is_op(text) else None

    def unexpected(self, expected: str = "") -> CompileError:
        token = self.token
        found = "end of expression" if token.kind == "end" else f"'{token.text}'"
        return _fail(token.position, f"unexpected {found}" + (f", expected {expected}" if expected else ""))

    def expect(self, text: str) -> Token:
        token = self.accept(text)
        if not token:
            raise self.unexpected(f"'{text}'")
        return token

    def expression(self) -> Expr:
        self.nesting += 1
        if self.nesting > MAX_NESTING:
            raise _fail(self.token.position, f"the expression is nested more than {MAX_NESTING} levels deep")
        condition = self.logical("||", lambda: self.logical("&&", self.relation))
        if question := self.accept("?"):
            then = self.logical("||", lambda: self.logical("&&", self.relation))
            self.expect(":")
            condition = Conditional(question.position, condition, then, self.expression())
        self.nesting -= 1
        return condition

    def logical(self, operator: str, operand: Callable[[], Expr]) -> Expr:
        first = operand()
        if not self.is_op(operator):
            return first
        position = self.token.position
        operands = [first]
        while self.accept(operator):
            operands.append(operand())
        return Logical(position, operator == "||", operands)

    def binary(self, operators: frozenset[str], operand: Callable[[], Expr]) -> Expr:
        left = operand()
        while self.is_op(*operators):
            token = self.advance()
            name = "@in" if token.text == "in" else f"_{token.text}_"
            left = Call(token.position, name, [left, operand()])
        return left

    def relation(self) -> Expr:
        return self.binary(_RELATIONS, self.sum)

    def sum(self) -> Expr:
        return self.binary(frozenset("+-"), self.product)

    def product(self) -> Expr:
        return self.binary(frozenset("*/%"), self.unary)

    def unary(self) -> Expr:
        operator = self.token
        if not self.is_op("!", "-"):
            return self.member()
        count = 0
        last = operator
        while self.is_op(operator.text):
            last = self.advance()
            count += 1
        if operator.text == "-" and self.token.kind in ("int", "double"):
            # The sign belongs to the number, so the smallest integer can be written.
            operand = self.member(negative=last)
            count -= 1
        else:
            operand = self.member()
        return Call(operator.position, f"{operator.text}_", [operand]) if count % 2 else operand

    def arguments(self, close: str) -> list[Expr]:
        args: list[Expr] = []
        if not self.is_op(close):
            args.append(self.expression())
            while self.accept(","):
                args.append(self.expression())
        self.expect(close)
        return args

    def member(self, negative: Token | None = None) -> Expr:
        expr = self.primary(negative)
        while True:
            if dot := self.accept("."):
                name = self.token
                if name.kind != "ident" or name.text in KEYWORDS:
                    raise self.unexpected("a name")
                self.advance()
                if paren := self.accept("("):
                    expr = self.member_call(expr, name.text, paren.position, self.arguments(")"))
                else:
                    expr = Select(dot.position, expr, name.text)
            elif bracket := self.accept("["):
                index = self.expression()
                self.expect("]")
                expr = Call(bracket.position, "_[_]", [expr, index])
            elif self.is_op("{") and isinstance(expr, Ident | Select):
                raise _fail(self.token.position, "message types are not available in workflow expressions")
            else:
                return expr

    def member_call(self, target: Expr, name: str, position: int, args: list[Expr]) -> Expr:
        if (name, len(args)) not in _MACROS:
            return Call(position, name, [target, *args], member=True)
        variable = args[0]
        if not isinstance(variable, Ident):
            raise _fail(variable.position, "The argument must be a simple name")
        if name == "map":
            return Macro(position, name, target, variable.name, args[1] if len(args) == 3 else None, args[-1])
        return Macro(position, name, target, variable.name, args[1], None)

    def primary(self, negative: Token | None) -> Expr:
        token = self.token
        start = negative.position if negative else token.position
        match token.kind:
            case "int" | "uint":
                self.advance()
                value = -token.value if negative else token.value
                low, high = (0, UINT_MAX) if token.kind == "uint" else (INT_MIN, INT_MAX)
                if not low <= value <= high:
                    raise _fail(start, f"invalid {token.kind} literal: {'-' if negative else ''}{token.text}")
                return Literal(start, Uint(value) if token.kind == "uint" else value)
            case "double":
                self.advance()
                return Literal(start, -token.value if negative else token.value)
            case "string" | "bytes":
                self.advance()
                return Literal(start, token.value)
            case "ident" if token.text != "in":
                self.advance()
                if token.text in KEYWORDS:
                    return Literal(start, {"true": True, "false": False, "null": None}[token.text])
                if token.text in RESERVED:
                    raise _fail(start, f"reserved identifier: {token.text}")
                if paren := self.accept("("):
                    return self.call(token.text, paren.position, self.arguments(")"))
                return Ident(start, token.text)
        if self.accept("("):
            inner = self.expression()
            self.expect(")")
            return inner
        if self.accept("["):
            items: list[Expr] = []
            while not self.is_op("]"):
                items.append(self.expression())
                if not self.accept(","):
                    break
            self.expect("]")
            return ListLiteral(start, items)
        if self.accept("{"):
            entries: list[tuple[Expr, Expr]] = []
            while not self.is_op("}"):
                key = self.expression()
                self.expect(":")
                entries.append((key, self.expression()))
                if not self.accept(","):
                    break
            self.expect("}")
            return MapLiteral(start, entries)
        raise self.unexpected()

    def call(self, name: str, position: int, args: list[Expr]) -> Expr:
        if name == "has" and len(args) == 1:
            target = args[0]
            if not isinstance(target, Select):
                raise _fail(position, "invalid argument to has() macro")
            return Has(position, target.operand, target.name, target)
        return Call(position, name, args)


def parse(source: str) -> Expr:
    parser = _Parser(source)
    expr = parser.expression()
    if parser.token.kind != "end":
        raise parser.unexpected("end of expression")
    return expr
