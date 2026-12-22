package com.studioautomation.platform.orchestration.internal;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.shared.audit.AuditPublisher.Actor;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.workflow.ExecutionHost.WaitRequest;
import com.studioautomation.platform.workforce.WorkerPrincipal;
import com.studioautomation.platform.workforce.WorkerRegistry;
import com.studioautomation.platform.workforce.WorkerRegistry.AgentReport;
import com.studioautomation.platform.workforce.WorkerRegistry.WorkerState;

/**
 * Worker tasks (ADR-0007): one per {@code WORKER} wait. Workers claim them (QUEUED → ASSIGNED),
 * start them right before touching the target system (→ RUNNING) and report the result, which
 * resolves the wait and advances the execution. Leases are renewed by heartbeats. When a lease
 * expires, an ASSIGNED task is queued again (nothing was done yet) and a RUNNING task becomes
 * UNKNOWN (something may have been done), which ends the execution as UNKNOWN.
 */
@Service
public class WorkerTasks {

    static final int MAX_EVIDENCE_PER_TASK = 20;
    static final int MAX_EVIDENCE_BYTES = 5 * 1024 * 1024;
    private static final byte[] PNG = {(byte) 0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n'};

    private final JdbcClient jdbc;
    private final Json json;
    private final ExecutionLifecycle lifecycle;
    private final EngineTasks tasks;
    private final WorkerRegistry workers;
    private final AccessControl access;
    private final TransactionTemplate tx;
    private final Duration lease;

    WorkerTasks(JdbcClient jdbc, Json json, ExecutionLifecycle lifecycle, EngineTasks tasks, WorkerRegistry workers,
                AccessControl access, PlatformTransactionManager transactionManager,
                @Value("${studio.workforce.task-lease:60s}") Duration lease) {
        this.jdbc = jdbc;
        this.json = json;
        this.lifecycle = lifecycle;
        this.tasks = tasks;
        this.workers = workers;
        this.access = access;
        this.tx = new TransactionTemplate(transactionManager);
        this.lease = lease;
    }

    // ------------------------------------------------------------------------------------------
    // Engine side (inside the advancing transaction)
    // ------------------------------------------------------------------------------------------

    /** Queues the task for a newly registered WORKER wait. */
    static void create(JdbcClient jdbc, Json json, ExecutionRow execution, WaitRequest request, OffsetDateTime now) {
        Map<String, Object> d = request.details();
        Object pool = d.get("pool");
        jdbc.sql("""
                        insert into worker_task (tenant_id, execution_id, wait_key, node_id, label, capability, pool,
                                                 interactive, priority, payload, status, created_at)
                        values (:t, :e, :k, :node, :label, :cap, :pool, :interactive, :p, cast(:payload as jsonb), 'QUEUED',
                                :now)
                        on conflict (execution_id, wait_key) do nothing""")
                .param("t", execution.tenantId()).param("e", execution.id()).param("k", request.key())
                .param("node", request.nodeId()).param("label", request.label() == null ? "" : request.label())
                .param("cap", String.valueOf(d.getOrDefault("capability", "browser")))
                .param("pool", pool instanceof String s && !s.isBlank() ? s : null)
                .param("interactive", Boolean.TRUE.equals(d.get("interactive"))).param("p", execution.priority())
                .param("payload", json.write(d.get("task"))).param("now", now).update();
    }

    static void cancelForWait(JdbcClient jdbc, UUID executionId, String waitKey, OffsetDateTime now) {
        jdbc.sql("""
                        update worker_task set status = 'CANCELLED', cancel_requested = true, finished_at = :now,
                               lease_until = null
                         where execution_id = :e and wait_key = :k and status in ('QUEUED', 'ASSIGNED', 'RUNNING')""")
                .param("now", now).param("e", executionId).param("k", waitKey).update();
    }

    static void cancelForExecution(JdbcClient jdbc, UUID executionId, OffsetDateTime now) {
        jdbc.sql("""
                        update worker_task set status = 'CANCELLED', cancel_requested = true, finished_at = :now,
                               lease_until = null
                         where execution_id = :e and status in ('QUEUED', 'ASSIGNED', 'RUNNING')""")
                .param("now", now).param("e", executionId).update();
    }

    // ------------------------------------------------------------------------------------------
    // Worker API (in the worker's tenant context)
    // ------------------------------------------------------------------------------------------

    public record Assignment(UUID taskId, UUID executionId, String label, Map<String, Object> payload,
                             long leaseSeconds) {
    }

    public record HeartbeatResponse(WorkerState worker, List<UUID> abort, long leaseSeconds) {
    }

    public record ResultRequest(String status, Map<String, Object> outputs, String errorCode, String errorMessage,
                                boolean infrastructureFailure) {
    }

    public record ResultResponse(boolean accepted, String taskStatus, String message) {
    }

    public record EvidenceResponse(UUID id, String sha256, int sizeBytes) {
    }

    private record TaskRow(UUID id, UUID executionId, String waitKey, String label, String status, UUID workerId,
                           String payload, OffsetDateTime leaseUntil, boolean cancelRequested) {
    }

    private static final String TASK_COLUMNS = """
            id, execution_id, wait_key, label, status, worker_id, payload::text as payload, lease_until, cancel_requested""";

    public HeartbeatResponse heartbeat(WorkerPrincipal worker, AgentReport report, List<UUID> running) {
        return tx.execute(s -> {
            WorkerState state = workers.heartbeat(worker, report);
            OffsetDateTime now = lifecycle.now();
            List<UUID> renewed = jdbc.sql("""
                            update worker_task set lease_until = :until
                             where tenant_id = :t and worker_id = :w and status in ('ASSIGNED', 'RUNNING') returning id""")
                    .param("until", now.plus(lease)).param("t", worker.tenantId()).param("w", worker.id())
                    .query(UUID.class).list();
            renewed.forEach(id -> tasks.schedule(Kind.WORKER_LEASE, worker.tenantId(), id, now.plus(lease), 90));
            List<UUID> abort = running == null ? List.of() : running.stream().filter(id -> !renewed.contains(id))
                    .distinct().limit(100).toList();
            return new HeartbeatResponse(state, abort, lease.toSeconds());
        });
    }

    /** Waits up to {@code waitSeconds} for a task this worker may take. */
    public Optional<Assignment> claim(WorkerPrincipal worker, int waitSeconds) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(Math.clamp(waitSeconds, 0, 25)).toNanos();
        while (true) {
            Optional<Assignment> assignment = tx.execute(s -> claimOnce(worker));
            if (assignment.isPresent() || System.nanoTime() >= deadline) {
                return assignment;
            }
            Thread.sleep(500);
        }
    }

