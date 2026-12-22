package com.studioautomation.platform.orchestration.internal;

import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.controlcenter.AutomationDirectory.WorkflowVersion;
import com.studioautomation.platform.identity.MemberDirectory;
import com.studioautomation.platform.orchestration.ApprovalRequestedEvent;
import com.studioautomation.platform.orchestration.ExecutionStatus;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.workflow.ExecutionHost.WaitKind;
import com.studioautomation.platform.workflow.WorkflowCodec;
import com.studioautomation.platform.workflow.WorkflowDefinition;
import com.studioautomation.platform.workflow.WorkflowInterpreter;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Step;
import com.studioautomation.platform.workflow.WorkflowInterpreter.StepStatus;
import com.studioautomation.platform.workflow.WorkflowInterpreter.Trace;

/**
 * Advances executions (ADR-0006). Each advance is one transaction holding the execution's row lock:
 * it replays the published definition from the start against the stored waits, persists the steps
 * and logs it reached, and either ends the execution or records what it waits for and when the
 * engine should look at it again. Callers establish the execution's tenant context.
 */
@Component
class Advancer {

    private static final List<String> FINAL_STEP_STATUSES = List.of("COMPLETED", "FAILED", "SKIPPED");

    private final JdbcClient jdbc;
    private final NamedParameterJdbcTemplate batch;
    private final ExecutionLifecycle lifecycle;
    private final ExecutionFactory factory;
    private final EngineTasks tasks;
    private final AutomationDirectory directory;
    private final MemberDirectory members;
    private final WorkflowCodec codec;
    private final WorkflowInterpreter interpreter;
    private final ApplicationEventPublisher events;
    private final Json json;

    Advancer(JdbcClient jdbc, NamedParameterJdbcTemplate batch, ExecutionLifecycle lifecycle, ExecutionFactory factory,
             EngineTasks tasks, AutomationDirectory directory, MemberDirectory members, WorkflowCodec codec,
             WorkflowInterpreter interpreter, ApplicationEventPublisher events, Json json) {
        this.jdbc = jdbc;
        this.batch = batch;
        this.lifecycle = lifecycle;
        this.factory = factory;
        this.tasks = tasks;
        this.directory = directory;
        this.members = members;
        this.codec = codec;
        this.interpreter = interpreter;
        this.events = events;
        this.json = json;
    }

    /**
     * First half of the first advance: QUEUED to DISPATCHED, committed on its own so the hand-over
     * to an engine node is visible even if the node dies while running the execution.
     *
     * @return whether the execution should now be advanced
     */
    @Transactional
    boolean dispatch(UUID executionId, String node) {
        Optional<ExecutionRow> locked = lifecycle.lock(executionId);
        if (locked.isEmpty() || locked.get().status().terminal()) {
            return false;
        }
        ExecutionRow e = locked.get();
        if (e.status() == ExecutionStatus.QUEUED) {
            if (e.paused()) {
                tasks.cancel(Kind.ADVANCE, e.id());
                return false;
            }
            lifecycle.transition(e, ExecutionStatus.DISPATCHED, "Dispatched to engine node " + node, ExecutionLifecycle.ENGINE);
        }
        return true;
    }

