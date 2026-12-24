"""Rebuilds a bot of Automation Anywhere as a workflow of this platform.

Every line of the bot gets a result: converted, converted but to be checked, left out with the reason, or
an open point that a person has to complete. Nothing is dropped silently, and a workflow with open points
cannot be published. ``rules`` holds the rules for the single actions.
"""

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from studio.migration.internal.a360 import REMOVED, Action, Bot, actions
from studio.migration.internal.builder import Item, Names, emit, goes_on
from studio.migration.internal.expressions import (
    DATA_TYPES,
    ENTRY,
    INDEX,
    KEY,
    KINDS,
    Kind,
    Term,
    Translator,
    Untranslatable,
    quote,
)
from studio.migration.internal.registry import Compatibility, Entry, assess
from studio.shared.models import ApiModel
from studio.workflow import SCHEMA_VERSION, DataType

Result = Literal["CONVERTED", "CHECK", "LEFT_OUT", "OPEN"]
Handler = Callable[["Converter", Action], None]
MAX_ASSIGNMENTS = 20
# Attributes that name a variable which the action changes.
_CHANGED = ("sourceList", "sourceMap", "table", "toTable")


class ActionReport(ApiModel):
    """What became of one line of the bot. ``node_id``: the activity that stands for it."""

    line: int
    depth: int
    feature: str
    title: str
    compatibility: Compatibility
    result: Result
    note: str
    node_id: str | None


class Need(ApiModel):
    """Something outside the workflow it needs: a connection, a credential or another migrated bot. ``key`` says
    what the bot used; ``name`` what it is called here."""

    key: str
    kind: Literal["CONNECTION", "CREDENTIAL", "BOT"]
    name: str
    purpose: str


@dataclass(frozen=True)
class Child:
    """A bot of the same project that others call. ``inputs`` and ``outputs``: the names here by those there.
    ``version`` is None until it is published."""

    automation_id: str
    version: int | None
    inputs: Mapping[str, tuple[str, DataType]]
    outputs: Mapping[str, tuple[str, DataType]]


@dataclass
class Conversion:
    definition: dict[str, Any]
    report: list[ActionReport]
    needs: list[Need]
    inputs: dict[str, tuple[str, DataType]]
    outputs: dict[str, tuple[str, DataType]]


@dataclass
class Book:
    """An open Excel or CSV file: where it is, and the variable that holds its content."""

    path: str
    sheet: str
    header: bool
    variable: str
    changed: bool = False


@dataclass
class _Current:
    notes: list[str] = field(default_factory=list)
    skipped: str | None = None


def plain(value: dict[str, Any]) -> Any:
    """The fixed content of a typed value."""
    match value.get("type"):
        case "NUMBER":
            try:
                return float(str(value.get("number") or 0).replace(",", ""))
            except ValueError:
                return 0.0
        case "BOOLEAN":
            return str(value.get("boolean")).lower() == "true"
        case "LIST":
            return [plain(v) for v in value.get("list") or [] if isinstance(v, dict)]
        case "DICTIONARY":
            return {str(e.get("key")): plain(e.get("value") or {}) for e in value.get("dictionary") or []
                    if isinstance(e, dict)}
        case "RECORD":
            return _row((value.get("record") or {}).get("schema"), (value.get("record") or {}).get("values"))
        case "TABLE":
            table = value.get("table") or {}
            rows = [_row(table.get("schema"), r.get("values")) for r in table.get("rows") or [] if isinstance(r, dict)]
            return [r for r in rows if any(v not in ("", None) for v in r.values())]
        case "FILE":
            return re.sub(r"^file://(?:/(?=[A-Za-z]:))?", "", str(value.get("string") or ""))
    return str(value.get("string") or "")


def _row(schema: Any, values: Any) -> dict[str, Any]:
    columns = [c.get("name") if isinstance(c, dict) else None for c in schema or []]
    return {str(columns[i] if i < len(columns) and columns[i] else f"column{i + 1}"): plain(v)
            for i, v in enumerate(values or []) if isinstance(v, dict)}


