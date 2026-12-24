"""The Studio API end to end: drafts, validation, debug runs, publishing, comparison, export. Ports StudioIT."""

import json
from typing import Any

import psycopg
import pytest

from studio.workflow import content_hash, read_definition
from tests.conftest import VIEWER, Api, Tenant, bearer
from tests.wf import Wf, assign


@pytest.fixture
def project(tenant: Tenant) -> str:
    workspace = tenant.post("/workspaces", {"name": "Finance"})["id"]
    project_id: str = tenant.post(f"/workspaces/{workspace}/projects", {"name": "AP"})["id"]
    return project_id


def automation(tenant: Tenant, project: str, name: str = "Invoice totals") -> str:
    created = tenant.post(f"/projects/{project}/automations", {"name": name, "criticality": "MEDIUM"})
    return f"/automations/{created['id']}"


def invoice_totals() -> Wf:
    """Totals invoice amounts and flags totals above the configured limit."""
    return (Wf().arg("invoices", "LIST").out("total", "NUMBER").out("flagged", "BOOLEAN").var("sum", "NUMBER", "0")
            .param("limit", "NUMBER", "invoice.limit").node("start", "start")
            .node("loop", "forEach", items="invoices", itemVariable="invoice", itemType="OBJECT")
            .node("add", "assign", assignments=assign(sum="sum + double(invoice.amount)"))
            .node("log", "log", message="'Total: ' + string(sum)")
            .node("end", "end", outputs={"total": "sum", "flagged": "sum > params.limit"})
            .link("start>loop", "loop:body>add", "loop:done>log", "log>end"))


def codes(issues: list[dict[str, Any]]) -> list[str]:
    return [i["code"] for i in issues]