    @Transactional
    void advance(UUID executionId) {
        Optional<ExecutionRow> locked = lifecycle.lock(executionId);
        if (locked.isEmpty()) {
            return;
        }
        ExecutionRow e = locked.get();
        if (e.status().terminal()) {
            tasks.cancel(Kind.ADVANCE, e.id());
            return;
        }
        if (e.paused() || e.status() == ExecutionStatus.QUEUED) {
            // Paused: resume asks for a new advance. Queued: dispatch first.
            if (e.paused()) {
                tasks.cancel(Kind.ADVANCE, e.id());
            }
            return;
        }
        OffsetDateTime now = lifecycle.now();
        WorkflowVersion version = directory.versionById(e.automationVersionId()).orElse(null);
        if (version == null) {
            lifecycle.finish(e, ExecutionStatus.NEEDS_REVIEW, null,
                    ExecutionLifecycle.error("DefinitionMissing", "The published version this execution runs is gone.", null),
                    "Published version missing", ExecutionLifecycle.ENGINE);
            return;
        }
        WorkflowDefinition definition = codec.read(version.definition());
        if (!codec.hash(definition).equals(e.definitionHash())) {
            lifecycle.finish(e, ExecutionStatus.NEEDS_REVIEW, null, ExecutionLifecycle.error("DefinitionChanged",
                            "The stored definition no longer matches the hash recorded when the execution started.", null),
                    "Definition hash mismatch", ExecutionLifecycle.ENGINE);
            return;
        }
        if (e.status() == ExecutionStatus.DISPATCHED) {
            e = lifecycle.transition(e, ExecutionStatus.RUNNING, "Running", ExecutionLifecycle.ENGINE);
            Integer timeout = definition.settings().timeoutSeconds();
            if (timeout != null && timeout > 0) {
                OffsetDateTime deadline = now.plusSeconds(timeout);
                jdbc.sql("update execution set deadline_at = :d where id = :id").param("d", deadline).param("id", e.id())
                        .update();
                tasks.schedule(Kind.TIMEOUT, e.tenantId(), e.id(), deadline, 100);
                e = lifecycle.find(e.id()).orElseThrow();
            }
        }

        EngineEnvironment environment = factory.environment(json.map(e.snapshot()));
        DurableHost host = new DurableHost(jdbc, json, e, now);
        Trace trace;
        try {
            trace = interpreter.run(definition, json.map(e.inputs()), environment,
                    WorkflowInterpreter.Options.execution(e.environmentId(), host));
        } catch (DurableHost.NonDeterminism n) {
            lifecycle.finish(e, ExecutionStatus.NEEDS_REVIEW, null, ExecutionLifecycle.error("NonDeterminism",
                    n.getMessage(), null), "Replay did not match the stored history", ExecutionLifecycle.ENGINE);
            return;
        }
        if (environment.changed()) {
            jdbc.sql("update execution set snapshot = cast(:s as jsonb) where id = :id")
                    .param("s", json.write(environment.snapshot())).param("id", e.id()).update();
        }
        persist(e, trace, now);
        jdbc.sql("update execution set replays = replays + 1, engine_attempts = 0 where id = :id").param("id", e.id())
                .update();
        e = lifecycle.find(e.id()).orElseThrow();

        switch (trace.status()) {
            case COMPLETED -> lifecycle.finish(e, ExecutionStatus.SUCCEEDED, trace.outputs(), null, "Completed",
                    ExecutionLifecycle.ENGINE);
            case FAILED -> {
                var f = trace.error();
                // A worker lost during a step: the target system may have changed (ADR-0007).
                ExecutionStatus end = "OutcomeUnknown".equals(f.code()) ? ExecutionStatus.UNKNOWN : ExecutionStatus.FAILED;
                lifecycle.finish(e, end, null, ExecutionLifecycle.error(f.code(), f.message(), f.nodeId()),
                        f.code() + ": " + f.message(), ExecutionLifecycle.ENGINE);
            }
            case SUSPENDED -> suspend(e, trace, host);
            case PAUSED -> throw new IllegalStateException("Executions have no breakpoints");
        }
    }

