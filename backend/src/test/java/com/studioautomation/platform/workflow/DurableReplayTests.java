package com.studioautomation.platform.workflow;

import static com.studioautomation.platform.workflow.Wf.list;
import static com.studioautomation.platform.workflow.Wf.map;
import static org.assertj.core.api.Assertions.assertThat;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.junit.jupiter.api.Test;

import com.studioautomation.platform.workflow.ExecutionHost.WaitKind;
import com.studioautomation.platform.workflow.ExecutionHost.WaitRequest;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Options;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Status;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Step;
import com.studioautomation.platform.workflow.WorkflowInterpreter.StepStatus;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Trace;
import com.studioautomation.platform.workflow.WorkflowValidatorTests.StubEnvironment;

/**
 * The interpreter in execution mode (ADR-0006): durable waits through a host, replay from
 * history, overlapping waits in Parallel, and equivalence with debug runs for workflows that
 * never wait.
 */
class DurableReplayTests {

    static final String APPROVER_ROLE = "00000000-0000-7000-8000-000000000001";

    final ActivityCatalog catalog = new ActivityCatalog();
    final ExpressionEngine expressions = new ExpressionEngine();
    final WorkflowValidator validator = new WorkflowValidator(catalog, expressions);
    final WorkflowInterpreter interpreter = new WorkflowInterpreter(catalog, expressions, validator);

    /** In-memory history: what a real engine stores in execution_wait. */
    static final class FakeHost implements ExecutionHost {
        final Map<String, Map<String, Object>> resolved = new LinkedHashMap<>();
        final Map<String, WaitRequest> pending = new LinkedHashMap<>();
        final Set<String> released = new HashSet<>();
        final List<String> requestedThisReplay = new ArrayList<>();

        @Override
        public Optional<Map<String, Object>> await(WaitRequest request) {
            requestedThisReplay.add(request.key());
            if (released.contains(request.key())) {
                return Optional.empty();
            }
            Map<String, Object> resolution = resolved.get(request.key());
            if (resolution == null) {
                pending.putIfAbsent(request.key(), request);
            }
            return Optional.ofNullable(resolution);
        }

        @Override
        public void release(String key) {
            pending.remove(key);
            released.add(key);
        }

        void resolve(String key, Map<String, Object> resolution) {
            assertThat(pending).containsKey(key);
            pending.remove(key);
            resolved.put(key, resolution);
        }

        void fireAllTimers() {
            new ArrayList<>(pending.values()).stream().filter(w -> w.kind() == WaitKind.TIMER)
                    .forEach(w -> resolve(w.key(), Map.of()));
        }
    }

    /** Stub environment in which the approver role exists. */
    static final class Env implements WorkflowEnvironment {
        final StubEnvironment stub = new StubEnvironment();

        @Override
        public Optional<SubWorkflow> subWorkflow(UUID automationId, int versionNumber) {
            return stub.subWorkflow(automationId, versionNumber);
        }

        @Override
        public boolean configurationKeyExists(String key) {
            return stub.configurationKeyExists(key);
        }

        @Override
        public Optional<Object> configurationValue(String key, UUID environmentId) {
            return stub.configurationValue(key, environmentId);
        }

        @Override
        public boolean roleExists(UUID roleId) {
            return APPROVER_ROLE.equals(roleId.toString());
        }
    }

    Trace replay(WorkflowDefinition definition, Map<String, Object> inputs, WorkflowEnvironment env, FakeHost host) {
        assertThat(validator.validate(definition, env).errors()).as("definition must be valid").isEmpty();
        host.requestedThisReplay.clear();
        return interpreter.run(definition, inputs, env, Options.execution(null, host));
    }

    @Test
    void delaySuspendsUntilTheTimerIsResolvedThenCompletes() {
        WorkflowDefinition wf = Wf.create().out("done", "BOOLEAN")
                .node("start", "start")
                .node("wait", "delay", "seconds", "30")
                .node("log", "log", "message", "'after wait'")
                .node("end", "end", "outputs", map("done", "true"))
                .link("start", "next", "wait").link("wait", "next", "log").link("log", "next", "end").build();
        FakeHost host = new FakeHost();
        Env env = new Env();

        Trace first = replay(wf, Map.of(), env, host);
        assertThat(first.status()).isEqualTo(Status.SUSPENDED);
        assertThat(host.pending).containsOnlyKeys("main||wait");
        assertThat(host.pending.get("main||wait").delaySeconds()).isEqualTo(30);
        assertThat(first.steps()).extracting(Step::nodeId, Step::status)
                .containsExactly(org.assertj.core.groups.Tuple.tuple("start", StepStatus.COMPLETED),
                        org.assertj.core.groups.Tuple.tuple("wait", StepStatus.WAITING));
        assertThat(first.logs()).isEmpty();

        // Replaying without a resolution reaches the same state again.
        Trace again = replay(wf, Map.of(), env, host);
        assertThat(again.status()).isEqualTo(Status.SUSPENDED);
        assertThat(again.steps()).extracting(Step::key).isEqualTo(first.steps().stream().map(Step::key).toList());

        host.fireAllTimers();
        Trace done = replay(wf, Map.of(), env, host);
        assertThat(done.status()).isEqualTo(Status.COMPLETED);
        assertThat(done.outputs()).containsEntry("done", true);
        assertThat(done.steps()).extracting(Step::nodeId).containsExactly("start", "wait", "log", "end");
        assertThat(done.logs()).extracting(WorkflowInterpreter.LogEntry::key).containsExactly("main||log");
    }

