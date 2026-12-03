package com.studioautomation.platform.it;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;

/** Controlled provisioning, identity linking, tenant membership and role-based access control. */
class IdentityAndAccessIT extends IntegrationTestSupport {

    @Test
    void unprovisionedUserIsRejectedEvenWithValidToken() throws Exception {
        JsonNode problem = getJson("/api/v1/me", as(unique("stranger")), 403);
        assertThat(problem.get("type").asString()).isEqualTo("urn:studio-automation:problem:not-provisioned");
    }

    @Test
    void provisionedUserWithUnverifiedEmailIsRejected() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String member = unique("member");
        postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", member, "displayName", "Member"), 201);
        getJson("/api/v1/me", as(member, false), 403);
        getJson("/api/v1/me", as(member, true), 200);
    }

    @Test
    void firstSignInLinksProvisionedUserAndListsTenants() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        JsonNode me = getJson("/api/v1/me", as(admin), 200);
        assertThat(me.get("email").asString()).isEqualTo(admin);
        assertThat(me.get("platformAdmin").asBoolean()).isFalse();
        assertThat(me.get("tenants").get(0).get("id").asString()).isEqualTo(tenant.toString());

        JsonNode platformAdmin = getJson("/api/v1/me", as(PLATFORM_ADMIN), 200);
        assertThat(platformAdmin.get("platformAdmin").asBoolean()).isTrue();
    }

    @Test
    void platformAdministrationRequiresPlatformAdmin() throws Exception {
        String admin = unique("admin");
        newTenant(admin);
        getJson("/api/v1/platform/tenants", as(admin), 403);
        getJson("/api/v1/platform/tenants", as(PLATFORM_ADMIN), 200);
    }

    @Test
    void platformAdminHasNoImplicitAccessToTenantData() throws Exception {
        UUID tenant = newTenant(unique("admin"));
        getJson(tenantPath(tenant, "/workspaces"), as(PLATFORM_ADMIN), 404);
    }

    @Test
    void nonMembersCannotSeeOrProbeOtherTenants() throws Exception {
        String adminA = unique("admin-a");
        String adminB = unique("admin-b");
        UUID tenantA = newTenant(adminA);
        newTenant(adminB);
        postJson(tenantPath(tenantA, "/workspaces"), as(adminA), Map.of("name", "Finance"), 201);

        getJson(tenantPath(tenantA, "/workspaces"), as(adminB), 404);
        getJson(tenantPath(UUID.randomUUID(), "/workspaces"), as(adminB), 404);
        getJson("/api/v1/tenants/not-a-uuid/workspaces", as(adminB), 404);
    }

    @Test
    void workspaceScopedRoleGrantsAccessToThatWorkspaceOnly() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String dev = unique("dev");
        JsonNode devMember = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", dev, "displayName", "Dev"), 201);
        String a = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "A"), 201).get("id").asString();
        String b = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "B"), 201).get("id").asString();
        String projectA = postJson(tenantPath(tenant, "/workspaces/" + a + "/projects"), as(admin), Map.of("name", "P"), 201).get("id").asString();
        String projectB = postJson(tenantPath(tenant, "/workspaces/" + b + "/projects"), as(admin), Map.of("name", "P"), 201).get("id").asString();
        postJson(tenantPath(tenant, "/projects/" + projectB + "/automations"), as(admin),
                Map.of("name", "Secret B automation", "criticality", "LOW"), 201);

        // Before any role assignment, a member sees nothing.
        assertThat(getJson(tenantPath(tenant, "/workspaces"), as(dev), 200)).isEmpty();
        getJson(tenantPath(tenant, "/workspaces/" + a), as(dev), 403);

        postJson(tenantPath(tenant, "/role-assignments"), as(admin), Map.of(
                "roleId", "00000000-0000-7000-8000-000000000002",
                "userId", devMember.get("userId").asString(),
                "workspaceId", a), 201);

        JsonNode visible = getJson(tenantPath(tenant, "/workspaces"), as(dev), 200);
        assertThat(visible).hasSize(1);
        assertThat(visible.get(0).get("id").asString()).isEqualTo(a);

        postJson(tenantPath(tenant, "/projects/" + projectA + "/automations"), as(dev),
                Map.of("name", "Invoice intake", "criticality", "HIGH"), 201);
        postJson(tenantPath(tenant, "/projects/" + projectB + "/automations"), as(dev),
                Map.of("name", "Not allowed", "criticality", "HIGH"), 403);
        postJson(tenantPath(tenant, "/workspaces"), as(dev), Map.of("name", "C"), 403);

        JsonNode automations = getJson(tenantPath(tenant, "/automations"), as(dev), 200);
        assertThat(automations.get("totalItems").asLong()).isEqualTo(1);
        assertThat(automations.get("items").get(0).get("name").asString()).isEqualTo("Invoice intake");

        // The denied attempt was recorded in the tenant's audit history.
        JsonNode denied = getJson(tenantPath(tenant, "/audit-events?action=ACCESS_DENIED"), as(admin), 200);
        assertThat(denied.get("totalItems").asLong()).isGreaterThanOrEqualTo(3);
        assertThat(denied.get("items").get(0).get("outcome").asString()).isEqualTo("DENIED");
    }

    @Test
    void workspaceScopedAssignmentGrantsOnlyWorkspaceLevelPermissions() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String lead = unique("lead");
        String leadId = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", lead, "displayName", "Lead"), 201)
                .get("userId").asString();
        String ws = postJson(tenantPath(tenant, "/workspaces"), as(admin), Map.of("name", "A"), 201).get("id").asString();
        postJson(tenantPath(tenant, "/role-assignments"), as(admin), Map.of(
                "roleId", "00000000-0000-7000-8000-000000000001", "userId", leadId, "workspaceId", ws), 201);

        patchJson(tenantPath(tenant, "/workspaces/" + ws), as(lead),
                Map.of("name", "A renamed", "status", "ACTIVE", "version", 0), 200);
        getJson(tenantPath(tenant, "/members"), as(lead), 403);
        getJson(tenantPath(tenant, "/environments"), as(lead), 403);
        JsonNode access = getJson(tenantPath(tenant, "/me/access"), as(lead), 200);
        assertThat(access.get("tenantWide")).isEmpty();
        assertThat(access.get("workspaces").get(ws).findValuesAsString("")).isEmpty();
        assertThat(access.get("workspaces").get(ws).toString()).contains("workspace:manage");
    }

    @Test
    void groupRolesApplyToGroupMembers() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String viewer = unique("viewer");
        String viewerId = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", viewer, "displayName", "V"), 201)
                .get("userId").asString();
        String group = postJson(tenantPath(tenant, "/groups"), as(admin), Map.of("name", "Readers"), 201).get("id").asString();
        postJson(tenantPath(tenant, "/role-assignments"), as(admin),
                Map.of("roleId", "00000000-0000-7000-8000-000000000003", "groupId", group), 201);

        getJson(tenantPath(tenant, "/environments"), as(viewer), 403);
        putJson(tenantPath(tenant, "/groups/" + group + "/members/" + viewerId), as(admin), null, 204);
        getJson(tenantPath(tenant, "/environments"), as(viewer), 200);
        postJson(tenantPath(tenant, "/environments"), as(viewer), Map.of("name", "Dev", "type", "DEVELOPMENT"), 403);
    }

    @Test
    void tenantCannotLockItselfOut() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String adminId = getJson("/api/v1/me", as(admin), 200).get("id").asString();

        patchJson(tenantPath(tenant, "/members/" + adminId), as(admin), Map.of("status", "DISABLED"), 409);
        JsonNode assignments = getJson(tenantPath(tenant, "/role-assignments"), as(admin), 200);
        String adminAssignment = assignments.get(0).get("id").asString();
        send(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete(
                tenantPath(tenant, "/role-assignments/" + adminAssignment)), as(admin), null, 409);

        // With a second administrator, the first may step down.
        String second = unique("admin2");
        String secondId = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", second, "displayName", "Second"), 201)
                .get("userId").asString();
        postJson(tenantPath(tenant, "/role-assignments"), as(admin),
                Map.of("roleId", "00000000-0000-7000-8000-000000000001", "userId", secondId), 201);
        send(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete(
                tenantPath(tenant, "/role-assignments/" + adminAssignment)), as(admin), null, 204);
    }

    @Test
    void disabledMemberLosesAccess() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String member = unique("member");
        String memberId = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", member, "displayName", "M"), 201)
                .get("userId").asString();
        getJson(tenantPath(tenant, "/me/access"), as(member), 200);
        patchJson(tenantPath(tenant, "/members/" + memberId), as(admin), Map.of("status", "DISABLED"), 200);
        getJson(tenantPath(tenant, "/me/access"), as(member), 403);
        assertThat(getJson("/api/v1/me", as(member), 200).get("tenants")).isEmpty();
    }

    @Test
    void suspendedTenantRefusesItsMembersUntilReactivated() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        getJson(tenantPath(tenant, "/workspaces"), as(admin), 200);
        String path = "/api/v1/platform/tenants/" + tenant;

        long version = tenantVersion(tenant);
        patchJson(path, as(admin), Map.of("status", "SUSPENDED", "version", version), 403);
        JsonNode suspended = patchJson(path, as(PLATFORM_ADMIN), Map.of("status", "SUSPENDED", "version", version), 200);
        assertThat(suspended.get("status").asString()).isEqualTo("SUSPENDED");

        JsonNode problem = getJson(tenantPath(tenant, "/workspaces"), as(admin), 403);
        assertThat(problem.get("detail").asString()).contains("suspended");
        patchJson(path, as(PLATFORM_ADMIN), Map.of("status", "ACTIVE", "version", version), 409);

        patchJson(path, as(PLATFORM_ADMIN), Map.of("status", "ACTIVE", "version", tenantVersion(tenant)), 200);
        getJson(tenantPath(tenant, "/workspaces"), as(admin), 200);
    }

    private long tenantVersion(UUID tenant) throws Exception {
        for (JsonNode t : getJson("/api/v1/platform/tenants", as(PLATFORM_ADMIN), 200)) {
            if (t.get("id").asString().equals(tenant.toString())) {
                return t.get("version").asLong();
            }
        }
        throw new AssertionError("tenant not listed: " + tenant);
    }

    @Test
    void customRolesAreTenantOwnedAndBuiltInRolesAreImmutable() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        JsonNode role = postJson(tenantPath(tenant, "/roles"), as(admin), Map.of(
                "name", "Release Reviewer", "permissions", List.of("automation:read", "audit:read")), 201);
        assertThat(role.get("system").asBoolean()).isFalse();
        putJson(tenantPath(tenant, "/roles/00000000-0000-7000-8000-000000000003"), as(admin), Map.of(
                "name", "Viewer", "permissions", List.of("audit:read"), "version", 0), 403);
        postJson(tenantPath(tenant, "/roles"), as(admin), Map.of("name", "Bad", "permissions", List.of("nope:nope")), 400);

        String otherAdmin = unique("admin");
        UUID otherTenant = newTenant(otherAdmin);
        JsonNode otherRoles = getJson(tenantPath(otherTenant, "/roles"), as(otherAdmin), 200);
        assertThat(otherRoles.findValuesAsString("name")).doesNotContain("Release Reviewer");
    }

    @Test
    void roleAssignmentNotifiesTheUser() throws Exception {
        String admin = unique("admin");
        UUID tenant = newTenant(admin);
        String dev = unique("dev");
        String devId = postJson(tenantPath(tenant, "/members"), as(admin), Map.of("email", dev, "displayName", "D"), 201)
                .get("userId").asString();
        postJson(tenantPath(tenant, "/role-assignments"), as(admin),
                Map.of("roleId", "00000000-0000-7000-8000-000000000003", "userId", devId), 201);

        JsonNode notifications = getJson(tenantPath(tenant, "/notifications"), as(dev), 200);
        assertThat(notifications.findValuesAsString("title"))
                .anyMatch(t -> t.startsWith("You were added to"))
                .contains("You were given the Viewer role");
        assertThat(getJson(tenantPath(tenant, "/notifications/unread-count"), as(dev), 200).get("unread").asLong()).isEqualTo(2);
        postJson(tenantPath(tenant, "/notifications/read-all"), as(dev), null, 204);
        assertThat(getJson(tenantPath(tenant, "/notifications/unread-count"), as(dev), 200).get("unread").asLong()).isZero();

        // Notifications are private to their recipient.
        assertThat(getJson(tenantPath(tenant, "/notifications"), as(admin), 200).findValuesAsString("title"))
                .doesNotContain("You were given the Viewer role");
    }
}
