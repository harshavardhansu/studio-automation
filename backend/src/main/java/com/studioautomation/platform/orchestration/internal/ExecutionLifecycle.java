package com.studioautomation.platform.orchestration.internal;

import java.time.Clock;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.orchestration.ExecutionFinishedEvent;
import com.studioautomation.platform.orchestration.ExecutionStatus;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.audit.AuditPublisher.Actor;
import com.studioautomation.platform.shared.tenant.TenantContext;

/**
 * Loads executions and moves them through the lifecycle. Every status change is checked against
 * {@link ExecutionStatus#canMoveTo}, written to {@code execution_transition} and, for milestones
 * (creation, terminal states, operator actions), to the audit chain, all in the caller's transaction.
 */
@Component
class ExecutionLifecycle {

    /** The engine acting on its own (timers, retries, recovery). */
    static final Actor ENGINE = new Actor(null, "engine");

    private final JdbcClient jdbc;
    private final Clock clock;
    private final EngineTasks tasks;
    private final AuditPublisher audit;
    private final ApplicationEventPublisher events;
    private final AutomationDirectory directory;
    private final Json json;

    ExecutionLifecycle(JdbcClient jdbc, Clock clock, EngineTasks tasks, AuditPublisher audit,
                       ApplicationEventPublisher events, AutomationDirectory directory, Json json) {
        this.jdbc = jdbc;
        this.clock = clock;
        this.tasks = tasks;
        this.audit = audit;
        this.events = events;
        this.directory = directory;
        this.json = json;
    }

    OffsetDateTime now() {
        return OffsetDateTime.ofInstant(clock.instant(), ZoneOffset.UTC);
    }

    Optional<ExecutionRow> find(UUID id) {
        return jdbc.sql("select " + ExecutionRow.COLUMNS + " from execution where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", id).query(ExecutionRow.class).optional();
    }

    /** Locks the execution row; every change to an execution and its tasks happens under this lock. */
    @Transactional(propagation = Propagation.MANDATORY)
    Optional<ExecutionRow> lock(UUID id) {
        return jdbc.sql("select " + ExecutionRow.COLUMNS + " from execution where tenant_id = :t and id = :id for update")
                .param("t", TenantContext.require()).param("id", id).query(ExecutionRow.class).optional();
    }

    /** Moves to {@code to}; returns the execution as it now is. */
    @Transactional(propagation = Propagation.MANDATORY)
    ExecutionRow transition(ExecutionRow e, ExecutionStatus to, String reason, Actor actor) {
        if (!e.status().canMoveTo(to)) {
            throw new IllegalStateException("Execution " + e.id() + " cannot move from " + e.status() + " to " + to);
        }
        OffsetDateTime now = now();
        jdbc.sql("""
                        update execution set status = :s, updated_at = :now, version = version + 1,
                               queued_at = case when :s = 'QUEUED' then :now else queued_at end,
                               started_at = case when :s = 'RUNNING' and started_at is null then :now else started_at end,
                               ended_at = case when :terminal then :now else ended_at end
                         where id = :id""")
                .param("s", to.name()).param("now", now).param("terminal", to.terminal()).param("id", e.id()).update();
        history(e.id(), e.status(), to, reason, actor, now);
        return find(e.id()).orElseThrow();
    }

    /** Records an operator action that does not change the status (pause, resume). */
    @Transactional(propagation = Propagation.MANDATORY)
    void note(ExecutionRow e, String reason, Actor actor) {
        history(e.id(), e.status(), e.status(), reason, actor, now());
    }

    private void history(UUID executionId, ExecutionStatus from, ExecutionStatus to, String reason, Actor actor,
                         OffsetDateTime at) {
        jdbc.sql("""
                        insert into execution_transition (tenant_id, execution_id, from_status, to_status, reason,
                                                          actor_user_id, actor_label, occurred_at)
                        values (:t, :e, :from, :to, :reason, :uid, :label, :at)""")
                .param("t", TenantContext.require()).param("e", executionId)
                .param("from", from == null ? null : from.name()).param("to", to.name())
                .param("reason", reason == null ? "" : reason).param("uid", actor.userId()).param("label", actor.label())
                .param("at", at).update();
    }

    /**
     * Ends the execution: final status, outputs or error, pending waits cancelled, engine tasks
     * removed, audit record and {@link ExecutionFinishedEvent} (which queues and completion
     * triggers react to, in this transaction).
     */
    @Transactional(propagation = Propagation.MANDATORY)
    ExecutionRow finish(ExecutionRow e, ExecutionStatus to, Map<String, Object> outputs, Map<String, Object> error,
                        String reason, Actor actor) {
        if (!to.terminal()) {
            throw new IllegalArgumentException(to + " is not a terminal status");
        }
        jdbc.sql("update execution set outputs = cast(:o as jsonb), error = cast(:err as jsonb) where id = :id")
                .param("o", outputs == null ? null : json.write(outputs))
                .param("err", error == null ? null : json.write(error)).param("id", e.id()).update();
        ExecutionRow ended = transition(e, to, reason, actor);
        jdbc.sql("""
                        update execution_wait set status = 'CANCELLED'
                         where tenant_id = :t and execution_id = :e and status = 'PENDING'""")
                .param("t", TenantContext.require()).param("e", e.id()).update();
        WorkerTasks.cancelForExecution(jdbc, e.id(), now());
        tasks.cancel(Kind.ADVANCE, e.id());
        tasks.cancel(Kind.TIMEOUT, e.id());
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("automationId", e.automationId().toString());
        details.put("versionNumber", e.versionNumber());
        details.put("status", to.name());
        if (error != null && error.get("code") != null) {
            details.put("errorCode", String.valueOf(error.get("code")));
        }
        audit.record(actor, "EXECUTION_" + to.name(), "execution", e.id(), details);
        String automationName = directory.automation(e.automationId()).map(AutomationDirectory.AutomationRef::name)
                .orElse("Automation");
        events.publishEvent(new ExecutionFinishedEvent(e.tenantId(), e.id(), e.automationId(), automationName,
                e.versionNumber(), to, error == null ? null : String.valueOf(error.get("message")), e.runAsUserId()));
        return ended;
    }

    static Map<String, Object> error(String code, String message, String nodeId) {
        Map<String, Object> error = new LinkedHashMap<>();
        error.put("code", code);
        error.put("message", message);
        if (nodeId != null) {
            error.put("nodeId", nodeId);
        }
        return error;
    }
}