    private Optional<Assignment> claimOnce(WorkerPrincipal worker) {
        Optional<WorkerState> state = workers.state(worker.id());
        if (state.isEmpty() || !state.get().available() || state.get().capabilities().isEmpty()) {
            return Optional.empty();
        }
        UUID tenant = worker.tenantId();
        long busy = jdbc.sql("""
                        select count(*) from worker_task
                         where tenant_id = :t and worker_id = :w and status in ('ASSIGNED', 'RUNNING')""")
                .param("t", tenant).param("w", worker.id()).query(Long.class).single();
        if (busy >= state.get().slots()) {
            return Optional.empty();
        }
        Optional<UUID> id = jdbc.sql("""
                        select id from worker_task
                         where tenant_id = :t and status = 'QUEUED'
                           and capability = any(string_to_array(:caps, ','))
                           and (pool is null or pool = :pool)
                           and (not interactive or :interactive)
                         order by priority desc, created_at
                         for update skip locked limit 1""")
                .param("t", tenant).param("caps", String.join(",", state.get().capabilities()))
                .param("pool", worker.pool()).param("interactive", state.get().interactiveSession())
                .query(UUID.class).optional();
        if (id.isEmpty()) {
            return Optional.empty();
        }
        OffsetDateTime now = lifecycle.now();
        TaskRow task = jdbc.sql("""
                        update worker_task set status = 'ASSIGNED', worker_id = :w, assignments = assignments + 1,
                               assigned_at = :now, lease_until = :until
                         where id = :id""" + " returning " + TASK_COLUMNS)
                .param("w", worker.id()).param("now", now).param("until", now.plus(lease)).param("id", id.get())
                .query(TaskRow.class).single();
        tasks.schedule(Kind.WORKER_LEASE, tenant, task.id(), now.plus(lease), 90);
        workers.event(worker.id(), "TASK_ASSIGNED", "Assigned '" + task.label() + "'",
                Map.of("taskId", task.id().toString(), "executionId", task.executionId().toString()), "engine");
        return Optional.of(new Assignment(task.id(), task.executionId(), task.label(), json.map(task.payload()),
                lease.toSeconds()));
    }