def literal_source(value: Any) -> str:
    """A fixed value as an expression."""
    match value:
        case None:
            return "null"
        case bool():
            return "true" if value else "false"
        case str():
            return quote(value)
        case list():
            return "[" + ", ".join(map(literal_source, value)) + "]"
        case dict():
            return "{" + ", ".join(f"{quote(k)}: {literal_source(v)}" for k, v in value.items()) + "}"
    return repr(value)


def title(action: Action) -> str:
    """The action in words, such as 'Excel MS: get single cell'."""
    command = action.command.rsplit(".", 1)[-1] if "." in action.command else action.command
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|_", " ", command).lower().strip()
    package = action.package.replace("_", " ")
    return f"{package}: {words}" if words != package.lower() else package


def _labelled(label: str, step: str) -> str:
    """What an activity does, then the step of the bot it belongs to, as far as there is room."""
    label = label if len(label) <= 70 else label[:69] + "…"
    return f"{label} ({step})"[:100] if step and len(label) < 60 else label


def described(action: Action) -> str:
    """The settings of an action for people."""
    lines = []
    for attribute in action.node.get("attributes") or []:
        value = attribute.get("value") or {}
        if value.get("type") == "UIOBJECT":
            ui = value.get("uiObject") or {}
            criteria = {k: literal_or_expression(c.get("value") or {}) for k, c in (ui.get("criteria") or {}).items()
                        if isinstance(c, dict) and c.get("enabled")}
            text = f"{ui.get('technologyType')} {ui.get('controlType')}: {json.dumps(criteria, ensure_ascii=False)}"
        else:
            text = literal_or_expression(value) or json.dumps(
                {k: v for k, v in value.items() if k != "type"}, ensure_ascii=False)
        if text and text != "{}":
            lines.append(f"{attribute.get('name')} = {text[:600]}")
        lines += [f"  {a.get('name')} = {literal_or_expression(a.get('value') or {})[:300]}"
                  for a in attribute.get("attributes") or []]
    if isinstance(target := action.node.get("returnTo"), dict) and target.get("variableName"):
        lines.append(f"result in {target['variableName']}")
    return f"{action.key}\n" + "\n".join(lines)


def literal_or_expression(value: dict[str, Any]) -> str:
    for name in ("expression", "string", "number", "boolean", "variableName"):
        if value.get(name) is not None:
            return str(value[name])
    return ""