    private void suspend(ExecutionRow e, Trace trace, DurableHost host) {
        host.cancelUnrequested();
        List<DurableHost.Wait> pending = host.pending();
        ExecutionStatus target;
        if (pending.stream().anyMatch(w -> w.kind == WaitKind.APPROVAL)) {
            target = ExecutionStatus.WAITING_FOR_APPROVAL;
        } else if (pending.stream().anyMatch(w -> w.key.contains("#retry"))) {
            target = ExecutionStatus.RETRYING;
        } else {
            target = ExecutionStatus.RUNNING;
        }
        if (target != e.status()) {
            String reason = trace.steps().stream().filter(s -> s.status() == StepStatus.WAITING).map(Step::detail)
                    .filter(Objects::nonNull).findFirst().orElse("Waiting");
            lifecycle.transition(e, target, reason, ExecutionLifecycle.ENGINE);
        }
        Optional<OffsetDateTime> next = pending.stream().map(w -> w.dueAt).filter(Objects::nonNull)
                .min(Comparator.naturalOrder());
        if (next.isPresent()) {
            tasks.schedule(Kind.ADVANCE, e.tenantId(), e.id(), next.get(), e.priority());
        } else {
            tasks.cancel(Kind.ADVANCE, e.id());
        }
        announceApprovals(e, host);
    }

    private void announceApprovals(ExecutionRow e, DurableHost host) {
        if (host.newApprovals().isEmpty()) {
            return;
        }
        String automationName = directory.automation(e.automationId()).map(AutomationDirectory.AutomationRef::name)
                .orElse("Automation");
        jdbc.sql("""
                        select id, assignee_role_id, request->>'title' as title from execution_wait
                         where id in (:ids) and status = 'PENDING'""")
                .param("ids", host.newApprovals())
                .query((rs, i) -> new Object[]{rs.getObject("id", UUID.class), rs.getObject("assignee_role_id", UUID.class),
                        rs.getString("title")})
                .list().forEach(row -> {
                    UUID role = (UUID) row[1];
                    List<UUID> approvers = role == null ? List.of() : members.roleHolders(role, e.workspaceId());
                    events.publishEvent(new ApprovalRequestedEvent(e.tenantId(), (UUID) row[0], e.id(), automationName,
                            (String) row[2], approvers));
                });
    }

    /** Upserts the steps the replay reached and inserts new log entries. Finished steps never change. */
    private void persist(ExecutionRow e, Trace trace, OffsetDateTime now) {
        Map<String, Object[]> existing = new HashMap<>();
        jdbc.sql("select step_key, seq, status from execution_step where tenant_id = :t and execution_id = :e")
                .param("t", e.tenantId()).param("e", e.id())
                .query((rs, i) -> new Object[]{rs.getString("step_key"), rs.getInt("seq"), rs.getString("status")})
                .list().forEach(r -> existing.put((String) r[0], r));
        int nextSeq = e.nextStepSeq();
        Map<String, Integer> seqByKey = new HashMap<>();
        List<MapSqlParameterSource> rows = new ArrayList<>();
        for (Step s : trace.steps()) {
            Object[] old = existing.get(s.key());
            int seq;
            if (old != null) {
                seq = (Integer) old[1];
                if (FINAL_STEP_STATUSES.contains((String) old[2])) {
                    seqByKey.put(s.key(), seq);
                    continue;
                }
            } else if (seqByKey.containsKey(s.key())) {
                continue;
            } else {
                seq = nextSeq++;
            }
            seqByKey.put(s.key(), seq);
            String status = s.status() == StepStatus.PAUSED ? "RUNNING" : s.status().name();
            Map<String, Object> error = s.error() == null ? null
                    : ExecutionLifecycle.error(s.error().code(), s.error().message(), s.error().nodeId());
            rows.add(new MapSqlParameterSource().addValue("t", e.tenantId()).addValue("e", e.id())
                    .addValue("k", s.key()).addValue("seq", seq).addValue("depth", s.depth())
                    .addValue("wf", s.workflow()).addValue("node", s.nodeId()).addValue("type", s.nodeType())
                    .addValue("label", s.label()).addValue("status", status)
                    .addValue("ctx", s.context() == null ? "" : s.context()).addValue("port", s.port())
                    .addValue("detail", s.detail()).addValue("vars", json.stepVariables(s.variables()))
                    .addValue("err", error == null ? null : json.write(error)).addValue("dur", s.durationMicros())
                    .addValue("now", now));
        }
        if (!rows.isEmpty()) {
            batch.batchUpdate("""
                            insert into execution_step (tenant_id, execution_id, step_key, seq, depth, workflow, node_id,
                                                        node_type, label, status, context, port, detail, variables, error,
                                                        duration_micros, started_at, updated_at)
                            values (:t, :e, :k, :seq, :depth, :wf, :node, :type, :label, :status, :ctx, :port, :detail,
                                    cast(:vars as jsonb), cast(:err as jsonb), :dur, :now, :now)
                            on conflict (execution_id, step_key) do update
                               set status = excluded.status, port = excluded.port, detail = excluded.detail,
                                   variables = excluded.variables, error = excluded.error,
                                   duration_micros = excluded.duration_micros, updated_at = excluded.updated_at""",
                    rows.toArray(MapSqlParameterSource[]::new));
        }
        List<MapSqlParameterSource> logs = new ArrayList<>();
        for (var log : trace.logs()) {
            Integer seq = seqByKey.get(log.key());
            logs.add(new MapSqlParameterSource().addValue("t", e.tenantId()).addValue("e", e.id())
                    .addValue("k", log.key()).addValue("seq", seq == null ? 0 : seq).addValue("depth", log.depth())
                    .addValue("node", log.nodeId()).addValue("level", log.level()).addValue("msg", log.message())
                    .addValue("now", now));
        }
        if (!logs.isEmpty()) {
            batch.batchUpdate("""
                            insert into execution_log (tenant_id, execution_id, step_key, seq, depth, node_id, level, message,
                                                       logged_at)
                            values (:t, :e, :k, :seq, :depth, :node, :level, :msg, :now)
                            on conflict (execution_id, step_key) do nothing""",
                    logs.toArray(MapSqlParameterSource[]::new));
        }
        if (nextSeq != e.nextStepSeq()) {
            jdbc.sql("update execution set next_step_seq = :n where id = :id").param("n", nextSeq).param("id", e.id())
                    .update();
        }
    }