    /** Called right before the worker touches the target system. */
    public ResultResponse start(WorkerPrincipal worker, UUID taskId) {
        return tx.execute(s -> {
            TaskRow task = owned(worker, taskId);
            if ("RUNNING".equals(task.status())) {
                return new ResultResponse(true, "RUNNING", "Already started.");
            }
            if (!"ASSIGNED".equals(task.status())) {
                return new ResultResponse(false, task.status(), "The task is " + task.status().toLowerCase()
                        + " and must not be started.");
            }
            OffsetDateTime now = lifecycle.now();
            jdbc.sql("""
                            update worker_task set status = 'RUNNING', started_at = :now, lease_until = :until
                             where id = :id""")
                    .param("now", now).param("until", now.plus(lease)).param("id", taskId).update();
            tasks.schedule(Kind.WORKER_LEASE, worker.tenantId(), taskId, now.plus(lease), 90);
            lifecycle.find(task.executionId()).ifPresent(e -> lifecycle.note(e, "Worker " + worker.name()
                    + " started '" + task.label() + "'", new Actor(null, worker.label())));
            return new ResultResponse(true, "RUNNING", "Started.");
        });
    }

    public EvidenceResponse evidence(WorkerPrincipal worker, UUID taskId, String kind, String name, String contentType,
                                     byte[] content) {
        if (!"SCREENSHOT".equals(kind) && !"LOG".equals(kind)) {
            throw ApiException.badRequest("kind must be SCREENSHOT or LOG.");
        }
        String type = "SCREENSHOT".equals(kind) ? "image/png" : "text/plain";
        if (contentType != null && !contentType.startsWith(type)) {
            throw ApiException.badRequest(kind + " evidence must be " + type + ".");
        }
        if (content == null || content.length == 0 || content.length > MAX_EVIDENCE_BYTES) {
            throw ApiException.badRequest("Evidence must be between 1 byte and 5 MB.");
        }
        if ("SCREENSHOT".equals(kind) && (content.length < PNG.length
                || !Arrays.equals(Arrays.copyOf(content, PNG.length), PNG))) {
            throw ApiException.badRequest("The screenshot is not a PNG image.");
        }
        String cleanName = name == null || name.isBlank() ? kind.toLowerCase() : name.strip();
        if (cleanName.length() > 200) {
            throw ApiException.badRequest("name may be at most 200 characters.");
        }
        return tx.execute(s -> {
            TaskRow task = owned(worker, taskId);
            if (!"RUNNING".equals(task.status())) {
                throw ApiException.conflict("Evidence can only be added while the task is running; it is "
                        + task.status().toLowerCase() + ".");
            }
            long count = jdbc.sql("select count(*) from execution_evidence where tenant_id = :t and worker_task_id = :id")
                    .param("t", worker.tenantId()).param("id", taskId).query(Long.class).single();
            if (count >= MAX_EVIDENCE_PER_TASK) {
                throw ApiException.conflict("A task may keep at most " + MAX_EVIDENCE_PER_TASK + " evidence files.");
            }
            String hash = sha256(content);
            UUID id = jdbc.sql("""
                            insert into execution_evidence (tenant_id, execution_id, worker_task_id, worker_id, kind, name,
                                                            content_type, size_bytes, sha256, content, created_at)
                            values (:t, :e, :task, :w, :kind, :name, :type, :size, :hash, :content, :now) returning id""")
                    .param("t", worker.tenantId()).param("e", task.executionId()).param("task", taskId)
                    .param("w", worker.id()).param("kind", kind).param("name", cleanName).param("type", type)
                    .param("size", content.length).param("hash", hash).param("content", content)
                    .param("now", lifecycle.now()).query(UUID.class).single();
            return new EvidenceResponse(id, hash, content.length);
        });
    }

