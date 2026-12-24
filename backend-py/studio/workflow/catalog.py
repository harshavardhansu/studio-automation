"""The activities a workflow may use, their output ports and settings.

``activities.json`` is the single source of truth: the Studio builds its palette and property forms
from it, and the validator checks definitions against it. Activities whose runtime does not exist
yet are marked DESIGN_ONLY: they can be designed and published, but runs stop with an explanation.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from studio.workflow.definition import Node

START, END, ASSIGN, LOG, IF, SWITCH = "start", "end", "assign", "log", "if", "switch"
FOR_EACH, WHILE, PARALLEL, TRY_CATCH, THROW, DELAY = "forEach", "while", "parallel", "tryCatch", "throw", "delay"
INVOKE_WORKFLOW, HTTP_REQUEST, HUMAN_APPROVAL = "invokeWorkflow", "httpRequest", "humanApproval"
BROWSER_ACTIONS, DESKTOP_ACTIONS = "browserActions", "desktopActions"
CONNECTOR = "connectorOperation"
PROCESS_DOCUMENT, AI_AGENT = "processDocument", "aiAgent"
EXIT_LOOP, NEXT_ITEM, OPEN_POINT = "exitLoop", "nextItem", "openPoint"

MAX_STEPS = 100
MAX_PARALLEL_BRANCHES = 10
MAX_SWITCH_CASES = 50

NameRule = Literal["required", "optional", "file", "secret"] | None


@dataclass(frozen=True)
class StepSpec:
    """What a browser or desktop step needs. ``name``: names a result ("optional": may be empty), an
    uploaded file, or the part of the credential to type."""

    selector: bool = False
    value: bool = False
    name: NameRule = None


_SHARED_STEPS = {
    "click": StepSpec(True), "fill": StepSpec(True, True), "select": StepSpec(True, True), "check": StepSpec(True),
    "waitFor": StepSpec(True), "expectText": StepSpec(True, True), "extractText": StepSpec(True, name="required"),
    "screenshot": StepSpec(name="optional")}
BROWSER_STEPS: dict[str, StepSpec] = {
    **_SHARED_STEPS, "goto": StepSpec(value=True), "press": StepSpec(True, True), "expectVisible": StepSpec(True),
    "fillSecret": StepSpec(True, name="secret"), "upload": StepSpec(True, True, "file"),
    "download": StepSpec(True, name="required"), "type": StepSpec(value=True), "close": StepSpec(),
    "isVisible": StepSpec(True, True, "required")}
DESKTOP_STEPS: dict[str, StepSpec] = {
    **_SHARED_STEPS, "press": StepSpec(value=True), "window": StepSpec(value=True)}
SECRET_FIELDS = ("username", "password", "token", "key")

@dataclass(frozen=True)
class PortSpec:
    """FLOW ports continue in the same scope; REGION ports start a nested body (loop, branch, try, catch)."""

    name: str
    label: str
    kind: Literal["FLOW", "REGION"]


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    kind: str
    required: bool
    expected_type: str | None
    options: list[str] | None
    default_value: Any


@dataclass(frozen=True)
class ActivitySpec:
    type: str
    label: str
    ports: tuple[PortSpec, ...]
    dynamic_ports: str | None
    fields: dict[str, FieldSpec]
    runtime_note: str | None
    executable: bool
    supports_retry: bool
    supports_timeout: bool


ACTIVITIES_JSON: list[dict[str, Any]] = json.loads(
    Path(__file__).with_name("activities.json").read_text(encoding="utf-8"))

ACTIVITIES: dict[str, ActivitySpec] = {
    a["type"]: ActivitySpec(
        a["type"], a["label"], tuple(PortSpec(p["name"], p["label"], p["kind"]) for p in a["ports"]),
        a["dynamicPorts"],
        {f["name"]: FieldSpec(f["name"], f["label"], f["kind"], f["required"], f["expectedType"], f["options"],
                              f["defaultValue"]) for f in a["fields"]},
        a["runtimeNote"], a["runtime"] == "EXECUTABLE", a["supportsRetry"], a["supportsTimeout"])
    for a in ACTIVITIES_JSON}


def ports(node: Node) -> list[PortSpec]:
    """Output ports of a node, including those its settings define (Switch cases, Parallel branches)."""
    spec = ACTIVITIES.get(node.type or "")
    if not spec:
        return []
    dynamic: list[PortSpec] = []
    if spec.dynamic_ports == "cases":
        dynamic = [PortSpec(p, p, "FLOW") for c in node.entries("cases")
                   if isinstance(p := c.get("port"), str) and p.strip()]
    elif spec.dynamic_ports == "branches":
        branches = node.integer("branches")
        count = min(2 if branches is None else branches, MAX_PARALLEL_BRANCHES)
        dynamic = [PortSpec(f"branch-{i}", f"Branch {i}", "REGION") for i in range(1, count + 1)]
    return [*dynamic, *spec.ports]
