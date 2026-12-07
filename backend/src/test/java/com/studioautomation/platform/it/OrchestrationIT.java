package com.studioautomation.platform.it;

import static com.studioautomation.platform.workflow.Wf.list;
import static com.studioautomation.platform.workflow.Wf.map;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import java.sql.Connection;
import java.sql.ResultSet;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import tools.jackson.databind.JsonNode;

import com.studioautomation.platform.orchestration.internal.Engine;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.workflow.Wf;

/**
 * The orchestration engine end to end (ADR-0006): executions through their lifecycle, durable
 * timers and approvals, operator actions, time limits, recovery from a dead engine node, work
 * queues with retries and dead letters, schedules, completion triggers and tenant isolation.
 * The engine loop is off; each test drives it with {@link Engine#runDueTasks()} and moves the clock.
 */
class OrchestrationIT extends IntegrationTestSupport {

    static final String ADMIN_ROLE = "00000000-0000-7000-8000-000000000001";
    static final String VIEWER_ROLE = "00000000-0000-7000-8000-000000000003";

    @Autowired
    Engine engine;

    @Autowired
    TestClock clock;

    @Autowired
    JdbcClient jdbc;

    record Fixture(UUID tenant, String admin, String workspace, String project) {
        String path(String suffix) {
            return tenantPath(tenant, suffix);
        }
    }

