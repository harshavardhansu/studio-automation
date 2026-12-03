package com.studioautomation.platform.controlcenter.internal;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.identity.WorkspaceScope;
import com.studioautomation.platform.shared.tenant.TenantContext;

/**
 * Tenant dashboard. Every figure is counted from persisted records the user is allowed to see;
 * sections the user may not see are omitted (null) rather than shown as zero.
 */
@Service
public class DashboardService {

    private final JdbcClient jdbc;
    private final AccessControl access;

    DashboardService(JdbcClient jdbc, AccessControl access) {
        this.jdbc = jdbc;
        this.access = access;
    }

    public record Dashboard(Long workspaces, Long projects, AutomationSummary automations, Long environments,
                            Long members, Executions executions) {
    }

    public record AutomationSummary(long total, long active, long archived, Map<String, Long> byCriticality,
                                    long publishedVersions) {
    }

    /** Executions are delivered by the orchestration engine (Phase 3); until then none exist. */
    public record Executions(boolean available, String note) {
    }

    @Transactional(readOnly = true)
    public Dashboard get() {
        UUID tenantId = TenantContext.require();
        Long workspaces = countInScope("workspace", "id", access.scope(Permission.WORKSPACE_READ), tenantId, "");
        Long projects = countInScope("project", "workspace_id", access.scope(Permission.PROJECT_READ), tenantId, "");
        WorkspaceScope automationScope = access.scope(Permission.AUTOMATION_READ);
        AutomationSummary automations = automationScope.isEmpty() ? null : automations(automationScope, tenantId);
        Long environments = access.has(Permission.ENVIRONMENT_READ)
                ? jdbc.sql("select count(*) from environment where tenant_id = :t and status = 'ACTIVE'")
                        .param("t", tenantId).query(Long.class).single()
                : null;
        Long members = access.has(Permission.USER_READ)
                ? jdbc.sql("select count(*) from tenant_membership where tenant_id = :t and status = 'ACTIVE'")
                        .param("t", tenantId).query(Long.class).single()
                : null;
        return new Dashboard(workspaces, projects, automations, environments, members,
                new Executions(false, "Workflow execution becomes available with the orchestration engine (Phase 3)."));
    }

    private Long countInScope(String table, String workspaceColumn, WorkspaceScope scope, UUID tenantId, String extra) {
        if (scope.isEmpty()) {
            return null;
        }
        String sql = "select count(*) from " + table + " where tenant_id = :t and status = 'ACTIVE'" + extra;
        if (scope.allWorkspaces()) {
            return jdbc.sql(sql).param("t", tenantId).query(Long.class).single();
        }
        return jdbc.sql(sql + " and " + workspaceColumn + " in (:ids)").param("t", tenantId)
                .param("ids", scope.workspaceIds()).query(Long.class).single();
    }

    private AutomationSummary automations(WorkspaceScope scope, UUID tenantId) {
        String filter = scope.allWorkspaces() ? "" : " and a.workspace_id in (:ids)";
        Map<String, Object> params = new LinkedHashMap<>();
        params.put("t", tenantId);
        if (!scope.allWorkspaces()) {
            params.put("ids", scope.workspaceIds());
        }
        record Row(String status, String criticality, long count) {
        }
        List<Row> rows = jdbc.sql("select a.status, a.criticality, count(*) as count from automation a where a.tenant_id = :t"
                        + filter + " group by a.status, a.criticality")
                .params(params).query(Row.class).list();
        long active = rows.stream().filter(r -> "ACTIVE".equals(r.status())).mapToLong(Row::count).sum();
        long archived = rows.stream().filter(r -> "ARCHIVED".equals(r.status())).mapToLong(Row::count).sum();
        Map<String, Long> byCriticality = new LinkedHashMap<>();
        for (String level : List.of("CRITICAL", "HIGH", "MEDIUM", "LOW")) {
            byCriticality.put(level, rows.stream().filter(r -> "ACTIVE".equals(r.status()) && level.equals(r.criticality()))
                    .mapToLong(Row::count).sum());
        }
        long published = jdbc.sql("select count(*) from automation_version v join automation a on a.id = v.automation_id"
                        + " where v.tenant_id = :t and v.status = 'PUBLISHED'" + filter)
                .params(params).query(Long.class).single();
        return new AutomationSummary(active + archived, active, archived, byCriticality, published);
    }
}
