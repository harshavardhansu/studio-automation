"""Structure of a workflow: which node follows which, and which scope (region) each node runs in.

The main path is the root region. A REGION port (loop body, parallel branch, try, catch) starts a
nested region that ends where its path ends; control then continues on the container's FLOW port.
Connections may not cross region boundaries and the graph must be acyclic: repetition is expressed
with For each or While, never with a connection back.
"""

import re
from collections import deque
from dataclasses import dataclass
from typing import ClassVar, Literal

from pydantic import ConfigDict

from studio.workflow import catalog
from studio.workflow.definition import Node, WorkflowDefinition
from studio.workflow.values import JSON_FIELDS

NODE_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class ValidationIssue:
    """ERROR blocks publishing and runs; WARNING does not.

    ``node_id`` is None for workflow-level issues; ``field`` is the setting or workflow section.
    """

    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    severity: Literal["ERROR", "WARNING"]
    code: str
    message: str
    node_id: str | None = None
    field: str | None = None

    @property
    def is_error(self) -> bool:
        return self.severity == "ERROR"


@dataclass(frozen=True)
class Region:
    """The main path (no container) or the body behind a container's REGION port."""

    id: str
    container: str = ""
    port: str = ""
    parent: "Region | None" = None

    @property
    def enclosing(self) -> "list[Region]":
        """This region and those around it, innermost first, without the main path."""
        found: list[Region] = []
        region: Region | None = self
        while region and region.container:
            found.append(region)
            region = region.parent
        return found

    def within(self, ancestor: "Region") -> bool:
        return not ancestor.container or any(r.id == ancestor.id for r in self.enclosing)


ROOT = Region("root")


class WorkflowGraph:
    def __init__(self, definition: WorkflowDefinition) -> None:
        self.nodes: dict[str, Node] = {}
        self.issues: list[ValidationIssue] = []
        self.start_id: str | None = None
        self.acyclic = True
        self._outgoing: dict[str, dict[str, str]] = {}
        self._region_of: dict[str, Region] = {}
        self._regions: dict[tuple[str, str], Region] = {}
        self._index_nodes(definition)
        self._index_connections(definition)
        self._find_cycles()
        self._assign_regions()
        self._check_ports()

    def next(self, node_id: str, port: str) -> str | None:
        """The node connected to an output port, if any."""
        return self._outgoing.get(node_id, {}).get(port)

    def region_of(self, node_id: str) -> Region | None:
        return self._region_of.get(node_id)

    def region_for(self, container: str, port: str) -> Region | None:
        return self._regions.get((container, port))

    def _error(self, code: str, message: str, node_id: str | None) -> None:
        self.issues.append(ValidationIssue("ERROR", code, message, node_id))

    def _index_nodes(self, definition: WorkflowDefinition) -> None:
        for node in definition.nodes:
            if not NODE_ID.fullmatch(node.key):
                self._error("invalid-node-id", f"Activity id '{node.id}' must start with a letter and contain only "
                            "letters, digits, '-' or '_' (max 64).", node.id)
                continue
            if node.key in self.nodes:
                self._error("duplicate-node-id", f"Two activities share the id '{node.id}'.", node.id)
                continue
            self.nodes[node.key] = node
            if node.type not in catalog.ACTIVITIES:
                self._error("unknown-activity", f"Unknown activity type '{node.type}'.", node.id)
            if node.type == catalog.START:
                if self.start_id is not None:
                    self._error("multiple-starts", "A workflow has exactly one Start.", node.id)
                else:
                    self.start_id = node.key
        if self.start_id is None:
            self._error("missing-start", "The workflow has no Start activity.", None)

    def _index_connections(self, definition: WorkflowDefinition) -> None:
        for c in definition.connections:
            source, target = self.nodes.get(c.source), self.nodes.get(c.target)
            if source is None or target is None:
                self._error("dangling-connection", "A connection refers to an activity that does not exist "
                            f"({c.source if source is None else c.target}).", source.id if source else None)
                continue
            if all(p.name != c.source_port for p in catalog.ports(source)):
                self._error("unknown-port", f"'{source.display_name}' has no output '{c.source_port}'.", source.id)
                continue
            if target.type == catalog.START:
                self._error("connection-to-start", "Nothing may connect into Start.", source.id)
                continue
            outputs = self._outgoing.setdefault(source.key, {})
            if c.source_port in outputs:
                self._error("port-connected-twice", f"Output '{c.source_port}' of '{source.display_name}' is connected "
                            "more than once; each output leads to one activity.", source.id)
                continue
            outputs[c.source_port] = target.key

    def _find_cycles(self) -> None:
        finished: set[str] = set()
        for root in self.nodes:
            if root in finished:
                continue
            active = {root}
            stack = [(root, iter(self._outgoing.get(root, {}).values()))]
            while stack:
                current, targets = stack[-1]
                target = next(targets, None)
                if target is None:
                    stack.pop()
                    active.discard(current)
                    finished.add(current)
                elif target in active:
                    self.acyclic = False
                    self._error("cycle", f"The connection from '{self.nodes[current].display_name}' back to "
                                f"'{self.nodes[target].display_name}' forms a loop. Use For each or While to repeat "
                                "steps.", current)
                elif target not in finished:
                    active.add(target)
                    stack.append((target, iter(self._outgoing.get(target, {}).values())))

    def _assign_regions(self) -> None:
        if self.start_id is None:
            return
        self._region_of[self.start_id] = ROOT
        queue = deque([self.start_id])
        reported: set[str] = set()
        while queue:
            node_id = queue.popleft()
            region = self._region_of[node_id]
            nested = {p.name for p in catalog.ports(self.nodes[node_id]) if p.kind == "REGION"}
            for port, next_id in self._outgoing.get(node_id, {}).items():
                target = region
                if port in nested:
                    target = self._regions.setdefault((node_id, port),
                                                      Region(f"{node_id}:{port}", node_id, port, region))
                existing = self._region_of.get(next_id)
                if existing is None:
                    self._region_of[next_id] = target
                    queue.append(next_id)
                elif existing.id != target.id and next_id not in reported:
                    reported.add(next_id)
                    self._error("crosses-scope", f"'{self.nodes[next_id].display_name}' is reached from two different "
                                "scopes (for example from inside and outside a loop body, or from two parallel "
                                "branches). Connections cannot jump into or out of a body, branch or try/catch block.",
                                next_id)
        for node in self.nodes.values():
            if node.key not in self._region_of:
                self._error("unreachable", f"'{node.display_name}' is not connected to the flow from Start.", node.id)

    def _check_ports(self) -> None:
        for node in self.nodes.values():
            region = self._region_of.get(node.key)
            if region is None:
                continue
            for port in catalog.ports(node):
                if self.next(node.key, port.name):
                    continue
                if port.kind == "REGION":
                    self.issues.append(ValidationIssue(
                        "WARNING", "empty-body", f"'{port.label}' of '{node.display_name}' has no activities.",
                        node.id))
                elif not region.container:
                    self._error("unconnected-output",
                                f"Output '{port.label}' of '{node.display_name}' is not connected. "
                                "Every path of the main flow must end with End or Throw.", node.id)
