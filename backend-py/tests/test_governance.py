"""Governance end to end (ADR-0017): releases, rules for environments, access reviews, audit search and export."""

import csv
import hashlib
import io
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.conftest import (
    AUDITOR,
    AUTOMATION_DEVELOPER,
    TENANT_ADMINISTRATOR,
    VIEWER,
    Api,
    Studio,
    bearer,
)
from tests.wf import Wf


def says(text: str) -> dict[str, Any]:
    return (Wf().arg("item", "OBJECT", required=False).out("said", "STRING").node("start", "start")
            .node("end", "end", outputs={"said": f"'{text}'"}).link("start>end").as_map())


class Governed:
    """A tenant whose production needs releases, with a developer and two people who may approve."""

    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self.production = studio.post("/environments", {"name": "Production", "type": "PRODUCTION"})
        self.env = self.production["id"]
        self.developer = studio.with_role(AUTOMATION_DEVELOPER)
        self.approver, self.approver_id = studio.member("approver")
        role = studio.post("/roles", {"name": "Release approver", "permissions": [
            "automation:read", "release:approve", "environment:read"]})["id"]
        studio.assign(role, userId=self.approver_id)

    def automation(self, *versions: str) -> str:
        """Published by the developer."""
        s = self.studio
        a: str = s.post(f"/projects/{s.project}/automations", {"name": versions[0], "criticality": "HIGH"},
                        user=self.developer)["id"]
        draft = None
        for text in versions:
            draft = s.put(f"/automations/{a}/workflow", {"definition": says(text), "version": draft},
                          user=self.developer)["version"]
            s.post(f"/automations/{a}/versions", {"draftVersion": draft}, user=self.developer)
        return a

    def request(self, automation: str, version: int, expected: int = 201, user: str | None = None, **more: Any) -> Any:
        return self.studio.post("/releases", {"automationId": automation, "versionNumber": version,
                                              "environmentId": self.env, **more}, expected, user or self.developer)

    def decide(self, release: str, approved: bool = True, expected: int = 200, user: str | None = None,
               comment: str = "") -> Any:
        return self.studio.post(f"/releases/{release}/decision", {"approved": approved, "comment": comment}, expected,
                                user or self.approver)

    def release(self, automation: str, version: int, **more: Any) -> Any:
        return self.decide(self.request(automation, version, **more)["id"])

    def start(self, automation: str, version: int) -> Any:
        s = self.studio
        e = s.post("/executions", {"automationId": automation, "versionNumber": version, "environmentId": self.env})
        s.run()
        return s.execution(e["id"])


@pytest.fixture
def governed(studio: Studio) -> Governed:
    return Governed(studio)


def test_only_an_approved_version_runs_in_production(governed: Governed) -> None:
    g, s = governed, governed.studio
    assert g.production["releaseRequired"] and g.production["approvalsRequired"] == 1
    a = g.automation("one", "two")
    refused = g.start(a, 1)
    assert refused["status"] == "FAILED"
    assert refused["error"]["message"] == ("Version 1 of 'one' is not released for 'Production'. "
                                           "Ask for its release first.")

    asked = g.request(a, 1, notes="First version")
    assert (asked["status"], asked["approvalsRequired"], asked["allowedActions"]) == ("REQUESTED", 1, ["CANCEL"])
    assert g.request(a, 2, 409)["detail"].startswith("There is already an open request")
    assert g.start(a, 1)["status"] == "FAILED"
    # Neither the person who asked nor a member without the permission may approve.
    g.decide(asked["id"], expected=403, user=g.developer)
    g.decide(asked["id"], expected=404, user=s.member("stranger")[0])
    detail = s.get(f"/releases/{asked['id']}")
    assert sorted(detail["approvers"]) == sorted([g.approver, s.admin])
    assert detail["release"]["allowedActions"] == ["APPROVE", "REJECT", "CANCEL"]
    assert s.notifications("RELEASE") == ["INFO", "INFO"]

    done = g.decide(asked["id"], comment="Tested")
    assert (done["status"], done["decisions"][0]["user"], done["decisions"][0]["comment"]) == (
        "ACTIVE", g.approver, "Tested")
    assert g.start(a, 1)["outputs"] == {"said": "one"}
    blocked = g.start(a, 2)
    assert "Released: version 1." in blocked["error"]["message"]
    assert {"RELEASE_REQUESTED", "RELEASE_APPROVED", "RELEASE_ACTIVATED"} <= set(s.audited())
    # A released version cannot be retired by accident.
    version = next(v for v in s.get(f"/automations/{a}/versions") if v["versionNumber"] == 1)
    s.post(f"/automations/{a}/versions/{version['id']}/retire", None, 409)


