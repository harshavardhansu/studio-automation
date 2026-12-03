package com.studioautomation.platform.it;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.sql.Connection;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;

/** Tamper-evident audit history, sign-in recording and configuration management. */
class AuditAndConfigurationIT extends IntegrationTestSupport {

    @Test
    void auditChainVerifiesAndDetectsTampering() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "Audited"), 201);
        postJson(tenantPath(tenant, "/environments"), as(admin), Map.of("name", "Test", "type", "TEST"), 201);

        JsonNode verification = getJson(tenantPath(tenant, "/audit-events/verification"), as(admin), 200);
        assertThat(verification.get("valid").asBoolean()).isTrue();
        assertThat(verification.get("eventsChecked").asInt()).isGreaterThanOrEqualTo(5);

        try (Connection owner = ownerConnection()) {
            // Even the owner cannot update audit rows while the append-only trigger is in place.
            assertThatThrownBy(() -> owner.createStatement().executeUpdate(
                    "update audit_event set actor_label = 'someone-else' where chain_key = '" + tenant + "'"))
                    .hasMessageContaining("append-only");
            // Simulate an attacker with full database control who bypasses the trigger.
            owner.createStatement().execute("alter table audit_event disable trigger audit_event_no_update_delete");
            owner.createStatement().executeUpdate("update audit_event set actor_label = 'someone-else' "
                    + "where chain_key = '" + tenant + "' and chain_seq = 2");
            owner.createStatement().execute("alter table audit_event enable trigger audit_event_no_update_delete");
        }
        JsonNode tampered = getJson(tenantPath(tenant, "/audit-events/verification"), as(admin), 200);
        assertThat(tampered.get("valid").asBoolean()).isFalse();
        assertThat(tampered.get("firstInvalidSeq").asLong()).isEqualTo(2);
    }

    @Test
    void auditReadRequiresPermission() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String viewer = unique("viewer");
        String viewerId = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", viewer, "displayName", "V"), 201)
                .get("userId").asString();
        postJson(tenantPath(tenant, "/role-assignments"), as(admin),
                Map.of("roleId", "00000000-0000-7000-8000-000000000003", "userId", viewerId), 201);
        getJson(tenantPath(tenant, "/audit-events"), as(viewer), 403);
        postJson(tenantPath(tenant, "/role-assignments"), as(admin),
                Map.of("roleId", "00000000-0000-7000-8000-000000000004", "userId", viewerId), 201);
        getJson(tenantPath(tenant, "/audit-events"), as(viewer), 200);
    }

    @Test
    void signInsAndRejectedSignInsAreRecordedInPlatformAudit() throws Exception {
        String admin = unique("admin");
        newTenant(admin);
        getJson("/api/v1/me", as(admin), 200);
        String stranger = unique("stranger");
        getJson("/api/v1/me", as(stranger), 403);

        JsonNode signIns = getJson("/api/v1/platform/audit-events?action=USER_SIGNED_IN&size=200", as(PLATFORM_ADMIN), 200);
        assertThat(signIns.findValuesAsString("actorLabel")).contains(admin);
        JsonNode rejected = getJson("/api/v1/platform/audit-events?action=SIGN_IN_REJECTED&size=200", as(PLATFORM_ADMIN), 200);
        assertThat(rejected.findValuesAsString("actorLabel")).contains(stranger);
        assertThat(getJson("/api/v1/platform/audit-events/verification", as(PLATFORM_ADMIN), 200).get("valid").asBoolean()).isTrue();
    }

    @Test
    void configurationSupportsDefaultsAndEnvironmentOverridesButNoSecrets() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String env = postJson(tenantPath(tenant, "/environments"), as(admin), Map.of("name", "Prod", "type", "PRODUCTION"), 201)
                .get("id").asString();

        putJson(tenantPath(tenant, "/configuration"), as(admin), Map.of("key", "invoice.batch-size", "value", 50), 200);
        JsonNode override = putJson(tenantPath(tenant, "/configuration"), as(admin),
                Map.of("key", "invoice.batch-size", "environmentId", env, "value", 200), 200);
        putJson(tenantPath(tenant, "/configuration"), as(admin), Map.of("key", "invoice.batch-size", "value", 10), 409);
        putJson(tenantPath(tenant, "/configuration"), as(admin),
                Map.of("key", "invoice.batch-size", "environmentId", env, "value", 300, "version", 0), 200);
        putJson(tenantPath(tenant, "/configuration"), as(admin),
                Map.of("key", "invoice.batch-size", "environmentId", env, "value", 400, "version", 0), 409);
        putJson(tenantPath(tenant, "/configuration"), as(admin),
                Map.of("key", "sap.api-key", "value", "abc"), 400);
        putJson(tenantPath(tenant, "/configuration"), as(admin),
                Map.of("key", "mail.settings", "value", Map.of("host", "smtp.example.test", "ports", List.of(25, 587))), 200);

        JsonNode entries = getJson(tenantPath(tenant, "/configuration"), as(admin), 200);
        assertThat(entries).hasSize(3);
        assertThat(entries.findValuesAsString("key")).containsExactly("invoice.batch-size", "invoice.batch-size", "mail.settings");
        assertThat(entries.get(1).get("value").asInt()).isEqualTo(300);
        assertThat(entries.get(2).get("value").get("ports").get(1).asInt()).isEqualTo(587);

        send(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete(
                tenantPath(tenant, "/configuration/" + override.get("id").asString())), as(admin), null, 204);
        assertThat(getJson(tenantPath(tenant, "/configuration"), as(admin), 200)).hasSize(2);
    }
}