def test_draft_is_saved_validated_and_published_as_an_immutable_version(tenant: Tenant, project: str,
                                                                        postgres: str) -> None:
    a = automation(tenant, project)
    # A new automation starts from the starter workflow, unsaved.
    initial = tenant.get(f"{a}/workflow")
    assert (initial["saved"], initial["basedOn"], initial["issues"]) == (False, "starter", [])
    tenant.post(f"{a}/versions", {"draftVersion": 0}, 409)

    # Malformed definitions are rejected outright; invalid ones are saved with their issues.
    malformed = tenant.put(f"{a}/workflow",
                           {"definition": {"schemaVersion": "1.0", "nodes": [], "surprise": True}}, 400)
    assert malformed["type"].endswith(":invalid-definition") and "surprise" in malformed["detail"]
    broken = Wf().node("start", "start").node("end", "end").as_map()
    saved = tenant.put(f"{a}/workflow", {"definition": broken})
    assert saved["saved"] and saved["version"] == 0 and saved["updatedByEmail"] == tenant.admin
    assert "unconnected-output" in codes(saved["issues"])
    refused = tenant.post(f"{a}/versions", {"draftVersion": 0}, 422)
    assert refused["type"].endswith(":workflow-invalid")
    assert set(refused["issues"][0]) == {"severity", "code", "message", "nodeId", "field"}
    assert "unconnected-output" in codes(refused["issues"])

    # Creating the draft twice, or saving over a stale version, is a conflict.
    tenant.put(f"{a}/workflow", {"definition": broken}, 409)
    tenant.put(f"{a}/workflow", {"definition": broken, "version": 7}, 409)

    # Stateless validation reports type errors with node and field.
    type_error = (Wf().var("n", "INTEGER", "0").node("start", "start")
                  .node("set", "assign", assignments=assign(n="'text'")).node("end", "end")
                  .link("start>set", "set>end").as_map())
    issue = tenant.post(f"{a}/workflow/validate", {"definition": type_error}, 200)[0]
    assert (issue["code"], issue["nodeId"], issue["field"]) == ("type-mismatch", "set", "assignments")

    # Parameters must refer to configuration that exists (a warning until it does).
    saved = tenant.put(f"{a}/workflow", {"definition": invoice_totals().as_map(), "version": 0})
    assert codes(saved["issues"]) == ["unknown-config-key"]
    tenant.put("/configuration", {"key": "invoice.limit", "value": 100})
    reloaded = tenant.get(f"{a}/workflow")
    assert reloaded["issues"] == []
    assert reloaded["definition"] == saved["definition"]
    assert reloaded["definitionHash"] == saved["definitionHash"]

    # The stored definition hashes to the recorded hash after the round trip through jsonb.
    v1 = tenant.post(f"{a}/versions", {"changeNotes": "First release", "draftVersion": 1})
    assert (v1["versionNumber"], v1["status"], v1["schemaVersion"]) == (1, "PUBLISHED", "1.0")
    assert v1["definitionHash"] == saved["definitionHash"]
    detail = tenant.get(f"{a}/versions/{v1['id']}")
    assert content_hash(read_definition(detail["definition"])) == v1["definitionHash"]
    assert "identical to version 1" in tenant.post(f"{a}/versions", {"draftVersion": 1}, 409)["detail"]

    # Change the draft (log -> warn -> end), compare it with v1, publish v2.
    changed = invoice_totals().node("warn", "log", level="WARN", message="'Large total'")
    changed.connections = [c for c in changed.connections if c["source"] != "log"]
    changed.link("log>warn", "warn>end")
    saved = tenant.put(f"{a}/workflow", {"definition": changed.as_map(), "version": 1})
    assert saved["latestVersion"] == 1 and saved["latestVersionHash"] != saved["definitionHash"]
    comparison = tenant.get(f"{a}/workflow/compare?from={v1['id']}&to=draft")
    assert (comparison["from"], comparison["fromLabel"], comparison["toLabel"]) == (v1["id"], "v1", "draft")
    assert [c["key"] for c in comparison["result"]["changes"]] == [
        "warn", "log:next → end", "log:next → warn", "warn:next → end"]
    v2 = tenant.post(f"{a}/versions", {"changeNotes": "Warn", "draftVersion": 2})
    assert v2["versionNumber"] == 2

    # Export downloads canonical JSON that reads back to the same hash.
    export = tenant.api.client.get(tenant.path(f"{a}/workflow/export?source={v2['id']}"), headers=bearer(tenant.admin))
    assert export.status_code == 200
    assert export.headers["Content-Disposition"] == 'attachment; filename="invoice-totals-v2.workflow.json"'
    assert content_hash(read_definition(export.text)) == v2["definitionHash"]

    # The database itself refuses to change or delete a published definition.
    with psycopg.connect(postgres, autocommit=True) as owner:
        with pytest.raises(psycopg.Error, match="immutable"):
            owner.execute("update automation_version set definition = '{}'::jsonb where id = %s", [v1["id"]])
        owner.execute("set role studio_app")
        with pytest.raises(psycopg.Error, match="permission denied"):
            owner.execute("delete from automation_version where id = %s", [v1["id"]])

    events = tenant.get(f"/audit-events?resourceType=automation&resourceId={a.split('/')[-1]}")["items"]
    assert {"WORKFLOW_DRAFT_SAVED", "AUTOMATION_VERSION_PUBLISHED"} <= {e["action"] for e in events}