    @Test
    void parallelBranchesWaitAtTheSameTime() {
        WorkflowDefinition wf = Wf.create()
                .node("start", "start")
                .node("par", "parallel", "branches", 2)
                .node("w1", "delay", "seconds", "10")
                .node("w2", "delay", "seconds", "10")
                .node("end", "end")
                .link("start", "next", "par").link("par", "branch-1", "w1").link("par", "branch-2", "w2")
                .link("par", "next", "end").build();
        FakeHost host = new FakeHost();

        Trace first = replay(wf, Map.of(), new Env(), host);
        assertThat(first.status()).isEqualTo(Status.SUSPENDED);
        // Both timers are registered in the same replay, so they run concurrently.
        assertThat(host.pending).containsOnlyKeys("main|par.b1|w1", "main|par.b2|w2");
        assertThat(first.steps()).filteredOn(s -> s.nodeId().equals("par")).singleElement()
                .extracting(Step::status).isEqualTo(StepStatus.RUNNING);

        host.resolve("main|par.b2|w2", Map.of());
        assertThat(replay(wf, Map.of(), new Env(), host).status()).isEqualTo(Status.SUSPENDED);
        host.resolve("main|par.b1|w1", Map.of());
        assertThat(replay(wf, Map.of(), new Env(), host).status()).isEqualTo(Status.COMPLETED);
    }

    @Test
    void waitKeysInLoopsAreDistinctPerIteration() {
        WorkflowDefinition wf = Wf.create().in("items", "LIST", true)
                .node("start", "start")
                .node("loop", "forEach", "items", "items", "itemVariable", "item")
                .node("wait", "delay", "seconds", "5")
                .node("end", "end")
                .link("start", "next", "loop").link("loop", "body", "wait").link("loop", "done", "end").build();
        FakeHost host = new FakeHost();
        Map<String, Object> inputs = Map.of("items", List.of(1, 2, 3));
        for (int i = 1; i <= 3; i++) {
            assertThat(replay(wf, inputs, new Env(), host).status()).isEqualTo(Status.SUSPENDED);
            assertThat(host.pending).containsOnlyKeys("main|loop#" + i + "|wait");
            host.fireAllTimers();
        }
        assertThat(replay(wf, inputs, new Env(), host).status()).isEqualTo(Status.COMPLETED);
    }

    WorkflowDefinition approvalWorkflow() {
        return Wf.create().out("result", "STRING").var("comment", "STRING", "")
                .node("start", "start")
                .node("try", "tryCatch", "errorVariable", "err")
                .nodeWithPolicy("approve", "humanApproval", map("timeoutSeconds", 3600),
                        "title", "'Pay invoice'", "assigneeRoleId", APPROVER_ROLE, "commentVariable", "comment")
                .node("yes", "assign", "assignments", list(map("variable", "comment", "value", "'approved: ' + comment")))
                .node("no", "assign", "assignments", list(map("variable", "comment", "value", "'rejected: ' + comment")))
                .node("timedOut", "assign", "assignments", list(map("variable", "comment", "value", "err.code")))
                .node("end", "end", "outputs", map("result", "comment"))
                .link("start", "next", "try").link("try", "try", "approve").link("try", "catch", "timedOut")
                .link("approve", "approved", "yes").link("approve", "rejected", "no").link("try", "next", "end")
                .build();
    }

