"""Recommendations for a workflow that is valid but could be safer. Rules only: the same workflow always
gets the same advice, and no model is needed."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import ClassVar, Literal

from pydantic import ConfigDict

from studio.connectors import CONNECTORS
from studio.workflow import catalog
from studio.workflow.definition import Node, WorkflowDefinition
from studio.workflow.graph import WorkflowGraph
from studio.workflow.values import JSON_FIELDS

_ON_WORKERS = frozenset([catalog.HTTP_REQUEST, catalog.BROWSER_ACTIONS, catalog.DESKTOP_ACTIONS, catalog.CONNECTOR,
                         catalog.PROCESS_DOCUMENT, catalog.AI_AGENT])


@dataclass(frozen=True)
class Advice:
    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    severity: Literal["WARNING", "INFO"]
    node_id: str | None
    message: str


def changes(node: Node) -> bool:
    """Whether an activity may change something in another system."""
    if node.type == catalog.CONNECTOR:
        connector = CONNECTORS.get(node.text("connector"))
        operation = connector.operations.get(node.text("operation")) if connector else None
        return operation is not None and operation.changes
    return node.type in (catalog.BROWSER_ACTIONS, catalog.DESKTOP_ACTIONS) or (
        node.type == catalog.HTTP_REQUEST and (node.text("method").strip() or "GET") != "GET")


def asks_a_model(node: Node) -> bool:
    return node.type == catalog.AI_AGENT or (node.type == catalog.CONNECTOR and node.text("connector") == "ai")


def advise(definition: WorkflowDefinition) -> list[Advice]:
    graph = WorkflowGraph(definition)
    if graph.issues:
        return []  # first things first: the validator explains what is wrong
    return [*_activities(definition, graph), *_unchecked_answers(definition, graph), *_limits(definition)]


def _activities(definition: WorkflowDefinition, graph: WorkflowGraph) -> Iterator[Advice]:
    for node in definition.nodes:
        policy, name = node.error_policy, f"'{node.display_name}'"
        repeated = policy is not None and policy.retry is not None and policy.retry.max_attempts > 1
        if node.type in _ON_WORKERS and not repeated and not _caught(node, graph):
            yield Advice("INFO", node.id, f"A temporary failure of {name} ends the workflow. Add a retry, or put it "
                         "into a Try / catch.")
        if node.type in (catalog.BROWSER_ACTIONS, catalog.DESKTOP_ACTIONS) and repeated:
            yield Advice("WARNING", node.id, f"When a late step of {name} fails, the retry repeats all steps, also "
                         "those that already changed something. Split it, or do not retry.")
        if node.type == catalog.HUMAN_APPROVAL and not (policy and policy.timeout_seconds):
            yield Advice("INFO", node.id, f"{name} waits without an end when nobody decides. Set a timeout.")
        if (node.type, node.text("connector"), node.text("operation")) == (catalog.CONNECTOR, "sql", "execute") \
                and not node.mapping("inputs").get("expectedRows", "").strip():
            yield Advice("INFO", node.id, f"{name} changes any number of rows. With 'Expected rows', a surprise "
                         "changes nothing.")


def _caught(node: Node, graph: WorkflowGraph) -> bool:
    region = graph.region_of(node.key)
    return region is not None and any(r.port == "try" for r in region.enclosing)


def _unchecked_answers(definition: WorkflowDefinition, graph: WorkflowGraph) -> Iterator[Advice]:
    """Changes that a model's answer can reach without a person in between."""
    after = _following(definition, graph)
    warned: set[str] = set()
    for origin in definition.nodes:
        if not asks_a_model(origin):
            continue
        seen, pending = set[str](), [*after[origin.key]]
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            node = graph.nodes[key]
            if node.type == catalog.HUMAN_APPROVAL:
                continue
            if changes(node) and key not in warned:
                warned.add(key)
                yield Advice("WARNING", node.id, f"'{node.display_name}' changes another system after a language model "
                             f"answered in '{origin.display_name}', without a person in between. Add a Human approval, "
                             "or check the values before.")
            pending += after[key]


def _following(definition: WorkflowDefinition, graph: WorkflowGraph) -> dict[str, list[str]]:
    """What can run after each activity, including what follows the loop or branch it is in."""
    after: dict[str, list[str]] = {node.key: [] for node in definition.nodes}
    for node in definition.nodes:
        for port in catalog.ports(node):
            target = graph.next(node.key, port.name)
            if target:
                after[node.key].append(target)
            region = graph.region_of(node.key)
            if target is None and port.kind == "FLOW" and region and region.container:
                after[node.key].append(region.container)
    return after


def _limits(definition: WorkflowDefinition) -> Iterator[Advice]:
    waits = any(n.type in _ON_WORKERS or n.type == catalog.HUMAN_APPROVAL for n in definition.nodes)
    if waits and not definition.settings.timeout_seconds:
        yield Advice("INFO", None, "The workflow has no time limit. Without one it can wait for a worker or a person "
                     "forever.")