    /** The execution's overall time limit has passed. */
    @Transactional
    void timeout(UUID executionId) {
        tasks.cancel(Kind.TIMEOUT, executionId);
        lifecycle.lock(executionId).filter(e -> !e.status().terminal()).ifPresent(e -> {
            OffsetDateTime deadline = e.deadlineAt();
            if (deadline != null && deadline.isAfter(lifecycle.now())) {
                tasks.schedule(Kind.TIMEOUT, e.tenantId(), e.id(), deadline, 100);
                return;
            }
            Map<String, Object> error = ExecutionLifecycle.error("ExecutionTimedOut",
                    "The execution did not finish within the workflow's time limit.", null);
            lifecycle.finish(e, ExecutionStatus.TIMED_OUT, null, error, "Time limit reached", ExecutionLifecycle.ENGINE);
        });
    }

    /**
     * An advance threw. Counts the failure; after {@code maxAttempts} the execution needs review.
     *
     * @return true if the execution was given up
     */
    @Transactional
    boolean engineFailure(UUID executionId, String message, int maxAttempts) {
        Optional<ExecutionRow> locked = lifecycle.lock(executionId);
        if (locked.isEmpty() || locked.get().status().terminal()) {
            return true;
        }
        ExecutionRow e = locked.get();
        int attempts = jdbc.sql("""
                        update execution set engine_attempts = engine_attempts + 1 where id = :id returning engine_attempts""")
                .param("id", e.id()).query(Integer.class).single();
        if (attempts < maxAttempts) {
            return false;
        }
        Map<String, Object> error = ExecutionLifecycle.error("EngineFailure",
                "The engine failed to advance this execution " + attempts + " times: " + message, null);
        lifecycle.finish(e, ExecutionStatus.NEEDS_REVIEW, null, error, "Engine failures", ExecutionLifecycle.ENGINE);
        return true;
    }
}