    @Test
    void approvalsFollowTheDecisionAndTimeoutsAreCatchable() {
        for (var decision : List.of("APPROVED", "REJECTED", "TIMED_OUT")) {
            FakeHost host = new FakeHost();
            Trace waiting = replay(approvalWorkflow(), Map.of(), new Env(), host);
            assertThat(waiting.status()).isEqualTo(Status.SUSPENDED);
            WaitRequest request = host.pending.get("main|try.try|approve");
            assertThat(request.kind()).isEqualTo(WaitKind.APPROVAL);
            assertThat(request.delaySeconds()).isEqualTo(3600);
            assertThat(request.details()).containsEntry("title", "Pay invoice").containsEntry("assigneeRoleId", APPROVER_ROLE);
            assertThat(waiting.steps()).filteredOn(s -> s.nodeId().equals("approve")).singleElement()
                    .extracting(Step::status).isEqualTo(StepStatus.WAITING);

            host.resolve(request.key(), map("decision", decision, "comment", "ok", "decidedBy", "approver@test.local"));
            Trace done = replay(approvalWorkflow(), Map.of(), new Env(), host);
            assertThat(done.status()).isEqualTo(Status.COMPLETED);
            String expected = switch (decision) {
                case "APPROVED" -> "approved: ok";
                case "REJECTED" -> "rejected: ok";
                default -> "ApprovalTimedOut";
            };
            assertThat(done.outputs()).containsEntry("result", expected);
        }
    }

    @Test
    void debugRunsStillStopAtHumanApproval() {
        Trace trace = interpreter.run(approvalWorkflow(), Map.of(), new Env(), new Options(null, Set.of(), 0, null));
        assertThat(trace.status()).isEqualTo(Status.FAILED);
        assertThat(trace.error().code()).isEqualTo("NotAvailableInDebugRun");
    }

    @Test
    void subWorkflowRetriesWaitWithBackoffAndDeadlinesAreReleased() {
        UUID child = UUID.randomUUID();
        WorkflowDefinition callee = Wf.create().in("fail", "BOOLEAN", true)
                .node("start", "start")
                .node("check", "if", "condition", "fail")
                .node("boom", "throw", "code", "Flaky", "message", "'failed'")
                .node("end", "end")
                .link("start", "next", "check").link("check", "true", "boom").link("check", "false", "end").build();
        Env env = new Env();
        env.stub.withSubWorkflow(child, 1, "Flaky step", callee);
        WorkflowDefinition caller = Wf.create().in("fail", "BOOLEAN", true)
                .node("start", "start")
                .nodeWithPolicy("call", "invokeWorkflow",
                        map("timeoutSeconds", 600, "retry", map("maxAttempts", 3, "initialIntervalSeconds", 10,
                                "backoffCoefficient", 2.0)),
                        "automationId", child.toString(), "version", 1, "inputs", map("fail", "fail"))
                .node("end", "end")
                .link("start", "next", "call").link("call", "next", "end").build();

        FakeHost host = new FakeHost();
        Trace first = replay(caller, Map.of("fail", true), env, host);
        assertThat(first.status()).isEqualTo(Status.SUSPENDED);
        assertThat(host.pending).containsOnlyKeys("main||call#retry2");
        assertThat(host.pending.get("main||call#retry2").delaySeconds()).isEqualTo(10);
        assertThat(host.released).contains("main||call#deadline1");
        assertThat(first.steps()).filteredOn(s -> s.nodeId().equals("call")).singleElement()
                .extracting(Step::status).isEqualTo(StepStatus.WAITING);

        host.fireAllTimers();
        replay(caller, Map.of("fail", true), env, host);
        assertThat(host.pending).containsOnlyKeys("main||call#retry3");
        assertThat(host.pending.get("main||call#retry3").delaySeconds()).isEqualTo(20);

        host.fireAllTimers();
        Trace failed = replay(caller, Map.of("fail", true), env, host);
        assertThat(failed.status()).isEqualTo(Status.FAILED);
        assertThat(failed.error().code()).isEqualTo("SubWorkflowFailed");
        assertThat(failed.error().message()).contains("after 3 attempts");
        // Sub-workflow steps are keyed by the calling step and attempt.
        assertThat(failed.steps()).extracting(Step::key).contains("main>/call@1||boom", "main>/call@3||boom");
    }

