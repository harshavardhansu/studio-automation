package com.studioautomation.platform.it;

import static com.studioautomation.platform.workflow.Wf.list;
import static com.studioautomation.platform.workflow.Wf.map;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import java.sql.Connection;
import java.sql.ResultSet;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import tools.jackson.databind.JsonNode;

import com.studioautomation.platform.orchestration.internal.Engine;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.workflow.Wf;

/**
 * Workers and worker tasks end to end (ADR-0007), with the worker program simulated over the real
 * worker API: registration and credentials, claiming, starting, evidence, results, lease expiry
 * (re-queue before start, UNKNOWN after start), retries, timeouts, cancellation, automatic
 * quarantine, maintenance, pools and tenant isolation.
 */
class WorkforceIT extends IntegrationTestSupport {

    static final String VIEWER_ROLE = "00000000-0000-7000-8000-000000000003";
    static final byte[] PNG = {(byte) 0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n', 0, 0, 0, 13, 'I', 'H', 'D', 'R', 1, 2};

    @Autowired
    Engine engine;

    @Autowired
    TestClock clock;

    @Autowired
    org.springframework.jdbc.core.simple.JdbcClient jdbc;

    record Fixture(UUID tenant, String admin, String workspace, String project) {
        String path(String suffix) {
            return tenantPath(tenant, suffix);
        }
    }

    record Worker(String id, String secret) {
    }

    Fixture fixture() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String ws = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "Ops"), 201).get("id").asString();
        String project = postJson(tenantPath(tenant, "/workspaces/" + ws + "/projects"), as(admin), Map.of("name", "Vendors"),
                201).get("id").asString();
        return new Fixture(tenant, admin, ws, project);
    }

    static RequestPostProcessor anonymous() {
        return request -> request;
    }

    static RequestPostProcessor worker(Worker w) {
        return request -> {
            request.addHeader("Authorization", "Worker " + w.id() + "." + w.secret());
            return request;
        };
    }

    static Map<String, Object> agent(String... capabilities) {
        return map("capabilities", List.of(capabilities), "agentVersion", "0.1.0", "os", "Test OS", "hostName", "test-host",
                "sessionType", "UNATTENDED", "slots", 1);
    }

    Worker newWorker(Fixture f, String name, String pool) throws Exception {
        JsonNode created = postJson(f.path("/workers"), as(f.admin()), map("name", name, "pool", pool), 201);
        String key = created.get("registrationKey").asString();
        JsonNode reg = postJson("/api/v1/worker/register", anonymous(), map("registrationKey", key, "agent", agent("browser")),
                200);
        Worker w = new Worker(reg.get("workerId").asString(), reg.get("secret").asString());
        heartbeat(w, List.of());
        return w;
    }

    JsonNode heartbeat(Worker w, List<String> running) throws Exception {
        return postJson("/api/v1/worker/heartbeat", worker(w), map("agent", agent("browser"), "runningTaskIds", running), 200);
    }

    JsonNode claim(Worker w) throws Exception {
        MvcResult r = mvc.perform(post("/api/v1/worker/tasks/claim?waitSeconds=0").with(worker(w))).andReturn();
        int status = r.getResponse().getStatus();
        assertThat(status).as(r.getResponse().getContentAsString()).isIn(200, 204);
        return status == 204 ? null : json.readTree(r.getResponse().getContentAsString());
    }

    int evidence(Worker w, String task, String kind, String type, byte[] body) throws Exception {
        return mvc.perform(post("/api/v1/worker/tasks/" + task + "/evidence?kind=" + kind + "&name=final").with(worker(w))
                .contentType(type).content(body)).andReturn().getResponse().getStatus();
    }

    JsonNode result(Worker w, String task, String status, Map<String, Object> outputs, String code, boolean infra)
            throws Exception {
        return postJson("/api/v1/worker/tasks/" + task + "/result", worker(w), map("status", status, "outputs", outputs,
                "errorCode", code, "errorMessage", code == null ? null : code + " happened", "infrastructureFailure", infra), 200);
    }

    String published(Fixture f, String name, Map<String, Object> definition) throws Exception {
        String a = postJson(f.path("/projects/" + f.project() + "/automations"), as(f.admin()),
                Map.of("name", name, "criticality", "MEDIUM"), 201).get("id").asString();
        JsonNode saved = putJson(f.path("/automations/" + a + "/workflow"), as(f.admin()), Map.of("definition", definition), 200);
        assertThat(saved.get("issues").toString()).doesNotContain("\"ERROR\"");
        postJson(f.path("/automations/" + a + "/versions"), as(f.admin()),
                Map.of("draftVersion", saved.get("version").asLong()), 201);
        return a;
    }

    static Map<String, Object> registerVendor(Map<String, Object> policy, String pool) {
        List<Object> steps = list(
                map("action", "fill", "selector", "#name", "value", "vendor + ' Ltd'"),
                map("action", "click", "selector", "#submit"),
                map("action", "expectText", "selector", "#result", "value", "'Registered'"),
                map("action", "extractText", "selector", "#reference", "name", "reference"));
        Object[] config = {"startUrl", "'https://portal.example.test/vendors/new'", "steps", steps, "browser", "chrome",
                "display", "headless", "pool", pool, "resultVariable", "page"};
        Wf wf = Wf.create().in("vendor", "STRING", true).out("reference", "STRING").var("page", "OBJECT", "{}")
                .node("start", "start");
        wf = policy == null ? wf.node("browse", "browserActions", config) : wf.nodeWithPolicy("browse", "browserActions",
                policy, config);
        return wf.node("end", "end", "outputs", map("reference", "string(page.extracted.reference)"))
                .link("start", "next", "browse").link("browse", "next", "end").asMap();
    }

    String start(Fixture f, String automation) throws Exception {
        return postJson(f.path("/executions"), as(f.admin()), Map.of("automationId", automation,
                "inputs", Map.of("vendor", "Acme")), 201).get("id").asString();
    }

    JsonNode execution(Fixture f, String id) throws Exception {
        return getJson(f.path("/executions/" + id), as(f.admin()), 200).get("execution");
    }

    List<String> events(Fixture f, Worker w) throws Exception {
        List<String> events = new ArrayList<>();
        getJson(f.path("/workers/" + w.id() + "/events"), as(f.admin()), 200).forEach(e -> events.add(e.get("event").asString()));
        return events;
    }

    @Test
    void aRegisteredWorkerRunsABrowserTaskAndItsEvidenceIsKept() throws Exception {
        Fixture f = fixture();
        String viewer = unique("viewer");
        String viewerId = postJson(f.path("/members"), as(f.admin()), Map.of("email", viewer, "displayName", "V"), 201)
                .get("userId").asString();
        postJson(f.path("/role-assignments"), as(f.admin()), Map.of("roleId", VIEWER_ROLE, "userId", viewerId), 201);
        postJson(f.path("/workers"), as(viewer), map("name", "nope"), 403);

        // Registration: the key works once; only hashes are stored.
        JsonNode created = postJson(f.path("/workers"), as(f.admin()), map("name", "Robot 1", "pool", "default"), 201);
        String key = created.get("registrationKey").asString();
        assertThat(created.get("worker").get("state").asString()).isEqualTo("PENDING_REGISTRATION");
        postJson("/api/v1/worker/register", anonymous(), map("registrationKey", "wrk_reg_wrong", "agent", agent("browser")), 401);
        JsonNode reg = postJson("/api/v1/worker/register", anonymous(), map("registrationKey", key, "agent", agent("browser")),
                200);
        postJson("/api/v1/worker/register", anonymous(), map("registrationKey", key, "agent", agent("browser")), 401);
        Worker w = new Worker(reg.get("workerId").asString(), reg.get("secret").asString());
        try (Connection c = ownerConnection(); ResultSet rs = c.createStatement().executeQuery(
                "select secret_hash, registration_key_hash from worker_credential where worker_id = '" + w.id() + "'")) {
            rs.next();
            assertThat(rs.getString(1)).hasSize(64).isNotEqualTo(w.secret());
            assertThat(rs.getString(2)).isNull();
        }

        // Worker credentials only work on worker endpoints, and user tokens do not work there.
        postJson("/api/v1/worker/heartbeat", anonymous(), map("agent", agent("browser")), 401);
        // A user (here injected as an authenticated JWT principal) is never a worker.
        postJson("/api/v1/worker/heartbeat", as(f.admin()), map("agent", agent("browser")), 403);
        postJson("/api/v1/worker/heartbeat", worker(new Worker(w.id(), "wrong")), map("agent", agent("browser")), 401);
        getJson(f.path("/workers"), worker(w), 401);
        postJson("/api/v1/worker/heartbeat", worker(w), map("agent", map("capabilities", List.of("browser"),
                "agentVersion", "0.0.1")), 400);
        heartbeat(w, List.of());
        JsonNode listed = getJson(f.path("/workers"), as(viewer), 200).get(0);
        assertThat(listed.get("state").asString()).isEqualTo("ONLINE");
        assertThat(listed.get("capabilities").get(0).asString()).isEqualTo("browser");

        // The execution waits for a worker; the task carries evaluated values only.
        String automation = published(f, "Register vendor", registerVendor(null, ""));
        String exec = start(f, automation);
        engine.runDueTasks();
        assertThat(execution(f, exec).get("status").asString()).isEqualTo("RUNNING");
        JsonNode task = claim(w);
        assertThat(task).isNotNull();
        String taskId = task.get("taskId").asString();
        assertThat(task.get("payload").get("steps").get(0).get("value").asString()).isEqualTo("Acme Ltd");
        assertThat(task.get("payload").get("startUrl").asString()).isEqualTo("https://portal.example.test/vendors/new");
        assertThat(claim(w)).isNull();

        // Evidence only while running, PNG only.
        assertThat(evidence(w, taskId, "SCREENSHOT", "image/png", PNG)).isEqualTo(409);
        assertThat(postJson("/api/v1/worker/tasks/" + taskId + "/start", worker(w), null, 200).get("accepted").asBoolean())
                .isTrue();
        assertThat(evidence(w, taskId, "SCREENSHOT", "image/png", "not a png".getBytes())).isEqualTo(400);
        assertThat(evidence(w, taskId, "SCREENSHOT", "image/png", PNG)).isEqualTo(200);

        JsonNode accepted = result(w, taskId, "SUCCEEDED", map("extracted", map("reference", "VEN-1042"),
                "url", "https://portal.example.test/vendors/1042", "title", "Vendor"), null, false);
        assertThat(accepted.get("accepted").asBoolean()).isTrue();
        assertThat(result(w, taskId, "SUCCEEDED", map(), null, false).get("accepted").asBoolean()).isFalse();
        engine.runDueTasks();

        JsonNode done = execution(f, exec);
        assertThat(done.get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(done.get("outputs").get("reference").asString()).isEqualTo("VEN-1042");
        JsonNode evidence = getJson(f.path("/executions/" + exec + "/evidence"), as(viewer), 200);
        assertThat(evidence).hasSize(1);
        assertThat(evidence.get(0).get("sha256").asString()).hasSize(64);
        MvcResult content = mvc.perform(get(f.path("/executions/" + exec + "/evidence/" + evidence.get(0).get("id").asString()
                + "/content")).with(as(viewer))).andReturn();
        assertThat(content.getResponse().getContentType()).isEqualTo("image/png");
        assertThat(content.getResponse().getContentAsByteArray()).isEqualTo(PNG);
        JsonNode tasks = getJson(f.path("/executions/" + exec + "/worker-tasks"), as(viewer), 200);
        assertThat(tasks.get(0).get("status").asString()).isEqualTo("SUCCEEDED");
        assertThat(events(f, w)).contains("CREATED", "REGISTERED", "TASK_ASSIGNED", "TASK_SUCCEEDED");

        // Evidence is immutable, even for the schema owner.
        try (Connection c = ownerConnection()) {
            assertThat(org.assertj.core.api.Assertions.catchThrowable(() -> c.createStatement()
                    .executeUpdate("delete from execution_evidence where execution_id = '" + exec + "'")))
                    .hasMessageContaining("immutable");
        }

        // Revoked workers are refused.
        postJson(f.path("/workers/" + w.id() + "/revoke"), as(f.admin()), null, 200);
        postJson("/api/v1/worker/heartbeat", worker(w), map("agent", agent("browser")), 401);
    }

    @Test
    void anExpiredLeaseRequeuesUnstartedTasksAndMakesStartedOnesUnknown() throws Exception {
        Fixture f = fixture();
        Worker w = newWorker(f, "Robot", "default");
        String automation = published(f, "Register vendor", registerVendor(null, ""));
        String exec = start(f, automation);
        engine.runDueTasks();

        // Claimed but never started: nothing was done, so the task is queued again.
        String first = claim(w).get("taskId").asString();
        clock.advance(Duration.ofSeconds(61));
        engine.runDueTasks();
        heartbeat(w, List.of(first));
        String second = claim(w).get("taskId").asString();
        assertThat(second).isEqualTo(first);
        assertThat(events(f, w)).contains("TASK_RETURNED");

        // Started, then the worker disappears: the outcome is unknown and never retried.
        postJson("/api/v1/worker/tasks/" + second + "/start", worker(w), null, 200);
        clock.advance(Duration.ofSeconds(61));
        engine.runDueTasks();
        JsonNode e = execution(f, exec);
        assertThat(e.get("status").asString()).isEqualTo("UNKNOWN");
        assertThat(e.get("error").get("code").asString()).isEqualTo("OutcomeUnknown");
        assertThat(e.get("error").get("message").asString()).contains("stopped reporting");
        assertThat(result(w, second, "SUCCEEDED", map(), null, false).get("accepted").asBoolean()).isFalse();
        heartbeat(w, List.of());
        assertThat(claim(w)).isNull();
    }

    @Test
    void failuresRetryAndQuarantineCancellationAbortsAndPoolsAndMaintenanceAreHonoured() throws Exception {
        Fixture f = fixture();
        Worker w = newWorker(f, "Robot", "default");
        Map<String, Object> policy = map("timeoutSeconds", 300,
                "retry", map("maxAttempts", 2, "initialIntervalSeconds", 0, "backoffCoefficient", 1.0));
        String automation = published(f, "Register vendor", registerVendor(policy, ""));

        // Two infrastructure failures: the retry policy is used up and the error is a normal workflow error.
        String exec = start(f, automation);
        engine.runDueTasks();
        for (int attempt = 1; attempt <= 2; attempt++) {
            String t = claim(w).get("taskId").asString();
            postJson("/api/v1/worker/tasks/" + t + "/start", worker(w), null, 200);
            result(w, t, "FAILED", map(), "WorkerInfrastructureFailure", true);
            engine.runDueTasks();
        }
        JsonNode failed = execution(f, exec);
        assertThat(failed.get("status").asString()).isEqualTo("FAILED");
        assertThat(failed.get("error").get("code").asString()).isEqualTo("WorkerInfrastructureFailure");

        // The third consecutive infrastructure failure quarantines the worker.
        String exec2 = start(f, automation);
        engine.runDueTasks();
        String t3 = claim(w).get("taskId").asString();
        postJson("/api/v1/worker/tasks/" + t3 + "/start", worker(w), null, 200);
        result(w, t3, "FAILED", map(), "WorkerInfrastructureFailure", true);
        engine.runDueTasks();
        JsonNode quarantined = getJson(f.path("/workers/" + w.id()), as(f.admin()), 200);
        assertThat(quarantined.get("state").asString()).isEqualTo("QUARANTINED");
        assertThat(quarantined.get("quarantineReason").asString()).contains("3 consecutive");
        assertThat(claim(w)).isNull();
        postJson(f.path("/workers/" + w.id() + "/release"), as(f.admin()), null, 200);

        // Cancelling the execution aborts the running task; its late result is ignored.
        String t4 = claim(w).get("taskId").asString();
        postJson("/api/v1/worker/tasks/" + t4 + "/start", worker(w), null, 200);
        postJson(f.path("/executions/" + exec2 + "/cancel"), as(f.admin()), map("reason", "test"), 200);
        assertThat(heartbeat(w, List.of(t4)).get("abort").get(0).asString()).isEqualTo(t4);
        assertThat(result(w, t4, "SUCCEEDED", map(), null, false).get("accepted").asBoolean()).isFalse();

        // Maintenance stops new claims.
        String exec3 = start(f, automation);
        engine.runDueTasks();
        postJson(f.path("/workers/" + w.id() + "/maintenance"), as(f.admin()), map("enabled", true), 200);
        assertThat(claim(w)).isNull();
        postJson(f.path("/workers/" + w.id() + "/maintenance"), as(f.admin()), map("enabled", false), 200);
        String t5 = claim(w).get("taskId").asString();

        // The activity time limit cancels the task and fails the attempt.
        postJson("/api/v1/worker/tasks/" + t5 + "/start", worker(w), null, 200);
        clock.advance(Duration.ofSeconds(301));
        heartbeat(w, List.of(t5));
        engine.runDueTasks();
        assertThat(heartbeat(w, List.of(t5)).get("abort").get(0).asString()).isEqualTo(t5);
        heartbeat(w, List.of());
        // The retry (attempt 2) is queued; it fails too, so the execution fails with the attempt's error.
        String t6 = claim(w).get("taskId").asString();
        postJson("/api/v1/worker/tasks/" + t6 + "/start", worker(w), null, 200);
        result(w, t6, "FAILED", map(), "ExpectationFailed", false);
        engine.runDueTasks();
        assertThat(execution(f, exec3).get("error").get("code").asString()).isEqualTo("ExpectationFailed");

        // Tasks for another pool are not taken by this worker.
        String poolAutomation = published(f, "Pool only", registerVendor(null, "finance"));
        start(f, poolAutomation);
        engine.runDueTasks();
        assertThat(claim(w)).isNull();
        Worker financeWorker = newWorker(f, "Finance robot", "finance");
        assertThat(claim(financeWorker)).isNotNull();
    }

    @Test
    void workersAndTheirTasksAreIsolatedBetweenTenants() throws Exception {
        Fixture a = fixture();
        Fixture b = fixture();
        Worker wa = newWorker(a, "Robot", "default");
        newWorker(b, "Robot", "default");
        String automation = published(b, "Register vendor", registerVendor(null, ""));
        String exec = start(b, automation);
        engine.runDueTasks();

        assertThat(claim(wa)).as("a worker of tenant A must not see tenant B's tasks").isNull();
        getJson(a.path("/workers"), as(a.admin()), 200).forEach(w -> assertThat(w.get("name").asString()).isEqualTo("Robot"));
        assertThat(getJson(a.path("/workers"), as(a.admin()), 200)).hasSize(1);
        getJson(b.path("/executions/" + exec + "/evidence"), as(a.admin()), 404);

        for (String table : List.of("worker", "worker_event", "worker_task", "execution_evidence")) {
            long seen = TenantContext.callAs(a.tenant(), () -> jdbc.sql("select count(*) from " + table
                    + " where tenant_id = :t").param("t", b.tenant()).query(Long.class).single());
            assertThat(seen).as(table).isZero();
            long own = TenantContext.callAs(b.tenant(), () -> jdbc.sql("select count(*) from " + table)
                    .query(Long.class).single());
            if (!"execution_evidence".equals(table)) {
                assertThat(own).as(table).isPositive();
            }
        }
    }
}
