package com.studioautomation.platform.orchestration.internal;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.controlcenter.AutomationDirectory.AutomationRef;
import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.orchestration.ExecutionStatus;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.orchestration.internal.ExecutionFactory.TriggerType;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;
import com.studioautomation.platform.shared.web.PageResponse;

/** Executions for people: start, inspect and operate (cancel, pause, resume, re-run). */
@Service
public class ExecutionService {

    static final String START_SCOPE = "execution.start";

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final AutomationDirectory directory;
    private final ExecutionFactory factory;
    private final ExecutionLifecycle lifecycle;
    private final EngineTasks tasks;
    private final Idempotency idempotency;
    private final Json json;

    ExecutionService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                     AutomationDirectory directory, ExecutionFactory factory, ExecutionLifecycle lifecycle,
                     EngineTasks tasks, Idempotency idempotency, Json json) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.directory = directory;
        this.factory = factory;
        this.lifecycle = lifecycle;
        this.tasks = tasks;
        this.idempotency = idempotency;
        this.json = json;
    }

    public record StartRequest(UUID automationId, Integer versionNumber, UUID environmentId, Map<String, Object> inputs,
                               Integer priority) {
    }

    /** @param created false when an earlier request with the same Idempotency-Key created it */
    public record Started(ExecutionView execution, boolean created) {
    }

    public record ExecutionView(UUID id, UUID workspaceId, UUID automationId, String automationName, int versionNumber,
                                UUID environmentId, String environmentName, ExecutionStatus status, String triggerType,
                                UUID triggerId, UUID workItemId, UUID rerunOf, int chainDepth, int priority,
                                boolean paused, Object inputs, Object outputs, Object error, UUID runAsUserId,
                                UUID createdBy, OffsetDateTime createdAt, OffsetDateTime queuedAt,
                                OffsetDateTime startedAt, OffsetDateTime endedAt, OffsetDateTime deadlineAt,
                                OffsetDateTime updatedAt, int replays, Long durationMillis, List<String> allowedActions) {
    }

    public record TransitionView(String fromStatus, String toStatus, String reason, String actor,
                                 OffsetDateTime occurredAt) {
    }

    public record WaitView(UUID id, String key, String kind, String nodeId, String label, String status,
                           OffsetDateTime dueAt, Object request, Object resolution, OffsetDateTime createdAt,
                           OffsetDateTime resolvedAt) {
    }

    public record ExecutionDetail(ExecutionView execution, List<TransitionView> transitions, List<WaitView> waits) {
    }

    public record StepView(int seq, String key, int depth, String workflow, String nodeId, String nodeType, String label,
                           String status, String context, String port, String detail, Object variables, Object error,
                           long durationMicros, OffsetDateTime startedAt, OffsetDateTime updatedAt) {
    }

    public record LogView(int seq, int depth, String nodeId, String level, String message, OffsetDateTime loggedAt) {
    }

    public record Summary(long active, long waitingForApproval, long succeeded24h, long failed24h, long needsReview) {
    }

    // ------------------------------------------------------------------------------------------
    // Start
    // ------------------------------------------------------------------------------------------

    @Transactional
    public Started start(StartRequest request, String idempotencyKey) {
        CurrentUser user = currentUser.get();
        AutomationRef automation = directory.automation(request.automationId())
                .orElseThrow(() -> ApiException.notFound("Automation"));
        access.require(Permission.EXECUTION_RUN, automation.workspaceId());
        String requestHash = null;
        if (idempotencyKey != null) {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("automationId", request.automationId().toString());
            body.put("versionNumber", request.versionNumber());
            body.put("environmentId", request.environmentId() == null ? null : request.environmentId().toString());
            body.put("inputs", request.inputs());
            body.put("priority", request.priority());
            requestHash = idempotency.hash(body);
            Optional<UUID> existing = idempotency.lookup(START_SCOPE, idempotencyKey, requestHash);
            if (existing.isPresent()) {
                return new Started(view(lifecycle.find(existing.get()).orElseThrow()), false);
            }
        }
        int versionNumber = request.versionNumber() != null ? request.versionNumber()
                : directory.latestPublishedVersion(automation.id()).orElseThrow(() -> ApiException.conflict(
                        "This automation has no published version to run."));
        if (directory.version(automation.id(), versionNumber).isEmpty()) {
            throw ApiException.notFound("Version " + versionNumber);
        }
        ExecutionFactory.Created created = factory.create(new ExecutionFactory.Request(automation.id(), versionNumber,
                request.environmentId(), request.inputs(), request.priority() == null ? 50 : request.priority(),
                TriggerType.MANUAL, null, null, null, null, 0, user.id(), user.id(), user.actor()));
        if (idempotencyKey != null) {
            idempotency.remember(START_SCOPE, idempotencyKey, requestHash, created.execution().id());
        }
        return new Started(view(created.execution()), true);
    }

    // ------------------------------------------------------------------------------------------
    // Read
    // ------------------------------------------------------------------------------------------

    @Transactional(readOnly = true)
    public PageResponse<ExecutionView> list(UUID automationId, List<String> statuses, UUID workspaceId, int page, int size) {
        WorkspaceScope scope = access.scope(Permission.EXECUTION_READ);
        if (scope.isEmpty() || (workspaceId != null && !scope.includes(workspaceId))) {
            return new PageResponse<>(List.of(), page, size, 0);
        }
        StringBuilder where = new StringBuilder(" where tenant_id = :t");
        Map<String, Object> params = new LinkedHashMap<>();
        params.put("t", TenantContext.require());
        if (!scope.allWorkspaces()) {
            where.append(" and workspace_id in (:scope)");
            params.put("scope", List.copyOf(scope.workspaceIds()));
        }
        if (workspaceId != null) {
            where.append(" and workspace_id = :ws");
            params.put("ws", workspaceId);
        }
        if (automationId != null) {
            where.append(" and automation_id = :a");
            params.put("a", automationId);
        }
        if (statuses != null && !statuses.isEmpty()) {
            for (String s : statuses) {
                ExecutionStatus.valueOf(s);
            }
            where.append(" and status in (:st)");
            params.put("st", statuses);
        }
        int safeSize = PageResponse.safeSize(size);
        int safePage = PageResponse.safePage(page);
        long total = jdbc.sql("select count(*) from execution" + where).params(params).query(Long.class).single();
        List<ExecutionRow> rows = jdbc.sql("select " + ExecutionRow.COLUMNS + " from execution" + where
                        + " order by created_at desc, id desc limit :limit offset :offset")
                .params(params).param("limit", safeSize).param("offset", (long) safePage * safeSize)
                .query(ExecutionRow.class).list();
        return new PageResponse<>(views(rows), safePage, safeSize, total);
    }

    @Transactional(readOnly = true)
    public ExecutionDetail get(UUID executionId) {
        ExecutionRow e = readable(executionId);
        List<TransitionView> transitions = jdbc.sql("""
                        select from_status, to_status, reason, actor_label, occurred_at from execution_transition
                         where tenant_id = :t and execution_id = :e order by occurred_at, id""")
                .param("t", TenantContext.require()).param("e", e.id())
                .query((rs, i) -> new TransitionView(rs.getString("from_status"), rs.getString("to_status"),
                        rs.getString("reason"), rs.getString("actor_label"), rs.getObject("occurred_at", OffsetDateTime.class)))
                .list();
        return new ExecutionDetail(view(e), transitions, waits(e.id()));
    }

    @Transactional(readOnly = true)
    public List<StepView> steps(UUID executionId) {
        ExecutionRow e = readable(executionId);
        return jdbc.sql("""
                        select seq, step_key, depth, workflow, node_id, node_type, label, status, context, port, detail,
                               variables::text as variables, error::text as error, duration_micros, started_at, updated_at
                          from execution_step where tenant_id = :t and execution_id = :e order by seq""")
                .param("t", TenantContext.require()).param("e", e.id())
                .query((rs, i) -> new StepView(rs.getInt("seq"), rs.getString("step_key"), rs.getInt("depth"),
                        rs.getString("workflow"), rs.getString("node_id"), rs.getString("node_type"), rs.getString("label"),
                        rs.getString("status"), rs.getString("context"), rs.getString("port"), rs.getString("detail"),
                        json.map(rs.getString("variables")), json.map(rs.getString("error")), rs.getLong("duration_micros"),
                        rs.getObject("started_at", OffsetDateTime.class), rs.getObject("updated_at", OffsetDateTime.class)))
                .list();
    }

    @Transactional(readOnly = true)
    public List<LogView> logs(UUID executionId) {
        ExecutionRow e = readable(executionId);
        return jdbc.sql("""
                        select seq, depth, node_id, level, message, logged_at from execution_log
                         where tenant_id = :t and execution_id = :e order by seq, step_key""")
                .param("t", TenantContext.require()).param("e", e.id())
                .query((rs, i) -> new LogView(rs.getInt("seq"), rs.getInt("depth"), rs.getString("node_id"),
                        rs.getString("level"), rs.getString("message"), rs.getObject("logged_at", OffsetDateTime.class)))
                .list();
    }

    @Transactional(readOnly = true)
    public Summary summary() {
        WorkspaceScope scope = access.scope(Permission.EXECUTION_READ);
        if (scope.isEmpty()) {
            return new Summary(0, 0, 0, 0, 0);
        }
        String filter = scope.allWorkspaces() ? "" : " and workspace_id in (:scope)";
        var spec = jdbc.sql("""
                        select count(*) filter (where ended_at is null) as active,
                               count(*) filter (where status = 'WAITING_FOR_APPROVAL') as waiting,
                               count(*) filter (where status = 'SUCCEEDED' and ended_at > :since) as succeeded,
                               count(*) filter (where status in ('FAILED', 'TIMED_OUT') and ended_at > :since) as failed,
                               count(*) filter (where status = 'NEEDS_REVIEW' and ended_at > :since) as review
                          from execution where tenant_id = :t""" + filter)
                .param("t", TenantContext.require()).param("since", lifecycle.now().minusHours(24));
        if (!scope.allWorkspaces()) {
            spec = spec.param("scope", List.copyOf(scope.workspaceIds()));
        }
        return spec.query((rs, i) -> new Summary(rs.getLong("active"), rs.getLong("waiting"), rs.getLong("succeeded"),
                rs.getLong("failed"), rs.getLong("review"))).single();
    }

    // ------------------------------------------------------------------------------------------
    // Operate
    // ------------------------------------------------------------------------------------------

    @Transactional
    public ExecutionView cancel(UUID executionId, String reason) {
        ExecutionRow e = manageable(executionId);
        if (e.status().terminal()) {
            throw ApiException.conflict("The execution has already ended (" + e.status() + ").");
        }
        CurrentUser user = currentUser.get();
        String why = "Cancelled by " + user.email() + (reason == null || reason.isBlank() ? "" : ": " + reason.strip());
        return view(lifecycle.finish(e, ExecutionStatus.CANCELLED, null,
                ExecutionLifecycle.error("Cancelled", why, null), why, user.actor()));
    }

    @Transactional
    public ExecutionView pause(UUID executionId) {
        ExecutionRow e = manageable(executionId);
        if (!e.status().active()) {
            throw ApiException.conflict("Only queued or running executions can be paused.");
        }
        if (e.paused()) {
            return view(e);
        }
        CurrentUser user = currentUser.get();
        jdbc.sql("update execution set paused = true, updated_at = :now, version = version + 1 where id = :id")
                .param("now", lifecycle.now()).param("id", e.id()).update();
        tasks.cancel(Kind.ADVANCE, e.id());
        lifecycle.note(e, "Paused by " + user.email(), user.actor());
        audit.record(user.actor(), "EXECUTION_PAUSED", "execution", e.id(), Map.of("status", e.status().name()));
        return view(lifecycle.find(e.id()).orElseThrow());
    }

    @Transactional
    public ExecutionView resume(UUID executionId) {
        ExecutionRow e = manageable(executionId);
        if (e.status().terminal() || !e.paused()) {
            throw ApiException.conflict("Only paused executions can be resumed.");
        }
        CurrentUser user = currentUser.get();
        jdbc.sql("update execution set paused = false, updated_at = :now, version = version + 1 where id = :id")
                .param("now", lifecycle.now()).param("id", e.id()).update();
        tasks.requestBy(Kind.ADVANCE, e.tenantId(), e.id(), lifecycle.now(), e.priority());
        lifecycle.note(e, "Resumed by " + user.email(), user.actor());
        audit.record(user.actor(), "EXECUTION_RESUMED", "execution", e.id(), Map.of("status", e.status().name()));
        return view(lifecycle.find(e.id()).orElseThrow());
    }

    @Transactional
    public ExecutionView rerun(UUID executionId) {
        ExecutionRow source = readable(executionId);
        access.require(Permission.EXECUTION_RUN, source.workspaceId());
        if (!source.status().terminal()) {
            throw ApiException.conflict("Only ended executions can be re-run.");
        }
        CurrentUser user = currentUser.get();
        ExecutionFactory.Created created = factory.create(new ExecutionFactory.Request(source.automationId(),
                source.versionNumber(), source.environmentId(), json.map(source.inputs()), source.priority(),
                TriggerType.RERUN, null, null, null, source.id(), 0, user.id(), user.id(), user.actor()));
        return view(created.execution());
    }

    // ------------------------------------------------------------------------------------------

    private ExecutionRow readable(UUID executionId) {
        ExecutionRow e = lifecycle.find(executionId).orElseThrow(() -> ApiException.notFound("Execution"));
        if (!access.has(Permission.EXECUTION_READ, e.workspaceId())) {
            // Hide existence from members who may not see it.
            throw ApiException.notFound("Execution");
        }
        return e;
    }

    private ExecutionRow manageable(UUID executionId) {
        ExecutionRow e = readable(executionId);
        access.require(Permission.EXECUTION_MANAGE, e.workspaceId());
        return lifecycle.lock(e.id()).orElseThrow();
    }

    List<WaitView> waits(UUID executionId) {
        return jdbc.sql("""
                        select id, wait_key, kind, node_id, label, status, due_at, request::text as request,
                               resolution::text as resolution, created_at, resolved_at
                          from execution_wait where tenant_id = :t and execution_id = :e order by created_at, id""")
                .param("t", TenantContext.require()).param("e", executionId)
                .query((rs, i) -> new WaitView(rs.getObject("id", UUID.class), rs.getString("wait_key"), rs.getString("kind"),
                        rs.getString("node_id"), rs.getString("label"), rs.getString("status"),
                        rs.getObject("due_at", OffsetDateTime.class), json.map(rs.getString("request")),
                        json.map(rs.getString("resolution")), rs.getObject("created_at", OffsetDateTime.class),
                        rs.getObject("resolved_at", OffsetDateTime.class)))
                .list();
    }

    ExecutionView view(ExecutionRow e) {
        return views(List.of(e)).getFirst();
    }

    List<ExecutionView> views(List<ExecutionRow> rows) {
        Set<UUID> automationIds = new HashSet<>();
        Set<UUID> environmentIds = new HashSet<>();
        Set<UUID> manageable = new HashSet<>();
        Set<UUID> runnable = new HashSet<>();
        for (ExecutionRow r : rows) {
            automationIds.add(r.automationId());
            if (r.environmentId() != null) {
                environmentIds.add(r.environmentId());
            }
            if (access.has(Permission.EXECUTION_MANAGE, r.workspaceId())) {
                manageable.add(r.workspaceId());
            }
            if (access.has(Permission.EXECUTION_RUN, r.workspaceId())) {
                runnable.add(r.workspaceId());
            }
        }
        Map<UUID, String> automations = directory.automationNames(automationIds);
        Map<UUID, String> environments = directory.environmentNames(environmentIds);
        List<ExecutionView> out = new ArrayList<>(rows.size());
        for (ExecutionRow e : rows) {
            List<String> actions = new ArrayList<>();
            if (manageable.contains(e.workspaceId())) {
                if (!e.status().terminal()) {
                    actions.add("CANCEL");
                }
                if (e.status().active() && !e.paused()) {
                    actions.add("PAUSE");
                }
                if (!e.status().terminal() && e.paused()) {
                    actions.add("RESUME");
                }
            }
            if (runnable.contains(e.workspaceId()) && e.status().terminal()) {
                actions.add("RERUN");
            }
            Long duration = e.startedAt() == null ? null
                    : Duration.between(e.startedAt(), e.endedAt() != null ? e.endedAt() : lifecycle.now()).toMillis();
            out.add(new ExecutionView(e.id(), e.workspaceId(), e.automationId(),
                    automations.getOrDefault(e.automationId(), "Automation"), e.versionNumber(), e.environmentId(),
                    e.environmentId() == null ? null : environments.get(e.environmentId()), e.status(), e.triggerType(),
                    e.triggerId(), e.workItemId(), e.rerunOf(), e.chainDepth(), e.priority(), e.paused(),
                    json.map(e.inputs()), e.outputs() == null ? null : json.map(e.outputs()),
                    e.error() == null ? null : json.map(e.error()), e.runAsUserId(), e.createdBy(), e.createdAt(),
                    e.queuedAt(), e.startedAt(), e.endedAt(), e.deadlineAt(), e.updatedAt(), e.replays(), duration,
                    actions));
        }
        return out;
    }
}