    public ResultResponse result(WorkerPrincipal worker, UUID taskId, ResultRequest request) {
        if (request == null || !("SUCCEEDED".equals(request.status()) || "FAILED".equals(request.status()))) {
            throw ApiException.badRequest("status must be SUCCEEDED or FAILED.");
        }
        return tx.execute(s -> {
            // Lock order: execution first, then task (as in checkLease and the advancing transaction).
            TaskRow peek = owned(worker, taskId, false);
            ExecutionRow e = lifecycle.lock(peek.executionId()).orElseThrow();
            TaskRow task = owned(worker, taskId);
            if (!"RUNNING".equals(task.status())) {
                return new ResultResponse(false, task.status(), "The task is " + task.status().toLowerCase()
                        + "; the result was not used.");
            }
            Map<String, Object> error = null;
            if ("FAILED".equals(request.status())) {
                error = new LinkedHashMap<>();
                String code = request.errorCode() == null || !request.errorCode().matches("^[A-Za-z][A-Za-z0-9]{0,63}$")
                        ? "BrowserActionFailed" : request.errorCode();
                error.put("code", code);
                error.put("message", truncate(request.errorMessage() == null ? "The worker reported a failure."
                        : request.errorMessage(), 2000));
            }
            Map<String, Object> outputs = request.outputs() == null ? Map.of() : request.outputs();
            if (json.write(outputs).length() > 65_536) {
                throw ApiException.badRequest("outputs may be at most 64 KB.");
            }
            finish(e, task, worker.id(), worker.name(), request.status(), outputs, error);
            workers.taskFinished(worker.id(), taskId, request.status(),
                    "FAILED".equals(request.status()) && request.infrastructureFailure(),
                    error == null ? "" : String.valueOf(error.get("message")));
            workers.event(worker.id(), "TASK_" + request.status(), "'" + task.label() + "' "
                            + request.status().toLowerCase() + (error == null ? "" : ": " + error.get("message")),
                    Map.of("taskId", taskId.toString(), "executionId", task.executionId().toString()), worker.label());
            return new ResultResponse(true, request.status(), "Recorded.");
        });
    }