def test_whoever_published_a_version_cannot_approve_it(governed: Governed) -> None:
    g, s = governed, governed.studio
    a = s.published("by the admin", says("x"))
    asked = g.request(a, 1)
    refused = g.decide(asked["id"], expected=403, user=s.admin)
    assert "You published this version" in refused["detail"]
    assert s.get(f"/releases/{asked['id']}")["approvers"] == [g.approver]
    assert g.decide(asked["id"])["status"] == "ACTIVE"


def test_two_approvals_rejection_and_cancellation(governed: Governed) -> None:
    g, s = governed, governed.studio
    rules = {"releaseRequired": True, "approvalsRequired": 2, "version": g.production["version"]}
    s.put(f"/environments/{g.env}/rules", rules)
    s.put(f"/environments/{g.env}/rules", rules, 409)  # stale
    a = g.automation("one")
    asked = g.request(a, 1)
    assert g.decide(asked["id"])["status"] == "REQUESTED"
    assert g.decide(asked["id"], expected=409)["detail"] == "You have already decided on this release."
    assert g.start(a, 1)["status"] == "FAILED"
    assert g.decide(asked["id"], user=s.admin)["status"] == "ACTIVE"
    assert g.start(a, 1)["status"] == "SUCCEEDED"

    b = g.automation("other")
    asked = g.request(b, 1)
    assert "Say why" in g.decide(asked["id"], False, 400)["detail"]
    rejected = g.decide(asked["id"], False, comment="No test evidence")
    assert (rejected["status"], rejected["endReason"]) == ("REJECTED", "No test evidence")
    g.decide(asked["id"], expected=409, user=s.admin)
    asked = g.request(b, 1)
    assert s.post(f"/releases/{asked['id']}/cancel", None, 200, g.developer)["status"] == "CANCELLED"
    assert s.get(f"/releases?automationId={b}")["totalItems"] == 2
    assert s.get(f"/releases?automationId={b}&status=ACTIVE")["totalItems"] == 0


def test_a_release_moves_triggers_and_queues_and_a_rollback_moves_them_back(governed: Governed) -> None:
    g, s = governed, governed.studio
    a = g.automation("one", "two")
    g.release(a, 1)
    trigger = s.post("/triggers", {"name": "Nightly", "automationId": a, "versionNumber": 1, "environmentId": g.env,
                                   "kind": "SCHEDULE", "scheduleType": "CRON", "cron": "0 3 * * *"})
    queue = s.post("/queues", {"name": "Work", "automationId": a, "versionNumber": 1, "environmentId": g.env,
                               "itemArgument": "item", "maxConcurrency": 1, "maxAttempts": 1, "retryInitialSeconds": 0,
                               "retryBackoff": 1})
    elsewhere = s.post("/triggers", {"name": "Test", "automationId": a, "versionNumber": 1, "kind": "SCHEDULE",
                                     "scheduleType": "CRON", "cron": "0 4 * * *"})
    second = g.release(a, 2)
    assert (second["replacesVersion"], sorted((m["kind"], m["name"], m["fromVersion"]) for m in second["moved"])) == (
        1, [("queue", "Work", 1), ("trigger", "Nightly", 1)])

    def versions() -> list[int]:
        return [s.get(f"/triggers/{trigger['id']}")["versionNumber"], s.get(f"/queues/{queue['id']}")["versionNumber"],
                s.get(f"/triggers/{elsewhere['id']}")["versionNumber"]]

    assert versions() == [2, 2, 1]
    assert g.start(a, 1)["status"] == "FAILED"
    s.post(f"/releases/{second['id']}/withdrawal", {"reason": "Wrong totals", "rollBack": True}, 403, g.developer)
    back = s.post(f"/releases/{second['id']}/withdrawal", {"reason": "Wrong totals", "rollBack": True}, 200, g.approver)
    assert (back["status"], back["endReason"]) == ("WITHDRAWN", "Wrong totals")
    assert versions() == [1, 1, 1]
    assert g.start(a, 1)["outputs"] == {"said": "one"}
    [first] = s.get(f"/releases?automationId={a}&status=ACTIVE")["items"]
    assert first["versionNumber"] == 1 and first["allowedActions"] == ["WITHDRAW"]
    s.post(f"/releases/{first['id']}/withdrawal", {"reason": "x", "rollBack": True}, 409)
    # Without triggers and queues: they keep their version.
    assert g.release(a, 2, moveTriggers=False)["moved"] == []
    assert versions() == [1, 1, 1]
    assert "Released: version 2." in s.get(f"/triggers/{trigger['id']}")["problem"]


