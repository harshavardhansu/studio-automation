package com.studioautomation.platform.it;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

/** Workspaces, projects, environments, automations and published versions, persisted end to end. */
class ControlCenterIT extends IntegrationTestSupport {

    @Test
    void automationLifecycleIsPersistedAndAudited() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String adminId = getJson("/api/v1/me", as(admin), 200).get("id").asString();
        String ws = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "Finance", "description", "AP and AR"), 201)
                .get("id").asString();
        String project = postJson(tenantPath(tenant, "/workspaces/" + ws + "/projects"), as(admin), Map.of("name", "Accounts Payable"), 201)
                .get("id").asString();

        JsonNode created = postJson(tenantPath(tenant, "/projects/" + project + "/automations"), as(admin), Map.of(
                "name", "Invoice intake", "description", "Reads supplier invoices", "businessProcess", "Procure to pay",
                "criticality", "HIGH", "ownerUserId", adminId, "tags", List.of("Invoices", "sap", "invoices")), 201);
        String automation = created.get("id").asString();
        assertThat(created.get("workspaceName").asString()).isEqualTo("Finance");
        assertThat(created.get("ownerEmail").asString()).isEqualTo(admin);
        assertThat(created.get("tags").findValuesAsString("")).isEmpty();
        assertThat(created.get("tags").toString()).isEqualTo("[\"invoices\",\"sap\"]");
        assertThat(created.get("latestVersion").isNull()).isTrue();

        // Duplicate names within a project are rejected.
        postJson(tenantPath(tenant, "/projects/" + project + "/automations"), as(admin),
                Map.of("name", "INVOICE INTAKE", "criticality", "LOW"), 409);

        // Optimistic locking: an update based on an old version is rejected.
        JsonNode updated = patchJson(tenantPath(tenant, "/automations/" + automation), as(admin), Map.of(
                "name", "Invoice intake", "criticality", "CRITICAL", "status", "ACTIVE", "version", 0, "tags", List.of("sap")), 200);
        assertThat(updated.get("version").asLong()).isEqualTo(1);
        patchJson(tenantPath(tenant, "/automations/" + automation), as(admin), Map.of(
                "name", "Invoice intake", "criticality", "LOW", "status", "ACTIVE", "version", 0), 409);

        // Publishing the saved workflow draft numbers versions sequentially.
        String path = tenantPath(tenant, "/automations/" + automation);
        JsonNode draft = getJson(path + "/workflow", as(admin), 200);
        JsonNode saved = putJson(path + "/workflow", as(admin), Map.of("definition", draft.get("definition")), 200);
        postJson(path + "/versions", as(admin), Map.of("changeNotes", "Initial", "draftVersion", saved.get("version").asLong()), 201);
        ObjectNode changed = (ObjectNode) saved.get("definition").deepCopy();
        changed.put("description", "Second revision");
        saved = putJson(path + "/workflow", as(admin), Map.of("definition", changed, "version", saved.get("version").asLong()), 200);
        JsonNode v2 = postJson(path + "/versions", as(admin),
                Map.of("changeNotes", "Fix", "draftVersion", saved.get("version").asLong()), 201);
        assertThat(v2.get("versionNumber").asInt()).isEqualTo(2);
        assertThat(v2.get("status").asString()).isEqualTo("PUBLISHED");
        postJson(path + "/versions/" + v2.get("id").asString() + "/retire", as(admin), null, 200);
        JsonNode versions = getJson(path + "/versions", as(admin), 200);
        assertThat(versions.findValuesAsString("status")).containsExactly("RETIRED", "PUBLISHED");
        assertThat(getJson(path, as(admin), 200).get("latestVersion").asInt()).isEqualTo(2);

        // Search finds by tag and by text.
        assertThat(getJson(tenantPath(tenant, "/automations?q=sap"), as(admin), 200).get("totalItems").asLong()).isEqualTo(1);
        assertThat(getJson(tenantPath(tenant, "/automations?q=nothing-matches"), as(admin), 200).get("totalItems").asLong()).isZero();

        // Archiving the project blocks new automations; the audit trail records the update diff.
        patchJson(tenantPath(tenant, "/projects/" + project), as(admin),
                Map.of("name", "Accounts Payable", "status", "ARCHIVED", "version", 0), 200);
        postJson(tenantPath(tenant, "/projects/" + project + "/automations"), as(admin),
                Map.of("name", "Another", "criticality", "LOW"), 409);

        JsonNode audit = getJson(tenantPath(tenant, "/audit-events?resourceType=automation&resourceId=" + automation), as(admin), 200);
        assertThat(audit.findValuesAsString("action")).contains("AUTOMATION_CREATED", "AUTOMATION_UPDATED",
                "WORKFLOW_DRAFT_SAVED", "AUTOMATION_VERSION_PUBLISHED", "AUTOMATION_VERSION_RETIRED");
        JsonNode updateEvent = audit.get("items").findParents("action").stream()
                .filter(e -> e.get("action").asString().equals("AUTOMATION_UPDATED")).findFirst().orElseThrow();
        assertThat(updateEvent.get("details").get("changes").get("criticality").get("to").asString()).isEqualTo("CRITICAL");

        JsonNode dashboard = getJson(tenantPath(tenant, "/dashboard"), as(admin), 200);
        assertThat(dashboard.get("automations").get("active").asLong()).isEqualTo(1);
        assertThat(dashboard.get("automations").get("byCriticality").get("CRITICAL").asLong()).isEqualTo(1);
        assertThat(dashboard.get("automations").get("publishedVersions").asLong()).isEqualTo(1);
        assertThat(dashboard.get("executions").get("available").asBoolean()).isFalse();
    }

    @Test
    void environmentsAreManagedPerTenant() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        JsonNode prod = postJson(tenantPath(tenant, "/environments"), as(admin),
                Map.of("name", "Production", "type", "PRODUCTION"), 201);
        postJson(tenantPath(tenant, "/environments"), as(admin), Map.of("name", "Development", "type", "DEVELOPMENT"), 201);
        postJson(tenantPath(tenant, "/environments"), as(admin), Map.of("name", "production", "type", "TEST"), 409);
        postJson(tenantPath(tenant, "/environments"), as(admin), Map.of("name", "Bad", "type", "MARS"), 400);

        assertThat(getJson(tenantPath(tenant, "/environments"), as(admin), 200).findValuesAsString("name"))
                .containsExactly("Development", "Production");
        JsonNode archived = patchJson(tenantPath(tenant, "/environments/" + prod.get("id").asString()), as(admin),
                Map.of("name", "Production", "status", "ARCHIVED", "version", 0), 200);
        assertThat(archived.get("status").asString()).isEqualTo("ARCHIVED");
        assertThat(archived.get("type").asString()).isEqualTo("PRODUCTION");
    }

    @Test
    void sameNamesAreAllowedInDifferentTenants() throws Exception {
        String adminA = unique("admin");
        String adminB = unique("admin");
        UUID a = newTenant(adminA);
        UUID b = newTenant(adminB);
        postJson(tenantPath(a, "/workspaces"), as(adminA), Map.of("name", "Shared Name"), 201);
        postJson(tenantPath(b, "/workspaces"), as(adminB), Map.of("name", "Shared Name"), 201);
    }

    @Test
    void invalidInputIsRejectedWithFieldErrors() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        JsonNode problem = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", " "), 400);
        assertThat(problem.get("errors").get(0).get("field").asString()).isEqualTo("name");
        getJson(tenantPath(tenant, "/automations/" + UUID.randomUUID()), as(admin), 404);
    }
}
