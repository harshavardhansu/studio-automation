package com.studioautomation.platform.orchestration.internal;

import java.time.OffsetDateTime;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;

import com.studioautomation.platform.workflow.ExecutionHost;

/**
 * The engine's {@link ExecutionHost} for one replay (ADR-0006). Answers waits from the execution's
 * stored waits, registers new ones, and resolves timers, deadlines and approval timeouts whose
 * time has come. Used inside the advancing transaction, which holds the execution's row lock.
 */
final class DurableHost implements ExecutionHost {

    /** A replay asked for a timer or approval that an earlier replay had given up: the history no longer fits. */
    static final class NonDeterminism extends RuntimeException {
        NonDeterminism(String message) {
            super(message, null, false, false);
        }
    }

    /** A stored wait. */
    static final class Wait {
        final UUID id;
        final String key;
        final WaitKind kind;
        String status;
        final OffsetDateTime dueAt;
        Map<String, Object> resolution;

        Wait(UUID id, String key, WaitKind kind, String status, OffsetDateTime dueAt, Map<String, Object> resolution) {
            this.id = id;
            this.key = key;
            this.kind = kind;
            this.status = status;
            this.dueAt = dueAt;
            this.resolution = resolution;
        }
    }

    private final JdbcClient jdbc;
    private final Json json;
    private final ExecutionRow execution;
    private final OffsetDateTime now;
    private final Map<String, Wait> waits = new LinkedHashMap<>();
    private final Set<String> requested = new HashSet<>();
    /** New approvals registered in this replay, so their approvers can be told. */
    private final List<UUID> newApprovals = new java.util.ArrayList<>();

    DurableHost(JdbcClient jdbc, Json json, ExecutionRow execution, OffsetDateTime now) {
        this.jdbc = jdbc;
        this.json = json;
        this.execution = execution;
        this.now = now;
        jdbc.sql("""
                        select id, wait_key, kind, status, due_at, resolution::text as resolution
                          from execution_wait where tenant_id = :t and execution_id = :e""")
                .param("t", execution.tenantId()).param("e", execution.id())
                .query((rs, i) -> new Wait(rs.getObject("id", UUID.class), rs.getString("wait_key"),
                        WaitKind.valueOf(rs.getString("kind")), rs.getString("status"),
                        rs.getObject("due_at", OffsetDateTime.class), json.map(rs.getString("resolution"))))
                .list().forEach(w -> waits.put(w.key, w));
    }

    @Override
    public Optional<Map<String, Object>> await(WaitRequest request) {
        requested.add(request.key());
        Wait wait = waits.get(request.key());
        if (wait == null) {
            return register(request);
        }
        if (wait.kind != request.kind()) {
            throw new NonDeterminism("Wait '" + request.key() + "' was a " + wait.kind + " and is now a " + request.kind()
                    + ".");
        }
        switch (wait.status) {
            case "RESOLVED" -> {
                return Optional.of(wait.resolution);
            }
            case "CANCELLED" -> {
                if (wait.kind == WaitKind.DEADLINE) {
                    return Optional.empty();
                }
                throw new NonDeterminism("The execution asked again for " + wait.kind.name().toLowerCase()
                        + " '" + request.label() + "' (" + request.key() + "), which an earlier run of it had cancelled."
                        + " The stored history no longer matches the workflow.");
            }
            default -> {
                if (wait.dueAt != null && !wait.dueAt.isAfter(now)) {
                    return Optional.of(resolve(wait, wait.kind == WaitKind.APPROVAL
                            ? approvalTimeout() : Map.of("firedAt", now.toString())));
                }
                return Optional.empty();
            }
        }
    }

    @Override
    public void release(String key) {
        Wait wait = waits.get(key);
        if (wait != null && "PENDING".equals(wait.status)) {
            cancel(wait);
        }
    }

    private Optional<Map<String, Object>> register(WaitRequest request) {
        boolean immediate = request.kind() == WaitKind.TIMER && request.delaySeconds() <= 0;
        OffsetDateTime due = request.delaySeconds() > 0 ? now.plusSeconds(request.delaySeconds()) : null;
        Map<String, Object> resolution = immediate ? Map.of("firedAt", now.toString()) : null;
        String status = immediate ? "RESOLVED" : "PENDING";
        Object roleId = request.details().get("assigneeRoleId");
        UUID assignee = request.kind() == WaitKind.APPROVAL && roleId instanceof String s && !s.isBlank()
                ? UUID.fromString(s) : null;
        UUID id = jdbc.sql("""
                        insert into execution_wait (tenant_id, execution_id, wait_key, kind, node_id, label, status, due_at,
                                                    request, resolution, created_at, resolved_at, assignee_role_id)
                        values (:t, :e, :k, :kind, :node, :label, :s, :due, cast(:req as jsonb), cast(:res as jsonb), :now,
                                :resolvedAt, :role)
                        returning id""")
                .param("t", execution.tenantId()).param("e", execution.id()).param("k", request.key())
                .param("kind", request.kind().name()).param("node", request.nodeId())
                .param("label", request.label() == null ? "" : request.label()).param("s", status).param("due", due)
                .param("req", json.write(requestDetails(request)))
                .param("res", resolution == null ? null : json.write(resolution)).param("now", now)
                .param("resolvedAt", immediate ? now : null).param("role", assignee)
                .query(UUID.class).single();
        waits.put(request.key(), new Wait(id, request.key(), request.kind(), status, due, resolution));
        if (request.kind() == WaitKind.APPROVAL) {
            newApprovals.add(id);
        }
        if (request.kind() == WaitKind.WORKER) {
            WorkerTasks.create(jdbc, json, execution, request, now);
        }
        return Optional.ofNullable(resolution);
    }

    private static Map<String, Object> requestDetails(WaitRequest request) {
        Map<String, Object> details = new LinkedHashMap<>(request.details());
        details.put("delaySeconds", request.delaySeconds());
        return details;
    }

    private static Map<String, Object> approvalTimeout() {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("decision", "TIMED_OUT");
        r.put("comment", "");
        r.put("decidedBy", "engine");
        return r;
    }

    private Map<String, Object> resolve(Wait wait, Map<String, Object> resolution) {
        jdbc.sql("""
                        update execution_wait set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now
                         where id = :id and status = 'PENDING'""")
                .param("r", json.write(resolution)).param("now", now).param("id", wait.id).update();
        wait.status = "RESOLVED";
        wait.resolution = resolution;
        return resolution;
    }

    private void cancel(Wait wait) {
        jdbc.sql("update execution_wait set status = 'CANCELLED' where id = :id and status = 'PENDING'")
                .param("id", wait.id).update();
        wait.status = "CANCELLED";
        if (wait.kind == WaitKind.WORKER) {
            WorkerTasks.cancelForWait(jdbc, execution.id(), wait.key, now);
        }
    }

    /** Cancels pending waits this replay did not ask for: the path that needed them has moved on. */
    void cancelUnrequested() {
        waits.values().stream().filter(w -> "PENDING".equals(w.status) && !requested.contains(w.key))
                .toList().forEach(this::cancel);
    }

    List<Wait> pending() {
        return waits.values().stream().filter(w -> "PENDING".equals(w.status)).toList();
    }

    List<UUID> newApprovals() {
        return newApprovals;
    }
}