    /** Engine task WORKER_LEASE: handles an expired lease, or waits for the current one. */
    @Transactional
    void checkLease(UUID taskId) {
        Optional<TaskRow> peek = jdbc.sql("select " + TASK_COLUMNS + " from worker_task where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", taskId).query(TaskRow.class).optional();
        if (peek.isEmpty()) {
            tasks.cancel(Kind.WORKER_LEASE, taskId);
            return;
        }
        ExecutionRow e = lifecycle.lock(peek.get().executionId()).orElseThrow();
        TaskRow task = jdbc.sql("select " + TASK_COLUMNS + " from worker_task where id = :id for update")
                .param("id", taskId).query(TaskRow.class).single();
        OffsetDateTime now = lifecycle.now();
        if (!"ASSIGNED".equals(task.status()) && !"RUNNING".equals(task.status())) {
            tasks.cancel(Kind.WORKER_LEASE, taskId);
            return;
        }
        if (task.leaseUntil().isAfter(now)) {
            tasks.schedule(Kind.WORKER_LEASE, e.tenantId(), taskId, task.leaseUntil(), 90);
            return;
        }
        String workerName = workers.state(task.workerId()).map(WorkerState::name).orElse("the worker");
        if ("ASSIGNED".equals(task.status())) {
            // The worker never started it: nothing was done, so another worker may take it.
            jdbc.sql("""
                            update worker_task set status = 'QUEUED', worker_id = null, lease_until = null,
                                   assigned_at = null where id = :id""")
                    .param("id", taskId).update();
            workers.event(task.workerId(), "TASK_RETURNED", "'" + task.label() + "' was not started before its lease"
                    + " expired and was queued again", Map.of("taskId", taskId.toString()), "engine");
            tasks.cancel(Kind.WORKER_LEASE, taskId);
            return;
        }
        Map<String, Object> error = new LinkedHashMap<>();
        error.put("code", "WorkerLost");
        error.put("message", "Worker " + workerName + " stopped reporting while '" + task.label() + "' was running.");
        finish(e, task, task.workerId(), workerName, "UNKNOWN", Map.of(), error);
        workers.event(task.workerId(), "TASK_UNKNOWN", String.valueOf(error.get("message")),
                Map.of("taskId", taskId.toString(), "executionId", task.executionId().toString()), "engine");
    }

    private void finish(ExecutionRow e, TaskRow task, UUID workerId, String workerName, String status,
                        Map<String, Object> outputs, Map<String, Object> error) {
        OffsetDateTime now = lifecycle.now();
        long evidence = jdbc.sql("select count(*) from execution_evidence where tenant_id = :t and worker_task_id = :id")
                .param("t", e.tenantId()).param("id", task.id()).query(Long.class).single();
        Map<String, Object> resolution = new LinkedHashMap<>();
        resolution.put("status", status);
        resolution.put("outputs", outputs);
        resolution.put("error", error);
        resolution.put("workerId", workerId.toString());
        resolution.put("workerName", workerName);
        resolution.put("taskId", task.id().toString());
        resolution.put("evidenceCount", evidence);
        jdbc.sql("""
                        update worker_task set status = :s, result = cast(:r as jsonb), finished_at = :now, lease_until = null
                         where id = :id""")
                .param("s", status).param("r", json.write(resolution)).param("now", now).param("id", task.id()).update();
        tasks.cancel(Kind.WORKER_LEASE, task.id());
        int resolved = jdbc.sql("""
                        update execution_wait set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now
                         where tenant_id = :t and execution_id = :e and wait_key = :k and status = 'PENDING'""")
                .param("r", json.write(resolution)).param("now", now).param("t", e.tenantId()).param("e", e.id())
                .param("k", task.waitKey()).update();
        if (resolved > 0 && !e.status().terminal()) {
            lifecycle.note(e, "Worker " + workerName + ": '" + task.label() + "' " + status.toLowerCase(),
                    new Actor(null, "worker:" + workerName));
            if (!e.paused()) {
                tasks.requestBy(Kind.ADVANCE, e.tenantId(), e.id(), now, e.priority());
            }
        }
    }

    private TaskRow owned(WorkerPrincipal worker, UUID taskId) {
        return owned(worker, taskId, true);
    }

    private TaskRow owned(WorkerPrincipal worker, UUID taskId, boolean lock) {
        return jdbc.sql("select " + TASK_COLUMNS + " from worker_task where tenant_id = :t and id = :id"
                        + (lock ? " for update" : ""))
                .param("t", worker.tenantId()).param("id", taskId).query(TaskRow.class).optional()
                .filter(t -> worker.id().equals(t.workerId()))
                .orElseThrow(() -> ApiException.notFound("Task"));
    }

    // ------------------------------------------------------------------------------------------
    // Views for members
    // ------------------------------------------------------------------------------------------