    Fixture fixture() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String ws = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "Finance"), 201).get("id").asString();
        String project = postJson(tenantPath(tenant, "/workspaces/" + ws + "/projects"), as(admin), Map.of("name", "AP"), 201)
                .get("id").asString();
        return new Fixture(tenant, admin, ws, project);
    }

    /** Creates an automation, saves the workflow and publishes it as version 1. */
    String published(Fixture f, String name, Map<String, Object> definition) throws Exception {
        String a = postJson(f.path("/projects/" + f.project() + "/automations"), as(f.admin()),
                Map.of("name", name, "criticality", "MEDIUM"), 201).get("id").asString();
        JsonNode saved = putJson(f.path("/automations/" + a + "/workflow"), as(f.admin()), Map.of("definition", definition), 200);
        assertThat(saved.get("issues").toString()).doesNotContain("\"ERROR\"");
        postJson(f.path("/automations/" + a + "/versions"), as(f.admin()),
                Map.of("draftVersion", saved.get("version").asLong()), 201);
        return a;
    }

    String member(Fixture f, String roleId) throws Exception {
        String email = unique("member");
        String id = postJson(f.path("/members"), as(f.admin()), Map.of("email", email, "displayName", "M"), 201)
                .get("userId").asString();
        postJson(f.path("/role-assignments"), as(f.admin()), Map.of("roleId", roleId, "userId", id), 201);
        return email;
    }

    JsonNode start(Fixture f, String automation, Map<String, Object> inputs) throws Exception {
        return postJson(f.path("/executions"), as(f.admin()), Map.of("automationId", automation, "inputs", inputs), 201);
    }

    JsonNode execution(Fixture f, String id) throws Exception {
        return getJson(f.path("/executions/" + id), as(f.admin()), 200).get("execution");
    }

    String status(Fixture f, String id) throws Exception {
        return execution(f, id).get("status").asString();
    }

    void advanceClock(Duration by) {
        clock.advance(by);
    }

    static Map<String, Object> doubler() {
        return Wf.create().in("x", "INTEGER", true).out("y", "INTEGER")
                .node("start", "start")
                .node("log", "log", "message", "'doubling ' + string(x)")
                .node("end", "end", "outputs", map("y", "x * 2"))
                .link("start", "next", "log").link("log", "next", "end").asMap();
    }

    static Map<String, Object> delayThenApproval() {
        return Wf.create().out("result", "STRING").var("comment", "STRING", "''")
                .node("start", "start")
                .node("wait", "delay", "seconds", "60")
                .node("approve", "humanApproval", "title", "'Pay invoice'", "assigneeRoleId", ADMIN_ROLE,
                        "commentVariable", "comment")
                .node("yes", "end", "outputs", map("result", "'approved: ' + comment"))
                .node("no", "end", "outputs", map("result", "'rejected: ' + comment"))
                .link("start", "next", "wait").link("wait", "next", "approve")
                .link("approve", "approved", "yes").link("approve", "rejected", "no").asMap();
    }

    static Map<String, Object> sleeper(int seconds, Integer timeoutSeconds) {
        Map<String, Object> wf = Wf.create().out("done", "BOOLEAN")
                .node("start", "start")
                .node("wait", "delay", "seconds", String.valueOf(seconds))
                .node("end", "end", "outputs", map("done", "true"))
                .link("start", "next", "wait").link("wait", "next", "end").asMap();
        if (timeoutSeconds != null) {
            wf.put("settings", map("timeoutSeconds", timeoutSeconds));
        }
        return wf;
    }

    @Test
    void manualExecutionRunsThroughTheLifecycleWithIdempotentStart() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Doubler", doubler());

        var request = post(f.path("/executions")).header("Idempotency-Key", "run-1");
        JsonNode first = send(request, as(f.admin()), Map.of("automationId", a, "inputs", Map.of("x", 21)), 201);
        assertThat(first.get("status").asString()).isEqualTo("QUEUED");
        assertThat(first.get("versionNumber").asInt()).isEqualTo(1);
        // Same key and body: the same execution. Same key, other body: rejected.
        JsonNode again = send(post(f.path("/executions")).header("Idempotency-Key", "run-1"), as(f.admin()),
                Map.of("inputs", Map.of("x", 21), "automationId", a), 200);
        assertThat(again.get("id").asString()).isEqualTo(first.get("id").asString());
        send(post(f.path("/executions")).header("Idempotency-Key", "run-1"), as(f.admin()),
                Map.of("automationId", a, "inputs", Map.of("x", 22)), 422);

        engine.runDueTasks();
        String id = first.get("id").asString();
        JsonNode detail = getJson(f.path("/executions/" + id), as(f.admin()), 200);
        assertThat(detail.get("execution").get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(detail.get("execution").get("outputs").get("y").asInt()).isEqualTo(42);
        assertThat(detail.get("transitions").findValuesAsString("toStatus"))
                .containsExactly("CREATED", "VALIDATING", "QUEUED", "DISPATCHED", "RUNNING", "SUCCEEDED");
        assertThat(detail.get("execution").get("allowedActions").toString()).contains("RERUN").doesNotContain("CANCEL");

        JsonNode steps = getJson(f.path("/executions/" + id + "/steps"), as(f.admin()), 200);
        assertThat(steps.findValuesAsString("nodeId")).containsExactly("start", "log", "end");
        assertThat(steps.findValuesAsString("status")).containsOnly("COMPLETED");
        JsonNode logs = getJson(f.path("/executions/" + id + "/logs"), as(f.admin()), 200);
        assertThat(logs.get(0).get("message").asString()).isEqualTo("doubling 21");

        // Milestones are audited.
        assertThat(auditActions(f.tenant())).contains("EXECUTION_CREATED", "EXECUTION_SUCCEEDED");

        // Re-run creates a new execution with the same inputs.
        JsonNode rerun = postJson(f.path("/executions/" + id + "/rerun"), as(f.admin()), null, 201);
        engine.runDueTasks();
        JsonNode rerunDone = execution(f, rerun.get("id").asString());
        assertThat(rerunDone.get("triggerType").asString()).isEqualTo("RERUN");
        assertThat(rerunDone.get("rerunOf").asString()).isEqualTo(id);
        assertThat(rerunDone.get("outputs").get("y").asInt()).isEqualTo(42);

        JsonNode page = getJson(f.path("/executions?automationId=" + a + "&status=SUCCEEDED"), as(f.admin()), 200);
        assertThat(page.get("totalItems").asLong()).isEqualTo(2);
    }

    @Test
    void invalidInputsFailValidationBeforeQueueingAndViewersCannotStart() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Doubler", doubler());
        JsonNode failed = start(f, a, Map.of());
        assertThat(failed.get("status").asString()).isEqualTo("FAILED");
        assertThat(failed.get("error").get("code").asString()).isEqualTo("ValidationFailed");
        assertThat(failed.get("error").get("problems").get(0).asString()).contains("x");

        String viewer = member(f, VIEWER_ROLE);
        postJson(f.path("/executions"), as(viewer), Map.of("automationId", a, "inputs", Map.of("x", 1)), 403);
        // Viewers can read executions.
        getJson(f.path("/executions/" + failed.get("id").asString()), as(viewer), 200);
        postJson(f.path("/executions/" + failed.get("id").asString() + "/rerun"), as(viewer), null, 403);
    }

    @Test
    void timersAndApprovalsAreDurableWaits() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Pay invoice", delayThenApproval());
        String id = start(f, a, Map.of()).get("id").asString();

        engine.runDueTasks();
        JsonNode detail = getJson(f.path("/executions/" + id), as(f.admin()), 200);
        assertThat(detail.get("execution").get("status").asString()).isEqualTo("RUNNING");
        JsonNode timer = detail.get("waits").get(0);
        assertThat(timer.get("kind").asString()).isEqualTo("TIMER");
        assertThat(timer.get("status").asString()).isEqualTo("PENDING");
        // Nothing happens before the timer is due.
        engine.runDueTasks();
        assertThat(status(f, id)).isEqualTo("RUNNING");

        advanceClock(Duration.ofSeconds(61));
        engine.runDueTasks();
        assertThat(status(f, id)).isEqualTo("WAITING_FOR_APPROVAL");
        JsonNode inbox = getJson(f.path("/approvals"), as(f.admin()), 200);
        JsonNode approval = null;
        for (JsonNode item : inbox) {
            if (item.get("executionId").asString().equals(id)) {
                approval = item;
            }
        }
        assertThat(approval).isNotNull();
        assertThat(approval.get("title").asString()).isEqualTo("Pay invoice");
        assertThat(notifications(f.tenant(), "APPROVAL")).isEqualTo(1);

        // Only members of the approver role may decide.
        String viewer = member(f, VIEWER_ROLE);
        assertThat(getJson(f.path("/approvals"), as(viewer), 200).size()).isZero();
        String approvalPath = "/approvals/" + approval.get("id").asString() + "/decision";
        postJson(f.path(approvalPath), as(viewer), Map.of("decision", "APPROVED"), 403);

        postJson(f.path(approvalPath), as(f.admin()), Map.of("decision", "APPROVED", "comment", "ok to pay"), 200);
        postJson(f.path(approvalPath), as(f.admin()), Map.of("decision", "REJECTED"), 409);
        engine.runDueTasks();
        JsonNode done = execution(f, id);
        assertThat(done.get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(done.get("outputs").get("result").asString()).isEqualTo("approved: ok to pay");
        assertThat(auditActions(f.tenant())).contains("APPROVAL_DECIDED");
        JsonNode steps = getJson(f.path("/executions/" + id + "/steps"), as(f.admin()), 200);
        assertThat(steps.findValuesAsString("nodeId")).containsExactly("start", "wait", "approve", "yes");
        assertThat(steps.findValuesAsString("status")).containsOnly("COMPLETED");
    }

    @Test
    void pauseResumeAndCancel() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Sleeper", sleeper(30, null));
        String id = start(f, a, Map.of()).get("id").asString();
        engine.runDueTasks();

        postJson(f.path("/executions/" + id + "/pause"), as(f.admin()), null, 200);
        advanceClock(Duration.ofSeconds(31));
        engine.runDueTasks();
        JsonNode paused = execution(f, id);
        assertThat(paused.get("status").asString()).isEqualTo("RUNNING");
        assertThat(paused.get("paused").asBoolean()).isTrue();
        assertThat(paused.get("allowedActions").toString()).contains("RESUME");

        postJson(f.path("/executions/" + id + "/resume"), as(f.admin()), null, 200);
        engine.runDueTasks();
        assertThat(status(f, id)).isEqualTo("SUCCEEDED");

        String second = start(f, a, Map.of()).get("id").asString();
        engine.runDueTasks();
        JsonNode cancelled = postJson(f.path("/executions/" + second + "/cancel"), as(f.admin()),
                Map.of("reason", "not needed"), 200);
        assertThat(cancelled.get("status").asString()).isEqualTo("CANCELLED");
        JsonNode detail = getJson(f.path("/executions/" + second), as(f.admin()), 200);
        assertThat(detail.get("waits").get(0).get("status").asString()).isEqualTo("CANCELLED");
        postJson(f.path("/executions/" + second + "/cancel"), as(f.admin()), null, 409);
        advanceClock(Duration.ofSeconds(31));
        engine.runDueTasks();
        assertThat(status(f, second)).isEqualTo("CANCELLED");
        assertThat(auditActions(f.tenant())).contains("EXECUTION_PAUSED", "EXECUTION_RESUMED", "EXECUTION_CANCELLED");
    }

    @Test
    void workflowTimeLimitEndsTheExecution() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Too slow", sleeper(300, 30));
        String id = start(f, a, Map.of()).get("id").asString();
        engine.runDueTasks();
        assertThat(execution(f, id).get("deadlineAt").isNull()).isFalse();
        advanceClock(Duration.ofSeconds(31));
        engine.runDueTasks();
        JsonNode e = execution(f, id);
        assertThat(e.get("status").asString()).isEqualTo("TIMED_OUT");
        assertThat(e.get("error").get("code").asString()).isEqualTo("ExecutionTimedOut");
        assertThat(notifications(f.tenant(), "EXECUTION")).isEqualTo(1);
    }

    @Test
    void tasksOfADeadEngineNodeAreTakenOverAndDispatchedExecutionsComplete() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Doubler", doubler());
        String id = start(f, a, Map.of("x", 5)).get("id").asString();

        // Another node claimed the task, moved the execution to DISPATCHED and died without a trace.
        UUID deadNode = UUID.randomUUID();
        OffsetDateTime now = OffsetDateTime.now(clock);
        try (Connection owner = ownerConnection()) {
            var node = owner.prepareStatement("insert into engine_node (id, host, started_at, heartbeat_at) values (?, 'dead', ?, ?)");
            node.setObject(1, deadNode);
            node.setObject(2, now.minusMinutes(5));
            node.setObject(3, now.minusMinutes(2));
            node.executeUpdate();
            var lease = owner.prepareStatement("update engine_task set lease_owner = ?, lease_until = ? where subject_id = ?");
            lease.setObject(1, deadNode);
            lease.setObject(2, now.plusMinutes(30));
            lease.setObject(3, UUID.fromString(id));
            assertThat(lease.executeUpdate()).isEqualTo(1);
            owner.createStatement().executeUpdate("update execution set status = 'DISPATCHED' where id = '" + id + "'");
        }
        // The dead node's lease is released at this node's heartbeat and the execution finishes.
        engine.runDueTasks();
        JsonNode e = execution(f, id);
        assertThat(e.get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(e.get("outputs").get("y").asInt()).isEqualTo(10);
    }

    static Map<String, Object> itemProcessor() {
        return Wf.create().in("item", "OBJECT", true).out("handled", "STRING")
                .node("start", "start")
                .node("wait", "delay", "seconds", "int(item.seconds)")
                .node("kind", "switch", "value", "string(item.mode)", "cases",
                        list(map("port", "business", "match", "'business'"), map("port", "flaky", "match", "'flaky'")))
                .node("business", "throw", "code", "BusinessRuleViolated", "message", "'invoice is not payable'")
                .node("flaky", "throw", "code", "Flaky", "message", "'temporary failure'")
                .node("end", "end", "outputs", map("handled", "string(item.ref)"))
                .link("start", "next", "wait").link("wait", "next", "kind")
                .link("kind", "business", "business").link("kind", "flaky", "flaky").link("kind", "default", "end").asMap();
    }

    @Test
    void workQueueRunsItemsWithConcurrencyRetriesAndDeadLetters() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Process item", itemProcessor());
        JsonNode queue = postJson(f.path("/queues"), as(f.admin()), Map.of("name", "Invoices", "automationId", a,
                "versionNumber", 1, "itemArgument", "item", "maxConcurrency", 1, "maxAttempts", 2,
                "retryInitialSeconds", 10, "retryBackoff", 2), 201);
        String q = queue.get("id").asString();
        String items = "/queues/" + q + "/items";
        String slow = postJson(f.path(items), as(f.admin()), Map.of("reference", "INV-1",
                "payload", Map.of("ref", "INV-1", "mode", "ok", "seconds", 30)), 201).get("id").asString();
        String ok = postJson(f.path(items), as(f.admin()), Map.of("reference", "INV-2",
                "payload", Map.of("ref", "INV-2", "mode", "ok", "seconds", 0)), 201).get("id").asString();
        String business = postJson(f.path(items), as(f.admin()), Map.of("reference", "INV-3",
                "payload", Map.of("ref", "INV-3", "mode", "business", "seconds", 0)), 201).get("id").asString();
        String flaky = postJson(f.path(items), as(f.admin()), Map.of("reference", "INV-4",
                "payload", Map.of("ref", "INV-4", "mode", "flaky", "seconds", 0)), 201).get("id").asString();
        // A business reference is accepted once per queue.
        JsonNode duplicate = postJson(f.path(items), as(f.admin()), Map.of("reference", "INV-1", "payload", Map.of()), 409);
        assertThat(duplicate.get("duplicateReference").asString()).isEqualTo("INV-1");

        // Concurrency 1: the slow item holds the only slot.
        engine.runDueTasks();
        JsonNode counts = getJson(f.path("/queues/" + q), as(f.admin()), 200).get("counts");
        assertThat(counts.get("IN_PROGRESS").asLong()).isEqualTo(1);
        assertThat(counts.get("NEW").asLong()).isEqualTo(3);

        advanceClock(Duration.ofSeconds(31));
        engine.runDueTasks();
        assertThat(item(f, slow).get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(item(f, slow).get("result").get("handled").asString()).isEqualTo("INV-1");
        assertThat(item(f, ok).get("status").asString()).isEqualTo("SUCCEEDED");
        JsonNode businessItem = item(f, business);
        assertThat(businessItem.get("status").asString()).isEqualTo("FAILED");
        assertThat(businessItem.get("attempts").asInt()).isEqualTo(1);
        assertThat(businessItem.get("lastError").get("code").asString()).isEqualTo("BusinessRuleViolated");
        JsonNode flakyItem = item(f, flaky);
        assertThat(flakyItem.get("status").asString()).isEqualTo("RETRY_PENDING");

        advanceClock(Duration.ofSeconds(11));
        engine.runDueTasks();
        flakyItem = item(f, flaky);
        assertThat(flakyItem.get("status").asString()).isEqualTo("DEAD_LETTER");
        assertThat(flakyItem.get("attempts").asInt()).isEqualTo(2);
        JsonNode history = getJson(f.path("/work-items/" + flaky), as(f.admin()), 200).get("events");
        assertThat(history.findValuesAsString("toStatus"))
                .containsExactly("NEW", "IN_PROGRESS", "RETRY_PENDING", "IN_PROGRESS", "DEAD_LETTER");

        // Requeue gives a fresh attempt budget.
        JsonNode requeued = postJson(f.path("/work-items/" + flaky + "/requeue"), as(f.admin()), null, 200);
        assertThat(requeued.get("status").asString()).isEqualTo("NEW");
        assertThat(requeued.get("attempts").asInt()).isZero();

        // Cancelling an item in progress cancels its execution.
        String waiting = postJson(f.path(items), as(f.admin()), Map.of("reference", "INV-5",
                "payload", Map.of("ref", "INV-5", "mode", "ok", "seconds", 600), "priority", 100), 201).get("id").asString();
        engine.runDueTasks();
        JsonNode inProgress = item(f, waiting);
        assertThat(inProgress.get("status").asString()).isEqualTo("IN_PROGRESS");
        postJson(f.path("/work-items/" + waiting + "/cancel"), as(f.admin()), null, 200);
        assertThat(item(f, waiting).get("status").asString()).isEqualTo("CANCELLED");
        assertThat(status(f, inProgress.get("executionId").asString())).isEqualTo("CANCELLED");
    }

    JsonNode item(Fixture f, String id) throws Exception {
        return getJson(f.path("/work-items/" + id), as(f.admin()), 200).get("item");
    }

    @Test
    void schedulesFireOnceMissFiresAndHonourExcludedDates() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Doubler", doubler());
        JsonNode preview = postJson(f.path("/triggers/cron-preview"), as(f.admin()),
                Map.of("cron", "*/5 * * * *", "timeZone", "Asia/Kolkata"), 200);
        assertThat(preview.size()).isEqualTo(5);

        JsonNode cron = postJson(f.path("/triggers"), as(f.admin()), Map.of("name", "Every 5 minutes", "automationId", a,
                "versionNumber", 1, "kind", "SCHEDULE", "inputs", Map.of("x", 3), "scheduleType", "CRON",
                "cron", "*/5 * * * *", "timeZone", "UTC", "misfirePolicy", "SKIP"), 201);
        String trigger = cron.get("id").asString();
        OffsetDateTime next = OffsetDateTime.parse(cron.get("nextFireAt").asString());
        assertThat(next.getMinute() % 5).isZero();

        advanceClock(Duration.between(OffsetDateTime.now(clock), next).plusSeconds(1));
        engine.runDueTasks();
        JsonNode events = getJson(f.path("/triggers/" + trigger + "/events"), as(f.admin()), 200);
        assertThat(events.get(0).get("event").asString()).isEqualTo("FIRED");
        String executionId = events.get(0).get("executionId").asString();
        JsonNode e = execution(f, executionId);
        assertThat(e.get("triggerType").asString()).isEqualTo("SCHEDULE");
        assertThat(e.get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(e.get("outputs").get("y").asInt()).isEqualTo(6);
        // Processing the same fire again changes nothing.
        engine.runDueTasks();
        assertThat(getJson(f.path("/triggers/" + trigger + "/events"), as(f.admin()), 200).findValuesAsString("event"))
                .containsExactly("FIRED", "CREATED");

        // The engine was "down" for 20 minutes: the missed fire is skipped, not made up.
        advanceClock(Duration.ofMinutes(20));
        engine.runDueTasks();
        events = getJson(f.path("/triggers/" + trigger + "/events"), as(f.admin()), 200);
        assertThat(events.get(0).get("event").asString()).isEqualTo("MISSED");
        JsonNode after = getJson(f.path("/triggers/" + trigger), as(f.admin()), 200);
        assertThat(OffsetDateTime.parse(after.get("nextFireAt").asString())).isAfter(OffsetDateTime.now(clock));
        postJson(f.path("/triggers/" + trigger + "/disable"), as(f.admin()), null, 200);

        // A one-time schedule on an excluded date does not run.
        OffsetDateTime runAt = OffsetDateTime.now(clock).plusHours(1).withOffsetSameInstant(ZoneOffset.UTC);
        JsonNode once = postJson(f.path("/triggers"), as(f.admin()), Map.of("name", "Once", "automationId", a,
                "versionNumber", 1, "kind", "SCHEDULE", "inputs", Map.of("x", 1), "scheduleType", "ONCE",
                "runAt", runAt.toString(), "timeZone", "UTC", "excludedDates", List.of(runAt.toLocalDate().toString())), 201);
        advanceClock(Duration.ofHours(1).plusSeconds(1));
        engine.runDueTasks();
        events = getJson(f.path("/triggers/" + once.get("id").asString() + "/events"), as(f.admin()), 200);
        assertThat(events.get(0).get("event").asString()).isEqualTo("SKIPPED_CALENDAR");
        assertThat(getJson(f.path("/triggers/" + once.get("id").asString()), as(f.admin()), 200).get("nextFireAt").isNull())
                .isTrue();
    }

    @Test
    void completionTriggersChainExecutionsUpToTheDepthLimit() throws Exception {
        Fixture f = fixture();
        String source = published(f, "Doubler", doubler());
        Map<String, Object> follower = Wf.create().in("upstream", "OBJECT", true).out("seen", "STRING")
                .node("start", "start").node("end", "end", "outputs", map("seen", "string(upstream.outputs.y)"))
                .link("start", "next", "end").asMap();
        String target = published(f, "Follower", follower);
        postJson(f.path("/triggers"), as(f.admin()), Map.of("name", "After doubler", "automationId", target,
                "versionNumber", 1, "kind", "COMPLETION", "sourceAutomationId", source,
                "sourceStatuses", List.of("SUCCEEDED"), "upstreamArgument", "upstream"), 201);
        start(f, source, Map.of("x", 4));
        engine.runDueTasks();
        JsonNode followers = getJson(f.path("/executions?automationId=" + target), as(f.admin()), 200).get("items");
        assertThat(followers.size()).isEqualTo(1);
        assertThat(followers.get(0).get("triggerType").asString()).isEqualTo("AUTOMATION_COMPLETED");
        assertThat(followers.get(0).get("chainDepth").asInt()).isEqualTo(1);
        assertThat(followers.get(0).get("outputs").get("seen").asString()).isEqualTo("8");

        // A trigger on itself stops at depth 10.
        String loop = published(f, "Loop", sleeper(0, null));
        String self = postJson(f.path("/triggers"), as(f.admin()), Map.of("name", "Again", "automationId", loop,
                "versionNumber", 1, "kind", "COMPLETION", "sourceAutomationId", loop,
                "sourceStatuses", List.of("SUCCEEDED")), 201).get("id").asString();
        start(f, loop, Map.of());
        engine.runDueTasks();
        JsonNode chain = getJson(f.path("/executions?automationId=" + loop + "&size=50"), as(f.admin()), 200);
        assertThat(chain.get("totalItems").asLong()).isEqualTo(11);
        JsonNode events = getJson(f.path("/triggers/" + self + "/events"), as(f.admin()), 200);
        assertThat(events.get(0).get("event").asString()).isEqualTo("FAILED");
        assertThat(events.get(0).get("detail").asString()).contains("depth 10");
    }

    @Test
    void executionsAndQueuesAreIsolatedBetweenTenants() throws Exception {
        Fixture f = fixture();
        String a = published(f, "Doubler", doubler());
        String id = start(f, a, Map.of("x", 1)).get("id").asString();
        engine.runDueTasks();
        postJson(f.path("/queues"), as(f.admin()), Map.of("name", "Q", "automationId", a, "versionNumber", 1,
                "itemArgument", "x", "maxConcurrency", 1, "maxAttempts", 1, "retryInitialSeconds", 0, "retryBackoff", 1), 201);

        Fixture other = fixture();
        getJson(other.path("/executions/" + id), as(other.admin()), 404);
        // A non-member is told the tenant does not exist.
        getJson(f.path("/executions/" + id), as(other.admin()), 404);
        assertThat(getJson(other.path("/executions"), as(other.admin()), 200).get("totalItems").asLong()).isZero();
        assertThat(getJson(other.path("/queues"), as(other.admin()), 200).size()).isZero();

        for (String table : List.of("execution", "execution_transition", "execution_step", "execution_log",
                "execution_wait", "work_queue", "automation_trigger", "idempotency_key")) {
            long seen = TenantContext.callAs(other.tenant(), () -> jdbc.sql("select count(*) from " + table)
                    .query(Long.class).single());
            assertThat(seen).as(table).isZero();
            long own = TenantContext.callAs(f.tenant(), () -> jdbc.sql("select count(*) from " + table)
                    .query(Long.class).single());
            if (List.of("execution", "execution_transition", "execution_step", "execution_log", "work_queue").contains(table)) {
                assertThat(own).as(table).isPositive();
            }
        }
    }

    List<String> auditActions(UUID tenant) throws Exception {
        List<String> actions = new ArrayList<>();
        try (Connection owner = ownerConnection();
             ResultSet rs = owner.createStatement().executeQuery(
                     "select action from audit_event where tenant_id = '" + tenant + "'")) {
            while (rs.next()) {
                actions.add(rs.getString(1));
            }
        }
        return actions;
    }

    long notifications(UUID tenant, String category) throws Exception {
        try (Connection owner = ownerConnection();
             ResultSet rs = owner.createStatement().executeQuery("select count(*) from notification where tenant_id = '"
                     + tenant + "' and category = '" + category + "'")) {
            rs.next();
            return rs.getLong(1);
        }
    }
}
