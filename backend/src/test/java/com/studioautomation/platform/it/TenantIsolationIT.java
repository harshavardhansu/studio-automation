package com.studioautomation.platform.it;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;

import com.studioautomation.platform.TestcontainersConfiguration;
import com.studioautomation.platform.shared.tenant.TenantContext;

/**
 * Verifies tenant isolation at the database layer, independent of application checks: the runtime
 * role cannot read or write another tenant's rows even with hand-written SQL.
 */
class TenantIsolationIT extends IntegrationTestSupport {

    @Autowired
    JdbcClient jdbc;

    @Test
    void runtimeDatabaseRoleIsSubjectToRowLevelSecurity() {
        var flags = jdbc.sql("select rolsuper, rolbypassrls from pg_roles where rolname = current_user")
                .query((rs, n) -> new boolean[] {rs.getBoolean(1), rs.getBoolean(2)}).single();
        assertThat(flags[0]).as("superuser").isFalse();
        assertThat(flags[1]).as("bypass RLS").isFalse();
    }

    @Test
    void rowsOfOtherTenantsAreInvisibleAndUnwritable() throws Exception {
        String adminA = unique("admin");
        String adminB = unique("admin");
        UUID tenantA = newTenant(adminA);
        UUID tenantB = newTenant(adminB);
        String workspaceA = postJson(tenantPath(tenantA, "/workspaces"), as(adminA), Map.of("name", "Payroll"), 201)
                .get("id").asString();

        // Tenant B's session cannot see tenant A's workspace, even by id and without a tenant filter.
        long visibleToB = TenantContext.callAs(tenantB, () -> jdbc.sql("select count(*) from workspace where id = :id")
                .param("id", UUID.fromString(workspaceA)).query(Long.class).single());
        assertThat(visibleToB).isZero();
        long visibleToA = TenantContext.callAs(tenantA, () -> jdbc.sql("select count(*) from workspace where id = :id")
                .param("id", UUID.fromString(workspaceA)).query(Long.class).single());
        assertThat(visibleToA).isEqualTo(1);

        // Without any tenant context, tenant tables appear empty.
        long noContext = TenantContext.callAs(null, () -> jdbc.sql("select count(*) from workspace").query(Long.class).single());
        assertThat(noContext).isZero();

        // Writing a row for another tenant is refused by the database.
        UUID adminBId = UUID.fromString(getJson("/api/v1/me", as(adminB), 200).get("id").asString());
        assertThatThrownBy(() -> TenantContext.runAs(tenantB, () -> jdbc.sql(
                        "insert into workspace (tenant_id, name, created_by) values (:t, 'Injected', :u)")
                .param("t", tenantA).param("u", adminBId).update()))
                .rootCause().hasMessageContaining("violates row-level security policy");

        // Updates and deletes across tenants silently affect nothing.
        int updated = TenantContext.callAs(tenantB, () -> jdbc.sql("update workspace set name = 'Hijacked' where id = :id")
                .param("id", UUID.fromString(workspaceA)).update());
        assertThat(updated).isZero();
    }

    @Test
    void pooledConnectionsNeverLeakTheTenantOfAPreviousRequest() throws Exception {
        String adminA = unique("admin");
        UUID tenantA = newTenant(adminA);
        postJson(tenantPath(tenantA, "/workspaces"), as(adminA), Map.of("name", "Ops"), 201);
        // Repeatedly alternate scopes; every checkout must reflect only the current context.
        for (int i = 0; i < 20; i++) {
            assertThat(TenantContext.callAs(tenantA, () -> jdbc.sql("select current_setting('app.tenant_id')")
                    .query(String.class).single())).isEqualTo(tenantA.toString());
            assertThat(TenantContext.callAs(null, () -> jdbc.sql("select current_setting('app.tenant_id')")
                    .query(String.class).single())).isEmpty();
        }
    }

    @Test
    void runtimeRoleCannotModifyAuditHistoryOrSchema() throws Exception {
        try (Connection app = DriverManager.getConnection(postgres.getJdbcUrl(),
                TestcontainersConfiguration.APP_USER, TestcontainersConfiguration.APP_PASSWORD)) {
            assertThatThrownBy(() -> app.createStatement().executeUpdate("delete from audit_event"))
                    .hasMessageContaining("permission denied");
            assertThatThrownBy(() -> app.createStatement().executeUpdate("drop table workspace"))
                    .hasMessageContaining("must be owner");
            try (PreparedStatement statement = app.prepareStatement("select count(*) from flyway_schema_history")) {
                assertThatThrownBy(statement::executeQuery).hasMessageContaining("permission denied");
            }
        }
        try (Connection owner = ownerConnection(); ResultSet rs = owner.createStatement()
                .executeQuery("select count(*) from audit_event")) {
            rs.next();
            assertThat(rs.getLong(1)).isPositive();
        }
    }
}