def test_queues_wait_while_their_environment_is_closed(governed: Governed) -> None:
    g, s = governed, governed.studio
    a = g.automation("one")
    queue = s.post("/queues", {"name": "Work", "automationId": a, "versionNumber": 1, "environmentId": g.env,
                               "itemArgument": "item", "maxConcurrency": 1, "maxAttempts": 1, "retryInitialSeconds": 0,
                               "retryBackoff": 1})
    item = s.post(f"/queues/{queue['id']}/items", {"payload": {"n": 1}})["id"]
    s.run()
    assert s.item(item)["status"] == "NEW"
    assert "is not released" in s.get(f"/queues/{queue['id']}")["blocked"]
    g.release(a, 1)
    s.run()
    assert s.item(item)["status"] == "SUCCEEDED"
    assert s.get(f"/queues/{queue['id']}")["blocked"] is None

    stopped = s.post(f"/environments/{g.env}/stop", {"reason": "Bank migration"}, 200)
    assert stopped["stopped"] and stopped["stoppedReason"] == "Bank migration"
    item = s.post(f"/queues/{queue['id']}/items", {"payload": {"n": 2}})["id"]
    s.run()
    assert s.item(item)["status"] == "NEW"
    assert "New executions are stopped in 'Production': Bank migration" in g.start(a, 1)["error"]["message"]
    s.post(f"/environments/{g.env}/stop", {"reason": "x"}, 403, g.developer)
    s.post(f"/environments/{g.env}/resume", None, 200)
    s.run()
    assert s.item(item)["status"] == "SUCCEEDED"


def test_a_schedule_does_not_start_anything_in_a_stopped_environment(governed: Governed) -> None:
    g, s = governed, governed.studio
    a = g.automation("one")
    g.release(a, 1)
    at = s.clock() + timedelta(minutes=5)
    trigger = s.post("/triggers", {"name": "Once", "automationId": a, "versionNumber": 1, "environmentId": g.env,
                                   "kind": "SCHEDULE", "scheduleType": "ONCE", "runAt": at.isoformat()})
    s.post(f"/environments/{g.env}/stop", {"reason": "Incident"}, 200)
    s.run(301)
    event = s.get(f"/triggers/{trigger['id']}/events")[0]
    assert (event["event"], event["executionId"]) == ("FAILED", None) and "Incident" in event["detail"]
    assert s.get(f"/executions?automationId={a}")["totalItems"] == 0


def test_new_rules_keep_what_runs_and_no_execution_escapes_them(studio: Studio) -> None:
    s = studio
    env = s.post("/environments", {"name": "Live", "type": "PRODUCTION", "releaseRequired": False})
    a, b = s.published("used", says("used")), s.published("unused", says("unused"))
    s.post("/triggers", {"name": "Nightly", "automationId": a, "versionNumber": 1, "environmentId": env["id"],
                         "kind": "SCHEDULE", "scheduleType": "CRON", "cron": "0 3 * * *"})
    s.put(f"/environments/{env['id']}/rules", {"releaseRequired": True, "adopt": True, "version": env["version"]})
    [adopted] = s.get("/releases")["items"]
    assert (adopted["automationName"], adopted["status"], adopted["approvalsRequired"]) == ("used", "ACTIVE", 0)
    assert "Nobody approved it" in adopted["notes"]

    def start(automation: str, **more: Any) -> str:
        e = s.post("/executions", {"automationId": automation, **more})
        s.run()
        return str(s.execution(e["id"])["status"])

    assert start(a, environmentId=env["id"]) == "SUCCEEDED"
    assert start(b, environmentId=env["id"]) == "FAILED"
    assert start(b) == "SUCCEEDED"  # without an environment
    assert s.get("/execution-policy") == {"environmentRequired": False, "version": 0}
    policy = s.put("/execution-policy", {"environmentRequired": True, "version": 0})
    assert policy == {"environmentRequired": True, "version": 1}
    s.put("/execution-policy", {"environmentRequired": False, "version": 0}, 409)
    assert start(b) == "FAILED"
    s.put("/execution-policy", {"environmentRequired": False, "version": 1})
    assert start(b) == "SUCCEEDED"