class Converter:
    """``children``: the other bots of the project by path. ``mappings``: names chosen for connections and
    credentials, by what the bot used. ``zone``: the time zone for dates as text."""

    handlers: dict[str, Handler] = {}  # noqa: RUF012  (filled by ``rules``)

    def __init__(self, bot: Bot, children: Mapping[str, Child] | None = None, mappings: Mapping[str, str] | None = None,
                 zone: str = "UTC") -> None:
        self.bot = bot
        self.children = children or {}
        self.zone = zone
        self.actions = actions(bot.content)
        self.items: list[Item] = []
        self.needs: dict[str, Need] = {}
        self.names = Names(KEY, INDEX, ENTRY, "run", "params")
        self.books: dict[str, Book] = {}
        self.titles: list[str] = []
        self.arguments: list[dict[str, Any]] = []
        self.variables: list[dict[str, Any]] = []
        self.credentials: list[str] = []
        self.credential_variables: dict[str, dict[str, Any]] = {}
        self.inputs: dict[str, tuple[str, DataType]] = {}
        self.outputs: dict[str, tuple[str, DataType]] = {}
        self.browser_windows = self._browser_windows()
        self._mappings = mappings or {}
        self._helpers: dict[str, str] = {}
        self._reports: dict[int, ActionReport] = {}
        self._nodes: dict[int, Item] = {}
        self._opened: dict[int, Item] = {}
        self._current = _Current()
        self._end: dict[str, str] = {}
        self._lost: list[str] = []
        self.translate = Translator(self._declare(), bot.name, zone)

    def convert(self) -> Conversion:
        if self._lost:
            note = (
                f"The bot held secrets as plain text in these variables: {', '.join(self._lost)}. They were not "
                "imported. Create credentials on the Credentials page and use them in the activities. Everybody who "
                "could open the bot could read these secrets, so change them."
            )
            self.items.append(Item(0, "openPoint", "Secrets in plain text", {"note": note}))
        self.run(self.actions)
        built = emit(self.items, self._end)
        for line, item in (self._nodes | self._opened).items():
            if line in self._reports:
                self._reports[line].node_id = item.id or None
        definition = {
            "schemaVersion": SCHEMA_VERSION, "arguments": self.arguments, "variables": self.variables, **built,
            "description": f"Migrated from Automation Anywhere: {self.bot.path}"[:4000],
            **({"credentials": [{"name": c} for c in self.credentials]} if self.credentials else {})}
        return Conversion(definition, [self._reports[line] for line in sorted(self._reports)],
                          list(self.needs.values()), self.inputs, self.outputs)

    # Actions

    def run(self, found: Iterable[Action]) -> None:
        for action in found:
            self._one(action)

    def inside(self, found: Iterable[Action], begin: Callable[[], None] | None = None) -> list[Item]:
        """The activities of a nested body. ``begin`` adds something before them."""
        def body() -> None:
            if begin:
                begin()
            self.run(found)

        return self.collect(body)

    def collect(self, work: Callable[[], None]) -> list[Item]:
        outer, self.items = self.items, []
        try:
            work()
            return self.items
        finally:
            self.items = outer

    def _one(self, action: Action) -> None:
        entry = assess(action.key)
        if action.disabled or not goes_on(self.items):
            self._leave_out(action, "Disabled in the bot." if action.disabled else
                            "Never reached: the path ends before.")
            return
        outer, self._current = self._current, _Current()
        begin = len(self.items)
        try:
            handler = self.handlers.get(action.key)
            if handler is None:
                raise Untranslatable(entry.reason)
            handler(self, action)
            if action.line in self._opened:
                return  # a part of it is to be built by a person
            notes = self._current.notes + self.translate.notes
            result: Result = "LEFT_OUT" if self._current.skipped else "CHECK" if notes or (
                entry.compatibility == "REQUIRES_MANUAL_REVIEW") else "CONVERTED"
            self.report(action, entry, result, self._current.skipped or " ".join(dict.fromkeys(notes)) or entry.reason)
        except Untranslatable as problem:
            del self.items[begin:]
            self.open(action, str(problem), entry)
            # What stands inside is converted all the same, so a person only completes the frame.
            self.run((*action.children, *action.branches))
        finally:
            self.translate.notes.clear()
            self._current = outer

    def report(self, action: Action, entry: Entry, result: Result, note: str) -> None:
        """What became of a line. An open point stays one, whatever else was built for the line."""
        if action.line in self._opened and result != "OPEN":
            return
        self._reports[action.line] = ActionReport(
            line=action.line, depth=action.depth, feature=action.key, title=title(action),
            compatibility=entry.compatibility, result=result, note=note, node_id=None)
        if self.items and result != "LEFT_OUT":
            self._nodes.setdefault(action.line, self.items[-1])

    def _leave_out(self, action: Action, reason: str) -> None:
        for each in action.every():
            self.report(each, assess(each.key), "LEFT_OUT", reason)

    def open(self, action: Action, reason: str, entry: Entry | None = None) -> None:
        """An open point in place of the action."""
        entry = entry or assess(action.key)
        reason = reason[:1].upper() + reason[1:].rstrip(".") + "."
        note = reason + (f" Use instead: {entry.target}." if entry.target and entry.target not in reason else "")
        self._opened[action.line] = self.add(
            action, "openPoint", title(action), {"note": note[:4000], "original": described(action)[:3500]})
        self.report(action, entry, "OPEN", note)

    def note(self, text: str) -> None:
        """Something a person should check after the conversion."""
        self._current.notes.append(text)

    def skip(self, reason: str) -> None:
        """The action has no activity of its own."""
        self._current.skipped = reason

    # Building

    def add(self, action: Action, type_: str, label: str, config: dict[str, Any], **bodies: list[Item]) -> Item:
        step = self.titles[-1] if self.titles else ""
        item = Item(action.line, type_, _labelled(label, step), config, bodies, step)
        self.items.append(item)
        self._nodes[action.line] = item
        return item

    def assign(self, action: Action, name: str, value: Term) -> None:
        """Stores a value in a variable of the bot."""
        target = self.translate.variables.get(name)
        if target is None:
            raise Untranslatable(f"the variable '{name}' is not declared in the bot")
        match target.kind:
            case "STRING":
                source = value.text()
            case "NUMBER":
                source = value.number()
            case "BOOLEAN":
                source = value.boolean()
            case "LIST":
                source = value.list()
            case "CREDENTIAL" | "WINDOW":
                raise Untranslatable(f"the {target.kind.lower()} variable '{name}' cannot be set")
            case _:
                source = value.source
        self.store(action, target.source, source)

    def store(self, action: Action, variable: str, source: str) -> None:
        """Sets a variable of the workflow. Consecutive assignments share an activity."""
        step, entry = self.titles[-1] if self.titles else "", {"variable": variable, "value": source}
        last = self.items[-1] if self.items else None
        if last and last.type == "assign" and last.title == step and len(last.config["assignments"]) < MAX_ASSIGNMENTS:
            last.config["assignments"].append(entry)
            names = dict.fromkeys(e["variable"] for e in last.config["assignments"])
            last.label = _labelled(f"Set {', '.join(names)}", step)
            self._nodes[action.line] = last
        else:
            self.add(action, "assign", f"Set {variable}", {"assignments": [entry]})

    def result(self, action: Action, value: Term) -> None:
        """Stores a value where the action wants its result."""
        self.assign(action, self.target(action), value)

    @staticmethod
    def target(action: Action) -> str:
        found = action.node.get("returnTo")
        if isinstance(found, dict) and found.get("variableName"):
            return str(found["variableName"])
        raise Untranslatable("the result is not stored in a variable")

    @staticmethod
    def has_target(action: Action) -> bool:
        return isinstance(action.node.get("returnTo"), dict) and bool(action.node["returnTo"].get("variableName"))

    def helper(self, name: str, type_: DataType) -> str:
        """A variable the bot does not have, for example for the result of a connector."""
        if name not in self._helpers:
            self._helpers[name] = self.names.new(name)
            self.variables.append({"name": self._helpers[name], "type": type_.value, "initialValue": "",
                                   "description": "Added by the migration."})
        return self._helpers[name]

    def operation(self, action: Action, connector: str, operation: str, inputs: dict[str, str], key: str,
                  suggestion: str, purpose: str, into: str = "", label: str = "") -> None:
        """An operation of a connector. ``into``: the helper variable for its result."""
        config = {"connector": connector, "connectorVersion": 1, "operation": operation, "inputs": inputs,
                  "connection": self.need("CONNECTION", key, suggestion, purpose)}
        if into:
            config["resultVariable"] = self.helper(into, DataType.OBJECT)
        self.add(action, "connectorOperation", label or title(action), config)

    def need(self, kind: Literal["CONNECTION", "CREDENTIAL", "BOT"], key: str, suggestion: str, purpose: str) -> str:
        if key not in self.needs:
            name = self._mappings.get(key) or Names().new(suggestion.lower())
            self.needs[key] = Need(key=key, kind=kind, name=name, purpose=purpose)
        return self.needs[key].name

    def credential(self, value: dict[str, Any], purpose: str) -> str:
        """The platform's credential for a credential of the Control Room; declared on the workflow."""
        name = str(value.get("variableName") or value.get("expression") or "").strip("$")
        found = value.get("credential") or self.credential_variables.get(name) or {}
        if not found.get("name"):
            raise Untranslatable("no credential is named")
        key = f"credential:{found.get('lockerName') or ''}/{found['name']}"
        return self.declared(self.need("CREDENTIAL", key, str(found["name"]), purpose))

    def declared(self, credential: str) -> str:
        if credential not in self.credentials:
            self.credentials.append(credential)
        return credential

    def end(self) -> dict[str, str]:
        return dict(self._end)

    # Declarations

    def _declare(self) -> dict[str, Term]:
        terms: dict[str, Term] = {}
        declared = [v for v in self.bot.content.get("variables") or [] if isinstance(v, dict) and v.get("name")]
        # The names of the arguments belong to the callers, so they come first and keep them if possible.
        arguments = {v["name"]: self.names.new(str(v["name"])) for v in declared if v.get("input") or v.get("output")}
        changed = self._changed()
        for v in declared:
            name, kind = str(v["name"]), KINDS.get(str(v.get("type")), "ANY")
            if v.get("type") == "SESSION":
                kind = "WINDOW"
            default = v.get("defaultValue") if isinstance(v.get("defaultValue"), dict) else {}
            assert isinstance(default, dict)
            if kind in ("CREDENTIAL", "WINDOW"):
                terms[name] = Term("", kind)
                if kind == "CREDENTIAL" and isinstance(default.get("credential"), dict):
                    self.credential_variables[name] = default["credential"]
                continue
            terms[name] = Term(self._variable(v, name, kind, default, arguments, name in changed), kind)
        return terms

    def _variable(self, v: dict[str, Any], name: str, kind: Kind, default: dict[str, Any], arguments: dict[str, str],
                  changed: bool) -> str:
        """Declares a variable, with arguments for what callers give and get. Returns its name in expressions."""
        type_, description = DATA_TYPES[kind], str(v.get("description") or "")[:1000]
        value = plain({"type": v.get("type"), **default}) if default else type_.default_value()
        if REMOVED in json.dumps(value):
            self._lost.append(name)
            value = type_.default_value()
        initial = "" if value in (None, "", 0.0, False, [], {}) else literal_source(value)
        if v.get("input"):
            self.arguments.append({"name": arguments[name], "direction": "IN", "type": type_.value, "required": False,
                                   "description": description, **({"defaultValue": value} if initial else {})})
            self.inputs[name] = (arguments[name], type_)
            if not changed and not v.get("output"):
                return arguments[name]
            initial = arguments[name]  # arguments are read-only, so the bot works on a copy
        ident = self.names.new(f"{name}Now" if v.get("input") else f"{name}Value" if v.get("output") else name)
        self.variables.append({"name": ident, "type": type_.value, "initialValue": initial, "description": description})
        if v.get("output"):
            out = self.names.new(f"{name}Out") if v.get("input") else arguments[name]
            self.arguments.append({"name": out, "direction": "OUT", "type": type_.value, "required": False,
                                   "description": description})
            self.outputs[name] = (out, type_)
            self._end[out] = ident
        return ident

    def _changed(self) -> set[str]:
        """The variables that some action sets."""
        found: set[str] = set()

        def targets(value: Any) -> None:
            if isinstance(value, dict):
                if value.get("type") == "VARIABLE" and value.get("variableName"):
                    found.add(str(value["variableName"]))
                for part in value.values():
                    targets(part)
            elif isinstance(value, list):
                for part in value:
                    targets(part)

        for top in self.actions:
            for action in top.every():
                targets(action.node.get("returnTo"))
                targets(action.node.get("returns"))
                for attribute in action.node.get("attributes") or []:
                    targets(attribute.get("returnTo"))
                    if attribute.get("name") in _CHANGED:
                        targets(attribute.get("value"))
        return found

    def _browser_windows(self) -> set[str]:
        """The window variables that stand for a browser."""
        found = set()
        for v in self.bot.content.get("variables") or []:
            window = ((v.get("defaultValue") or {}).get("window") or {}) if v.get("type") == "WINDOW" else {}
            if str(window.get("windowType")).startswith("BROWSER") or re.search(
                    r"chrome|edge|firefox", f"{window.get('class')} {window.get('path')}", re.IGNORECASE):
                found.add(str(v.get("name")))
        for top in self.actions:
            for action in top.every():
                value = action.value("uiObject")
                if (value.get("uiObject") or {}).get("technologyType") == "HTML":
                    found.add(str((value.get("uiObjectWindow") or {}).get("expression") or "").strip("$"))
        return found - {""}
