package com.studioautomation.platform.workflow;

import static com.studioautomation.platform.workflow.Wf.list;
import static com.studioautomation.platform.workflow.Wf.map;
import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.junit.jupiter.api.Test;

import com.studioautomation.platform.workflow.WorkflowInterpreter.Options;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Status;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Step;
import com.studioautomation.platform.workflow.WorkflowInterpreter.StepStatus;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Trace;
import com.studioautomation.platform.workflow.WorkflowValidatorTests.StubEnvironment;

class WorkflowInterpreterTests {

    final ActivityCatalog catalog = new ActivityCatalog();
    final ExpressionEngine expressions = new ExpressionEngine();
    final WorkflowValidator validator = new WorkflowValidator(catalog, expressions);
    final WorkflowInterpreter interpreter = new WorkflowInterpreter(catalog, expressions, validator);

    Trace run(Wf wf, Map<String, Object> inputs) {
        return run(wf, inputs, new StubEnvironment(), Set.of(), 0);
    }

    Trace run(Wf wf, Map<String, Object> inputs, WorkflowEnvironment env, Set<String> breakpoints, int skip) {
        WorkflowDefinition definition = wf.build();
        assertThat(validator.validate(definition, env).errors()).as("definition must be valid").isEmpty();
        return interpreter.run(definition, inputs, env, new Options(null, breakpoints, skip, null));
    }

    /** Sums invoice amounts, flags totals above a configured limit and returns the total. */
    Wf invoiceTotals() {
        return Wf.create()
                .in("invoices", "LIST", true).out("total", "NUMBER").out("flagged", "BOOLEAN")
                .var("sum", "NUMBER", "0")
                .param("limit", "NUMBER", "invoice.limit")
                .node("start", "start")
                .node("loop", "forEach", "items", "invoices", "itemVariable", "invoice", "itemType", "OBJECT")
                .node("add", "assign", "assignments", list(map("variable", "sum", "value", "sum + double(invoice.amount)")))
                .node("check", "if", "condition", "sum > params.limit")
                .node("warn", "log", "level", "WARN", "message", "'Total ' + string(sum) + ' exceeds limit'")
                .node("end", "end", "outputs", map("total", "sum", "flagged", "sum > params.limit"))
                .link("start", "next", "loop").link("loop", "body", "add").link("loop", "done", "check")
                .link("check", "true", "warn").link("check", "false", "end").link("warn", "next", "end");
    }

    @Test
    void runsLoopsConditionsAndReturnsOutputs() {
        StubEnvironment env = new StubEnvironment().withConfig("invoice.limit", 100.0);
        Trace trace = run(invoiceTotals(), Map.of("invoices", List.of(map("amount", 40), map("amount", 75.5))),
                env, Set.of(), 0);

        assertThat(trace.status()).isEqualTo(Status.COMPLETED);
        assertThat(trace.outputs()).containsEntry("total", 115.5).containsEntry("flagged", true);
        assertThat(trace.steps()).extracting(Step::nodeId)
                .containsExactly("start", "loop", "add", "add", "check", "warn", "end");
        assertThat(trace.steps().get(1).detail()).isEqualTo("2 item(s) processed");
        assertThat(trace.steps().get(3).context()).isEqualTo("loop #2");
        assertThat(trace.steps().get(3).variables()).containsEntry("sum", 115.5);
        assertThat(trace.logs()).singleElement().satisfies(l -> {
            assertThat(l.level()).isEqualTo("WARN");
            assertThat(l.message()).isEqualTo("Total 115.5 exceeds limit");
        });
    }

