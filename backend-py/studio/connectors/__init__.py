"""Connector manifests (ADR-0011): what each connector needs and can do. Pure data and checks; the
implementations run on workers and are held to these manifests by a contract test."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from studio.shared.hosts import LOCAL_HOSTS

_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?|::1")

# Errors after which the next call fails most likely too: the system is down, refuses the sign-in, or asks for a
# break. After several in a row, the connection rests (ADR-0020). Every other answer shows that it works.
OUTAGES = frozenset({"ConnectionFailed", "SignInFailed", "ModelUnavailable", "RateLimited"})


@dataclass(frozen=True)
class Parameter:
    """A setting of a connection, or an input or output of an operation.

    ``literal`` inputs are fixed text in the workflow, never computed: an SQL statement built from
    data would let the data change its meaning.
    """

    name: str
    label: str
    type: str
    required: bool = False
    options: list[str] | None = None
    default: Any = None
    help: str | None = None
    min: int | None = None
    max: int | None = None
    multiline: bool = False
    literal: bool = False


@dataclass(frozen=True)
class Operation:
    """``repeatable``: running it twice has the same effect as once. ``changes``: it may change something
    in the other system. ``internal``: used by the platform itself, not offered in workflows."""

    name: str
    label: str
    description: str
    repeatable: bool
    changes: bool
    internal: bool
    inputs: dict[str, Parameter]
    outputs: dict[str, Parameter]


@dataclass(frozen=True)
class Connector:
    key: str
    name: str
    version: str
    config: dict[str, Parameter]
    credential_types: list[str]
    local_only: dict[str, list[str]]
    operations: dict[str, Operation]
    timeout_seconds: int  # when a workflow names no limit

    @property
    def major(self) -> int:
        return int(self.version.split(".")[0])

    @property
    def capability(self) -> str:
        return capability(self.key, self.major)

    def hosts(self, config: Mapping[str, Any]) -> list[str]:
        return [str(config[p.name]) for p in self.config.values() if p.type == "HOST" and config.get(p.name)]

    def check_config(self, given: Mapping[str, Any]) -> dict[str, Any]:
        """The settings with defaults filled in. ValueError names the first problem."""
        if unknown := set(given) - set(self.config):
            raise ValueError(f"{self.name} has no setting '{sorted(unknown)[0]}'")
        clean = {}
        for p in self.config.values():
            value = given.get(p.name)
            if isinstance(value, str):
                value = value.strip()
            if value in (None, ""):
                value = p.default
            if value is None:
                if p.required:
                    raise ValueError(f"{p.label} is required")
                continue
            clean[p.name] = _check_value(p, value)
        if not all(h in LOCAL_HOSTS for h in self.hosts(clean)):
            for name, values in self.local_only.items():
                if clean.get(name) in values:
                    raise ValueError(f"{self.config[name].label} '{clean[name]}' is allowed only for the worker's own "
                                     "machine")
        return clean


def capability(key: str, major: int) -> str:
    return f"connector:{key}:{major}"


def _check_value(p: Parameter, value: Any) -> Any:
    match p.type:
        case "INTEGER":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{p.label} must be a whole number")
            if (p.min is not None and value < p.min) or (p.max is not None and value > p.max):
                raise ValueError(f"{p.label} must be from {p.min} to {p.max}")
        case "DECIMAL":
            value = str(value)
            if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?", value):
                raise ValueError(f"{p.label} must be a number such as 4.50")
        case "HOST":
            value = str(value).lower()
            if not _HOST.fullmatch(value) or ".." in value:
                raise ValueError(f"{p.label} must be a host name, without scheme, port or path")
        case _:
            if not isinstance(value, str) or len(value) > (20_000 if p.multiline else 1000):
                raise ValueError(f"{p.label} must be text of reasonable length")
            if not p.multiline and not value.isprintable():
                raise ValueError(f"{p.label} must be a single line")
            if p.options and value not in p.options:
                raise ValueError(f"{p.label} must be one of {', '.join(p.options)}")
    return value


MANIFESTS: list[dict[str, Any]] = [
    json.loads(file.read_text(encoding="utf-8")) for file in sorted(Path(__file__).parent.glob("*.json"))]


def _parameters(items: list[dict[str, Any]]) -> dict[str, Parameter]:
    return {i["name"]: Parameter(**i) for i in items}


def parse(m: Mapping[str, Any]) -> Connector:
    return Connector(
        m["key"], m["name"], m["version"], _parameters(m["config"]), m["credentialTypes"], m["localOnly"],
        {o["name"]: Operation(o["name"], o["label"], o["description"], o["repeatable"], o["changes"],
                              o.get("internal", False), _parameters(o["inputs"]), _parameters(o["outputs"]))
         for o in m["operations"]}, m.get("timeoutSeconds", 30))


# Extensions add to both when the platform starts (see extensions.py).
CONNECTORS: dict[str, Connector] = {m["key"]: parse(m) for m in MANIFESTS}