    public record WorkerTaskView(UUID id, UUID executionId, String nodeId, String label, String capability, String pool,
                                 String status, UUID workerId, int assignments, Object payload, Object result,
                                 OffsetDateTime createdAt, OffsetDateTime assignedAt, OffsetDateTime startedAt,
                                 OffsetDateTime finishedAt) {
    }

    public record EvidenceView(UUID id, UUID workerTaskId, UUID workerId, String kind, String name, String contentType,
                               int sizeBytes, String sha256, OffsetDateTime createdAt) {
    }

    public record EvidenceContent(String contentType, String name, byte[] content) {
    }

    private static final String VIEW_COLUMNS = """
            id, execution_id, node_id, label, capability, pool, status, worker_id, assignments, payload::text as payload,
            result::text as result, created_at, assigned_at, started_at, finished_at""";

    private WorkerTaskView taskView(java.sql.ResultSet rs) throws java.sql.SQLException {
        return new WorkerTaskView(rs.getObject("id", UUID.class), rs.getObject("execution_id", UUID.class),
                rs.getString("node_id"), rs.getString("label"), rs.getString("capability"), rs.getString("pool"),
                rs.getString("status"), rs.getObject("worker_id", UUID.class), rs.getInt("assignments"),
                json.tree(rs.getString("payload")), rs.getString("result") == null ? null : json.tree(rs.getString("result")),
                rs.getObject("created_at", OffsetDateTime.class), rs.getObject("assigned_at", OffsetDateTime.class),
                rs.getObject("started_at", OffsetDateTime.class), rs.getObject("finished_at", OffsetDateTime.class));
    }

    private ExecutionRow readable(UUID executionId) {
        ExecutionRow e = lifecycle.find(executionId).orElseThrow(() -> ApiException.notFound("Execution"));
        access.require(Permission.EXECUTION_READ, e.workspaceId());
        return e;
    }

    @Transactional(readOnly = true)
    public List<WorkerTaskView> forExecution(UUID executionId) {
        readable(executionId);
        return jdbc.sql("select " + VIEW_COLUMNS + " from worker_task where tenant_id = :t and execution_id = :e"
                        + " order by created_at")
                .param("t", TenantContext.require()).param("e", executionId).query((rs, i) -> taskView(rs)).list();
    }

    @Transactional(readOnly = true)
    public List<WorkerTaskView> forWorker(UUID workerId, int limit) {
        access.require(Permission.WORKER_READ);
        return jdbc.sql("select " + VIEW_COLUMNS + " from worker_task where tenant_id = :t and worker_id = :w"
                        + " order by created_at desc limit :l")
                .param("t", TenantContext.require()).param("w", workerId).param("l", Math.clamp(limit, 1, 500))
                .query((rs, i) -> taskView(rs)).list();
    }

    @Transactional(readOnly = true)
    public List<EvidenceView> evidence(UUID executionId) {
        readable(executionId);
        return jdbc.sql("""
                        select id, worker_task_id, worker_id, kind, name, content_type, size_bytes, sha256, created_at
                          from execution_evidence where tenant_id = :t and execution_id = :e order by created_at, id""")
                .param("t", TenantContext.require()).param("e", executionId).query(EvidenceView.class).list();
    }

    @Transactional(readOnly = true)
    public EvidenceContent evidenceContent(UUID executionId, UUID evidenceId) {
        readable(executionId);
        return jdbc.sql("""
                        select content_type, name, content from execution_evidence
                         where tenant_id = :t and execution_id = :e and id = :id""")
                .param("t", TenantContext.require()).param("e", executionId).param("id", evidenceId)
                .query((rs, i) -> new EvidenceContent(rs.getString("content_type"), rs.getString("name"),
                        rs.getBytes("content")))
                .optional().orElseThrow(() -> ApiException.notFound("Evidence"));
    }

    static String sha256(byte[] content) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static String truncate(String value, int max) {
        return value.length() <= max ? value : value.substring(0, max);
    }
}
