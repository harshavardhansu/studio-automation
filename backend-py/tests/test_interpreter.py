"""Running workflows: debug runs and durable replays. Ports WorkflowInterpreterTests and DurableReplayTests."""

from typing import Any
from uuid import uuid4

import pytest

from studio.workflow import (
    EmptyEnvironment,
    Options,
    Trace,
    WaitRequest,
    WorkflowDefinition,
    WorkflowEnvironment,
    run,
    validate,
)
from studio.workflow.interpreter import DEBUG_LIMITS, retry_wait
from tests.wf import StubEnvironment, Wf, assign

LIMIT = {"invoice.limit": 100.0}


def debug(wf: Wf | WorkflowDefinition, inputs: dict[str, Any] | None = None, env: WorkflowEnvironment | None = None,
          breakpoints: tuple[str, ...] = (), skip: int = 0) -> Trace:
    definition, env = wf.build() if isinstance(wf, Wf) else wf, env or StubEnvironment()
    assert validate(definition, env).errors == []
    return run(definition, inputs, env, Options(None, frozenset(breakpoints), skip))


def invoice_totals() -> Wf:
    """Sums invoice amounts, flags totals above a configured limit and returns the total."""
    return (Wf().arg("invoices", "LIST").out("total", "NUMBER").out("flagged", "BOOLEAN").var("sum", "NUMBER", "0")
            .param("limit", "NUMBER", "invoice.limit").node("start", "start")
            .node("loop", "forEach", items="invoices", itemVariable="invoice", itemType="OBJECT")
            .node("add", "assign", assignments=assign(sum="sum + double(invoice.amount)"))
            .node("check", "if", condition="sum > params.limit")
            .node("warn", "log", level="WARN", message="'Total ' + string(sum) + ' exceeds limit'")
            .node("end", "end", outputs={"total": "sum", "flagged": "sum > params.limit"})
            .link("start>loop", "loop:body>add", "loop:done>check", "check:true>warn", "check:false>end", "warn>end"))


# Debug runs

def test_runs_loops_conditions_and_returns_outputs() -> None:
    trace = debug(invoice_totals(), {"invoices": [{"amount": 40}, {"amount": 75.5}]}, StubEnvironment(LIMIT))
    assert trace.status == "COMPLETED"
    assert trace.outputs == {"total": 115.5, "flagged": True}
    assert [s.node_id for s in trace.steps] == ["start", "loop", "add", "add", "check", "warn", "end"]
    assert trace.steps[1].detail == "2 items processed"
    assert trace.steps[3].context == "loop #2"
    assert trace.steps[3].variables["sum"] == 115.5
    [log] = trace.logs
    assert (log.level, log.message) == ("WARN", "Total 115.5 exceeds limit")


def test_breakpoints_pause_deterministically_and_continue_by_replay() -> None:
    def go(skip: int) -> Trace:
        return debug(invoice_totals(), {"invoices": [{"amount": 10}, {"amount": 20}, {"amount": 30}]},
                     StubEnvironment(LIMIT), ("add",), skip)

    first = go(0)
    assert first.status == "PAUSED" and first.paused_at
    assert (first.paused_at.node_id, first.paused_at.breakpoint_hit) == ("add", 1)
    assert [s.status for s in first.steps] == ["COMPLETED", "RUNNING", "PAUSED"]
    second = go(2)
    assert second.paused_at and second.paused_at.breakpoint_hit == 3
    paused = second.steps[-1]
    assert paused.context == "loop #3"
    assert paused.variables["sum"] == 30.0 and paused.variables["invoice"] == {"amount": 30}
    done = go(3)
    assert done.status == "COMPLETED"
    assert done.outputs == {"total": 60.0, "flagged": False}


def test_try_catch_handles_thrown_errors() -> None:
    trace = debug(Wf().out("result", "STRING").var("message", "STRING").node("start", "start")
                  .node("try", "tryCatch", errorVariable="err")
                  .node("fail", "throw", code="InvoiceNotFound", message="'Invoice 42 is missing'")
                  .node("handle", "assign", assignments=assign(message="err.code + ': ' + err.message"))
                  .node("end", "end", outputs={"result": "message"})
                  .link("start>try", "try:try>fail", "try:catch>handle", "try>end"))
    assert trace.status == "COMPLETED"
    assert trace.outputs == {"result": "InvoiceNotFound: Invoice 42 is missing"}
    statuses = {s.node_id: s.status for s in trace.steps}
    assert (statuses["fail"], statuses["try"]) == ("FAILED", "COMPLETED")