def test_an_environment_can_be_limited_to_roles(studio: Studio) -> None:
    s = studio
    env = s.post("/environments", {"name": "Test", "type": "TEST"})
    assert env["releaseRequired"] is False
    a = s.published("one", says("one"))
    developer = s.with_role(AUTOMATION_DEVELOPER)
    s.put(f"/environments/{env['id']}/rules", {"releaseRequired": False, "runnerRoleIds": [TENANT_ADMINISTRATOR],
                                               "version": env["version"]})
    s.put(f"/environments/{env['id']}/rules", {"releaseRequired": False, "version": env["version"] + 1,
                                               "runnerRoleIds": ["00000000-0000-7000-8000-0000000000ff"]}, 400)
    body = {"automationId": a, "environmentId": env["id"]}
    assert "certain roles" in s.post("/executions", body, user=developer)["error"]["message"]
    assert s.post("/executions", body)["status"] == "QUEUED"
    # A release where none is required takes effect at once.
    released = s.post("/releases", {"automationId": a, "versionNumber": 1, "environmentId": env["id"]})
    assert released["status"] == "ACTIVE"


def test_a_release_covers_the_workflows_it_calls(governed: Governed) -> None:
    g, s = governed, governed.studio
    child = g.automation("child")
    parent = s.post(f"/projects/{s.project}/automations", {"name": "parent", "criticality": "LOW"},
                    user=g.developer)["id"]
    workflow = (Wf().out("said", "STRING").var("answer", "STRING", "''").node("start", "start")
                .node("call", "invokeWorkflow", automationId=child, version=1, inputs={}, outputs={"answer": "said"})
                .node("end", "end", outputs={"said": "answer"}).link("start>call", "call>end").as_map())
    saved = s.put(f"/automations/{parent}/workflow", {"definition": workflow}, user=g.developer)
    s.post(f"/automations/{parent}/versions", {"draftVersion": saved["version"]}, user=g.developer)
    asked = g.request(parent, 1)
    assert [(i["name"], i["versionNumber"]) for i in s.get(f"/releases/{asked['id']}")["includes"]] == [("child", 1)]
    g.decide(asked["id"])
    assert g.start(parent, 1)["outputs"] == {"said": "child"}
    assert g.start(child, 1)["status"] == "FAILED"


def test_releases_are_isolated_between_tenants(governed: Governed, api: Api) -> None:
    a = governed.automation("one")
    release = governed.request(a, 1)["id"]
    other = Studio(api, governed.studio.platform, governed.studio.clock, governed.studio.owner_url)
    other.get(f"/releases/{release}", 404)
    other.post(f"/releases/{release}/decision", {"approved": True}, 404)
    other.post("/releases", {"automationId": a, "versionNumber": 1, "environmentId": governed.env}, 404)
    assert other.get("/releases")["totalItems"] == 0


# Access reviews


def test_an_access_review_removes_what_nobody_needs(studio: Studio) -> None:
    s = studio
    viewer, viewer_id = s.member("viewer")
    s.assign(VIEWER, userId=viewer_id)
    group = s.post("/groups", {"name": "Finance team"})["id"]
    s.assign(AUTOMATION_DEVELOPER, groupId=group, workspaceId=s.workspace)
    reviewer, reviewer_id = s.member("reviewer")
    s.assign(TENANT_ADMINISTRATOR, userId=reviewer_id)
    auditor = s.with_role(AUDITOR)
    due = (datetime.now(UTC) + timedelta(days=14)).isoformat()
    s.post("/access-reviews", {"name": "Q4", "dueAt": "2020-01-01T00:00:00Z"}, 400)
    s.post("/access-reviews", {"name": "Q4", "dueAt": due}, 403, auditor)
    review = s.post("/access-reviews", {"name": "Q4", "dueAt": due})
    s.post("/access-reviews", {"name": "Q4 again", "dueAt": due}, 409)
    r = review["review"]["id"]
    items = {(i["subject"], i["roleName"]): i for i in review["items"]}
    assert len(items) == review["review"]["undecided"] == 5
    assert items[(viewer, "Viewer")]["hints"] == ["Has never signed in."]
    assert items[("Finance team", "Automation Developer")]["hints"][0] == "The group has no members."
    assert items[("Finance team", "Automation Developer")]["workspaceName"] == "Finance"
    assert "Full control." in items[(s.admin, "Tenant Administrator")]["hints"]

    def decide(decision: str, *chosen: tuple[str, str], user: str | None = None, expected: int = 200) -> Any:
        return s.post(f"/access-reviews/{r}/decisions", {"itemIds": [items[c]["id"] for c in chosen],
                                                         "decision": decision, "comment": "asked"}, expected, user)

    mine = (s.admin, "Tenant Administrator")
    assert items[mine]["own"] and "your own access" in decide("KEEP", mine, expected=403)["detail"]
    decide("REVOKE", (viewer, "Viewer"), ("Finance team", "Automation Developer"))
    decide("KEEP", (reviewer, "Tenant Administrator"), (auditor, "Auditor"))
    assert "1 assignment(s) still need a decision" in s.post(f"/access-reviews/{r}/completion", None, 409)["detail"]
    decide("KEEP", mine, user=reviewer)
    assert s.get(f"/access-reviews/{r}", user=auditor)["review"]["toRemove"] == 2
    done = s.post(f"/access-reviews/{r}/completion", None, 200)
    assert done["review"]["status"] == "COMPLETED"
    assert {i["result"] for i in done["items"] if i["decision"] == "REVOKE"} == {"Removed"}
    left = {a["userEmail"] or a["groupName"] for a in s.get("/role-assignments")}
    assert left == {s.admin, reviewer, auditor}
    s.get("/workspaces", user=viewer)  # still a member, but sees nothing
    assert s.get("/workspaces", user=viewer) == []
    decide("KEEP", (viewer, "Viewer"), expected=409)
    assert s.audited().count("ROLE_UNASSIGNED") == 2 and "ACCESS_REVIEW_COMPLETED" in s.audited()


