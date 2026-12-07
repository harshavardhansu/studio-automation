package com.studioautomation.platform.orchestration.internal;

import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.MemberDirectory;
import com.studioautomation.platform.orchestration.internal.EngineTasks.Kind;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Human approvals: the inbox of decisions waiting for the current member and the decision itself.
 * A member may decide an approval if they hold its approver role tenant-wide or for the
 * execution's workspace, checked again when deciding.
 */
@Service
public class ApprovalService {

    private final JdbcClient jdbc;
    private final CurrentUserProvider currentUser;
    private final MemberDirectory members;
    private final AutomationDirectory directory;
    private final ExecutionLifecycle lifecycle;
    private final EngineTasks tasks;
    private final AuditPublisher audit;
    private final Json json;

    ApprovalService(JdbcClient jdbc, CurrentUserProvider currentUser, MemberDirectory members,
                    AutomationDirectory directory, ExecutionLifecycle lifecycle, EngineTasks tasks, AuditPublisher audit,
                    Json json) {
        this.jdbc = jdbc;
        this.currentUser = currentUser;
        this.members = members;
        this.directory = directory;
        this.lifecycle = lifecycle;
        this.tasks = tasks;
        this.audit = audit;
        this.json = json;
    }

    public record ApprovalView(UUID id, UUID executionId, UUID automationId, String automationName, int versionNumber,
                               String nodeId, String title, String instructions, UUID assigneeRoleId, String status,
                               OffsetDateTime requestedAt, OffsetDateTime dueAt, Object resolution,
                               OffsetDateTime resolvedAt) {
    }

    private record Row(UUID id, UUID executionId, UUID workspaceId, UUID automationId, int versionNumber, String nodeId,
                       String request, UUID assigneeRoleId, String status, OffsetDateTime createdAt,
                       OffsetDateTime dueAt, String resolution, OffsetDateTime resolvedAt) {
    }

    private static final String SELECT = """
            select w.id, w.execution_id, e.workspace_id, e.automation_id, e.version_number, w.node_id,
                   w.request::text as request, w.assignee_role_id, w.status, w.created_at, w.due_at,
                   w.resolution::text as resolution, w.resolved_at
              from execution_wait w join execution e on e.id = w.execution_id
             where w.tenant_id = :t and w.kind = 'APPROVAL'""";

    /** Pending approvals the current member may decide, oldest first. */
    @Transactional(readOnly = true)
    public List<ApprovalView> inbox() {
        UUID me = currentUser.get().id();
        List<Row> rows = jdbc.sql(SELECT + " and w.status = 'PENDING' order by w.created_at")
                .param("t", TenantContext.require()).query(Row.class).list();
        List<Row> mine = rows.stream().filter(r -> r.assigneeRoleId() != null
                && members.holdsRole(me, r.assigneeRoleId(), r.workspaceId())).toList();
        return views(mine);
    }

    public record Decision(String decision, String comment) {
    }

    @Transactional
    public ApprovalView decide(UUID approvalId, Decision decision) {
        CurrentUser user = currentUser.get();
        if (!"APPROVED".equals(decision.decision()) && !"REJECTED".equals(decision.decision())) {
            throw ApiException.badRequest("decision must be APPROVED or REJECTED.");
        }
        Row row = find(approvalId);
        if (row.assigneeRoleId() == null || !members.holdsRole(user.id(), row.assigneeRoleId(), row.workspaceId())) {
            throw ApiException.forbidden("Only members of the approver role can decide this approval.");
        }
        ExecutionRow e = lifecycle.lock(row.executionId()).orElseThrow();
        // Re-read under the execution lock: the engine may have timed it out or cancelled it meanwhile.
        row = find(approvalId);
        if (!"PENDING".equals(row.status()) || e.status().terminal()) {
            throw ApiException.conflict("This approval is no longer waiting for a decision.");
        }
        String comment = decision.comment() == null ? "" : decision.comment().strip();
        if (comment.length() > 4000) {
            throw ApiException.badRequest("The comment may be at most 4000 characters.");
        }
        Map<String, Object> resolution = new LinkedHashMap<>();
        resolution.put("decision", decision.decision());
        resolution.put("comment", comment);
        resolution.put("decidedBy", user.email());
        OffsetDateTime now = lifecycle.now();
        jdbc.sql("""
                        update execution_wait set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now,
                               resolved_by = :u
                         where id = :id and status = 'PENDING'""")
                .param("r", json.write(resolution)).param("now", now).param("u", user.id()).param("id", approvalId)
                .update();
        lifecycle.note(e, decision.decision().charAt(0) + decision.decision().substring(1).toLowerCase()
                + " by " + user.email(), user.actor());
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("executionId", e.id().toString());
        details.put("decision", decision.decision());
        details.put("nodeId", row.nodeId());
        audit.record(user.actor(), "APPROVAL_DECIDED", "approval", approvalId, details);
        if (!e.paused()) {
            tasks.requestBy(Kind.ADVANCE, e.tenantId(), e.id(), now, e.priority());
        }
        return views(List.of(find(approvalId))).getFirst();
    }

    /** Approvals of one execution (any status), for its detail page. Callers check read access. */
    @Transactional(readOnly = true)
    public List<ApprovalView> forExecution(UUID executionId) {
        return views(jdbc.sql(SELECT + " and w.execution_id = :e order by w.created_at")
                .param("t", TenantContext.require()).param("e", executionId).query(Row.class).list());
    }

    private Row find(UUID approvalId) {
        return jdbc.sql(SELECT + " and w.id = :id").param("t", TenantContext.require()).param("id", approvalId)
                .query(Row.class).optional().orElseThrow(() -> ApiException.notFound("Approval"));
    }

    private List<ApprovalView> views(List<Row> rows) {
        Set<UUID> automationIds = new HashSet<>();
        rows.forEach(r -> automationIds.add(r.automationId()));
        Map<UUID, String> names = directory.automationNames(automationIds);
        List<ApprovalView> out = new ArrayList<>();
        for (Row r : rows) {
            Map<String, Object> request = json.map(r.request());
            out.add(new ApprovalView(r.id(), r.executionId(), r.automationId(), names.getOrDefault(r.automationId(),
                    "Automation"), r.versionNumber(), r.nodeId(), String.valueOf(request.getOrDefault("title", "")),
                    String.valueOf(request.getOrDefault("instructions", "")), r.assigneeRoleId(), r.status(),
                    r.createdAt(), r.dueAt(), r.resolution() == null ? null : json.map(r.resolution()), r.resolvedAt()));
        }
        return out;
    }
}
