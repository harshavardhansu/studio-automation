"""Structural comparison of two workflow definitions, for version comparison in the Studio."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Annotated, Any, ClassVar, Literal

from pydantic import ConfigDict, Field

from studio.workflow.definition import Connection, Node, WorkflowDefinition, content_hash, text_order, to_json
from studio.workflow.expressions import abbreviate
from studio.workflow.values import JSON_FIELDS


@dataclass(frozen=True)
class FieldChange:
    field: str
    from_: Annotated[str | None, Field(alias="from")]
    to: str | None


@dataclass(frozen=True)
class Change:
    """``area`` is NODE, CONNECTION, ARGUMENT, VARIABLE, PARAMETER, CREDENTIAL, DESCRIPTION, SETTINGS or PERMISSIONS.

    ``key`` is the node id, the connection (``source:port → target``) or the declared name.
    """

    kind: Literal["ADDED", "REMOVED", "CHANGED"]
    area: str
    key: str
    label: str
    fields: list[FieldChange] = field(default_factory=list)


@dataclass(frozen=True)
class Comparison:
    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    changes: list[Change]
    layout_changed: bool  # positions never affect behaviour
    from_hash: str
    to_hash: str

    @property
    def identical(self) -> bool:
        return not self.changes and not self.layout_changed


def compare(old: WorkflowDefinition, new: WorkflowDefinition) -> Comparison:
    changes: list[Change] = []
    if old.description != new.description:
        changes.append(Change("CHANGED", "DESCRIPTION", "description", "Description", [
            FieldChange("description", abbreviate(old.description, 300), abbreviate(new.description, 300))]))

    def named(item: Any) -> str:
        return str(item.name)

    changes += _by_key("ARGUMENT", old.arguments, new.arguments, named, lambda a: f"{a.name} ({a.direction})")
    changes += _by_key("VARIABLE", old.variables, new.variables, named, named)
    changes += _by_key("PARAMETER", old.parameters, new.parameters, named, named)
    changes += _by_key("CREDENTIAL", old.credentials, new.credentials, named, named)
    for area, before, after in (("SETTINGS", old.settings, new.settings),
                                ("PERMISSIONS", old.permissions, new.permissions)):
        if before != after:
            changes.append(Change("CHANGED", area, area.lower(), area.capitalize(), _fields(before, after)))
    changes += _by_key("NODE", old.nodes, new.nodes, lambda n: n.key, lambda n: f"{n.display_name} ({n.type})")

    names = {n.key: n.display_name for n in (*reversed(old.nodes), *reversed(new.nodes))}

    def connection_label(c: Connection) -> str:
        return f"{names.get(c.source, c.source)} [{c.source_port}] → {names.get(c.target, c.target)}"

    changes += _by_key("CONNECTION", old.connections, new.connections,
                       lambda c: f"{c.source}:{c.source_port} → {c.target}", connection_label)
    return Comparison(changes, old.layout != new.layout, content_hash(old), content_hash(new))


def _by_key(area: str, old: Iterable[Any], new: Iterable[Any], key: Callable[[Any], str],
            label: Callable[[Any], str]) -> list[Change]:
    before = {key(item): item for item in reversed(list(old))}
    after = {key(item): item for item in reversed(list(new))}
    changes: list[Change] = []
    for k in sorted(before, key=text_order):
        if k not in after:
            changes.append(Change("REMOVED", area, k, label(before[k])))
        elif to_json(before[k]) != to_json(after[k]):  # as text: 1, 1.0 and true are different settings
            changes.append(Change("CHANGED", area, k, label(after[k]), _fields(before[k], after[k])))
    changes += [Change("ADDED", area, k, label(after[k])) for k in sorted(after, key=text_order) if k not in before]
    return changes


def _fields(old: Any, new: Any) -> list[FieldChange]:
    """Field-level differences, one level deep; nested values are compared as JSON text."""
    before, after = _flatten(old), _flatten(new)
    found = ((k, _render(before.get(k)), _render(after.get(k))) for k in sorted({*before, *after}, key=text_order))
    return [FieldChange(k, a, b) for k, a, b in found if a != b]


def _flatten(part: Any) -> dict[str, Any]:
    if isinstance(part, Node):
        return {"label": part.label, "type": part.type, "errorPolicy": part.error_policy,
                **{f"config.{k}": v for k, v in part.config.items()}}
    return {info.alias or name: getattr(part, name) for name, info in type(part).model_fields.items()}


def _render(value: Any) -> str | None:
    if value is None:
        return None
    return abbreviate(value if isinstance(value, str) else to_json(value), 300)