    @Test
    void breakpointsPauseDeterministicallyAndContinueByReplay() {
        StubEnvironment env = new StubEnvironment().withConfig("invoice.limit", 100.0);
        Map<String, Object> inputs = Map.of("invoices", List.of(map("amount", 10), map("amount", 20), map("amount", 30)));

        Trace first = run(invoiceTotals(), inputs, env, Set.of("add"), 0);
        assertThat(first.status()).isEqualTo(Status.PAUSED);
        assertThat(first.pausedAt().nodeId()).isEqualTo("add");
        assertThat(first.pausedAt().breakpointHit()).isEqualTo(1);
        assertThat(first.steps()).extracting(Step::status)
                .containsExactly(StepStatus.COMPLETED, StepStatus.RUNNING, StepStatus.PAUSED);

        Trace second = run(invoiceTotals(), inputs, env, Set.of("add"), 2);
        assertThat(second.pausedAt().breakpointHit()).isEqualTo(3);
        Step paused = second.steps().getLast();
        assertThat(paused.context()).isEqualTo("loop #3");
        assertThat(paused.variables()).containsEntry("sum", 30.0).containsEntry("invoice", map("amount", 30L));

        Trace done = run(invoiceTotals(), inputs, env, Set.of("add"), 3);
        assertThat(done.status()).isEqualTo(Status.COMPLETED);
        assertThat(done.outputs()).containsEntry("total", 60.0).containsEntry("flagged", false);
    }

    @Test
    void tryCatchHandlesThrownErrors() {
        Wf wf = Wf.create().out("result", "STRING").var("message", "STRING", "")
                .node("start", "start")
                .node("try", "tryCatch", "errorVariable", "err")
                .node("fail", "throw", "code", "InvoiceNotFound", "message", "'Invoice 42 is missing'")
                .node("handle", "assign", "assignments", list(map("variable", "message", "value", "err.code + ': ' + err.message")))
                .node("end", "end", "outputs", map("result", "message"))
                .link("start", "next", "try").link("try", "try", "fail").link("try", "catch", "handle")
                .link("try", "next", "end");
        Trace trace = run(wf, Map.of());
        assertThat(trace.status()).isEqualTo(Status.COMPLETED);
        assertThat(trace.outputs()).containsEntry("result", "InvoiceNotFound: Invoice 42 is missing");
        assertThat(trace.steps()).extracting(Step::nodeId, Step::status).contains(
                org.assertj.core.groups.Tuple.tuple("fail", StepStatus.FAILED),
                org.assertj.core.groups.Tuple.tuple("try", StepStatus.COMPLETED));
    }

    @Test
    void uncaughtErrorsAndLoopLimitsFailTheRun() {
        Wf wf = Wf.create().var("n", "INTEGER", "0")
                .node("start", "start")
                .node("spin", "while", "condition", "true", "maxIterations", 5)
                .node("inc", "assign", "assignments", list(map("variable", "n", "value", "n + 1")))
                .node("end", "end")
                .link("start", "next", "spin").link("spin", "body", "inc").link("spin", "done", "end");
        Trace trace = run(wf, Map.of());
        assertThat(trace.status()).isEqualTo(Status.FAILED);
        assertThat(trace.error().code()).isEqualTo("LoopLimitExceeded");
        assertThat(trace.error().nodeId()).isEqualTo("spin");

        Wf divide = Wf.create().in("d", "INTEGER", true).var("x", "INTEGER", "")
                .node("start", "start")
                .node("calc", "assign", "assignments", list(map("variable", "x", "value", "10 / d")))
                .node("end", "end")
                .link("start", "next", "calc").link("calc", "next", "end");
        Trace failed = run(divide, Map.of("d", 0));
        assertThat(failed.error().code()).isEqualTo("ExpressionError");
        assertThat(failed.error().message()).contains("by zero");
    }

    @Test
    void inputsAreValidatedBeforeTheRunStarts() {
        Wf wf = Wf.create().in("amount", "NUMBER", true, "value > 0.0")
                .node("start", "start").node("end", "end").link("start", "next", "end");
        assertThat(run(wf, Map.of()).error().message()).isEqualTo("Input 'amount' is required.");
        assertThat(run(wf, Map.of("amount", "ten")).error().message()).contains("expected a number but got a string");
        assertThat(run(wf, Map.of("amount", -5)).error().message()).contains("does not satisfy its constraint");
        assertThat(run(wf, Map.of("amount", 5)).status()).isEqualTo(Status.COMPLETED);
        assertThat(run(wf, Map.of("amount", 5, "extra", 1)).error().code()).isEqualTo("InvalidInput");
    }