def test_debug_runs_use_configuration_breakpoints_and_sub_workflows(tenant: Tenant, project: str) -> None:
    a = automation(tenant, project)
    production = tenant.post("/environments", {"name": "Production", "type": "PRODUCTION"})["id"]
    tenant.put("/configuration", {"key": "invoice.limit", "value": 100})
    tenant.put("/configuration", {"key": "invoice.limit", "environmentId": production, "value": 1000})
    inputs = {"invoices": [{"amount": 150}, {"amount": 50.5}]}

    def debug(definition: Wf, expected: int = 200, **request: Any) -> Any:
        return tenant.post(f"{a}/workflow/debug-runs", {"definition": definition.as_map(), **request}, expected)

    trace = debug(invoice_totals(), inputs=inputs)["trace"]  # default configuration: 200.5 > 100
    assert trace["status"] == "COMPLETED"
    assert trace["outputs"] == {"total": 200.5, "flagged": True}
    assert trace["logs"][0]["message"] == "Total: 200.5"
    assert {"nodeId", "nodeType", "durationMicros", "variables", "key"} <= set(trace["steps"][0])

    # The production override applies when running against production.
    assert not debug(invoice_totals(), inputs=inputs, environmentId=production)["trace"]["outputs"]["flagged"]

    # Breakpoints pause with the variables at that point; continuing replays past earlier hits.
    trace = debug(invoice_totals(), inputs=inputs, breakpoints=["add"], skipBreakpointHits=1)["trace"]
    assert trace["status"] == "PAUSED" and trace["pausedAt"] == {"nodeId": "add", "breakpointHit": 2}
    assert trace["steps"][-1]["variables"]["sum"] == 150.0

    # Invalid definitions and bad inputs are reported, not run.
    assert debug(Wf().node("start", "start"), 422)["issues"]
    assert debug(invoice_totals(), inputs={})["trace"]["error"]["code"] == "InvalidInput"

    # A published sub-workflow can be invoked from another automation's draft.
    child = automation(tenant, project, "Approval check")
    callee = (Wf().arg("amount", "NUMBER").out("approved", "BOOLEAN").node("start", "start")
              .node("end", "end", outputs={"approved": "amount < 500.0"}).link("start>end"))
    tenant.put(f"{child}/workflow", {"definition": callee.as_map()})
    tenant.post(f"{child}/versions", {"draftVersion": 0})
    child_id = child.split("/")[-1]
    caller = (Wf().arg("amount", "NUMBER").out("ok", "BOOLEAN").var("approved", "BOOLEAN").node("start", "start")
              .node("call", "invokeWorkflow", automationId=child_id, version=1, inputs={"amount": "amount"},
                    outputs={"approved": "approved"})
              .node("end", "end", outputs={"ok": "approved"}).link("start>call", "call>end"))
    trace = debug(caller, inputs={"amount": 120})["trace"]
    assert trace["status"] == "COMPLETED" and trace["outputs"] == {"ok": True}
    assert "Approval check v1" in {s["workflow"] for s in trace["steps"]}

    # Referencing a version that is not published is a validation error.
    missing = (Wf().node("start", "start").node("call", "invokeWorkflow", automationId=child_id, version=9)
               .node("end", "end").link("start>call", "call>end"))
    issues = tenant.post(f"{a}/workflow/validate", {"definition": missing.as_map()}, 200)
    assert "unknown-subworkflow" in codes(issues)

    # Numbers JSON cannot express are shown as text instead of failing the request.
    endless = (Wf().out("x", "NUMBER").node("start", "start").node("end", "end", outputs={"x": "1.0 / 0.0"})
               .link("start>end"))
    assert debug(endless)["trace"]["outputs"] == {"x": "Infinity"}

    events = tenant.get(f"/audit-events?resourceType=automation&resourceId={a.split('/')[-1]}")["items"]
    assert "WORKFLOW_DEBUG_RUN" in {e["action"] for e in events}


def test_permissions_and_tenant_boundaries_apply_to_the_studio(api: Api, tenant: Tenant, project: str) -> None:
    a = automation(tenant, project)
    viewer, viewer_id = tenant.member("viewer")
    tenant.assign(VIEWER, userId=viewer_id)
    starter = tenant.get(f"{a}/workflow", user=viewer)["definition"]
    tenant.get("/studio/catalog", user=viewer)
    tenant.put(f"{a}/workflow", {"definition": starter}, 403, viewer)
    tenant.post(f"{a}/workflow/debug-runs", {"definition": starter}, 403, viewer)
    tenant.post(f"{a}/versions", {"draftVersion": 0}, 403, viewer)
    # Another tenant's administrator cannot reach this automation's workflow, through either tenant.
    other = Tenant(api)
    other.get(f"{a}/workflow", 404)
    tenant.get(f"{a}/workflow", 404, other.admin)


def test_catalog_describes_activities_and_their_runtime_availability(tenant: Tenant) -> None:
    catalog = tenant.get("/studio/catalog")
    assert catalog["schemaVersion"] == "1.0" and "NUMBER" in catalog["dataTypes"]
    runtimes = {a["type"]: a["runtime"] for a in catalog["activities"]}
    assert set(runtimes) == {
        "start", "end", "assign", "if", "switch", "forEach", "while", "parallel", "tryCatch", "throw", "delay", "log",
        "invokeWorkflow", "httpRequest", "humanApproval", "browserActions", "desktopActions",
        "connectorOperation", "processDocument", "aiAgent", "exitLoop", "nextItem", "openPoint"}
    assert set(runtimes.values()) == {"EXECUTABLE"}
    assert json.dumps(catalog["limits"], sort_keys=True) == json.dumps({
        "debugMaxMillis": 10000, "debugMaxSteps": 2000, "maxBytes": 1000000, "maxNodes": 500,
        "maxParallelBranches": 10, "maxSwitchCases": 50})
