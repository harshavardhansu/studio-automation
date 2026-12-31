"""Controlled provisioning, identity linking, tenant membership and role-based access control."""

import uuid

from tests.conftest import (
    AUTOMATION_DEVELOPER,
    PLATFORM_ADMIN,
    TENANT_ADMINISTRATOR,
    VIEWER,
    Api,
    Tenant,
    unique,
)


def test_unprovisioned_user_is_rejected_even_with_valid_token(api: Api) -> None:
    problem = api.get("/api/v1/me", unique("stranger"), 403)
    assert problem["type"] == "urn:studio-automation:problem:not-provisioned"


def test_provisioned_user_with_unverified_email_is_rejected(api: Api, tenant: Tenant) -> None:
    member, _ = tenant.member("member")
    api.get("/api/v1/me", member, 403, email_verified=False)
    api.get("/api/v1/me", member, 200)


def test_first_sign_in_links_provisioned_user_and_lists_tenants(api: Api, tenant: Tenant) -> None:
    me = api.get("/api/v1/me", tenant.admin)
    assert me["email"] == tenant.admin
    assert me["platformAdmin"] is False
    assert me["lastSignInAt"] is not None
    assert me["tenants"][0]["id"] == tenant.id
    assert api.get("/api/v1/me", PLATFORM_ADMIN)["platformAdmin"] is True


def test_platform_administration_requires_platform_admin(api: Api, tenant: Tenant) -> None:
    api.get("/api/v1/platform/tenants", tenant.admin, 403)
    api.get("/api/v1/platform/tenants", PLATFORM_ADMIN, 200)


def test_platform_admin_has_no_implicit_access_to_tenant_data(tenant: Tenant) -> None:
    tenant.get("/workspaces", 404, user=PLATFORM_ADMIN)


def test_non_members_cannot_see_or_probe_other_tenants(api: Api, tenant: Tenant) -> None:
    other = Tenant(api)
    tenant.post("/workspaces", {"name": "Finance"})
    tenant.get("/workspaces", 404, user=other.admin)
    api.get(f"/api/v1/tenants/{uuid.uuid4()}/workspaces", other.admin, 404)
    api.get("/api/v1/tenants/not-a-uuid/workspaces", other.admin, 404)


def test_workspace_scoped_role_grants_access_to_that_workspace_only(tenant: Tenant) -> None:
    dev, dev_id = tenant.member("dev")
    a = tenant.post("/workspaces", {"name": "A"})["id"]
    b = tenant.post("/workspaces", {"name": "B"})["id"]
    project_a = tenant.post(f"/workspaces/{a}/projects", {"name": "P"})["id"]
    project_b = tenant.post(f"/workspaces/{b}/projects", {"name": "P"})["id"]
    tenant.post(f"/projects/{project_b}/automations", {"name": "Secret B automation", "criticality": "LOW"})

    # Before any role assignment, a member sees nothing.
    assert tenant.get("/workspaces", user=dev) == []
    tenant.get(f"/workspaces/{a}", 403, user=dev)

    tenant.assign(AUTOMATION_DEVELOPER, userId=dev_id, workspaceId=a)
    assert [w["id"] for w in tenant.get("/workspaces", user=dev)] == [a]
    tenant.post(f"/projects/{project_a}/automations", {"name": "Invoice intake", "criticality": "HIGH"}, user=dev)
    tenant.post(f"/projects/{project_b}/automations", {"name": "Not allowed", "criticality": "HIGH"}, 403, user=dev)
    tenant.post("/workspaces", {"name": "C"}, 403, user=dev)
    automations = tenant.get("/automations", user=dev)
    assert automations["totalItems"] == 1
    assert automations["items"][0]["name"] == "Invoice intake"

    # The denied attempts were recorded in the tenant's audit history.
    denied = tenant.get("/audit-events?action=ACCESS_DENIED")
    assert denied["totalItems"] >= 3
    assert denied["items"][0]["outcome"] == "DENIED"


def test_workspace_scoped_assignment_grants_only_workspace_level_permissions(tenant: Tenant) -> None:
    lead, lead_id = tenant.member("lead")
    ws = tenant.post("/workspaces", {"name": "A"})["id"]
    tenant.assign(TENANT_ADMINISTRATOR, userId=lead_id, workspaceId=ws)
    tenant.patch(f"/workspaces/{ws}", {"name": "A renamed", "status": "ACTIVE", "version": 0}, user=lead)
    tenant.get("/members", 403, user=lead)
    tenant.get("/environments", 403, user=lead)
    access = tenant.get("/me/access", user=lead)
    assert access["tenantWide"] == []
    assert "workspace:manage" in access["workspaces"][ws]