    @Test
    void switchParallelAndDelayBehaveAsDocumented() {
        Wf wf = Wf.create().in("tier", "STRING", true).out("discount", "INTEGER").out("tags", "LIST")
                .var("rate", "INTEGER", "0").var("a", "LIST", "[]").var("b", "LIST", "[]")
                .node("start", "start")
                .node("sw", "switch", "value", "tier", "cases", list(map("port", "gold", "match", "'gold'")))
                .node("gold", "assign", "assignments", list(map("variable", "rate", "value", "20")))
                .node("par", "parallel", "branches", 2)
                .node("pa", "assign", "assignments", list(map("variable", "a", "value", "['x']")))
                .node("pb", "assign", "assignments", list(map("variable", "b", "value", "['y']")))
                .node("wait", "delay", "seconds", "3600")
                .node("end", "end", "outputs", map("discount", "rate", "tags", "a + b"))
                .link("start", "next", "sw").link("sw", "gold", "gold").link("sw", "default", "par")
                .link("gold", "next", "par").link("par", "branch-1", "pa").link("par", "branch-2", "pb")
                .link("par", "next", "wait").link("wait", "next", "end");
        Trace gold = run(wf, Map.of("tier", "gold"));
        assertThat(gold.outputs()).containsEntry("discount", 20L).containsEntry("tags", List.of("x", "y"));
        Step delay = gold.steps().stream().filter(s -> s.nodeId().equals("wait")).findFirst().orElseThrow();
        assertThat(delay.status()).isEqualTo(StepStatus.SKIPPED);
        assertThat(delay.detail()).contains("debug runs do not wait");
        assertThat(gold.durationMillis()).isLessThan(5000);

        assertThat(run(wf, Map.of("tier", "bronze")).outputs()).containsEntry("discount", 0L);
    }

    @Test
    void subWorkflowsRunPublishedDefinitionsAndReturnOutputs() {
        UUID child = UUID.randomUUID();
        WorkflowDefinition callee = Wf.create().in("amount", "NUMBER", true).out("approved", "BOOLEAN")
                .node("start", "start").node("end", "end", "outputs", map("approved", "amount < 100.0"))
                .link("start", "next", "end").build();
        StubEnvironment env = new StubEnvironment().withSubWorkflow(child, 3, "Approval check", callee);
        Wf caller = Wf.create().in("amount", "NUMBER", true).out("ok", "BOOLEAN").var("approved", "BOOLEAN", "")
                .node("start", "start")
                .node("call", "invokeWorkflow", "automationId", child.toString(), "version", 3,
                        "inputs", map("amount", "amount"), "outputs", map("approved", "approved"))
                .node("end", "end", "outputs", map("ok", "approved"))
                .link("start", "next", "call").link("call", "next", "end");
        Trace trace = run(caller, Map.of("amount", 42.0), env, Set.of(), 0);
        assertThat(trace.status()).isEqualTo(Status.COMPLETED);
        assertThat(trace.outputs()).containsEntry("ok", true);
        assertThat(trace.steps()).extracting(Step::depth, Step::workflow).contains(
                org.assertj.core.groups.Tuple.tuple(1, "Approval check v3"));
    }

    @Test
    void designOnlyActivitiesStopTheRunWithAnExplanation() {
        Wf wf = Wf.create().var("response", "OBJECT", "")
                .node("start", "start")
                .node("call", "httpRequest", "method", "GET", "url", "'https://example.invalid/api'",
                        "responseVariable", "response")
                .node("end", "end")
                .link("start", "next", "call").link("call", "next", "end");
        Trace trace = run(wf, Map.of());
        assertThat(trace.status()).isEqualTo(Status.FAILED);
        assertThat(trace.error().code()).isEqualTo("NotAvailableInDebugRun");
        assertThat(trace.error().message()).contains("Phase 5");
    }

    @Test
    void stepLimitStopsRunawayRuns() {
        Wf wf = Wf.create().var("n", "INTEGER", "0")
                .node("start", "start")
                .node("spin", "while", "condition", "n < 100000", "maxIterations", 100000)
                .node("inc", "assign", "assignments", list(map("variable", "n", "value", "n + 1")))
                .node("end", "end")
                .link("start", "next", "spin").link("spin", "body", "inc").link("spin", "done", "end");
        Trace trace = run(wf, Map.of());
        assertThat(trace.error().code()).isEqualTo("StepLimitExceeded");
        assertThat(trace.steps().size()).isLessThanOrEqualTo(WorkflowInterpreter.Limits.DEBUG.maxSteps() + 1);
    }
}
