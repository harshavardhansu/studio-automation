package com.studioautomation.platform.identity.internal;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

import org.springframework.context.ApplicationEventPublisher;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.studioautomation.platform.identity.AccessControl;
import com.studioautomation.platform.identity.CurrentUser;
import com.studioautomation.platform.identity.CurrentUserProvider;
import com.studioautomation.platform.identity.MemberAddedEvent;
import com.studioautomation.platform.identity.RoleAssignedEvent;
import com.studioautomation.platform.shared.audit.AuditPublisher;
import com.studioautomation.platform.shared.tenant.TenantContext;
import com.studioautomation.platform.shared.web.ApiException;

/** Platform-level administration of organizations and tenants (platform administrators only). */
@Service
public class TenantAdministration {

    private final JdbcClient jdbc;
    private final AccessControl access;
    private final CurrentUserProvider currentUser;
    private final AuditPublisher audit;
    private final ApplicationEventPublisher events;

    TenantAdministration(JdbcClient jdbc, AccessControl access, CurrentUserProvider currentUser, AuditPublisher audit,
                         ApplicationEventPublisher events) {
        this.jdbc = jdbc;
        this.access = access;
        this.currentUser = currentUser;
        this.audit = audit;
        this.events = events;
    }

    public record OrganizationView(UUID id, String name, String slug, String status, OffsetDateTime createdAt,
                                   long tenantCount) {
    }

    public record TenantView(UUID id, UUID organizationId, String organizationName, String name, String slug,
                             String status, OffsetDateTime createdAt, long memberCount, long version) {
    }

    @Transactional(readOnly = true)
    public List<OrganizationView> organizations() {
        access.requirePlatformAdmin();
        return jdbc.sql("""
                        select o.id, o.name, o.slug, o.status, o.created_at,
                               (select count(*) from tenant t where t.organization_id = o.id) as tenant_count
                          from organization o order by o.name""")
                .query(OrganizationView.class).list();
    }

    @Transactional
    public OrganizationView createOrganization(String name, String slug) {
        access.requirePlatformAdmin();
        UUID id = jdbc.sql("insert into organization (name, slug) values (:name, :slug) returning id")
                .param("name", name.trim()).param("slug", slug)
                .query(UUID.class).single();
        audit.recordPlatform(currentUser.get().actor(), "ORGANIZATION_CREATED", "organization", id,
                Map.of("name", name.trim(), "slug", slug));
        return organizations().stream().filter(o -> o.id().equals(id)).findFirst().orElseThrow();
    }

    @Transactional(readOnly = true)
    public List<TenantView> tenants() {
        access.requirePlatformAdmin();
        return jdbc.sql("""
                        select t.id, t.organization_id, o.name as organization_name, t.name, t.slug, t.status,
                               t.created_at, t.version,
                               (select count(*) from tenant_membership m where m.tenant_id = t.id) as member_count
                          from tenant t join organization o on o.id = t.organization_id
                         order by o.name, t.name""")
                .query(TenantView.class).list();
    }

    /**
     * Creates a tenant and provisions its first Tenant Administrator. Platform and tenant audit
     * entries are written in the same transaction as the tenant itself.
     */
    @Transactional
    public TenantView createTenant(UUID organizationId, String name, String slug, String adminEmail, String adminDisplayName) {
        access.requirePlatformAdmin();
        CurrentUser actor = currentUser.get();
        UUID tenantId = jdbc.sql("insert into tenant (organization_id, name, slug) values (:org, :name, :slug) returning id")
                .param("org", organizationId).param("name", name.trim()).param("slug", slug)
                .query(UUID.class).single();
        audit.recordPlatform(actor.actor(), "TENANT_CREATED", "tenant", tenantId,
                Map.of("name", name.trim(), "slug", slug, "organizationId", organizationId.toString()));

        String email = adminEmail.trim().toLowerCase(Locale.ROOT);
        UUID adminId = UserProvisioning.ensureUser(jdbc, email, adminDisplayName);
        jdbc.sql("insert into tenant_membership (tenant_id, user_id, created_by) values (:t, :u, :by)")
                .param("t", tenantId).param("u", adminId).param("by", actor.id()).update();

        // Switch this transaction to the new tenant for its row-level-security protected rows.
        jdbc.sql("select set_config('app.tenant_id', :t, true)").param("t", tenantId.toString()).query((rs, n) -> 1).list();
        TenantContext.runAs(tenantId, () -> {
            UUID assignmentId = jdbc.sql("""
                            insert into role_assignment (tenant_id, role_id, user_id, created_by)
                            values (:t, :role, :u, :by) returning id""")
                    .param("t", tenantId).param("role", AdminGuard.TENANT_ADMIN_ROLE).param("u", adminId).param("by", actor.id())
                    .query(UUID.class).single();
            audit.record(actor.actor(), "TENANT_CREATED", "tenant", tenantId, Map.of("name", name.trim()));
            audit.record(actor.actor(), "MEMBER_ADDED", "user", adminId, Map.of("email", email));
            audit.record(actor.actor(), "ROLE_ASSIGNED", "role_assignment", assignmentId,
                    Map.of("role", "Tenant Administrator", "userId", adminId.toString()));
            events.publishEvent(new MemberAddedEvent(tenantId, name.trim(), adminId, actor.email()));
            events.publishEvent(new RoleAssignedEvent(tenantId, assignmentId, "Tenant Administrator", null,
                    List.of(adminId), actor.email()));
        });
        return TenantContext.callAs(null, () -> tenants().stream().filter(t -> t.id().equals(tenantId)).findFirst().orElseThrow());
    }

    @Transactional
    public TenantView setTenantStatus(UUID tenantId, String status, long version) {
        access.requirePlatformAdmin();
        int updated = jdbc.sql("""
                        update tenant set status = :status, updated_at = now(), version = version + 1
                         where id = :id and version = :version""")
                .param("status", status).param("id", tenantId).param("version", version).update();
        if (updated == 0) {
            boolean exists = jdbc.sql("select exists (select 1 from tenant where id = :id)").param("id", tenantId)
                    .query(Boolean.class).single();
            throw exists ? ApiException.staleVersion("Tenant") : ApiException.notFound("Tenant");
        }
        audit.recordPlatform(currentUser.get().actor(), "ACTIVE".equals(status) ? "TENANT_ACTIVATED" : "TENANT_SUSPENDED",
                "tenant", tenantId, Map.of());
        return tenants().stream().filter(t -> t.id().equals(tenantId)).findFirst().orElseThrow();
    }
}