def test_uncaught_errors_and_loop_limits_fail_the_run() -> None:
    trace = debug(Wf().var("n", "INTEGER", "0").node("start", "start")
                  .node("spin", "while", condition="true", maxIterations=5)
                  .node("inc", "assign", assignments=assign(n="n + 1")).node("end", "end")
                  .link("start>spin", "spin:body>inc", "spin:done>end"))
    assert trace.status == "FAILED" and trace.error
    assert (trace.error.code, trace.error.node_id) == ("LoopLimitExceeded", "spin")
    failed = debug(Wf().arg("d", "INTEGER").var("x", "INTEGER").node("start", "start")
                   .node("calc", "assign", assignments=assign(x="10 / d")).node("end", "end")
                   .link("start>calc", "calc>end"), {"d": 0})
    assert failed.error and failed.error.code == "ExpressionError"
    assert "by zero" in failed.error.message


def test_loops_can_be_left_and_rounds_skipped() -> None:
    d = (Wf().var("seen", "LIST").var("n", "INTEGER").out("result", "LIST").node("start", "start")
         .node("each", "forEach", items="range(1, 9)", itemVariable="i", itemType="INTEGER")
         .node("odd", "if", condition="i % 2 == 1").node("skip", "nextItem")
         .node("guard", "tryCatch", errorVariable="e").node("late", "if", condition="i > 6").node("leave", "exitLoop")
         .node("note", "assign", assignments=assign(seen="seen + [i]"))
         .node("again", "while", condition="true").node("count", "assign", assignments=assign(n="n + 1"))
         .node("enough", "if", condition="n >= 3").node("stop", "exitLoop")
         .node("end", "end", outputs={"result": "seen + [n]"})
         .link("start>each", "each:body>odd", "odd:true>skip", "odd:false>guard", "guard:try>late", "late:true>leave",
               "guard:next>note", "each:done>again", "again:body>count", "count>enough", "enough:true>stop",
               "again:done>end").build())
    trace = run(d, {}, EmptyEnvironment())
    assert trace.status == "COMPLETED", trace.error
    assert trace.outputs == {"result": [2, 4, 6, 3]}
    details = {s.node_id: s.detail for s in trace.steps}
    assert details["each"] == "Left at item 8 of 9" and details["again"] == "Left at iteration 3"
    assert details["guard"] == "Left the loop"  # the steps around the exit are complete, not failed
    assert {s.status for s in trace.steps} == {"COMPLETED"}


@pytest.mark.parametrize("type_", ["exitLoop", "nextItem"])
def test_loop_exits_stand_inside_loops(type_: str) -> None:
    outside = Wf().node("start", "start").node("x", type_).link("start>x").build()
    across = (Wf().node("start", "start").node("w", "while", condition="false").node("p", "parallel", branches=2)
              .node("x", type_).node("end", "end")
              .link("start>w", "w:body>p", "p:branch-1>x", "w:done>end").build())
    for d in (outside, across):
        assert "outside-loop" in [e.code for e in validate(d, EmptyEnvironment()).errors]


def test_an_open_point_blocks_publishing_but_debug_runs_reach_it() -> None:
    d = (Wf().var("a", "INTEGER").node("start", "start")
         .node("set", "assign", assignments=[{"variable": "a", "value": "1"}])
         .node("todo", "openPoint", note="Read the folder from the settings").node("end", "end")
         .link("start>set", "set>todo", "todo>end").build())
    assert [e.code for e in validate(d, EmptyEnvironment()).errors] == ["open-point"]
    trace = run(d, {}, EmptyEnvironment())
    assert trace.status == "FAILED" and trace.error and trace.error.code == "OpenPoint"
    assert "Read the folder from the settings" in trace.error.message
    assert [s.node_id for s in trace.steps] == ["start", "set", "todo"]


