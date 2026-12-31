"""Workflows inside packages: what they need and do, and how they are fitted into a tenant. Pure functions.

In a package, a workflow calls another one of the package as ``package:<key>``.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from studio.connectors import CONNECTORS
from studio.shared.models import ApiModel
from studio.shared.words import many
from studio.workflow import ACTIVITIES

REFERENCE = "package:"
_SECRET = re.compile(
    r"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?token)['\"]?\s*[=:]\s*['\"]?[^\s'\"{}+]{8,}"
    r"|bearer\s+[a-z0-9._~+/-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY")


class Need(ApiModel):
    """Something the workflows expect. ``detail``: the connector of a connection, the type of a setting.
    ``ROLE``: the activity in which somebody has to choose who decides."""

    kind: str
    name: str
    detail: str = ""


def entries(definition: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """The settings of every activity, for changing them."""
    for node in definition.get("nodes", []):
        yield node.setdefault("config", {})


def _calls(definition: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for node in definition.get("nodes", []):
        config = node.get("config", {})
        if node.get("type") == "invokeWorkflow":
            yield config
        elif node.get("type") == "aiAgent":
            yield from config.get("tools") or []


def needs(definitions: Mapping[str, Mapping[str, Any]]) -> list[Need]:
    found: dict[tuple[str, str], Need] = {}

    def add(kind: str, name: Any, detail: str = "") -> None:
        if isinstance(name, str) and name.strip():
            found.setdefault((kind, name), Need(kind=kind, name=name, detail=detail))

    for definition in definitions.values():
        for node in definition.get("nodes", []):
            config = node.get("config", {})
            if node["type"] == "connectorOperation":
                add("CONNECTION", config.get("connection"), str(config.get("connector", "")))
            if node["type"] == "aiAgent":
                add("CONNECTION", config.get("connection"), "ai")
            add("CREDENTIAL", config.get("credential"))
            if node["type"] == "processDocument":
                add("DOCUMENT_TYPE", config.get("documentType"))
            if node["type"] == "desktopActions":
                add("APPLICATION", config.get("application"))
            if node["type"] == "humanApproval" or (node["type"] == "processDocument"
                                                   and config.get("review") != "never"):
                add("ROLE", str(node.get("label") or node["type"]))
        for p in definition.get("parameters", []):
            add("SETTING", p.get("configKey"), str(p.get("type", "")))
    order = ("CONNECTION", "CREDENTIAL", "SETTING", "DOCUMENT_TYPE", "APPLICATION", "ROLE")
    return sorted(found.values(), key=lambda n: (order.index(n.kind), n.name))


def effects(definitions: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """What the workflows can do to other systems, for the person who decides about the installation."""
    found: dict[str, None] = {}
    for definition in definitions.values():
        for node in definition.get("nodes", []):
            config, kind = node.get("config", {}), node["type"]
            if kind == "connectorOperation" and (connector := CONNECTORS.get(str(config.get("connector")))):
                operation = connector.operations.get(str(config.get("operation")))
                if operation:
                    verb = "Changes something" if operation.changes else "Reads"
                    found[f"{verb} with {connector.name}: {operation.label}"] = None
            elif kind == "httpRequest":
                found[f"Sends a {config.get('method', 'GET')} request to {_host(config.get('url'))}"] = None
            elif kind == "browserActions":
                found[f"Works in a browser on {_host(config.get('startUrl'))}"] = None
            elif kind == "desktopActions":
                found[f"Works in the Windows application '{config.get('application')}'"] = None
            elif kind == "aiAgent":
                found[f"Lets an AI model choose among {many(len(config.get('tools') or []), 'workflow')}"] = None
            elif kind == "processDocument":
                found["Reads documents"] = None
    return sorted(found)


def _host(expression: Any) -> str:
    """The server in a fixed address. Everything else is only known when the workflow runs."""
    match = re.fullmatch(r"\s*'(https?://[^'{}]+)'\s*", str(expression or ""))
    host = urlsplit(match.group(1)).hostname if match else None
    return host or "an address that is computed"


def unknown_parts(definitions: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Activities and connectors this platform does not have."""
    missing: dict[str, None] = {}
    for definition in definitions.values():
        for node in definition.get("nodes", []):
            config = node.get("config", {})
            if node["type"] not in ACTIVITIES:
                missing[f"the activity '{node['type']}'"] = None
            elif node["type"] == "connectorOperation":
                key = str(config.get("connector"))
                have = CONNECTORS.get(key)
                if have is None or have.major != config.get("connectorVersion"):
                    missing[f"the connector '{key}' version {config.get('connectorVersion')}"] = None
    return list(missing)


def ordered(definitions: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Keys so that every workflow comes after those it calls. ValueError for a circle."""
    done: list[str] = []

    def visit(key: str, path: tuple[str, ...]) -> None:
        if key in path:
            raise ValueError(f"The workflows call each other in a circle: {' > '.join((*path, key))}")
        if key not in done:
            for call in _calls(definitions[key]):
                if str(call.get("automationId", "")).startswith(REFERENCE):
                    visit(str(call["automationId"]).removeprefix(REFERENCE), (*path, key))
            done.append(key)

    for key in definitions:
        visit(key, ())
    return done


def fitted(definition: Mapping[str, Any], names: Mapping[str, Mapping[str, str]],
           place: Callable[[str], tuple[UUID, int] | None]) -> dict[str, Any]:
    """A copy with the tenant's names, and with calls to the installed workflows. ``place`` says where a called
    workflow is; a call of one that is not published becomes an open point."""
    result: dict[str, Any] = _copy(definition)
    connections, credentials = names.get("connections", {}), names.get("credentials", {})
    settings = names.get("settings", {})
    for config in entries(result):
        for field, known in (("connection", connections), ("credential", credentials)):
            if isinstance(config.get(field), str):
                config[field] = known.get(config[field], config[field])
    for c in result.get("credentials", []):
        c["name"] = credentials.get(c["name"], c["name"])
    for p in result.get("parameters", []):
        p["configKey"] = settings.get(p.get("configKey"), p.get("configKey"))
    for node in result.get("nodes", []):
        config = node["config"]
        for call in [config] if node["type"] == "invokeWorkflow" else config.get("tools") or [] \
                if node["type"] == "aiAgent" else []:
            key = str(call.get("automationId", ""))
            if not key.startswith(REFERENCE):
                continue
            target = place(key.removeprefix(REFERENCE))
            if target:
                call["automationId"], call["version"] = str(target[0]), target[1]
            elif node["type"] == "invokeWorkflow":
                node["type"], node["config"] = "openPoint", {
                    "note": f"Publish the workflow '{key.removeprefix(REFERENCE)}' of this package, then run it here.",
                    "original": "Run sub-workflow"}
                node.pop("errorPolicy", None)
    return result


def _copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _copy(v) for k, v in value.items()}
    return [_copy(v) for v in value] if isinstance(value, list | tuple) else value


def secrets(definition: Any, path: str = "") -> list[str]:
    """Places that look as if they held a password or key in plain text."""
    if isinstance(definition, Mapping):
        return [p for k, v in definition.items() for p in secrets(v, f"{path}.{k}" if path else str(k))]
    if isinstance(definition, list):
        return [p for i, v in enumerate(definition) for p in secrets(v, f"{path}[{i}]")]
    return [path] if isinstance(definition, str) and _SECRET.search(definition) else []
