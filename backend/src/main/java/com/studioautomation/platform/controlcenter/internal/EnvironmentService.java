package com.studioautomation.platform.controlcenter.internal;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.Permission;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/**
 * Deployment environments of the tenant (e.g. Development, Test, Production). An environment's
 * type is fixed at creation because later phases attach policies (such as deployment approvals)
 * to it.
 */
@Service
public class EnvironmentService {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;

    EnvironmentService(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
    }

    public record EnvironmentView(UUID id, String name, String type, String description, String status,
                                  OffsetDateTime createdAt, OffsetDateTime updatedAt, long version) {
    }

    private static final String SELECT = """
            select id, name, type, description, status, created_at, updated_at, version
              from environment where tenant_id = :t""";

    @Transactional(readOnly = true)
    public List<EnvironmentView> list() {
        access.require(Permission.ENVIRONMENT_READ);
        return jdbc.sql(SELECT + " order by case type when 'DEVELOPMENT' then 1 when 'TEST' then 2"
                        + " when 'STAGING' then 3 else 4 end, name")
                .param("t", TenantContext.require()).query(EnvironmentView.class).list();
    }

    @Transactional
    public EnvironmentView create(String name, String type, String description) {
        access.require(Permission.ENVIRONMENT_MANAGE);
        UUID id;
        try {
            id = jdbc.sql("""
                            insert into environment (tenant_id, name, type, description, created_by)
                            values (:t, :n, :type, :d, :by) returning id""")
                    .param("t", TenantContext.require()).param("n", name.trim()).param("type", type)
                    .param("d", WorkspaceService.trim(description)).param("by", currentUser.get().id())
                    .query(UUID.class).single();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("An environment with this name already exists.");
        }
        audit.record(currentUser.get().actor(), "ENVIRONMENT_CREATED", "environment", id, Map.of("name", name.trim(), "type", type));
        return find(id);
    }

    @Transactional
    public EnvironmentView update(UUID id, String name, String description, String status, long version) {
        access.require(Permission.ENVIRONMENT_MANAGE);
        EnvironmentView before = find(id);
        int updated;
        try {
            updated = jdbc.sql("""
                            update environment set name = :n, description = :d, status = :s, updated_at = now(), version = version + 1
                             where id = :id and version = :v""")
                    .param("n", name.trim()).param("d", WorkspaceService.trim(description)).param("s", status)
                    .param("id", id).param("v", version).update();
        } catch (DuplicateKeyException e) {
            throw ApiException.conflict("An environment with this name already exists.");
        }
        if (updated == 0) {
            throw ApiException.staleVersion("Environment");
        }
        Changes changes = new Changes().field("name", before.name(), name.trim())
                .field("description", before.description(), WorkspaceService.trim(description))
                .field("status", before.status(), status);
        audit.record(currentUser.get().actor(), WorkspaceService.statusAction("ENVIRONMENT", before.status(), status),
                "environment", id, changes.asDetails());
        return find(id);
    }

    private EnvironmentView find(UUID id) {
        return jdbc.sql(SELECT + " and id = :id").param("t", TenantContext.require()).param("id", id)
                .query(EnvironmentView.class).optional()
                .orElseThrow(() -> ApiException.notFound("Environment"));
    }
}
