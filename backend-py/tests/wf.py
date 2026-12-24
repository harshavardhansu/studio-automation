"""Test helper: builds workflow definitions as JSON and reads them through the real codec."""

import json
from typing import Any, Self
from uuid import UUID

from studio.workflow import SubWorkflow, WorkflowDefinition, read_definition


class Wf:
    def __init__(self) -> None:
        self.arguments: list[dict[str, Any]] = []
        self.variables: list[dict[str, Any]] = []
        self.parameters: list[dict[str, Any]] = []
        self.credentials: list[dict[str, Any]] = []
        self.nodes: list[dict[str, Any]] = []
        self.connections: list[dict[str, Any]] = []

    def arg(self, name: str, type_: str, required: bool = True, constraint: str | None = None) -> Self:
        self.arguments.append({"name": name, "direction": "IN", "type": type_, "required": required,
                               **({"constraint": constraint} if constraint else {})})
        return self

    def out(self, name: str, type_: str) -> Self:
        self.arguments.append({"name": name, "direction": "OUT", "type": type_, "required": True})
        return self

    def var(self, name: str, type_: str, initial: str = "") -> Self:
        self.variables.append({"name": name, "type": type_, "initialValue": initial})
        return self

    def param(self, name: str, type_: str, key: str) -> Self:
        self.parameters.append({"name": name, "type": type_, "configKey": key})
        return self

    def node(self, node_id: str, type_: str, policy: dict[str, Any] | None = None, **config: Any) -> Self:
        self.nodes.append({"id": node_id, "type": type_, "label": node_id, "config": config,
                           **({"errorPolicy": policy} if policy else {})})
        return self

    def link(self, *links: str) -> Self:
        """Connections written as ``source:port>target``; the port is ``next`` when left out."""
        for link in links:
            source, target = link.split(">")
            source, _, port = source.partition(":")
            self.connections.append({"source": source, "sourcePort": port or "next", "target": target})
        return self

    def credential(self, name: str) -> Self:
        self.credentials.append({"name": name})
        return self

    def as_map(self) -> dict[str, Any]:
        return {"schemaVersion": "1.0", "arguments": self.arguments, "variables": self.variables,
                "parameters": self.parameters,
                **({"credentials": self.credentials} if self.credentials else {}),
                "nodes": self.nodes, "connections": self.connections}

    def build(self) -> WorkflowDefinition:
        return read_definition(json.dumps(self.as_map()))


def assign(**values: str) -> list[dict[str, str]]:
    return [{"variable": k, "value": v} for k, v in values.items()]


class StubEnvironment:
    """An in-memory tenant."""

    def __init__(self, config: dict[str, Any] | None = None, roles: tuple[str, ...] = (),
                 credentials: tuple[dict[str, Any], ...] = ()) -> None:
        self.config = config or {}
        self.roles = roles
        self.credentials = {c["name"]: c for c in credentials}
        self.connections: dict[str, dict[str, Any]] = {}
        self.subs: dict[tuple[UUID, int], SubWorkflow] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.kinds: list[dict[str, Any]] = []

    def add(self, automation_id: UUID, version: int, name: str, definition: WorkflowDefinition) -> Self:
        self.subs[automation_id, version] = SubWorkflow(automation_id, name, version, definition)
        return self

    def sub_workflow(self, automation_id: UUID, version_number: int) -> SubWorkflow | None:
        return self.subs.get((automation_id, version_number))

    def configuration_key_exists(self, key: str) -> bool:
        return key in self.config

    def configuration_value(self, key: str, environment_id: UUID | None) -> tuple[Any] | None:
        return (self.config[key],) if key in self.config else None

    def role_exists(self, role_id: UUID) -> bool:
        return str(role_id) in self.roles

    def credential(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        return self.credentials.get(name)

    def connection(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        return self.connections.get(name)

    def document(self, key: str, reference: Any) -> dict[str, Any]:
        if str(reference) not in self.documents:
            raise ValueError("There is no such document")
        return self.documents[str(reference)]

    def document_kinds(self, key: str | None) -> list[dict[str, Any]]:
        return [k for k in self.kinds if key in (None, k["key"])]
