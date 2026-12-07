package com.studioautomation.platform.controlcenter.internal;

import java.util.Collection;
import java.util.HashMap;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.controlcenter.AutomationDirectory;
import com.studioautomation.platform.shared.tenant.TenantContext;

@Service
class AutomationDirectoryService implements AutomationDirectory {

    private static final String VERSION = """
            select v.id, v.automation_id, a.name as automation_name, a.workspace_id, v.version_number, v.status,
                   v.definition_hash, v.definition::text as definition
              from automation_version v join automation a on a.id = v.automation_id
             where v.tenant_id = :t and v.definition is not null""";

    private final JdbcClient jdbc;

    AutomationDirectoryService(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<AutomationRef> automation(UUID automationId) {
        return jdbc.sql("select id, workspace_id, project_id, name, status from automation where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", automationId).query(AutomationRef.class).optional();
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<WorkflowVersion> version(UUID automationId, int versionNumber) {
        return jdbc.sql(VERSION + " and v.automation_id = :a and v.version_number = :n")
                .param("t", TenantContext.require()).param("a", automationId).param("n", versionNumber)
                .query(WorkflowVersion.class).optional();
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<WorkflowVersion> versionById(UUID versionId) {
        return jdbc.sql(VERSION + " and v.id = :id")
                .param("t", TenantContext.require()).param("id", versionId).query(WorkflowVersion.class).optional();
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<String> environmentStatus(UUID environmentId) {
        return jdbc.sql("select status from environment where tenant_id = :t and id = :id")
                .param("t", TenantContext.require()).param("id", environmentId).query(String.class).optional();
    }

    @Override
    @Transactional(readOnly = true)
    public Optional<Integer> latestPublishedVersion(UUID automationId) {
        return jdbc.sql("""
                        select max(version_number) from automation_version
                         where tenant_id = :t and automation_id = :a and status = 'PUBLISHED' and definition is not null""")
                .param("t", TenantContext.require()).param("a", automationId).query(Integer.class).optional();
    }

    @Override
    @Transactional(readOnly = true)
    public Map<UUID, String> automationNames(Collection<UUID> automationIds) {
        return names("automation", automationIds);
    }

    @Override
    @Transactional(readOnly = true)
    public Map<UUID, String> environmentNames(Collection<UUID> environmentIds) {
        return names("environment", environmentIds);
    }

    private Map<UUID, String> names(String table, Collection<UUID> ids) {
        Map<UUID, String> names = new HashMap<>();
        if (ids == null || ids.isEmpty()) {
            return names;
        }
        jdbc.sql("select id, name from " + table + " where tenant_id = :t and id in (:ids)")
                .param("t", TenantContext.require()).param("ids", ids.stream().distinct().toList())
                .query((rs, i) -> names.put(rs.getObject("id", UUID.class), rs.getString("name"))).list();
        return names;
    }
}
