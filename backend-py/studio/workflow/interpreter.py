"""Interprets a workflow definition. The same interpreter serves two purposes.

- **Debug runs** (no host): in memory, nothing persisted. Delays and retry intervals are not waited
  for, parallel branches run one after another, and activities that need a person or a worker stop
  the run with an explanation.
- **Executions** (with a host, ADR-0006): delays, retry intervals, approvals, deadlines and worker
  tasks become durable waits that the host answers from stored history. The engine replays the
  definition from the start on every advance; an unresolved wait suspends its path, and a Parallel
  keeps running its other branches so their waits overlap.

Breakpoints are stateless: a run stops before the (n+1)-th breakpoint hit when asked to skip n hits.
Runs are deterministic, so "continue" re-runs from the start with a higher skip count.

Every step and wait has a structural key: the chain of sub-workflow calls (with attempt numbers),
the enclosing loop iterations and branches, and the node id. It does not depend on the order in
which branches reach their waits, so it is stable across replays.
"""

import math
import re
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Literal, Never, Protocol
from uuid import UUID

from pydantic import ConfigDict

from studio.connectors import CONNECTORS
from studio.shared.hosts import host_allowed, request_host
from studio.shared.words import many
from studio.workflow import agents, catalog
from studio.workflow.cel.library import text as as_text
from studio.workflow.cel.values import equal
from studio.workflow.definition import Node, WorkflowDefinition
from studio.workflow.expressions import (
    Compiled,
    ExpressionError,
    abbreviate,
    compile_expression,
    evaluate_expression,
)
from studio.workflow.graph import WorkflowGraph
from studio.workflow.validator import (
    MAX_SECONDS,
    RUN_VALUES,
    SELECTOR_PART,
    SubWorkflow,
    WorkflowEnvironment,
    expected_statuses,
    input_scope,
    item_type,
    scope_at,
    validate,
)
from studio.workflow.values import JSON_FIELDS, DataType, JsonObject, java_text, normalize

# Nested activities and sub-workflows nest Python calls. Python 3.11+ does not use the C stack for them.
sys.setrecursionlimit(max(sys.getrecursionlimit(), 20_000))

WaitKind = Literal["TIMER", "APPROVAL", "DEADLINE", "WORKER", "REVIEW"]
Status = Literal["COMPLETED", "FAILED", "PAUSED", "SUSPENDED"]
StepStatus = Literal["COMPLETED", "FAILED", "SKIPPED", "PAUSED", "RUNNING", "WAITING"]


@dataclass(frozen=True)
class WaitRequest:
    """Something an execution waits for.

    ``key`` is structural and stable across replays. ``delay_seconds`` is the timer delay, approval
    timeout (0: none) or deadline. ``details`` is non-secret context shown to operators.
    """

    key: str
    kind: WaitKind
    node_id: str
    label: str
    delay_seconds: int
    details: dict[str, Any] = field(default_factory=dict)


class ExecutionHost(Protocol):
    """Durable side of an execution, supplied by the orchestration engine.

    It answers from the execution's stored history, so replaying with the same history always
    reaches the same state.
    """

    def wait(self, request: WaitRequest) -> dict[str, Any] | None:
        """The stored resolution, or None while pending. The first request for a key registers the wait.

        Resolutions: TIMER and DEADLINE ``{}``; APPROVAL ``{decision: APPROVED|REJECTED|TIMED_OUT,
        comment, decidedBy}``; WORKER ``{status: SUCCEEDED|FAILED|UNKNOWN, outputs, error, workerName}``;
        REVIEW ``{status: ACCEPTED|REJECTED|UNRELIABLE, reviewed, fields, tables, problems, confidence,
        decidedBy, comment}``.
        A pending DEADLINE does not suspend the path; the others do.
        """

    def release(self, key: str) -> None:
        """The wait (normally a deadline) is no longer needed; a pending one is cancelled."""


@dataclass(frozen=True)
class Limits:
    max_steps: int
    max_seconds: int
    max_depth: int = 5


DEBUG_LIMITS = Limits(2000, 10)
EXECUTION_LIMITS = Limits(50_000, 30)  # for each replay


@dataclass(frozen=True)
class Options:
    environment_id: UUID | None = None
    breakpoints: frozenset[str] = frozenset()
    skip_breakpoint_hits: int = 0
    host: ExecutionHost | None = None
    # About this run, for expressions: run.id and run.startedAt. The same in every replay.
    about: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> Limits:
        return EXECUTION_LIMITS if self.host else DEBUG_LIMITS


@dataclass(frozen=True)
class Failure:
    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    code: str
    message: str
    node_id: str | None


@dataclass(frozen=True)
class Pause:
    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    node_id: str
    breakpoint_hit: int


@dataclass(frozen=True, slots=True)
class Step:
    """One executed activity.

    ``depth`` is 0 for the workflow itself; ``workflow`` is "main" or "<automation> v<n>";
    ``context`` names enclosing loop iterations and branches; ``port`` is the output taken next;
    ``variables`` are those visible after the activity ran. RUNNING marks an enclosing activity that
    was still running when the run paused or suspended; WAITING one that waits itself.
    """

    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    sequence: int
    depth: int
    workflow: str
    node_id: str
    node_type: str
    label: str
    status: StepStatus
    context: str
    port: str | None
    detail: str | None
    variables: JsonObject
    error: Failure | None
    duration_micros: int
    key: str


@dataclass(frozen=True)
class LogEntry:
    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    sequence: int
    depth: int
    node_id: str
    level: str
    message: str
    key: str


@dataclass(frozen=True)
class Trace:
    __pydantic_config__: ClassVar[ConfigDict] = JSON_FIELDS

    status: Status
    outputs: JsonObject | None
    error: Failure | None
    paused_at: Pause | None
    steps: list[Step]
    logs: list[LogEntry]
    duration_millis: int


class _Fault(Exception):
    """An error the workflow can catch with Try / catch."""

    def __init__(self, code: str, message: str, node_id: str | None) -> None:
        super().__init__(message)
        self.failure = Failure(code, message, node_id)


class _Stop(Exception):
    """Stops the run regardless of Try / catch (limits, unavailable runtime, invalid input)."""

    def __init__(self, code: str, message: str, node_id: str | None = None) -> None:
        super().__init__(message)
        self.failure = Failure(code, message, node_id)


