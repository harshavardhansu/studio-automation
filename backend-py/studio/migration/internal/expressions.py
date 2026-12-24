"""Translates values of Automation Anywhere into expressions of this platform.

There, a value is fixed text or text with variables between dollar signs, such as ``Total: $sum$ EUR``,
``$customers[0]$``, ``$row{Name}$`` or ``$n.Number:toString$``. In number fields it is a calculation:
``$n$ + 1``.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from studio.workflow import DataType

Kind = Literal["STRING", "NUMBER", "BOOLEAN", "LIST", "OBJECT", "ANY", "DATETIME", "CREDENTIAL", "WINDOW", "RECORD"]

DATA_TYPES: dict[Kind, DataType] = {
    "STRING": DataType.STRING, "NUMBER": DataType.NUMBER, "BOOLEAN": DataType.BOOLEAN, "LIST": DataType.LIST,
    "OBJECT": DataType.OBJECT, "RECORD": DataType.OBJECT, "ANY": DataType.ANY, "DATETIME": DataType.STRING}
KINDS: dict[str, Kind] = {
    "STRING": "STRING", "NUMBER": "NUMBER", "BOOLEAN": "BOOLEAN", "LIST": "LIST", "TABLE": "LIST", "RECORD": "RECORD",
    "DICTIONARY": "OBJECT", "DATETIME": "DATETIME", "CREDENTIAL": "CREDENTIAL", "WINDOW": "WINDOW", "FILE": "STRING"}

# Names inside generated expressions; variables of a bot never get them.
KEY, INDEX, ENTRY = "key_", "index_", "entry_"
_NUMBER_TOKEN = re.compile(r"\s+|\d+(?:\.\d+)?|\.\d+|[-+*/()]")


class Untranslatable(Exception):
    """The reason is shown to the person who completes the migration."""


@dataclass(frozen=True)
class Term:
    """An expression of this platform and what it produces."""

    source: str
    kind: Kind

    def text(self) -> str:
        return self.source if self.kind in ("STRING", "DATETIME") else f"text({self.source})"

    def number(self) -> str:
        if self.kind in ("LIST", "OBJECT", "RECORD", "BOOLEAN", "DATETIME"):
            raise Untranslatable(f"a {self.kind.lower()} is used as a number")
        return self.source if self.kind == "NUMBER" else f"double({self.source})"

    def boolean(self) -> str:
        return self.source if self.kind in ("BOOLEAN", "ANY") else f"{self.text()} == 'true'"

    def list(self) -> str:
        if self.kind not in ("LIST", "ANY"):
            raise Untranslatable("a single value is used as a list")
        return self.source

    def time(self) -> str:
        if self.kind not in ("DATETIME", "STRING", "ANY"):
            raise Untranslatable("a value that is not a date is used as a date")
        return f"timestamp({self.source})"


def quote(text: str) -> str:
    """Text as a literal of the expression language."""
    escaped = text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r").replace("\t",
                                                                                                                "\\t")
    return "'" + "".join(c if c.isprintable() else f"\\u{ord(c):04x}" if ord(c) < 0x10000 else c
                         for c in escaped) + "'"


def whole(source: str) -> str:
    """A number as an integer, without the detour for fixed ones."""
    return source[:-2] if re.fullmatch(r"-?\d+\.0", source) else f"int({source})"


@dataclass(frozen=True)
class _Reference:
    name: str
    path: tuple[tuple[str, str], ...]  # ("[", index) or ("{", key), each again a value with variables
    function: str


def _parse(text: str) -> list[str | _Reference]:
    """Fixed text and references, in order. A dollar sign that begins no reference is text."""
    parts: list[str | _Reference] = []
    plain, i = "", 0
    while i < len(text):
        if text[i] != "$":
            plain += text[i]
            i += 1
            continue
        if text.startswith("$$", i):
            plain += "$"
            i += 2
            continue
        found = _reference(text, i + 1)
        if found is None:
            plain += "$"
            i += 1
            continue
        reference, i = found
        if plain:
            parts.append(plain)
        parts.append(reference)
        plain = ""
    if plain:
        parts.append(plain)
    return parts


def _reference(text: str, start: int) -> tuple[_Reference, int] | None:
    match = re.compile(r"[^$\[\]{}.\n]+").match(text, start)
    if not match:
        return None
    name, i, path, function = match.group(), match.end(), [], ""
    while i < len(text) and text[i] != "$":
        if text[i] in "[{":
            closing = {"[": "]", "{": "}"}[text[i]]
            inside, j = False, i + 1
            while j < len(text) and (inside or text[j] != closing):
                inside ^= text[j] == "$"
                j += 1
            if j >= len(text):
                return None
            path.append((text[i], text[i + 1:j]))
            i = j + 1
        elif text[i] == "." and (called := re.compile(r"\.([A-Za-z_ ]+:[A-Za-z_]+)").match(text, i)):
            function, i = called.group(1), called.end()
        else:
            return None
    return (_Reference(name, tuple(path), function), i + 1) if i < len(text) else None


class Translator:
    """``variables``: the bot's variables by name, as terms of this platform."""

    def __init__(self, variables: Mapping[str, Term], bot_name: str, zone: str = "UTC") -> None:
        self.variables = variables
        self.zone = zone
        self.used: set[str] = set()  # the bot's names of the variables in use
        self.notes: list[str] = []
        self._bot_name = bot_name

    def text(self, value: dict[str, Any]) -> str:
        """A value of a text field as an expression that produces text."""
        if value.get("type") == "CREDENTIAL":
            raise Untranslatable("a credential is used as normal text; use a credential of the activity instead")
        if "variableName" in value:
            return self.variable(str(value["variableName"]), str(value.get("packageName") or "")).text()
        if value.get("expression") is not None:
            return self.join(str(value["expression"]))
        for name in ("string", "number"):
            if value.get(name) is not None:
                return quote(str(value[name]))
        if isinstance(value.get("boolean"), bool | str):
            return quote(str(value["boolean"]).lower())
        return "''"

    def join(self, template: str) -> str:
        parts = [quote(p) if isinstance(p, str) else self.term(p).text() for p in _parse(template)]
        return " + ".join(parts) or "''"

    def number(self, value: dict[str, Any]) -> str:
        """A value of a number field as an expression that produces a number."""
        if "variableName" in value:
            return self.variable(str(value["variableName"])).number()
        source = value.get("expression")
        if source is None:
            fixed = str(value.get("number") if value.get("number") is not None else value.get("string") or "").strip()
            try:
                return repr(float(fixed.replace(",", "")))
            except ValueError:
                raise Untranslatable(f"'{fixed[:40]}' is not a number") from None
        result, parts = "", _parse(str(source))
        for part in parts:
            if isinstance(part, _Reference):
                result += self.term(part).number()
                continue
            position = 0
            while position < len(part):
                token = _NUMBER_TOKEN.match(part, position)
                if token is None:
                    raise Untranslatable(f"the calculation '{str(source)[:80]}' uses '{part[position:position + 10]}'")
                found, position = token.group(), token.end()
                result += repr(float(found)) if found[0].isdigit() or found[0] == "." else found if found.strip() \
                    else " "
        return result.strip() or "0.0"

    def boolean(self, value: dict[str, Any]) -> str:
        if "variableName" in value:
            return self.variable(str(value["variableName"])).boolean()
        if isinstance(value.get("expression"), str):
            parts = _parse(value["expression"])
            if len(parts) == 1 and isinstance(parts[0], _Reference):
                return self.term(parts[0]).boolean()
            raise Untranslatable("a condition is put together from text")
        return "true" if str(value.get("boolean") if value.get("boolean") is not None
                             else value.get("string")).lower() == "true" else "false"

    def any(self, value: dict[str, Any]) -> Term:
        """A value of a field that accepts everything."""
        if "variableName" in value:
            return self.variable(str(value["variableName"]), str(value.get("packageName") or ""))
        if isinstance(value.get("expression"), str):
            parts = _parse(value["expression"])
            if len(parts) == 1 and isinstance(parts[0], _Reference):
                return self.term(parts[0])
        match value.get("type"):
            case "NUMBER":
                return Term(self.number(value), "NUMBER")
            case "BOOLEAN":
                return Term(self.boolean(value), "BOOLEAN")
            case "LIST":
                return Term("[" + ", ".join(self.any(v).source for v in value.get("list") or []
                                            if isinstance(v, dict)) + "]", "LIST")
            case "DICTIONARY":
                entries = [e for e in value.get("dictionary") or [] if isinstance(e, dict)]
                return Term("{" + ", ".join(f"{quote(str(e.get('key')))}: {self.any(e.get('value') or {}).source}"
                                            for e in entries) + "}", "OBJECT")
            case "STRING" | "FILE" | "DATETIME" | None:
                return Term(self.text(value), "STRING")
        raise Untranslatable(f"a value of the type {value.get('type')} has no counterpart")

    def file(self, value: dict[str, Any]) -> str:
        """A path. The bots write ``file://`` in front of it."""
        fixed = value.get("expression") if value.get("expression") is not None else value.get("string")
        if isinstance(fixed, str):
            if fixed.startswith("repository:"):
                raise Untranslatable("a file of the Control Room's repository is used")
            path = re.sub(r"^file://", "", fixed)
            path = path[1:] if re.match(r"/[A-Za-z]:", path) else path
            return self.join(path) if value.get("expression") is not None else quote(path)
        return self.text(value)

    # References

    def variable(self, name: str, package: str = "") -> Term:
        return self.term(_Reference(f"{package}:{name}" if package else name, (), ""))

    def term(self, reference: _Reference) -> Term:
        term = self._named(reference.name)
        for bracket, inner in reference.path:
            term = self._entry(term, bracket, inner, reference.name)
        return self._call(term, reference.function) if reference.function else term

    def _named(self, name: str) -> Term:
        if name in self.variables:
            term = self.variables[name]
            if term.kind in ("CREDENTIAL", "WINDOW"):
                raise Untranslatable(f"the {term.kind.lower()} variable '{name}' is used as a value")
            self.used.add(name)
            return term
        match name:
            case "System:Date":
                self.notes.append("The date and time are those of the start of the execution, not of the moment.")
                return Term("run.startedAt", "DATETIME")
            case "System:AATaskName":
                return Term(quote(self._bot_name), "STRING")
            case "System:Machine" | "System:AAControlRoom":
                self.notes.append(f"'{name.removeprefix('System:')}' is empty here: a workflow does not know on which "
                                  "machine it runs. The execution's page shows the worker of every activity.")
                return Term("''", "STRING")
        if ":" in name:
            raise Untranslatable(f"the value '{name[:80]}' comes from the machine or a package and does not exist here")
        raise Untranslatable(f"'{name[:80]}' is not a variable of the bot; it may be a global value, which becomes a "
                             "configuration entry here")

    def _entry(self, term: Term, bracket: str, inner: str, name: str) -> Term:
        if bracket == "{":
            if term.kind not in ("OBJECT", "RECORD", "ANY"):
                raise Untranslatable(f"'{name}' has no fields")
            return Term(f"{term.source}[{self.join(inner)}]", "ANY")
        index = whole(self.number({"expression": inner}))
        if term.kind == "RECORD":  # a row: its values in the order of the columns
            return Term(_column(term.source, index), "ANY")
        if term.kind not in ("LIST", "ANY"):
            raise Untranslatable(f"'{name}' is no list")
        # A second index means a column of a table's row.
        if re.search(r"\]$", term.source) and term.kind == "ANY":
            return Term(_column(term.source, index), "ANY")
        return Term(f"{term.source}[{index}]", "ANY")

    def _call(self, term: Term, function: str) -> Term:
        match function:
            case "Number:toString" | "Boolean:toString" | "Datetime:toString" | "String:assign":
                return Term(term.text(), "STRING")
            case "String:toNumber":
                return Term(f"double({term.text()})", "NUMBER")
            case "String:length":
                return Term(f"double(size({term.text()}))", "NUMBER")
            case "String:trim" | "String:lowercase" | "String:uppercase":
                method = {"trim": "trim", "lowercase": "lower", "uppercase": "upper"}[function.partition(":")[2]]
                return Term(f"{member(term.text())}.{method}()", "STRING")
            case "List:listSize" | "DataTable:getNumberOfRows":
                return Term(f"double(size({term.list()}))", "NUMBER")
        raise Untranslatable(f"the function '{function}' inside a value has no counterpart")


def _column(row: str, index: str) -> str:
    """The value of a row at a position: rows are objects whose fields keep the order of the columns."""
    return f"{row}.map({KEY}, {row}[{KEY}])[{index}]"


def member(source: str) -> str:
    """The expression so that a function can be called on it."""
    simple = re.fullmatch(r"[A-Za-z_][\w.]*(?:\[[^\[\]]*\])*|'(?:[^'\\]|\\.)*'|\w+\([^()]*\)", source)
    return source if simple else f"({source})"