def test_a_review_cannot_remove_the_last_administrator(studio: Studio) -> None:
    s = studio
    reviewer, reviewer_id = s.member("reviewer")
    role = s.post("/roles", {"name": "Reviewer", "permissions": ["governance:read", "governance:manage"]})["id"]
    s.assign(role, userId=reviewer_id)
    due = (datetime.now(UTC) + timedelta(days=14)).isoformat()
    review = s.post("/access-reviews", {"name": "All", "dueAt": due}, user=reviewer)
    r, own = review["review"]["id"], next(i["id"] for i in review["items"] if i["own"])
    other = next(i["id"] for i in review["items"] if not i["own"])
    s.post(f"/access-reviews/{r}/decisions", {"itemIds": [other], "decision": "REVOKE"}, 200, reviewer)
    s.post(f"/access-reviews/{r}/decisions", {"itemIds": [own], "decision": "KEEP"}, 200)
    s.post(f"/access-reviews/{r}/completion", None, 409, reviewer)
    assert s.get("/members")["totalItems"] == 2 and len(s.get("/role-assignments")) == 2
    assert s.post(f"/access-reviews/{r}/cancel", None, 200, reviewer)["review"]["status"] == "CANCELLED"


# Audit


def test_the_audit_history_can_be_searched_and_exported(governed: Governed) -> None:
    g, s = governed, governed.studio
    a = g.automation("=1+1")
    g.decide(g.request(a, 1)["id"])
    viewer = s.with_role(VIEWER)
    s.post("/workspaces", {"name": "x"}, 403, viewer)
    assert {e["action"] for e in s.get(f"/audit-events?q={g.approver}&size=200")["items"]} >= {"RELEASE_APPROVED"}
    assert s.get("/audit-events?q=100%25")["totalItems"] == 0  # a percent sign is no placeholder
    actions = {e["action"] for e in s.get("/audit-events?security=true&size=200")["items"]}
    assert {"ACCESS_DENIED", "ROLE_ASSIGNED", "RELEASE_APPROVED", "ROLE_CREATED"} <= actions
    assert not {"AUTOMATION_CREATED", "WORKFLOW_DRAFT_SAVED"} & actions

    def export(kind: str) -> str:
        response = s.api.client.get(s.path(f"/audit-events/export?format={kind}"), headers=bearer(s.admin))
        assert response.status_code == 200 and f'filename="audit.{kind}"' in response.headers["content-disposition"]
        return response.text

    rows = list(csv.DictReader(io.StringIO(export("csv"))))
    assert [int(r["chain_seq"]) for r in rows] == list(range(1, len(rows) + 1))
    assert rows[-1]["action"] == "AUDIT_EXPORTED"
    # The chain can be checked with nothing but the file.
    previous = "0" * 64
    for line in export("jsonl").splitlines():
        e = json.loads(line)
        fields = [e[c] or "" for c in ("id", "chain_key", "chain_seq", "occurred_at", "actor_user_id", "actor_label",
                                       "action", "resource_type", "resource_id", "outcome", "details", "client_ip",
                                       "prev_hash")]
        text = "".join(f"{len(str(f).encode('utf-16-le')) // 2}:{f}|" for f in fields)
        assert e["prev_hash"] == previous and e["hash"] == hashlib.sha256(text.encode()).hexdigest()
        previous = e["hash"]
    response = s.api.client.get(s.path("/audit-events/export"), headers=bearer(viewer))
    assert response.status_code == 403