def test_expressions_know_when_the_run_was_created() -> None:
    d = (Wf().out("day", "STRING").var("begin", "STRING", "run.startedAt").node("start", "start")
         .node("end", "end", outputs={"day": "formatTime(timestamp(begin), 'yyyy-MM-dd') + run.id"})
         .link("start>end").build())
    about = {"id": "#7", "startedAt": "2026-03-04T05:06:07Z"}
    assert run(d, {}, EmptyEnvironment(), Options(about=about)).outputs == {"day": "2026-03-04#7"}
    # A workflow may still call something of its own "run".
    own = (Wf().out("day", "STRING").var("run", "OBJECT", "{'id': 'mine'}").node("start", "start")
           .node("end", "end", outputs={"day": "run.id"}).link("start>end").build())
    assert run(own, {}, EmptyEnvironment(), Options(about=about)).outputs == {"day": "mine"}


def test_inputs_are_validated_before_the_run_starts() -> None:
    wf = (Wf().arg("amount", "NUMBER", True, "value > 0.0").node("start", "start").node("end", "end").link("start>end"))

    def message(**inputs: Any) -> str:
        error = debug(wf, inputs).error
        assert error and error.code == "InvalidInput"
        return error.message

    assert message() == "Input 'amount' is required."
    assert "expected a number but got a string" in message(amount="ten")
    assert "does not satisfy its constraint" in message(amount=-5)
    assert "The workflow has no input 'extra'" in message(amount=5, extra=1)
    assert debug(wf, {"amount": 5}).status == "COMPLETED"


def test_switch_parallel_and_delay_behave_as_documented() -> None:
    wf = (Wf().arg("tier", "STRING").out("discount", "INTEGER").out("tags", "LIST").var("rate", "INTEGER", "0")
          .var("a", "LIST", "[]").var("b", "LIST", "[]").node("start", "start")
          .node("sw", "switch", value="tier", cases=[{"port": "gold", "match": "'gold'"}])
          .node("gold", "assign", assignments=assign(rate="20")).node("par", "parallel", branches=2)
          .node("pa", "assign", assignments=assign(a="['x']")).node("pb", "assign", assignments=assign(b="['y']"))
          .node("wait", "delay", seconds="3600").node("end", "end", outputs={"discount": "rate", "tags": "a + b"})
          .link("start>sw", "sw:gold>gold", "sw:default>par", "gold>par", "par:branch-1>pa", "par:branch-2>pb",
                "par>wait", "wait>end"))
    gold = debug(wf, {"tier": "gold"})
    assert gold.outputs == {"discount": 20, "tags": ["x", "y"]}
    [delay] = [s for s in gold.steps if s.node_id == "wait"]
    assert delay.status == "SKIPPED" and "debug runs do not wait" in (delay.detail or "")
    assert gold.duration_millis < 5000
    assert (debug(wf, {"tier": "bronze"}).outputs or {})["discount"] == 0


def test_sub_workflows_run_published_definitions_and_return_outputs() -> None:
    child = uuid4()
    callee = (Wf().arg("amount", "NUMBER").out("approved", "BOOLEAN").node("start", "start")
              .node("end", "end", outputs={"approved": "amount < 100.0"}).link("start>end").build())
    caller = (Wf().arg("amount", "NUMBER").out("ok", "BOOLEAN").var("approved", "BOOLEAN").node("start", "start")
              .node("call", "invokeWorkflow", automationId=str(child), version=3, inputs={"amount": "amount"},
                    outputs={"approved": "approved"})
              .node("end", "end", outputs={"ok": "approved"}).link("start>call", "call>end"))
    trace = debug(caller, {"amount": 42.0}, StubEnvironment().add(child, 3, "Approval check", callee))
    assert trace.status == "COMPLETED" and trace.outputs == {"ok": True}
    assert (1, "Approval check v3") in [(s.depth, s.workflow) for s in trace.steps]


@pytest.mark.parametrize("type_, config", [
    ("httpRequest", {"method": "GET", "url": "'https://example.invalid/api'"}),
    ("desktopActions", {"application": "erp", "window": "'ERP'", "steps": [{"action": "screenshot"}]}),
    ("browserActions", {"startUrl": "'https://a.test'", "steps": [{"action": "screenshot"}]})])