def test_group_roles_apply_to_group_members(tenant: Tenant) -> None:
    viewer, viewer_id = tenant.member("viewer")
    group = tenant.post("/groups", {"name": "Readers"})["id"]
    tenant.assign(VIEWER, groupId=group)
    tenant.get("/environments", 403, user=viewer)
    tenant.put(f"/groups/{group}/members/{viewer_id}", None, 204)
    tenant.get("/environments", user=viewer)
    tenant.post("/environments", {"name": "Dev", "type": "DEVELOPMENT"}, 403, user=viewer)


def test_tenant_cannot_lock_itself_out(api: Api, tenant: Tenant) -> None:
    admin_id = api.get("/api/v1/me", tenant.admin)["id"]
    tenant.patch(f"/members/{admin_id}", {"status": "DISABLED"}, 409)
    assignment = tenant.get("/role-assignments")[0]["id"]
    tenant.delete(f"/role-assignments/{assignment}", 409)

    # With a second administrator, the first may step down.
    _, second_id = tenant.member("admin2")
    tenant.assign(TENANT_ADMINISTRATOR, userId=second_id)
    tenant.delete(f"/role-assignments/{assignment}")


def test_removing_the_last_administrators_group_is_refused(api: Api, tenant: Tenant) -> None:
    admin_id = api.get("/api/v1/me", tenant.admin)["id"]
    direct = tenant.get("/role-assignments")[0]["id"]
    group = tenant.post("/groups", {"name": "Admins"})["id"]
    tenant.put(f"/groups/{group}/members/{admin_id}", None, 204)
    tenant.assign(TENANT_ADMINISTRATOR, groupId=group)
    tenant.delete(f"/role-assignments/{direct}")
    tenant.delete(f"/groups/{group}/members/{admin_id}", 409)
    tenant.delete(f"/groups/{group}", 409)


def test_disabled_member_loses_access(api: Api, tenant: Tenant) -> None:
    member, member_id = tenant.member("member")
    tenant.get("/me/access", user=member)
    tenant.patch(f"/members/{member_id}", {"status": "DISABLED"})
    tenant.get("/me/access", 403, user=member)
    assert api.get("/api/v1/me", member)["tenants"] == []


def test_somebody_with_two_devices_does_not_sign_in_with_every_request(api: Api, tenant: Tenant) -> None:
    person, _ = tenant.member("person")

    def sign_ins() -> int:
        found = api.get("/api/v1/platform/audit-events?action=USER_SIGNED_IN&size=200", PLATFORM_ADMIN)["items"]
        return sum(e["actorLabel"] == person for e in found)

    before = sign_ins()
    for device in ("computer", "phone", "computer", "phone", "computer"):
        api.get("/api/v1/me", person, sid=device)
    assert sign_ins() == before + 2


def test_suspended_tenant_refuses_its_members_until_reactivated(api: Api, tenant: Tenant) -> None:
    def version() -> int:
        return next(t["version"] for t in api.get("/api/v1/platform/tenants", PLATFORM_ADMIN) if t["id"] == tenant.id)

    path = f"/api/v1/platform/tenants/{tenant.id}"
    tenant.get("/workspaces")
    before = version()
    api.patch(path, tenant.admin, {"status": "SUSPENDED", "version": before}, 403)
    suspended = api.patch(path, PLATFORM_ADMIN, {"status": "SUSPENDED", "version": before})
    assert suspended["status"] == "SUSPENDED"
    assert "suspended" in tenant.get("/workspaces", 403)["detail"]
    api.patch(path, PLATFORM_ADMIN, {"status": "ACTIVE", "version": before}, 409)
    api.patch(path, PLATFORM_ADMIN, {"status": "ACTIVE", "version": version()})
    tenant.get("/workspaces")


def test_custom_roles_are_tenant_owned_and_built_in_roles_are_immutable(api: Api, tenant: Tenant) -> None:
    role = tenant.post("/roles", {"name": "Release Reviewer", "permissions": ["automation:read", "audit:read"]})
    assert role["system"] is False
    tenant.put(f"/roles/{VIEWER}", {"name": "Viewer", "permissions": ["audit:read"], "version": 0}, 403)
    tenant.post("/roles", {"name": "Bad", "permissions": ["nope:nope"]}, 400)
    assert "Release Reviewer" not in [r["name"] for r in Tenant(api).get("/roles")]