    @Test
    void aFiredDeadlineFailsTheAttempt() {
        UUID child = UUID.randomUUID();
        WorkflowDefinition callee = Wf.create()
                .node("start", "start").node("slow", "delay", "seconds", "3600").node("end", "end")
                .link("start", "next", "slow").link("slow", "next", "end").build();
        Env env = new Env();
        env.stub.withSubWorkflow(child, 1, "Slow step", callee);
        WorkflowDefinition caller = Wf.create().out("code", "STRING").var("message", "STRING", "'none'")
                .node("start", "start")
                .node("try", "tryCatch", "errorVariable", "err")
                .nodeWithPolicy("call", "invokeWorkflow", map("timeoutSeconds", 60),
                        "automationId", child.toString(), "version", 1)
                .node("caught", "assign", "assignments", list(map("variable", "message", "value", "err.message")))
                .node("end", "end", "outputs", map("code", "message"))
                .link("start", "next", "try").link("try", "try", "call").link("try", "catch", "caught")
                .link("try", "next", "end").build();
        FakeHost host = new FakeHost();
        assertThat(replay(caller, Map.of(), env, host).status()).isEqualTo(Status.SUSPENDED);
        assertThat(host.pending).containsOnlyKeys("main|try.try|call#deadline1", "main>try.try/call@1||slow");

        host.resolve("main|try.try|call#deadline1", Map.of());
        Trace done = replay(caller, Map.of(), env, host);
        assertThat(done.status()).isEqualTo(Status.COMPLETED);
        assertThat(String.valueOf(done.outputs().get("code"))).contains("did not finish within 60 s");
        // The child's timer is no longer requested, so the engine cancels it after this replay.
        assertThat(host.requestedThisReplay).doesNotContain("main>try.try/call@1||slow");
    }

    @Test
    void aFailingBranchStopsTheWorkflowAndAbandonsItsSiblingsWaits() {
        WorkflowDefinition wf = Wf.create()
                .node("start", "start")
                .node("par", "parallel", "branches", 2)
                .node("w1", "delay", "seconds", "60")
                .node("w2", "delay", "seconds", "5")
                .node("boom", "throw", "code", "Broken", "message", "'branch 2 failed'")
                .node("end", "end")
                .link("start", "next", "par").link("par", "branch-1", "w1").link("par", "branch-2", "w2")
                .link("w2", "next", "boom").link("par", "next", "end").build();
        FakeHost host = new FakeHost();
        replay(wf, Map.of(), new Env(), host);
        host.resolve("main|par.b2|w2", Map.of());
        Trace failed = replay(wf, Map.of(), new Env(), host);
        assertThat(failed.status()).isEqualTo(Status.FAILED);
        assertThat(failed.error().code()).isEqualTo("Broken");
    }

    /** Workflows that never wait behave identically in debug runs and executions. */
    @Test
    void executionsMatchDebugRunsForWorkflowsWithoutWaits() {
        StubEnvironment stub = new StubEnvironment().withConfig("invoice.limit", 100.0);
        WorkflowDefinition wf = Wf.create()
                .in("invoices", "LIST", true).out("total", "NUMBER").out("flagged", "BOOLEAN")
                .var("sum", "NUMBER", "0")
                .param("limit", "NUMBER", "invoice.limit")
                .node("start", "start")
                .node("loop", "forEach", "items", "invoices", "itemVariable", "invoice", "itemType", "OBJECT")
                .node("add", "assign", "assignments", list(map("variable", "sum", "value", "sum + double(invoice.amount)")))
                .node("par", "parallel", "branches", 2)
                .node("l1", "log", "message", "'one'")
                .node("l2", "log", "message", "'two'")
                .node("check", "switch", "value", "sum > params.limit",
                        "cases", list(map("port", "high", "match", "true")))
                .node("warn", "log", "level", "WARN", "message", "'high'")
                .node("end", "end", "outputs", map("total", "sum", "flagged", "sum > params.limit"))
                .link("start", "next", "loop").link("loop", "body", "add").link("loop", "done", "par")
                .link("par", "branch-1", "l1").link("par", "branch-2", "l2").link("par", "next", "check")
                .link("check", "high", "warn").link("check", "default", "end").link("warn", "next", "end").build();
        for (List<Object> invoices : List.of(List.<Object>of(), List.<Object>of(map("amount", 40), map("amount", 75.5)),
                List.<Object>of(map("amount", "x")))) {
            Map<String, Object> inputs = Map.of("invoices", invoices);
            Trace debug = interpreter.run(wf, inputs, stub, new Options(null, Set.of(), 0, null));
            Trace execution = interpreter.run(wf, inputs, stub, Options.execution(null, new FakeHost()));
            assertThat(execution.status()).isEqualTo(debug.status());
            assertThat(execution.outputs()).isEqualTo(debug.outputs());
            assertThat(execution.error()).isEqualTo(debug.error());
            assertThat(execution.steps()).extracting(Step::key, Step::status, Step::port, Step::variables)
                    .isEqualTo(debug.steps().stream().map(s -> org.assertj.core.groups.Tuple.tuple(s.key(), s.status(),
                            s.port(), s.variables())).toList());
            assertThat(execution.logs()).isEqualTo(debug.logs());
        }
    }
}