def test_debug_runs_stop_at_activities_that_need_a_worker(type_: str, config: dict[str, Any]) -> None:
    trace = debug(Wf().node("start", "start").node("call", type_, **config).node("end", "end")
                  .link("start>call", "call>end"))
    assert trace.status == "FAILED" and trace.error and trace.error.code == "NotAvailableInDebugRun"
    assert "registered worker, so debug runs stop here" in trace.error.message


@pytest.mark.parametrize("body", [True, False])
def test_limits_stop_runaway_runs(body: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    wf = (Wf().var("n", "INTEGER", "0").node("start", "start")
          .node("spin", "while", condition="n < 100000", maxIterations=100_000)
          .node("inc", "assign", assignments=assign(n="n + 1")).node("end", "end").link("start>spin", "spin:done>end"))
    if body:
        trace = debug(wf.link("spin:body>inc"))
        assert trace.error and trace.error.code == "StepLimitExceeded"
        assert len(trace.steps) <= DEBUG_LIMITS.max_steps + 1
    else:  # an empty body runs no steps, so only the time limit ends it
        monkeypatch.setattr("studio.workflow.interpreter.DEBUG_LIMITS", type(DEBUG_LIMITS)(2000, 0))
        wf.nodes = [n for n in wf.nodes if n["id"] != "inc"]
        trace = debug(wf)
        assert trace.error and trace.error.code == "TimeLimitExceeded"


def test_deeply_nested_activities_run() -> None:
    wf = Wf().node("start", "start").node("end", "end").link("start>t0", "t0>end")
    for i in range(400):
        wf.node(f"t{i}", "tryCatch", errorVariable=f"e{i}")
        if i:
            wf.link(f"t{i - 1}:try>t{i}")
    assert debug(wf).status == "COMPLETED"


# Executions: durable waits through a host, replayed from history

APPROVER_ROLE = "00000000-0000-7000-8000-000000000001"


class FakeHost:
    """In-memory history: what the engine stores in execution_wait."""

    def __init__(self) -> None:
        self.resolved: dict[str, dict[str, Any]] = {}
        self.pending: dict[str, WaitRequest] = {}
        self.released: set[str] = set()
        self.requested: list[str] = []

    def wait(self, request: WaitRequest) -> dict[str, Any] | None:
        self.requested.append(request.key)
        if request.key in self.released:
            return None
        if request.key not in self.resolved:
            self.pending.setdefault(request.key, request)
        return self.resolved.get(request.key)

    def release(self, key: str) -> None:
        self.pending.pop(key, None)
        self.released.add(key)

    def resolve(self, key: str, **resolution: Any) -> None:
        del self.pending[key]
        self.resolved[key] = resolution

    def fire_timers(self) -> None:
        for request in list(self.pending.values()):
            if request.kind == "TIMER":
                self.resolve(request.key)


def replay(definition: WorkflowDefinition, host: FakeHost, inputs: dict[str, Any] | None = None,
           env: StubEnvironment | None = None) -> Trace:
    env = env or StubEnvironment(roles=(APPROVER_ROLE,))
    assert validate(definition, env).errors == []
    host.requested.clear()
    return run(definition, inputs, env, Options(host=host))


def status_of(trace: Trace, node_id: str) -> str:
    [status] = [s.status for s in trace.steps if s.node_id == node_id]
    return status


def test_delay_suspends_until_the_timer_is_resolved_then_completes() -> None:
    wf = (Wf().out("done", "BOOLEAN").node("start", "start").node("wait", "delay", seconds="30")
          .node("log", "log", message="'after wait'").node("end", "end", outputs={"done": "true"})
          .link("start>wait", "wait>log", "log>end").build())
    host = FakeHost()
    first = replay(wf, host)
    assert first.status == "SUSPENDED"
    assert list(host.pending) == ["main||wait"] and host.pending["main||wait"].delay_seconds == 30
    assert [(s.node_id, s.status) for s in first.steps] == [("start", "COMPLETED"), ("wait", "WAITING")]
    assert not first.logs
    again = replay(wf, host)  # without a resolution the same state is reached again
    assert again.status == "SUSPENDED" and [s.key for s in again.steps] == [s.key for s in first.steps]
    host.fire_timers()
    done = replay(wf, host)
    assert done.status == "COMPLETED" and done.outputs == {"done": True}
    assert [s.node_id for s in done.steps] == ["start", "wait", "log", "end"]
    assert [entry.key for entry in done.logs] == ["main||log"]


def test_parallel_branches_wait_at_the_same_time() -> None:
    wf = (Wf().node("start", "start").node("par", "parallel", branches=2).node("w1", "delay", seconds="10")
          .node("w2", "delay", seconds="10").node("end", "end")
          .link("start>par", "par:branch-1>w1", "par:branch-2>w2", "par>end").build())
    host = FakeHost()
    first = replay(wf, host)
    assert first.status == "SUSPENDED"
    assert set(host.pending) == {"main|par.b1|w1", "main|par.b2|w2"}  # registered in the same replay
    assert status_of(first, "par") == "RUNNING"
    host.resolve("main|par.b2|w2")
    assert replay(wf, host).status == "SUSPENDED"
    host.resolve("main|par.b1|w1")
    assert replay(wf, host).status == "COMPLETED"


def test_wait_keys_in_loops_are_distinct_per_iteration() -> None:
    wf = (Wf().arg("items", "LIST").node("start", "start")
          .node("loop", "forEach", items="items", itemVariable="item").node("wait", "delay", seconds="5")
          .node("end", "end").link("start>loop", "loop:body>wait", "loop:done>end").build())
    host, inputs = FakeHost(), {"items": [1, 2, 3]}
    for i in range(1, 4):
        assert replay(wf, host, inputs).status == "SUSPENDED"
        assert list(host.pending) == [f"main|loop#{i}|wait"]
        host.fire_timers()
    assert replay(wf, host, inputs).status == "COMPLETED"


def approval_workflow() -> WorkflowDefinition:
    return (Wf().out("result", "STRING").var("comment", "STRING").node("start", "start")
            .node("try", "tryCatch", errorVariable="err")
            .node("approve", "humanApproval", {"timeoutSeconds": 3600}, title="'Pay invoice'",
                  assigneeRoleId=APPROVER_ROLE, commentVariable="comment")
            .node("yes", "assign", assignments=assign(comment="'approved: ' + comment"))
            .node("no", "assign", assignments=assign(comment="'rejected: ' + comment"))
            .node("timedOut", "assign", assignments=assign(comment="err.code"))
            .node("end", "end", outputs={"result": "comment"})
            .link("start>try", "try:try>approve", "try:catch>timedOut", "approve:approved>yes", "approve:rejected>no",
                  "try>end").build())


@pytest.mark.parametrize(("decision", "expected"), [
    ("APPROVED", "approved: ok"), ("REJECTED", "rejected: ok"), ("TIMED_OUT", "ApprovalTimedOut")])
def test_approvals_follow_the_decision_and_timeouts_are_catchable(decision: str, expected: str) -> None:
    host = FakeHost()
    waiting = replay(approval_workflow(), host)
    assert waiting.status == "SUSPENDED"
    request = host.pending["main|try.try|approve"]
    assert (request.kind, request.delay_seconds) == ("APPROVAL", 3600)
    assert request.details["title"] == "Pay invoice" and request.details["assigneeRoleId"] == APPROVER_ROLE
    assert status_of(waiting, "approve") == "WAITING"
    host.resolve(request.key, decision=decision, comment="ok", decidedBy="approver@test.local")
    done = replay(approval_workflow(), host)
    assert done.status == "COMPLETED" and done.outputs == {"result": expected}


def test_debug_runs_still_stop_at_human_approval() -> None:
    trace = debug(approval_workflow(), env=StubEnvironment(roles=(APPROVER_ROLE,)))
    assert trace.status == "FAILED" and trace.error and trace.error.code == "NotAvailableInDebugRun"


def test_sub_workflow_retries_wait_with_backoff_and_deadlines_are_released() -> None:
    child = uuid4()
    callee = (Wf().arg("fail", "BOOLEAN").node("start", "start").node("check", "if", condition="fail")
              .node("boom", "throw", code="Flaky", message="'failed'").node("end", "end")
              .link("start>check", "check:true>boom", "check:false>end").build())
    env = StubEnvironment().add(child, 1, "Flaky step", callee)
    policy = {"timeoutSeconds": 600,
              "retry": {"maxAttempts": 3, "initialIntervalSeconds": 10, "backoffCoefficient": 2.0}}
    caller = (Wf().arg("fail", "BOOLEAN").node("start", "start")
              .node("call", "invokeWorkflow", policy, automationId=str(child), version=1, inputs={"fail": "fail"})
              .node("end", "end").link("start>call", "call>end").build())
    host, inputs = FakeHost(), {"fail": True}
    first = replay(caller, host, inputs, env)
    assert first.status == "SUSPENDED"
    assert list(host.pending) == ["main||call#retry2"] and host.pending["main||call#retry2"].delay_seconds == 10
    assert "main||call#deadline1" in host.released
    assert status_of(first, "call") == "WAITING"
    host.fire_timers()
    replay(caller, host, inputs, env)
    assert list(host.pending) == ["main||call#retry3"] and host.pending["main||call#retry3"].delay_seconds == 20
    host.fire_timers()
    failed = replay(caller, host, inputs, env)
    assert failed.status == "FAILED" and failed.error and failed.error.code == "SubWorkflowFailed"
    assert "after 3 attempts" in failed.error.message
    # Sub-workflow steps are keyed by the calling step and attempt.
    assert {"main>/call@1||boom", "main>/call@3||boom"} <= {s.key for s in failed.steps}


def test_a_fired_deadline_fails_the_attempt() -> None:
    child = uuid4()
    callee = (Wf().node("start", "start").node("slow", "delay", seconds="3600").node("end", "end")
              .link("start>slow", "slow>end").build())
    env = StubEnvironment().add(child, 1, "Slow step", callee)
    caller = (Wf().out("code", "STRING").var("message", "STRING", "'none'").node("start", "start")
              .node("try", "tryCatch", errorVariable="err")
              .node("call", "invokeWorkflow", {"timeoutSeconds": 60}, automationId=str(child), version=1)
              .node("caught", "assign", assignments=assign(message="err.message"))
              .node("end", "end", outputs={"code": "message"})
              .link("start>try", "try:try>call", "try:catch>caught", "try>end").build())
    host = FakeHost()
    assert replay(caller, host, env=env).status == "SUSPENDED"
    assert set(host.pending) == {"main|try.try|call#deadline1", "main>try.try/call@1||slow"}
    host.resolve("main|try.try|call#deadline1")
    done = replay(caller, host, env=env)
    assert done.status == "COMPLETED" and "did not finish within 60 s" in (done.outputs or {})["code"]
    # The child's timer is no longer requested, so the engine cancels it after this replay.
    assert "main>try.try/call@1||slow" not in host.requested


def test_a_failing_branch_stops_the_workflow_and_abandons_its_siblings_waits() -> None:
    wf = (Wf().node("start", "start").node("par", "parallel", branches=2).node("w1", "delay", seconds="60")
          .node("w2", "delay", seconds="5").node("boom", "throw", code="Broken", message="'branch 2 failed'")
          .node("end", "end").link("start>par", "par:branch-1>w1", "par:branch-2>w2", "w2>boom", "par>end").build())
    host = FakeHost()
    replay(wf, host)
    host.resolve("main|par.b2|w2")
    failed = replay(wf, host)
    assert failed.status == "FAILED" and failed.error and failed.error.code == "Broken"


@pytest.mark.parametrize("invoices", [[], [{"amount": 40}, {"amount": 75.5}], [{"amount": "x"}]])
def test_executions_match_debug_runs_for_workflows_without_waits(invoices: list[Any]) -> None:
    wf = (Wf().arg("invoices", "LIST").out("total", "NUMBER").out("flagged", "BOOLEAN").var("sum", "NUMBER", "0")
          .param("limit", "NUMBER", "invoice.limit").node("start", "start")
          .node("loop", "forEach", items="invoices", itemVariable="invoice", itemType="OBJECT")
          .node("add", "assign", assignments=assign(sum="sum + double(invoice.amount)"))
          .node("par", "parallel", branches=2).node("l1", "log", message="'one'").node("l2", "log", message="'two'")
          .node("check", "switch", value="sum > params.limit", cases=[{"port": "high", "match": "true"}])
          .node("warn", "log", level="WARN", message="'high'")
          .node("end", "end", outputs={"total": "sum", "flagged": "sum > params.limit"})
          .link("start>loop", "loop:body>add", "loop:done>par", "par:branch-1>l1", "par:branch-2>l2", "par>check",
                "check:high>warn", "check:default>end", "warn>end").build())
    env, inputs = StubEnvironment(LIMIT), {"invoices": invoices}
    in_debug, executed = debug(wf, inputs, env), replay(wf, FakeHost(), inputs, env)
    assert (executed.status, executed.outputs, executed.error) == (in_debug.status, in_debug.outputs, in_debug.error)
    assert executed.logs == in_debug.logs
    assert [(s.key, s.status, s.port, s.variables) for s in executed.steps] == [
        (s.key, s.status, s.port, s.variables) for s in in_debug.steps]


# Browser actions: a wait for a worker

def browser_workflow(**policy: Any) -> WorkflowDefinition:
    return (Wf().var("page", "OBJECT").out("title", "STRING").node("start", "start")
            .node("open", "browserActions", policy, startUrl="'https://a.test'", pool=" p1 ", resultVariable="page",
                  steps=[{"action": "fill", "selector": "#q", "value": "'x' + 'y'"},
                         {"action": "extractText", "selector": "h1", "name": "title"}])
            .node("end", "end", outputs={"title": "string(page.title)"}).link("start>open", "open>end").build())


def test_browser_actions_send_concrete_values_and_return_outputs() -> None:
    host = FakeHost()
    assert replay(browser_workflow(), host).status == "SUSPENDED"
    request = host.pending["main||open@1"]
    assert request.kind == "WORKER"
    assert request.details == {
        "capability": "browser", "pool": "p1", "interactive": False, "attempt": 1,
        "task": {"type": "browser", "startUrl": "https://a.test", "browser": "chrome", "headless": True, "steps": [
            {"action": "fill", "selector": "#q", "value": "xy"},
            {"action": "extractText", "selector": "h1", "name": "title"}]}}
    host.resolve(request.key, status="SUCCEEDED", outputs={"title": "Hi"}, workerName="w1", evidenceCount=2)
    done = replay(browser_workflow(), host)
    assert done.outputs == {"title": "Hi"}
    assert done.steps[1].detail == "Ran 2 browser steps on w1; 2 evidence files"


def test_browser_selectors_may_have_computed_parts() -> None:
    d = (Wf().var("row", "NUMBER", "2.0").node("start", "start")
         .node("b", "browserActions", startUrl="'https://a.test'", steps=[
             {"action": "click", "selector": "tr:nth-child({{row + 1.0}}) td.{{'na' + 'me'}}"}])
         .node("end", "end").link("start>b", "b>end").build())
    host = FakeHost()
    replay(d, host)
    assert host.pending["main||b@1"].details["task"]["steps"][0]["selector"] == "tr:nth-child(3) td.name"
    broken = (Wf().node("start", "start").node("b", "browserActions", startUrl="'https://a.test'", steps=[
        {"action": "click", "selector": "#x{{nothing}}"}]).link("start>b").build())
    assert "invalid-expression" in [e.code for e in validate(broken, StubEnvironment()).errors]


def test_failed_browser_actions_are_retried_but_unknown_outcomes_stop() -> None:
    retry = {"retry": {"maxAttempts": 2, "initialIntervalSeconds": 0, "backoffCoefficient": 1.0}}
    host = FakeHost()
    replay(browser_workflow(**retry), host)
    host.resolve("main||open@1", status="FAILED", workerName="w1",
                 error={"code": "ElementNotFound", "message": "no h1"})
    assert replay(browser_workflow(**retry), host).status == "SUSPENDED"
    host.resolve("main||open@2", status="UNKNOWN", workerName="w2", error={"message": "Worker stopped."})
    stopped = replay(browser_workflow(**retry), host)
    assert stopped.error and stopped.error.code == "OutcomeUnknown"
    assert "on w2 is unknown: Worker stopped. Check the target system" in stopped.error.message


ERP = {"id": "c1", "name": "erp", "type": "BEARER_TOKEN", "headerName": None, "allowedHosts": ["*.example.com"]}


def api_call(**config: Any) -> Wf:
    settings = {"method": "POST", "url": "'https://api.example.com/items/' + id", "credential": "erp",
                "headers": [{"name": "X-Id", "value": "id"}], "body": "{'id': id, 'n': [1, 2.5]}",
                "expectedStatus": "201, 4XX", "responseVariable": "r", **config}
    return (Wf().arg("id", "STRING").out("status", "INTEGER").var("r", "OBJECT", "{}").credential("erp")
            .node("start", "start").node("call", "httpRequest", **settings)
            .node("end", "end", outputs={"status": "int(r.status)"}).link("start>call", "call>end"))


def call(wf: Wf, host: FakeHost, id_: str = "a1", credentials: tuple[dict[str, Any], ...] = (ERP,)) -> Trace:
    return run(wf.build(), {"id": id_}, StubEnvironment(credentials=credentials), Options(host=host))


def test_api_requests_send_concrete_values_and_a_credential_reference() -> None:
    host = FakeHost()
    assert call(api_call(), host).status == "SUSPENDED"
    request = host.pending["main||call@1"]
    assert request.details == {
        "capability": "http", "interactive": False, "attempt": 1, "task": {
            "type": "http", "method": "POST", "url": "https://api.example.com/items/a1", "headers": {"X-Id": "a1"},
            "credential": ERP, "timeoutSeconds": 30, "expectedStatus": ["201", "4xx"], "expectedType": "any",
            "body": {"id": "a1", "n": [1, 2.5]}}}
    host.resolve(request.key, status="SUCCEEDED", outputs={"status": 201}, workerName="w1", evidenceCount=1)
    done = call(api_call(), host)
    assert done.outputs == {"status": 201}
    assert done.steps[1].detail == "POST api.example.com answered 201 on w1; 1 evidence files"


@pytest.mark.parametrize("config, id_, credentials, code", [
    ({"url": "id"}, "http://api.example.com/", (ERP,), "InvalidUrl"),
    ({"url": "id"}, "https://ann:pw@api.example.com/", (ERP,), "InvalidUrl"),
    ({"url": "id"}, "https://api.example.com/a b", (ERP,), "InvalidUrl"),
    ({"url": "id"}, "https://evil.org/?x=.example.com", (ERP,), "HostNotAllowed"),
    ({"url": "id"}, "https://evil.org\\@api.example.com/", (ERP,), "InvalidUrl"),
    ({}, "a\r\nX-Evil: 1", (ERP,), "InvalidUrl"),
    ({"url": "'https://api.example.com/'"}, "a\r\nX-Evil: 1", (ERP,), "InvalidHeader"),
    ({}, "a1", (), "CredentialNotFound")])
def test_unsafe_api_requests_are_never_queued(config: dict[str, Any], id_: str, credentials: Any, code: str) -> None:
    host = FakeHost()
    trace = call(api_call(**config), host, id_, credentials)
    assert trace.error and trace.error.code == code, trace.error
    assert not host.pending


def test_desktop_actions_go_to_workers_that_allow_the_application() -> None:
    wf = (Wf().arg("id", "STRING").var("r", "OBJECT", "{}").node("start", "start")
          .node("erp", "desktopActions", application="erp-client", window="'ERP ' + id", pool="p1", resultVariable="r",
                steps=[{"action": "fill", "selector": "id=a", "value": "id"}, {"action": "press", "value": "'Enter'"}])
          .node("end", "end").link("start>erp", "erp>end"))
    host = FakeHost()
    call(wf, host)
    assert host.pending["main||erp@1"].details == {
        "capability": "desktop:erp-client", "pool": "p1", "interactive": True, "attempt": 1, "task": {
            "type": "desktop", "application": "erp-client", "window": "ERP a1", "steps": [
                {"action": "fill", "selector": "id=a", "value": "a1"}, {"action": "press", "value": "Enter"}]}}


def test_retry_intervals_round_half_up() -> None:
    assert [retry_wait(1, 1.5, attempt) for attempt in (2, 3, 4)] == [1, 2, 2]
    assert retry_wait(5, 1.1, 3) == 6