class _Paused(Exception):
    def __init__(self, node_id: str, hit: int) -> None:
        self.node_id = node_id
        self.hit = hit


class _Suspended(Exception):
    """A path reached an unresolved wait. ``origin`` is None when a container suspends for its children."""

    def __init__(self, origin: str | None, detail: str) -> None:
        self.origin = origin
        self.detail = detail


class _LoopExit(Exception):
    """Leaves a loop, or only its current round (``again``)."""

    def __init__(self, again: bool) -> None:
        self.again = again


class _Ended(Exception):
    def __init__(self, outputs: dict[str, Any]) -> None:
        self.outputs = outputs


@dataclass
class _Frame:
    """One workflow being run. ``path`` is "main", or the caller's path plus the calling step and attempt."""

    definition: WorkflowDefinition
    graph: WorkflowGraph
    depth: int
    name: str
    path: str
    globals: dict[str, Any] = field(default_factory=dict)
    compiled: dict[tuple[str, str], Compiled] = field(default_factory=dict)

    def variable_type(self, name: str) -> DataType:
        return next(v.type for v in self.definition.variables if v.name == name)


@dataclass(frozen=True)
class _Locals:
    """Variables of enclosing containers, where we are in words, and the same as part of every step key."""

    values: dict[str, Any] = field(default_factory=dict)
    context: str = ""
    path: str = ""

    def enter(self, label: str, segment: str, **values: Any) -> "_Locals":
        return _Locals(self.values | values, f"{self.context} › {label}" if self.context else label,  # noqa: RUF001
                       f"{self.path}/{segment}" if self.path else segment)


@dataclass(frozen=True)
class _Outcome:
    port: str
    detail: str
    status: StepStatus = "COMPLETED"


def run(definition: WorkflowDefinition, inputs: Mapping[str, Any] | None, environment: WorkflowEnvironment,
        options: Options | None = None) -> Trace:
    """Runs a definition from the start."""
    state = _Run(environment, options or Options())
    try:
        frame = state.frame(definition, 0, "main", "main")
        state.initialize(frame, inputs or {})
        return state.trace("COMPLETED", outputs=state.execute(frame))
    except (_Fault, _Stop) as e:
        return state.trace("FAILED", error=e.failure)
    except _Paused as e:
        return state.trace("PAUSED", paused_at=Pause(e.node_id, e.hit))
    except _Suspended:
        return state.trace("SUSPENDED")


def check_inputs(definition: WorkflowDefinition, inputs: Mapping[str, Any] | None, environment: WorkflowEnvironment,
                 environment_id: UUID | None, later: str | None = None) -> Failure | None:
    """Checks inputs and parameters without running any activity, so bad input fails before queueing. ``later``: an
    argument whose value exists only when the run starts."""
    state = _Run(environment, Options(environment_id))
    try:
        state.initialize(state.frame(definition, 0, "main", "main"), inputs or {}, later)
    except (_Fault, _Stop) as e:
        return e.failure
    return None


def retry_wait(initial_seconds: int, backoff: float, attempt: int) -> int:
    """Whole seconds to wait before an attempt (2 or later)."""
    return math.floor(initial_seconds * backoff ** (attempt - 2) + 0.5)


