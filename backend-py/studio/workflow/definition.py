"""The canonical, versioned workflow definition and its JSON form.

This is the single source of truth for what a workflow does; the Studio edits it and the engine
interprets it. Semantics live in ``nodes`` and ``connections``; ``layout`` only records where the
Studio draws each node.

The canonical JSON sorts nodes, connections and configuration keys, so the same workflow always
gives the same text and hash. Hashes equal those the Java backend stored for published versions.
"""

import hashlib
import json
from collections.abc import Iterable
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, model_validator
from pydantic.alias_generators import to_camel

from studio.workflow.cel.values import double_text
from studio.workflow.values import DataType, normalize

SCHEMA_VERSION = "1.0"
MAX_BYTES = 1_000_000
MAX_NODES = 500


class InvalidDefinition(Exception):
    """A definition that could not be read at all (not JSON, wrong shape or too large)."""


def text_order(text: str) -> bytes:
    """Sort key giving Java's string order, which published hashes depend on."""
    return text.encode("utf-16-be", "surrogatepass")


def _sorted_config(config: dict[str, Any]) -> dict[str, Any]:
    plain = normalize(config)
    return {key: plain[key] for key in sorted(plain, key=text_order)}


class _Part(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", alias_generator=to_camel)

    @model_validator(mode="before")
    @classmethod
    def _null_means_default(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        known = {f.alias for f in cls.model_fields.values()}
        return {k: v for k, v in data.items() if v is not None or k not in known}


class Argument(_Part):
    """IN arguments are supplied by the caller and read-only. OUT arguments are set by End.

    ``constraint`` is an optional boolean expression over ``value`` that inputs must satisfy.
    """

    name: str | None = None
    direction: Literal["IN", "OUT"] = "IN"
    type: DataType = DataType.ANY
    required: bool
    default_value: Annotated[Any, AfterValidator(normalize)] = None
    constraint: str = ""
    description: str = ""


class Variable(_Part):
    """``initial_value`` is an optional expression."""

    name: str | None = None
    type: DataType = DataType.ANY
    initial_value: str = ""
    description: str = ""


class Parameter(_Part):
    """Bound to a tenant configuration key and read in expressions as ``params.<name>``."""

    name: str | None = None
    type: DataType = DataType.ANY
    config_key: str | None = None
    description: str = ""


class Credential(_Part):
    """A named reference to a credential in the secret store. Definitions never contain secret values."""

    name: str | None = None
    description: str = ""


class Settings(_Part):
    """``timeout_seconds`` limits a whole execution."""

    timeout_seconds: int | None = None


class Permissions(_Part):
    """Roles allowed to start executions (empty: anyone allowed to run the automation)."""

    runner_role_ids: tuple[UUID, ...] = ()


class RetryPolicy(_Part):
    """Waits ``initial_interval_seconds * backoff_coefficient ** (attempt - 1)`` between attempts."""

    max_attempts: int
    initial_interval_seconds: int
    backoff_coefficient: float


class ErrorPolicy(_Part):
    timeout_seconds: int | None = None
    retry: RetryPolicy | None = None


class Node(_Part):
    """An activity. ``config`` holds its settings as described by the activity catalog."""

    id: str | None = None
    type: str | None = None
    label: str = ""
    config: Annotated[dict[str, Any], AfterValidator(_sorted_config)] = {}
    error_policy: ErrorPolicy | None = None

    @property
    def key(self) -> str:
        """The id; every node that was read has one."""
        assert self.id is not None
        return self.id

    @property
    def display_name(self) -> str:
        """The label, or the type when no label is set; for messages."""
        return self.label if self.label.strip() else self.type or ""

    def text(self, field: str) -> str:
        """A text setting, or "" when it is missing or not text."""
        value = self.config.get(field)
        return value if isinstance(value, str) else ""

    def integer(self, field: str) -> int | None:
        value = self.config.get(field)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def entries(self, field: str) -> list[dict[str, Any]]:
        """The objects in a list setting."""
        value = self.config.get(field)
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    def mapping(self, field: str) -> dict[str, str]:
        """A setting that maps names to text; other values are skipped."""
        value = self.config.get(field)
        return {k: v for k, v in value.items() if isinstance(v, str)} if isinstance(value, dict) else {}


class Connection(_Part):
    """Control flow from an output port of one node to another node."""

    source: str = ""
    source_port: str = ""
    target: str = ""


class Position(_Part):
    x: float
    y: float


class WorkflowDefinition(_Part):
    schema_version: str | None = None
    description: str = ""
    arguments: tuple[Argument, ...] = ()
    variables: tuple[Variable, ...] = ()
    parameters: tuple[Parameter, ...] = ()
    credentials: tuple[Credential, ...] = ()
    settings: Settings = Settings()
    permissions: Permissions = Permissions()
    nodes: tuple[Node, ...] = ()
    connections: tuple[Connection, ...] = ()
    layout: dict[str, Position] = {}

    @property
    def inputs(self) -> list[Argument]:
        return [a for a in self.arguments if a.direction == "IN"]

    @property
    def outputs(self) -> list[Argument]:
        return [a for a in self.arguments if a.direction == "OUT"]

    @property
    def calls(self) -> list[tuple[UUID, int]]:
        """The workflows this one may start, with their versions: sub-workflows and the tools of AI agents."""
        entries = [entry for n in self.nodes for entry in
                   ([n.config] if n.type == "invokeWorkflow" else n.entries("tools") if n.type == "aiAgent" else [])]
        return list(dict.fromkeys((UUID(str(e.get("automationId"))), int(e.get("version") or 0)) for e in entries))

    @classmethod
    def starter(cls) -> Self:
        """A new workflow: Start connected to End."""
        return cls.model_validate({
            "schemaVersion": SCHEMA_VERSION,
            "nodes": [{"id": "start", "type": "start", "label": "Start"},
                      {"id": "end", "type": "end", "label": "End", "config": {"outputs": {}}}],
            "connections": [{"source": "start", "sourcePort": "next", "target": "end"}],
            "layout": {"start": {"x": 80, "y": 200}, "end": {"x": 400, "y": 200}}})


# Reading

def _location(path: tuple[int | str, ...]) -> str:
    text = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in path)
    return f" (at {text.removeprefix('.')})" if text else ""



def read_definition(source: str | dict[str, Any] | None) -> WorkflowDefinition:
    """Reads JSON text or an already parsed JSON object."""
    if source is None or source == "":
        raise InvalidDefinition("The workflow definition is empty.")
    if isinstance(source, str):
        if len(source.encode("utf-8", "surrogatepass")) > MAX_BYTES:
            raise InvalidDefinition("The workflow definition is larger than 1 MB.")
        try:
            data = json.loads(source)
        except (ValueError, RecursionError) as e:
            raise InvalidDefinition(f"The workflow definition is not valid JSON: {e}") from None
    else:
        data = source
    if not isinstance(data, dict):
        raise InvalidDefinition("The workflow definition must be a JSON object.")
    try:
        definition = WorkflowDefinition.model_validate(data)
    except ValidationError as e:
        error = e.errors()[0]
        if error["type"] == "extra_forbidden":
            message = f"unknown property '{error['loc'][-1]}'"
        else:
            message = error["msg"].removeprefix("Value error, ")
        raise InvalidDefinition(f"The workflow definition is not valid: {message}{_location(error['loc'])}") from None
    except RecursionError:
        raise InvalidDefinition("The workflow definition is nested too deeply.") from None
    if definition.schema_version != SCHEMA_VERSION:
        raise InvalidDefinition(f"Unsupported schemaVersion '{definition.schema_version or 'null'}'; this platform "
                                f"reads {SCHEMA_VERSION}.")
    if len(definition.nodes) > MAX_NODES:
        raise InvalidDefinition(f"A workflow may have at most {MAX_NODES} activities.")
    if any(n.id is None or n.type is None for n in definition.nodes):
        raise InvalidDefinition("Every activity needs an id and a type.")
    if any(c.model_fields_set != {"source", "source_port", "target"} for c in definition.connections):
        raise InvalidDefinition("Every connection needs source, sourcePort and target.")
    try:
        size = len(canonical(definition).encode())
    except UnicodeEncodeError:
        raise InvalidDefinition("The workflow definition contains text that is not valid Unicode.") from None
    except RecursionError:
        raise InvalidDefinition("The workflow definition is nested too deeply.") from None
    if size > MAX_BYTES:
        raise InvalidDefinition("The workflow definition is larger than 1 MB.")
    return definition


# Writing

_ESCAPES = {ord('"'): '\\"', ord("\\"): "\\\\", 8: "\\b", 9: "\\t", 10: "\\n", 12: "\\f", 13: "\\r"}
_ESCAPES = {**{i: f"\\u{i:04X}" for i in range(32)}, **_ESCAPES}


def _scalar(value: Any, plain_numbers: bool) -> str:
    match value:
        case None:
            return "null"
        case bool():
            return "true" if value else "false"
        case str():
            return f'"{value.translate(_ESCAPES)}"'
        case float() if plain_numbers and value.is_integer():
            return f"{int(value)}.0"
        case float():
            return double_text(value)
    return str(value)


def _items(value: Any) -> Iterable[tuple[str, Any]]:
    """The properties to write: model fields in declaration order without nulls, other objects by key."""
    if isinstance(value, _Part):
        return ((field.alias or name, item) for name, field in type(value).model_fields.items()
                if (item := getattr(value, name)) is not None)
    return ((key, value[key]) for key in sorted(value, key=text_order))


def to_json(value: Any, pretty: bool = False, plain_numbers: bool = False, indent: str = "") -> str:
    """Canonical JSON text. ``pretty`` indents it for people; the content is the same."""
    inner = indent + "  "
    if isinstance(value, _Part | dict):
        colon = " : " if pretty else ":"
        parts = [_scalar(key, False) + colon + to_json(item, pretty, plain_numbers, inner)
                 for key, item in _items(value)]
        if not pretty:
            return "{" + ",".join(parts) + "}"
        return "{\n" + ",\n".join(inner + p for p in parts) + f"\n{indent}}}" if parts else "{ }"
    if isinstance(value, list | tuple):
        # Pretty lists stay on one line; only the objects inside them are indented.
        parts = [to_json(item, pretty, plain_numbers, indent) for item in value]
        if not pretty:
            return "[" + ",".join(parts) + "]"
        return "[ " + ", ".join(parts) + " ]" if parts else "[ ]"
    if isinstance(value, UUID):
        value = str(value)
    return _scalar(value, plain_numbers)


def _in_order(d: WorkflowDefinition) -> WorkflowDefinition:
    return d.model_copy(update={
        "nodes": tuple(sorted(d.nodes, key=lambda n: text_order(n.key))),
        "connections": tuple(sorted(d.connections, key=lambda c: (
            text_order(c.source), text_order(c.source_port), text_order(c.target))))})


def canonical(definition: WorkflowDefinition) -> str:
    """Canonical compact JSON; the text that is hashed."""
    return to_json(_in_order(definition))


def storage_json(definition: WorkflowDefinition) -> str:
    """For ``jsonb`` columns. PostgreSQL would turn 1.0E7 into an integer, so numbers have no exponent there."""
    return to_json(_in_order(definition), plain_numbers=True)


def pretty(definition: WorkflowDefinition) -> str:
    """Canonical JSON, indented for people (exports)."""
    return to_json(_in_order(definition), pretty=True) + "\n"


def to_tree(definition: WorkflowDefinition) -> dict[str, Any]:
    """The canonical definition as JSON values, for API responses."""
    tree: dict[str, Any] = json.loads(canonical(definition))
    return tree


def content_hash(definition: WorkflowDefinition) -> str:
    """SHA-256 of the canonical JSON, hex encoded."""
    return hashlib.sha256(canonical(definition).encode()).hexdigest()