def test_role_assignment_notifies_the_user(tenant: Tenant) -> None:
    dev, dev_id = tenant.member("dev")
    tenant.assign(VIEWER, userId=dev_id)
    titles = [n["title"] for n in tenant.get("/notifications", user=dev)["items"]]
    assert any(t.startswith("You were added to") for t in titles)
    assert "You were given the Viewer role" in titles
    assert tenant.get("/notifications/unread-count", user=dev)["unread"] == 2
    tenant.post("/notifications/read-all", None, 204, user=dev)
    assert tenant.get("/notifications/unread-count", user=dev)["unread"] == 0
    # Notifications are private to their recipient.
    assert "You were given the Viewer role" not in [n["title"] for n in tenant.get("/notifications")["items"]]


def test_permission_enum_matches_the_database_catalog(tenant: Tenant) -> None:
    from studio.identity import Permission

    catalog = {p["code"]: p["workspaceScoped"] for p in tenant.get("/permissions")}
    assert catalog == {p.code: p.workspace_scoped for p in Permission}


def test_groups_are_filled_emptied_and_deleted(tenant: Tenant) -> None:
    member, member_id = tenant.member("member")
    group = tenant.post("/groups", {"name": "Buyers"})["id"]
    tenant.post("/groups", {"name": " Buyers "}, 409)
    for _ in range(2):  # adding somebody twice changes nothing
        tenant.put(f"/groups/{group}/members/{member_id}", None, 204)
    assert [m["email"] for m in tenant.get(f"/groups/{group}/members")] == [member]
    tenant.put(f"/groups/{group}/members/{uuid.uuid4()}", None, 400)
    tenant.delete(f"/groups/{group}/members/{member_id}")
    tenant.delete(f"/groups/{group}/members/{member_id}", 404)

    # A deleted group takes its rights along.
    tenant.put(f"/groups/{group}/members/{member_id}", None, 204)
    tenant.assign(VIEWER, groupId=group)
    tenant.get("/environments", user=member)
    tenant.delete(f"/groups/{group}")
    tenant.get("/environments", 403, user=member)
    tenant.get(f"/groups/{group}/members", 404)
    tenant.delete(f"/groups/{group}", 404)
    actions = [e["action"] for e in tenant.get("/audit-events?size=50")["items"]]
    assert actions.count("GROUP_MEMBER_ADDED") == 2 and {"GROUP_MEMBER_REMOVED", "GROUP_DELETED"} <= set(actions)


def test_roles_are_changed_and_deleted(tenant: Tenant) -> None:
    member, member_id = tenant.member("member")
    role = tenant.post("/roles", {"name": "Reader", "permissions": ["automation:read"]})
    path, target = f"/roles/{role['id']}", {"userId": member_id}
    assignment = tenant.assign(role["id"], **target)["id"]
    tenant.get("/environments", 403, user=member)

    # A change counts at once, for everybody who has the role.
    change = {"name": " Watcher ", "description": "Looks at environments", "permissions": ["environment:read"]}
    changed = tenant.put(path, {**change, "version": 0})
    assert (changed["name"], changed["permissions"], changed["version"]) == ("Watcher", ["environment:read"], 1)
    tenant.get("/environments", user=member)
    tenant.put(path, {**change, "version": 0}, 409)
    tenant.put(path, {**change, "permissions": [], "version": 1}, 400)
    tenant.post("/roles", {"name": "Other", "permissions": ["audit:read"]})
    tenant.put(path, {**change, "name": "Other", "version": 1}, 409)
    assert tenant.get("/roles")[-1]["name"] == "Watcher"  # a refused change leaves nothing behind

    # An assignment names one existing person or group, once.
    tenant.post("/role-assignments", {"roleId": role["id"], **target}, 409)
    tenant.post("/role-assignments", {"roleId": role["id"]}, 400)
    group = tenant.post("/groups", {"name": "G"})["id"]
    tenant.post("/role-assignments", {"roleId": role["id"], "groupId": group, **target}, 400)
    tenant.post("/role-assignments", {"roleId": str(uuid.uuid4()), **target}, 404)
    tenant.post("/role-assignments", {"roleId": role["id"], "userId": str(uuid.uuid4())}, 400)

    tenant.delete(path, 409)  # somebody still has it
    tenant.delete(f"/role-assignments/{assignment}")
    tenant.get("/environments", 403, user=member)
    tenant.delete(path)
    tenant.delete(path, 404)
    tenant.delete(f"/roles/{VIEWER}", 403)