class _Run:
    def __init__(self, environment: WorkflowEnvironment, options: Options) -> None:
        self.environment = environment
        self.options = options
        self.host = options.host
        self.started = time.perf_counter()
        self.steps: list[Step] = []
        self.logs: list[LogEntry] = []
        self.breakpoint_hits = 0
        self.about = {f"run.{name}": options.about.get(name, "") for name in RUN_VALUES}

    def frame(self, definition: WorkflowDefinition, depth: int, name: str, path: str) -> _Frame:
        result = validate(definition, self.environment)
        # A debug run may go as far as the first open point.
        if errors := [e for e in result.errors if self.host or e.code != "open-point"]:
            raise _Stop("InvalidDefinition", f"{'The workflow' if depth == 0 else name} has validation errors: "
                        f"{errors[0].message}", errors[0].node_id)
        return _Frame(definition, result.graph, depth, name, path)

    @staticmethod
    def key(frame: _Frame, scope: _Locals, node: Node) -> str:
        return f"{frame.path}|{scope.path}|{node.id}"

    def wait(self, request: WaitRequest, detail: str) -> dict[str, Any]:
        """The host's answer; suspends the current path while there is none."""
        assert self.host
        resolution = self.host.wait(request)
        if resolution is None:
            raise _Suspended(request.key, detail)
        return resolution

    # Inputs

    def initialize(self, frame: _Frame, inputs: Mapping[str, Any], later: str | None = None) -> None:
        d = frame.definition
        accepted = {a.name for a in d.inputs}
        for name in [*inputs, *([later] if later else [])]:
            if name not in accepted:
                raise _Stop("InvalidInput", f"{frame.name if frame.depth else 'The workflow'} has no input '{name}'.")
        for a in d.inputs:
            assert a.name
            if a.name == later:
                continue
            if inputs.get(a.name) is not None:
                value = self.setup_value(a.type, inputs[a.name], f"Input '{a.name}'")
            elif a.default_value is not None:
                value = self.setup_value(a.type, a.default_value, f"Default of '{a.name}'")
            elif a.required:
                raise _Stop("InvalidInput", f"Input '{a.name}' is required.")
            else:
                value = a.type.default_value()
            if a.constraint.strip() and self.setup_expression(a.constraint, {"value": a.type},
                                                              {"value": value}) is not True:
                raise _Stop("InvalidInput", f"Input '{a.name}' does not satisfy its constraint: {a.constraint}")
            frame.globals[a.name] = value
        for p in d.parameters:
            found = self.environment.configuration_value(p.config_key or "", self.options.environment_id)
            if found is None:
                raise _Stop("MissingConfiguration", f"Parameter '{p.name}' needs configuration key '{p.config_key}', "
                            "which has no value for the selected environment.")
            frame.globals[f"params.{p.name}"] = self.setup_value(p.type, found[0], f"Parameter '{p.name}'")
        initial_scope, initial_values = input_scope(d), self.about | frame.globals
        for v in d.variables:
            assert v.name
            value = v.type.default_value()
            if v.initial_value.strip():
                value = self.setup_value(v.type, self.setup_expression(v.initial_value, initial_scope, initial_values),
                                         f"Initial value of '{v.name}'", computed=True)
            frame.globals[v.name] = value

    @staticmethod
    def setup_value(wanted: DataType, value: Any, what: str, computed: bool = False) -> Any:
        try:
            return wanted.coerce(value if computed else normalize(value))
        except ValueError as e:
            raise _Stop("InvalidInput", f"{what}: {e}.") from None

    @staticmethod
    def setup_expression(source: str, scope: Mapping[str, DataType], values: Mapping[str, Any]) -> Any:
        try:
            return evaluate_expression(compile_expression(source, scope), values)
        except ExpressionError as e:
            raise _Stop("InvalidInput", str(e)) from None

    # Control flow

    def execute(self, frame: _Frame) -> dict[str, Any]:
        assert frame.graph.start_id
        try:
            self.run_path(frame, frame.graph.start_id, _Locals())
        except _Ended as end:
            return end.outputs
        return {}

    def run_path(self, frame: _Frame, node_id: str | None, scope: _Locals) -> None:
        while node_id is not None:
            node_id = frame.graph.next(node_id, self.step(frame, frame.graph.nodes[node_id], scope))

    def run_region(self, frame: _Frame, container: Node, port: str, scope: _Locals) -> None:
        self.run_path(frame, frame.graph.next(container.key, port), scope)

    def round(self, frame: _Frame, loop: Node, scope: _Locals) -> bool:
        """One round of a loop. False when the loop is to be left."""
        try:
            self.run_region(frame, loop, "body", scope)
        except _LoopExit as e:
            return e.again
        return True

    def step(self, frame: _Frame, node: Node, scope: _Locals) -> str:
        """Runs one activity and returns the output port to continue on."""
        self.check_limits(node)
        index = len(self.steps)
        started = time.perf_counter()

        def record(status: StepStatus, port: str | None = None, detail: str | None = None,
                   error: Failure | None = None) -> None:
            # Containers finish after their bodies; the step stays where the activity began.
            self.steps.insert(index, Step(
                0, frame.depth, frame.name, node.key, node.type or "", node.display_name, status, scope.context, port,
                detail, frame.globals | scope.values, error, int((time.perf_counter() - started) * 1e6),
                self.key(frame, scope, node)))

        if frame.depth == 0 and node.id in self.options.breakpoints:
            self.breakpoint_hits += 1
            if self.breakpoint_hits > self.options.skip_breakpoint_hits:
                record("PAUSED", detail=f"Paused at breakpoint (hit {self.breakpoint_hits})")
                raise _Paused(node.key, self.breakpoint_hits)
        try:
            outcome = self.perform(frame, node, scope)
        except _Fault as e:
            record("FAILED", error=e.failure)
            raise
        except _Stop as e:
            if e.failure.node_id == node.id:
                record("FAILED", error=e.failure)
            raise
        except _Ended:
            record("COMPLETED", detail="Workflow finished")
            raise
        except _LoopExit as e:
            record("COMPLETED", detail="Went on with the next round" if e.again else "Left the loop")
            raise
        except _Paused:
            record("RUNNING", detail="Running when the debug run paused")
            raise
        except _Suspended as e:
            own = re.escape(self.key(frame, scope, node))
            if e.origin and re.match(rf"{own}(?:[#@]|$)", e.origin):
                record("WAITING", detail=e.detail)
            else:
                record("RUNNING", detail="Waiting for activities inside it")
            raise
        record(outcome.status, outcome.port, outcome.detail)
        return outcome.port

    def check_limits(self, node: Node) -> None:
        limits = self.options.limits
        if len(self.steps) >= limits.max_steps:
            raise _Stop("StepLimitExceeded", f"{'Executions' if self.host else 'Debug runs'} stop after "
                        f"{limits.max_steps} steps.", node.id)
        if time.perf_counter() - self.started > limits.max_seconds:
            raise _Stop("TimeLimitExceeded", f"An execution may compute for at most {limits.max_seconds} seconds per "
                        "advance." if self.host else f"Debug runs stop after {limits.max_seconds} seconds.", node.id)

    def value(self, frame: _Frame, node: Node, source: str, scope: _Locals, wanted: DataType, what: str) -> Any:
        """Evaluates an expression at a node and converts the result."""
        return self.coerce(wanted, self.evaluate(frame, node, source, scope), what, node)

    def evaluate(self, frame: _Frame, node: Node, source: str, scope: _Locals) -> Any:
        cached = (node.key, source)
        if cached not in frame.compiled:
            try:
                frame.compiled[cached] = compile_expression(
                    source, scope_at(frame.definition, frame.graph, node.key))
            except ExpressionError as e:
                raise _Stop("InvalidExpression", str(e), node.id) from None
        try:
            return evaluate_expression(frame.compiled[cached], self.about | frame.globals | scope.values)
        except ExpressionError as e:
            raise _Fault("ExpressionError", str(e), node.id) from None

    @staticmethod
    def coerce(wanted: DataType, value: Any, what: str, node: Node) -> Any:
        try:
            return wanted.coerce(value)
        except ValueError as e:
            raise _Fault("TypeError", f"{what}: {e}.", node.id) from None

    # Activities

    def perform(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        label = node.display_name

        def value(field_name: str, wanted: DataType, what: str) -> Any:
            return self.value(frame, node, node.text(field_name), scope, wanted, what)

        match node.type:
            case catalog.START:
                return _Outcome("next", "Started")
            case catalog.END:
                mappings = node.mapping("outputs")
                raise _Ended({
                    a.name: self.value(frame, node, mappings[a.name], scope, a.type, f"Output '{a.name}'")
                    for a in frame.definition.outputs if a.name and mappings.get(a.name, "").strip()})
            case catalog.ASSIGN:
                details = []
                for entry in node.entries("assignments"):
                    name = entry["variable"]
                    assigned = self.value(frame, node, entry["value"], scope, frame.variable_type(name),
                                          f"Variable '{name}'")
                    frame.globals[name] = assigned
                    details.append(f"{name} = {_format(assigned)}")
                return _Outcome("next", "; ".join(details))
            case catalog.LOG:
                message = value("message", DataType.STRING, "Log message")
                level = node.text("level").strip() or "INFO"
                self.logs.append(LogEntry(len(self.steps) + 1, frame.depth, node.key, level, message,
                                          self.key(frame, scope, node)))
                return _Outcome("next", f"[{level}] {message}")
            case catalog.IF:
                condition = java_text(value("condition", DataType.BOOLEAN, "Condition"))
                return _Outcome(condition, f"Condition is {condition}")
            case catalog.SWITCH:
                found = self.evaluate(frame, node, node.text("value"), scope)
                for case in node.entries("cases"):
                    if equal(found, self.evaluate(frame, node, case["match"], scope)):
                        return _Outcome(case["port"], f"Value {_format(found)} matched case '{case['port']}'")
                return _Outcome("default", f"Value {_format(found)} matched no case")
            case catalog.FOR_EACH:
                items = value("items", DataType.LIST, "Items")
                for i, item in enumerate(items, 1):
                    typed = self.coerce(item_type(node), item, f"Item {i} of '{label}'", node)
                    if not self.round(frame, node, scope.enter(
                            f"{label} #{i}", f"{node.id}#{i}", **{node.text("itemVariable"): typed})):
                        return _Outcome("done", f"Left at item {i} of {len(items)}")
                return _Outcome("done", f"{many(len(items), 'item')} processed")
            case catalog.WHILE:
                configured = node.integer("maxIterations")
                maximum = 1000 if configured is None else configured
                iterations = 0
                while value("condition", DataType.BOOLEAN, "Condition"):
                    iterations += 1
                    if iterations > maximum:
                        raise _Fault("LoopLimitExceeded", f"'{label}' exceeded its maximum of {maximum} iterations.",
                                     node.id)
                    self.check_limits(node)  # a loop with an empty body runs no steps
                    if not self.round(frame, node, scope.enter(f"{label} #{iterations}", f"{node.id}#{iterations}")):
                        return _Outcome("done", f"Left at iteration {iterations}")
                return _Outcome("done", many(iterations, 'iteration'))
            case catalog.EXIT_LOOP | catalog.NEXT_ITEM:
                raise _LoopExit(node.type == catalog.NEXT_ITEM)
            case catalog.OPEN_POINT:
                raise _Stop("OpenPoint", f"Still to be done: {node.text('note')}", node.id)
            case catalog.PARALLEL:
                return self.parallel(frame, node, scope)
            case catalog.TRY_CATCH:
                try:
                    self.run_region(frame, node, "try", scope.enter(f"{label} try", f"{node.id}.try"))
                    return _Outcome("next", "Try completed without error")
                except _Fault as e:
                    caught = e.failure
                error = {"code": caught.code, "message": caught.message, "nodeId": caught.node_id}
                self.run_region(frame, node, "catch", scope.enter(
                    f"{label} catch", f"{node.id}.catch", **{node.text("errorVariable"): error}))
                return _Outcome("next", f"Caught {caught.code}: {caught.message}")
            case catalog.THROW:
                raise _Fault(node.text("code"), value("message", DataType.STRING, "Message"), node.id)
            case catalog.DELAY:
                return self.delay(frame, node, scope, value("seconds", DataType.INTEGER, "Seconds"))
            case catalog.INVOKE_WORKFLOW:
                return self.invoke(frame, node, scope)
            case catalog.HUMAN_APPROVAL:
                return self.approval(frame, node, scope)
            case catalog.BROWSER_ACTIONS:
                return self.browser(frame, node, scope)
            case catalog.DESKTOP_ACTIONS:
                return self.desktop(frame, node, scope)
            case catalog.HTTP_REQUEST:
                return self.http(frame, node, scope)
            case catalog.CONNECTOR:
                return self.connector(frame, node, scope)
            case catalog.PROCESS_DOCUMENT:
                return self.document(frame, node, scope)
            case catalog.AI_AGENT:
                return self.agent(frame, node, scope)
        spec = catalog.ACTIVITIES[node.type or ""]
        raise _Stop("ActivityNotAvailable" if self.host else "NotAvailableInDebugRun",
                    f"{spec.label} cannot run yet: {spec.runtime_note}", node.id)

    def parallel(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        configured = node.integer("branches")
        branches = 2 if configured is None else configured
        waiting = 0
        for b in range(1, branches + 1):
            try:
                self.run_region(frame, node, f"branch-{b}",
                                scope.enter(f"{node.display_name} branch {b}", f"{node.id}.b{b}"))
            except _Suspended:
                waiting += 1  # keep going: the other branches' waits overlap with this one
        if waiting:
            raise _Suspended(None, f"{waiting} of {branches} branch(es) waiting")
        return _Outcome("next", f"{branches} branch(es) completed"
                        + ("" if self.host else " (run one after another in debug runs)"))

    def delay(self, frame: _Frame, node: Node, scope: _Locals, seconds: int) -> _Outcome:
        if not 0 <= seconds <= MAX_SECONDS:
            raise _Fault("InvalidDelay", f"Delay must be between 0 and {MAX_SECONDS} seconds, got {seconds}.", node.id)
        if not self.host:
            return _Outcome("next", f"Would wait {seconds} s; debug runs do not wait", "SKIPPED")
        if seconds:
            self.wait(WaitRequest(self.key(frame, scope, node), "TIMER", node.key, node.display_name, seconds),
                      f"Waiting {seconds} s")
        return _Outcome("next", f"Waited {seconds} s")

    # Attempts (sub-workflows and worker tasks)

    def start_attempt(self, node: Node, step_key: str, attempt: int, what: str) -> _Fault | None:
        """Waits before a retry and starts the attempt's deadline. Returns a fault if the deadline has passed."""
        policy = node.error_policy
        if not self.host or not policy:
            return None
        if attempt > 1 and policy.retry and policy.retry.initial_interval_seconds > 0:
            seconds = retry_wait(policy.retry.initial_interval_seconds, policy.retry.backoff_coefficient, attempt)
            self.wait(WaitRequest(f"{step_key}#retry{attempt}", "TIMER", node.key, node.display_name, seconds,
                                  {"attempt": attempt}), f"Waiting {seconds} s before attempt {attempt}")
        if policy.timeout_seconds:
            deadline = WaitRequest(f"{step_key}#deadline{attempt}", "DEADLINE", node.key, node.display_name,
                                   policy.timeout_seconds, {"attempt": attempt})
            if self.host.wait(deadline) is not None:
                return _Fault("Timeout", f"{what} did not finish within {policy.timeout_seconds} s.", node.id)
        return None

    def finish_attempt(self, node: Node, step_key: str, attempt: int) -> None:
        if self.host and node.error_policy and node.error_policy.timeout_seconds:
            self.host.release(f"{step_key}#deadline{attempt}")

    @staticmethod
    def attempts(node: Node) -> int:
        return node.error_policy.retry.max_attempts if node.error_policy and node.error_policy.retry else 1

    def invoke(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        version = node.integer("version")
        assert version is not None
        limits = self.options.limits
        if frame.depth + 1 > limits.max_depth:
            raise _Stop("DepthLimitExceeded",
                        f"Sub-workflows may nest at most {limits.max_depth} levels deep.", node.id)
        sub: SubWorkflow | None = self.environment.sub_workflow(UUID(node.text("automationId")), version)
        if sub is None:
            raise _Fault("SubWorkflowNotFound", f"Version {version} of the sub-workflow is not available.", node.id)
        inputs = {name: self.evaluate(frame, node, source, scope) for name, source in node.mapping("inputs").items()}
        name = f"{sub.automation_name} v{version}"
        step_key, attempts = self.key(frame, scope, node), self.attempts(node)
        last: _Fault | None = None
        for attempt in range(1, attempts + 1):
            if missed := self.start_attempt(node, step_key, attempt, name):
                last = missed
                continue
            child = self.frame(sub.definition, frame.depth + 1, name, f"{frame.path}>{scope.path}/{node.id}@{attempt}")
            try:
                try:
                    self.initialize(child, inputs)
                except _Stop as e:
                    raise _Fault(e.failure.code, f"{name}: {e.failure.message}", node.id) from None
                outputs = self.execute(child)
                self.finish_attempt(node, step_key, attempt)
                details = []
                for variable, out_name in node.mapping("outputs").items():
                    value = self.coerce(frame.variable_type(variable), outputs.get(out_name),
                                        f"Output '{out_name}'", node)
                    frame.globals[variable] = value
                    details.append(f"{variable} = {_format(value)}")
                return _Outcome("next", "; ".join([f"Ran {name}{_after(attempt)}", *details]))
            except _Fault as e:
                self.finish_attempt(node, step_key, attempt)
                last = e
        assert last
        raise _Fault("SubWorkflowFailed", f"{name} failed{_after(attempts)}: {last.failure.message}", node.id)

    def approval(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """Human approval: a durable wait for a decision by a member of the approver role."""
        if not self.host:
            raise _Stop("NotAvailableInDebugRun",
                        "Human approval waits for a person, so debug runs stop here. Start an "
                        "execution to wait for a real decision.", node.id)
        title = self.value(frame, node, node.text("title"), scope, DataType.STRING, "Title")
        timeout = (node.error_policy.timeout_seconds if node.error_policy else None) or 0
        resolution = self.wait(WaitRequest(
            self.key(frame, scope, node), "APPROVAL", node.key, node.display_name, timeout,
            {"title": title, "instructions": node.text("instructions"), "assigneeRoleId": node.text("assigneeRoleId")}),
            f"Waiting for approval: {title}")
        decision = resolution.get("decision")
        if decision == "TIMED_OUT":
            raise _Fault("ApprovalTimedOut", f"No decision on '{title}' within {timeout} s.", node.id)
        comment = resolution.get("comment") or ""
        if node.text("commentVariable").strip():
            frame.globals[node.text("commentVariable")] = self.coerce(DataType.STRING, comment, "Comment", node)
        approved = decision == "APPROVED"
        return _Outcome("approved" if approved else "rejected", f"{'Approved' if approved else 'Rejected'} by "
                        f"{resolution.get('decidedBy')}" + (f": {comment}" if str(comment).strip() else ""))

    def browser(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """Browser actions: a durable wait for a worker (ADR-0007).

        Every expression is evaluated here, so the worker receives concrete values and replays
        reproduce the same task. A FAILED result is a normal, catchable error and may be retried; an
        UNKNOWN result stops the execution, because the target system may have changed.
        """
        self.need_worker(node, "Browser actions run")
        session = node.text("session").strip()
        start_url = ""  # go on in the open browser
        if node.text("startUrl").strip():
            start_url = self.value(frame, node, node.text("startUrl"), scope, DataType.STRING, "Start URL")
            if not re.fullmatch(r"https?://\S+", start_url):
                raise _Fault("InvalidUrl", f"The start URL must be an http or https URL: {start_url}", node.id)
        steps = self.worker_steps(frame, node, scope)
        headless = node.text("display") != "visible"
        details = {
            "capability": "browser", **self.pool(node), "interactive": not headless,
            "task": {"type": "browser", "startUrl": start_url, "browser": node.text("browser").strip() or "chrome",
                     "headless": headless, "steps": steps, **self.credential(node),
                     **({"session": session} if session else {})}}
        result, attempt = self.worker_task(frame, node, scope, details, f"{len(steps)} browser steps",
                                           "BrowserActionFailed")
        return self.worker_outcome(frame, node, "resultVariable", result, attempt, f"Ran {len(steps)} browser steps")

    def desktop(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """Desktop actions: like browser actions, in a Windows application the worker's owner allowed."""
        self.need_worker(node, "Desktop actions run")
        window = self.value(frame, node, node.text("window"), scope, DataType.STRING, "Window title").strip()
        if not window:
            raise _Fault("InvalidWindow", "The window title must not be empty.", node.id)
        steps = self.worker_steps(frame, node, scope)
        application = node.text("application")
        details = {"capability": f"desktop:{application}", **self.pool(node), "interactive": True,
                   "task": {"type": "desktop", "application": application, "window": window, "steps": steps}}
        result, attempt = self.worker_task(frame, node, scope, details, f"{len(steps)} desktop steps",
                                           "DesktopActionFailed")
        return self.worker_outcome(frame, node, "resultVariable", result, attempt,
                                   f"Ran {len(steps)} steps in {application}")

    def http(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """API request (ADR-0008): sent by a worker, so it leaves from the customer's network."""
        self.need_worker(node, "API requests are sent by")
        url = self.value(frame, node, node.text("url"), scope, DataType.STRING, "URL")
        try:
            host = request_host(url)
        except ValueError as e:
            raise _Fault("InvalidUrl", f"{e}.", node.id) from None
        credential = self.credential(node)
        if credential and not host_allowed(credential["credential"]["allowedHosts"], host):
            raise _Fault("HostNotAllowed", f"The credential '{node.text('credential')}' may not be sent to {host}.",
                         node.id)
        headers = {}
        for header in node.entries("headers"):
            text = self.value(frame, node, header["value"], scope, DataType.STRING, f"Header '{header['name']}'")
            if not text.isascii() or not text.isprintable():
                raise _Fault("InvalidHeader", f"Header '{header['name']}' must be a single line of plain ASCII text.",
                             node.id)
            headers[header["name"]] = text
        method = node.text("method").strip() or "GET"
        task = {"type": "http", "method": method, "url": url, "headers": headers, **credential,
                "timeoutSeconds": node.integer("requestTimeoutSeconds") or 30,
                "expectedStatus": expected_statuses(node.text("expectedStatus")) or ["2xx"],
                "expectedType": node.text("expectedType").strip() or "any"}
        if node.text("body").strip():
            task["body"] = self.value(frame, node, node.text("body"), scope, DataType.ANY, "Body")
        what = f"{method} {host}"
        result, attempt = self.worker_task(
            frame, node, scope, {"capability": "http", **self.pool(node), "interactive": False, "task": task},
            what, "ApiRequestFailed")
        outputs = result.get("outputs")
        status = outputs.get("status") if isinstance(outputs, dict) else None
        return self.worker_outcome(frame, node, "responseVariable", result, attempt, f"{what} answered {status}")

    def connector(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """An operation of a connector (ADR-0011), through a connection of the tenant."""
        self.need_worker(node, "Connector operations run")
        name = node.text("connection")
        spec = CONNECTORS[node.text("connector")]
        operation = spec.operations[node.text("operation")]
        connection = self.connection(node, name, spec.key)
        inputs: dict[str, Any] = {}
        for given, source in node.mapping("inputs").items():
            parameter = operation.inputs[given]
            if not source.strip():
                continue
            value = source if parameter.literal else self.value(frame, node, source, scope, DataType(parameter.type),
                                                                parameter.label)
            if isinstance(value, int) and not isinstance(value, bool) and (
                    (parameter.min is not None and value < parameter.min)
                    or (parameter.max is not None and value > parameter.max)):
                raise _Fault("InvalidInput", f"{parameter.label} must be from {parameter.min} to {parameter.max}, got "
                             f"{value}.", node.id)
            inputs[given] = value
        what = f"{operation.label} ({name})"
        result, attempt = self.worker_task(frame, node, scope, self.operation(
            connection, operation.name, inputs, node.integer("operationTimeoutSeconds")), what, "ConnectorFailed")
        return self.worker_outcome(frame, node, "resultVariable", result, attempt, what)

    def connection(self, node: Node, name: str, connector: str) -> dict[str, Any]:
        found = self.environment.connection(name, self.options.environment_id)
        if found is None:
            raise _Fault("ConnectionNotFound", f"There is no enabled connection '{name}' for this environment.",
                         node.id)
        if found["connector"] != connector:
            raise _Fault("ConnectionNotFound", f"The connection '{name}' is not for {CONNECTORS[connector].name}.",
                         node.id)
        return found

    @staticmethod
    def operation(connection: dict[str, Any], operation: str, inputs: dict[str, Any], seconds: int | None = None
                  ) -> dict[str, Any]:
        """The worker task for one operation of a connection."""
        spec = CONNECTORS[connection["connector"]]
        return {
            "capability": spec.capability, "interactive": False,
            **({"pool": connection["pool"]} if connection["pool"] else {}),
            "connectionId": connection["id"], "operationsPerMinute": connection["operationsPerMinute"],
            "task": {"type": "connector", "connector": spec.key, "version": spec.major, "operation": operation,
                     "connection": {"id": connection["id"], "name": connection["name"]}, "config": connection["config"],
                     **({"credential": connection["credential"]} if connection["credential"] else {}),
                     "inputs": inputs, "timeoutSeconds": seconds or spec.timeout_seconds}}

    # Documents (ADR-0015)

    def document(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """Reads a document by rules on a worker, asks a language model for required values the rules did
        not find, if the document type names one, and lets the platform and perhaps a person check it."""
        self.need_worker(node, "Documents are read")
        step_key = self.key(frame, scope, node)
        reference = self.evaluate(frame, node, node.text("document"), scope)
        expected = self.value(frame, node, node.text("reference"), scope, DataType.OBJECT, "Expected values") \
            if node.text("reference").strip() else {}
        try:
            document = self.environment.document(step_key, reference)
        except ValueError as e:
            raise _Fault("DocumentNotFound", f"{e}.", node.id) from None
        chosen, notes = node.text("documentType").strip(), list[str]()
        kinds = self.environment.document_kinds(chosen or None)
        if not kinds:
            raise _Fault("DocumentTypeNotFound", f"There is no document type '{chosen}'." if chosen else
                         "No document types are defined.", node.id)
        result, attempt = self.read(frame, node, scope, document, kinds, bool(chosen), "#read")
        if result["outputs"]["type"] is None:
            kinds = [self.sort(frame, node, scope, kinds, result["outputs"]["text"])]
            result, attempt = self.read(frame, node, scope, document, kinds, True, "#readAs")
        read = result["outputs"]
        kind = next(k for k in kinds if k["key"] == read["type"])
        found = self.ask_for_values(frame, node, scope, kind["definition"], read, notes)
        mode = node.text("review") or "whenNeeded"
        checked = self.wait(WaitRequest(f"{step_key}#review", "REVIEW", node.key, node.display_name, 0, {
            "title": f"Check {kind['name']}: {document['name']}", "assigneeRoleId": node.text("reviewerRoleId"),
            "documentId": document["id"], "workerTaskId": result.get("taskId"), "kind": kind, "read": read, "ai": found,
            "notes": notes, "reference": expected, "review": mode}),
            f"Waiting for a person to check '{document['name']}'")
        problems = checked["problems"]
        if checked["status"] == "UNRELIABLE":
            raise _Fault("DocumentNotReliable", f"'{document['name']}' was not read reliably: {' '.join(problems[:3])}",
                         node.id)
        accepted = checked["status"] == "ACCEPTED"
        if node.text("resultVariable").strip():
            frame.globals[node.text("resultVariable")] = {
                "documentId": document["id"], "name": document["name"], "type": kind["key"], "accepted": accepted,
                **{k: checked[k] for k in ("fields", "tables", "problems", "confidence", "reviewed", "decidedBy",
                                           "comment")}}
        who = f"by {checked['decidedBy']}" if checked["reviewed"] else "without a review"
        return _Outcome("accepted" if accepted else "rejected", f"{kind['name']} '{document['name']}' "
                        f"{checked['status'].lower()} {who}" + _after(attempt))

    def read(self, frame: _Frame, node: Node, scope: _Locals, document: dict[str, Any], kinds: list[dict[str, Any]],
             decided: bool, part: str) -> tuple[dict[str, Any], int]:
        wanted = ("keywords", "decimalSeparator", "dateOrder", "fields", "tables")
        details = {"capability": "document:1", **self.pool(node), "interactive": False, "task": {
            "type": "document", "document": {"id": document["id"], "name": document["name"]},
            "mediaType": document["mediaType"], "sha256": document["sha256"], "decided": decided,
            "types": [{"key": k["key"], **{w: k["definition"][w] for w in wanted}} for k in kinds],
            "timeoutSeconds": 180}}
        return self.worker_task(frame, node, scope, details, f"reading '{document['name']}'", "DocumentUnreadable",
                                part)

    def sort(self, frame: _Frame, node: Node, scope: _Locals, kinds: list[dict[str, Any]], text: str) -> dict[str, Any]:
        """The kind of a document that the keywords did not settle, from a language model."""
        name = next((k["definition"]["aiConnection"] for k in kinds if k["definition"]["aiConnection"]), None)
        unknown = _Fault("DocumentTypeUnknown", "The document fits none of the document types clearly.", node.id)
        if name is None or not text.strip():
            raise unknown
        result, _ = self.worker_task(frame, node, scope, self.operation(self.connection(node, name, "ai"), "classify", {
            "text": text[:50_000], "categories": {k["key"]: k["name"] for k in kinds}}), "recognizing the document",
            "DocumentTypeUnknown", "#sort")
        return next((k for k in kinds if k["key"] == result["outputs"].get("category")), None) or _raise(unknown)

    def ask_for_values(self, frame: _Frame, node: Node, scope: _Locals, definition: dict[str, Any],
                       read: dict[str, Any], notes: list[str]) -> dict[str, Any] | None:
        """What a language model finds, when a required value is missing or uncertain. A model that does
        not answer is no reason to fail: a person can still look at the document."""
        doubtful = [f for f in definition["fields"] if read["fields"][f["name"]]["value"] is None
                    or read["fields"][f["name"]]["confidence"] < definition["acceptAt"]]
        if not definition["aiConnection"] or not any(f["required"] for f in doubtful) or not read["text"].strip():
            return None
        try:
            result, _ = self.worker_task(frame, node, scope, self.operation(
                self.connection(node, definition["aiConnection"], "ai"), "extract", {
                    "text": read["text"], "decimalSeparator": definition["decimalSeparator"],
                    "dateOrder": definition["dateOrder"],
                    "fields": [{"name": f["name"], "type": f["type"], "description": f["description"] or f["label"]}
                               for f in doubtful]}), "asking the language model", "ModelUnavailable", "#ask")
            found: dict[str, Any] = result["outputs"]
            return found
        except _Fault as e:
            notes.append(f"The language model could not help: {e.failure.message}")
            return None

    # AI agents (ADR-0014)

    def agent(self, frame: _Frame, node: Node, scope: _Locals) -> _Outcome:
        """A conversation with a language model in which each turn, tool and approval is a durable wait.
        The conversation only ever grows: the model's own messages go back to it unchanged."""
        self.need_worker(node, "AI agents run")
        connection = self.connection(node, node.text("connection"), "ai")
        task = self.value(frame, node, node.text("task"), scope, DataType.STRING, "Task")
        data = self.evaluate(frame, node, node.text("data"), scope) if node.text("data").strip() else None
        tools = {t["name"]: t for t in node.entries("tools")}
        subs = {name: self.published(node, t["automationId"], t["version"]) for name, t in tools.items()}
        entries = node.entries("answer")
        inputs = {"system": agents.RULES, "answer": agents.answer_schema(entries), "tools": [
            {"name": name, "description": t["description"], "schema": agents.tool_schema(subs[name].definition)}
            for name, t in tools.items()]}
        messages: list[dict[str, Any]] = [{"role": "user", "text": agents.opening(task, data)}]
        used: list[dict[str, Any]] = []
        most = node.integer("maxTurns") or 8
        for turn in range(1, most + 1):
            result, _ = self.worker_task(frame, node, scope, self.operation(
                connection, "converse", {**inputs, "messages": list(messages)}), f"turn {turn} of the agent",
                "AgentFailed", f"#turn{turn}")
            reply = result["outputs"]
            messages.append(reply["message"])
            if reply["answer"] is not None:
                answer = {e["name"]: None if (value := reply["answer"].get(e["name"])) is None else self.coerce(
                    DataType(e["type"]), value, f"Answer '{e['name']}'", node) for e in entries}
                if node.text("resultVariable").strip():
                    frame.globals[node.text("resultVariable")] = {"answer": answer, "toolsUsed": used, "turns": turn,
                                                                  "model": reply["model"], "aiGenerated": True}
                told = ", ".join(f"{u['tool']} {u['outcome'].lower()}" for u in used) or "no tools"
                return _Outcome("next", f"Answered by {reply['model']} after {many(turn, 'turn')}, {told}")
            results = []
            for number, call in enumerate(reply["calls"], 1):
                outcome, text = self.use_tool(frame, node, scope, f"#turn{turn}.{number}", call, tools, subs)
                used.append({"tool": call["name"], "inputs": call["arguments"], "outcome": outcome})
                results.append({"id": call["id"], "text": text, "error": outcome != "SUCCEEDED"})
            messages.append({"role": "tools", "results": results})
        raise _Fault("AgentLimitExceeded", f"The agent gave no answer within {most} turns.", node.id)

    def use_tool(self, frame: _Frame, node: Node, scope: _Locals, part: str, call: dict[str, Any],
                 tools: dict[str, dict[str, Any]], subs: dict[str, SubWorkflow]) -> tuple[str, str]:
        """Runs what the model proposed, if it may. Returns the outcome and what the model is told."""
        name, arguments = call["name"], call["arguments"]
        if name not in tools:
            return "REFUSED", f"There is no tool '{name}'."
        sub, step_key = subs[name], self.key(frame, scope, node)
        if frame.depth + 1 > self.options.limits.max_depth:
            raise _Stop("DepthLimitExceeded",
                        f"Sub-workflows may nest at most {self.options.limits.max_depth} levels deep.", node.id)
        allowed = agents.tool_schema(sub.definition)["properties"]
        if not isinstance(arguments, dict) or set(arguments) - set(allowed):
            return "REFUSED", f"The input of '{name}' does not fit. It takes: {', '.join(allowed) or 'nothing'}."
        given = {k: v for k, v in arguments.items() if v is not None}
        child = self.frame(sub.definition, frame.depth + 1, f"{sub.automation_name} v{sub.version_number}",
                           f"{frame.path}>{scope.path}/{node.id}{part}")
        try:
            self.initialize(child, given)  # checks types and constraints before anybody is asked
        except _Stop as e:
            return "REFUSED", e.failure.message
        # Asked again here, although the validator has checked it: this is what protects other systems.
        if tools[name].get("approval") or agents.change(sub.definition, self.environment):
            title = f"AI agent '{node.display_name}' wants to run '{sub.automation_name}'"
            decided = self.wait(WaitRequest(f"{step_key}{part}approval", "APPROVAL", node.key, node.display_name, 0, {
                "title": title, "assigneeRoleId": node.text("approverRoleId"),
                "instructions": f"The agent chose this input:\n{agents.described(given)}"}),
                f"Waiting for approval: {title}")
            if decided.get("decision") != "APPROVED":
                comment = str(decided.get("comment") or "").strip()
                return "DECLINED", "A person declined this." + (f" Reason: {comment}" if comment else "")
        try:
            return "SUCCEEDED", agents.result_text(self.execute(child))
        except _Fault as e:
            return "FAILED", f"{e.failure.code}: {e.failure.message}"

    def published(self, node: Node, automation_id: str, version: int) -> SubWorkflow:
        sub = self.environment.sub_workflow(UUID(automation_id), version)
        if sub is None:
            raise _Fault("SubWorkflowNotFound", f"Version {version} of a tool's workflow is not available.", node.id)
        return sub

    # Worker tasks

    def need_worker(self, node: Node, what: str) -> None:
        if not self.host:
            worker = "a registered worker" if what.endswith("by") else "on a registered worker"
            raise _Stop("NotAvailableInDebugRun", f"{what} {worker}, so debug runs stop here. Start an execution to "
                        "run them.", node.id)

    @staticmethod
    def pool(node: Node) -> dict[str, str]:
        pool = node.text("pool").strip()
        return {"pool": pool} if pool else {}

    def credential(self, node: Node) -> dict[str, dict[str, Any]]:
        """The reference to the activity's credential. The worker fetches the value itself."""
        name = node.text("credential").strip()
        if not name:
            return {}
        found = self.environment.credential(name, self.options.environment_id)
        if found is None:
            raise _Fault("CredentialNotFound", f"There is no credential '{name}' for this environment.", node.id)
        return {"credential": found}

    def worker_steps(self, frame: _Frame, node: Node, scope: _Locals) -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        for entry in node.entries("steps"):
            step = {"action": str(entry.get("action"))}
            for name in ("selector", "value", "name"):
                setting = entry.get(name)
                if isinstance(setting, str) and setting.strip():
                    if name == "value":
                        setting = self.value(frame, node, setting, scope, DataType.STRING, "Step value")
                    elif name == "selector" and node.type == catalog.BROWSER_ACTIONS:
                        setting = SELECTOR_PART.sub(
                            lambda m: as_text(self.evaluate(frame, node, m[1], scope)), setting)
                    step[name] = setting
            steps.append(step)
        return steps

    @staticmethod
    def worker_outcome(frame: _Frame, node: Node, variable: str, result: dict[str, Any], attempt: int,
                       done: str) -> _Outcome:
        outputs = result.get("outputs")
        if node.text(variable).strip():
            frame.globals[node.text(variable)] = outputs if isinstance(outputs, dict) else {}
        evidence = result.get("evidenceCount")
        return _Outcome("next", f"{done} on {result.get('workerName', 'a worker')}" + _after(attempt)
                        + ("" if evidence is None else f"; {evidence} evidence files"))

    def worker_task(self, frame: _Frame, node: Node, scope: _Locals, details: dict[str, Any], what: str,
                    failure_code: str, part: str = "") -> tuple[dict[str, Any], int]:
        """Runs a task on a worker, with the node's retries. Returns the successful result and the attempt.
        ``part`` tells the tasks of an activity that needs several apart."""
        step_key, last = self.key(frame, scope, node) + part, None
        for attempt in range(1, self.attempts(node) + 1):
            if missed := self.start_attempt(node, step_key, attempt, node.display_name):
                last = missed
                continue
            result = self.wait(WaitRequest(f"{step_key}@{attempt}", "WORKER", node.key, node.display_name, 0,
                                           {**details, "attempt": attempt}), f"Waiting for a worker ({what})")
            self.finish_attempt(node, step_key, attempt)
            if result.get("status") == "SUCCEEDED":
                return result, attempt
            worker, error = result.get("workerName", "a worker"), result.get("error")
            error = error if isinstance(error, dict) else {}
            message = error.get("message", "No details were reported.")
            if result.get("status") == "UNKNOWN":
                raise _Stop("OutcomeUnknown", f"The outcome of '{node.display_name}' on {worker} is unknown: {message} "
                            "Check the target system before running it again.", node.id)
            code = str(error.get("code", failure_code))
            last = _Fault(code if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", code) else failure_code,
                          f"{node.display_name} failed on {worker}: {message}", node.id)
        assert last
        raise last

    def trace(self, status: Status, outputs: dict[str, Any] | None = None, error: Failure | None = None,
              paused_at: Pause | None = None) -> Trace:
        return Trace(status, outputs, error, paused_at,
                     [replace(step, sequence=i) for i, step in enumerate(self.steps, 1)], self.logs,
                     int((time.perf_counter() - self.started) * 1000))


def _raise(fault: _Fault) -> Never:
    raise fault


def _after(attempt: int) -> str:
    return f" after {attempt} attempts" if attempt > 1 else ""


def _format(value: Any) -> str:
    return abbreviate(f"'{value}'" if isinstance(value, str) else java_text(value), 120)
