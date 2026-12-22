"""Workspaces, projects, environments and automations, persisted end to end."""

import uuid

from tests.conftest import Api, Tenant


def test_automation_lifecycle_is_persisted_and_audited(api: Api, tenant: Tenant) -> None:
    admin_id = api.get("/api/v1/me", tenant.admin)["id"]
    ws = tenant.post("/workspaces", {"name": "Finance", "description": "AP and AR"})["id"]
    project = tenant.post(f"/workspaces/{ws}/projects", {"name": "Accounts Payable"})["id"]
    created = tenant.post(f"/projects/{project}/automations", {
        "name": "Invoice intake", "description": "Reads supplier invoices", "businessProcess": "Procure to pay",
        "criticality": "HIGH", "ownerUserId": admin_id, "tags": ["Invoices", "sap", "invoices"]})
    assert created["workspaceName"] == "Finance"
    assert created["ownerEmail"] == tenant.admin
    assert created["tags"] == ["invoices", "sap"]
    assert created["latestVersion"] is None
    path = f"/automations/{created['id']}"

    # Duplicate names within a project are rejected.
    tenant.post(f"/projects/{project}/automations", {"name": "INVOICE INTAKE", "criticality": "LOW"}, 409)

    # Optimistic locking: an update based on an old version is rejected.
    update = {"name": "Invoice intake", "criticality": "CRITICAL", "status": "ACTIVE", "version": 0, "tags": ["sap"]}
    assert tenant.patch(path, update)["version"] == 1
    tenant.patch(path, {**update, "criticality": "LOW"}, 409)

    # Publishing the saved workflow draft numbers versions sequentially.
    definition = tenant.get(f"{path}/workflow")["definition"]
    saved = tenant.put(f"{path}/workflow", {"definition": definition})
    tenant.post(f"{path}/versions", {"changeNotes": "Initial", "draftVersion": saved["version"]})
    saved = tenant.put(f"{path}/workflow", {"definition": {**saved["definition"], "description": "Second revision"},
                                            "version": saved["version"]})
    second = tenant.post(f"{path}/versions", {"changeNotes": "Fix", "draftVersion": saved["version"]})
    assert (second["versionNumber"], second["status"]) == (2, "PUBLISHED")
    tenant.post(f"{path}/versions/{second['id']}/retire", None, 200)
    assert [v["status"] for v in tenant.get(f"{path}/versions")] == ["RETIRED", "PUBLISHED"]
    assert tenant.get(path)["latestVersion"] == 2

    # Search finds by tag and by text.
    assert tenant.get("/automations?q=sap")["totalItems"] == 1
    assert tenant.get("/automations?q=nothing-matches")["totalItems"] == 0

    # Archiving the project blocks new automations; the audit trail records the update diff.
    tenant.patch(f"/projects/{project}", {"name": "Accounts Payable", "status": "ARCHIVED", "version": 0})
    tenant.post(f"/projects/{project}/automations", {"name": "Another", "criticality": "LOW"}, 409)
    audit = tenant.get(f"/audit-events?resourceType=automation&resourceId={created['id']}")["items"]
    assert {"AUTOMATION_CREATED", "AUTOMATION_UPDATED", "WORKFLOW_DRAFT_SAVED", "AUTOMATION_VERSION_PUBLISHED",
            "AUTOMATION_VERSION_RETIRED"} <= {e["action"] for e in audit}
    changes = next(e for e in audit if e["action"] == "AUTOMATION_UPDATED")["details"]["changes"]
    assert changes["criticality"] == {"from": "HIGH", "to": "CRITICAL"}
    assert changes["ownerUserId"] == {"from": admin_id, "to": None}
    assert "name" not in changes

    dashboard = tenant.get("/dashboard")
    assert dashboard["automations"]["active"] == 1
    assert dashboard["automations"]["byCriticality"]["CRITICAL"] == 1
    assert dashboard["automations"]["publishedVersions"] == 1
    assert dashboard["executions"]["available"] is True


def test_environments_are_managed_per_tenant(tenant: Tenant) -> None:
    prod = tenant.post("/environments", {"name": "Production", "type": "PRODUCTION"})
    tenant.post("/environments", {"name": "Development", "type": "DEVELOPMENT"})
    tenant.post("/environments", {"name": "production", "type": "TEST"}, 409)
    tenant.post("/environments", {"name": "Bad", "type": "MARS"}, 400)
    assert [e["name"] for e in tenant.get("/environments")] == ["Development", "Production"]
    archived = tenant.patch(f"/environments/{prod['id']}", {"name": "Production", "status": "ARCHIVED", "version": 0})
    assert archived["status"] == "ARCHIVED"
    assert archived["type"] == "PRODUCTION"


def test_same_names_are_allowed_in_different_tenants(api: Api, tenant: Tenant) -> None:
    tenant.post("/workspaces", {"name": "Shared Name"})
    Tenant(api).post("/workspaces", {"name": "Shared Name"})


def test_invalid_input_is_rejected_with_field_errors(tenant: Tenant) -> None:
    assert tenant.post("/workspaces", {"name": " "}, 400)["errors"][0]["field"] == "name"
    too_long = tenant.post("/workspaces", {"name": "x" * 101}, 400)["errors"][0]
    assert too_long == {"field": "name", "message": "size must be between 0 and 100"}
    tenant.get(f"/automations/{uuid.uuid4()}", 404)
    assert "workspaceId" in tenant.get("/workspaces/nope", 400)["detail"]
