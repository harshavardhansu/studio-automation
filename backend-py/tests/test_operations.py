"""Monitoring and retention end to end (ADR-0017, ADR-0018)."""

import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from studio.operations.internal.levels import last_deadlines
from studio.shared.context import TenantContext
from studio.shared.migrations import load
from studio.shared.settings import MIGRATIONS
from tests.conftest import (
    AUDITOR,
    PLATFORM_ADMIN,
    TENANT_ADMINISTRATOR,
    VIEWER,
    Api,
    Studio,
    bearer,
)
from tests.test_orchestration import delay_then_approval, doubler, sleeper
from tests.test_workforce import PNG, Worker, new_worker, register_vendor, start
from tests.wf import Wf


def failing() -> dict[str, Any]:
    return (Wf().arg("fail", "BOOLEAN").node("start", "start").node("bad", "if", condition="fail")
            .node("stop", "throw", code="Broken", message="'secret text'").node("end", "end")
            .link("start>bad", "bad:true>stop", "bad:false>end").as_map())


def rule(studio: Studio, kind: str, expected: int = 201, user: str | None = None, **more: Any) -> Any:
    return studio.post("/alert-rules", {"name": kind, "kind": kind, "severity": "WARNING",
                                        "recipientRoleIds": [TENANT_ADMINISTRATOR], **more}, expected, user)


def alerts(studio: Studio, status: str = "CURRENT", **query: str) -> list[dict[str, Any]]:
    more = "".join(f"&{k}={v}" for k, v in query.items())
    found: list[dict[str, Any]] = studio.get(f"/alerts?status={status}{more}")["items"]
    return found


def look(studio: Studio, seconds: float = 61) -> None:
    """Twice, because the engine checks the rules beside its other work."""
    studio.run(seconds)
    studio.run(61)


def finish(robot: Worker) -> None:
    task = robot.begin()
    assert robot.evidence(task, PNG) == 200
    robot.result(task, outputs={"extracted": {"reference": "VEN-1"}})


def test_an_alert_opens_once_tells_people_and_closes_by_itself(studio: Studio) -> None:
    a = studio.published("Payments", failing())
    created = rule(studio, "FAILED_EXECUTIONS", threshold=2, minutes=30)
    assert (created["kindLabel"], created["minutes"], created["threshold"]) == ("Failed executions", 30, 2)
    rule(studio, "FAILED_EXECUTIONS", 409)
    studio.start(a, fail=True)
    look(studio)
    assert alerts(studio) == []
    studio.start(a, fail=True)
    look(studio)
    look(studio)
    [alert] = alerts(studio)
    assert (alert["status"], alert["subjectName"], alert["message"]) == (
        "OPEN", "Payments", "2 failed executions in 30 minutes")
    assert alert["allowedActions"] == ["ACKNOWLEDGE"]
    assert studio.get("/alerts/summary") == {"open": 1, "critical": 0, "acknowledged": 0}
    assert studio.notifications("ALERT") == ["WARNING"]

    viewer = studio.with_role(VIEWER)
    assert studio.get("/alerts?status=OPEN", user=viewer)["items"][0]["allowedActions"] == []
    studio.post(f"/alerts/{alert['id']}/acknowledgement", {"comment": "x"}, 403, viewer)
    taken = studio.post(f"/alerts/{alert['id']}/acknowledgement", {"comment": "Bank is down"}, 200)
    assert (taken["status"], taken["acknowledgedBy"], taken["comment"]) == (
        "ACKNOWLEDGED", studio.admin, "Bank is down")
    assert "closes by itself" in studio.post(f"/alerts/{alert['id']}/closure", {"comment": "x"}, 409)["detail"]
    look(studio, 31 * 60)
    assert alerts(studio) == []
    [closed] = alerts(studio, "RESOLVED")
    assert (closed["resolvedBy"], closed["comment"]) == (None, "Bank is down")
    checked = studio.get("/alert-rules")[0]
    assert checked["lastCheckedAt"] and checked["lastError"] is None and checked["openAlerts"] == 0


def test_an_unclear_outcome_needs_a_person_to_close_it(studio: Studio) -> None:
    robot = new_worker(studio)
    automation = studio.published("Register vendor", register_vendor())
    rule(studio, "UNCLEAR_OUTCOME", severity="CRITICAL")
    e = start(studio, automation)
    task = robot.claim()
    robot.post(f"/tasks/{task['taskId']}/start")
    studio.run(61)  # the worker is lost while it works
    studio.run()
    assert studio.execution(e)["status"] == "UNKNOWN"
    look(studio)
    [alert] = alerts(studio, severity="CRITICAL")
    assert (alert["subjectId"], alert["allowedActions"]) == (e, ["ACKNOWLEDGE", "CLOSE"])
    assert "stopped reporting" in alert["message"]
    studio.post(f"/alerts/{alert['id']}/closure", {"comment": " "}, 400)
    done = studio.post(f"/alerts/{alert['id']}/closure", {"comment": "The vendor was registered"}, 200)
    assert (done["status"], done["resolvedBy"]) == ("RESOLVED", studio.admin)
    look(studio)
    assert alerts(studio) == []  # what a person closed stays closed
    assert "ALERT_CLOSED" in studio.audited()


def test_alerts_about_workers_queues_triggers_and_people(studio: Studio) -> None:
    s = studio
    robot = new_worker(s, machine={"cpuPercent": 5, "memoryPercent": 40, "diskFreeMb": 900})
    for kind in ("WORKER_QUARANTINED", "WORKER_DISK", "TASKS_WAITING", "DEAD_LETTERS", "QUEUE_WAITING",
                 "TRIGGER_FAILED", "APPROVAL_WAITING", "LONG_RUNNING"):
        rule(s, kind)
    rule(s, "WORKER_OFFLINE", minutes=10)
    # The audit history has the real time, which the test clock is ahead of.
    rule(s, "ACCESS_DENIED", minutes=60 + int((s.clock() - datetime.now(UTC)).total_seconds() // 60))
    look(s, 0)
    assert [(x["ruleName"], x["message"]) for x in alerts(s)] == [("WORKER_DISK", "Only 900 MB are free on its disk")]
    robot.heartbeat(machine={"diskFreeMb": 90_000})

    vendor = s.published("Register vendor", register_vendor(pool="elsewhere"))
    start(s, vendor)
    a = s.published("Items", (Wf().arg("item", "OBJECT").node("start", "start")
                              .node("no", "throw", code="Broken", message="'no'").link("start>no").as_map()))
    queue = s.post("/queues", {"name": "Invoices", "automationId": a, "versionNumber": 1, "itemArgument": "item",
                               "maxConcurrency": 1, "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1})
    s.post(f"/queues/{queue['id']}/items", {"payload": {"n": 1}})
    paused = s.post("/queues", {"name": "Paused", "automationId": a, "versionNumber": 1, "itemArgument": "item",
                                "maxConcurrency": 1, "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1})
    s.patch(f"/queues/{paused['id']}", {
        "queue": {k: paused[k] for k in ("name", "automationId", "versionNumber", "itemArgument", "maxConcurrency",
                                         "maxAttempts", "retryInitialSeconds", "retryBackoff")},
        "status": "PAUSED", "version": paused["version"]})
    s.post(f"/queues/{paused['id']}/items", {"payload": {"n": 2}})
    viewer = s.with_role(VIEWER)
    for _ in range(20):
        s.post("/workspaces", {"name": "x"}, 403, viewer)
    approval = s.published("Approval", delay_then_approval())
    s.start(approval)
    look(s, 61)
    assert {(x["ruleName"], x["subjectName"]) for x in alerts(s)} == {("DEAD_LETTERS", "Invoices"),
                                                                      ("ACCESS_DENIED", viewer)}
    look(s, 16 * 60)
    assert {(x["ruleName"], x["subjectName"]) for x in alerts(s)} == {
        ("DEAD_LETTERS", "Invoices"), ("WORKER_OFFLINE", "Robot"), ("TASKS_WAITING", "browser (pool elsewhere)"),
        ("ACCESS_DENIED", viewer)}
    robot.heartbeat()
    s.post(f"/workers/{robot.id}/quarantine", {"reason": "Strange clicks"}, 200)
    look(s, 1441 * 60)
    found = {(x["ruleName"], x["subjectName"]): x["message"] for x in alerts(s)}
    assert found[("WORKER_QUARANTINED", "Robot")] == "Strange clicks"
    assert found[("QUEUE_WAITING", "Paused")].startswith("1 item waits too long, the oldest for 24 hours")
    assert ("APPROVAL_WAITING", "Approval") in found and ("LONG_RUNNING", "Register vendor") in found
    assert {r["kind"]: r["openAlerts"] for r in s.get("/alert-rules")}["WORKER_QUARANTINED"] == 1


def test_recommended_rules_an_action_and_rights(studio: Studio) -> None:
    s = studio
    reported = s.published("Report", (Wf().arg("alert", "OBJECT").out("text", "STRING").node("start", "start")
                                      .node("end", "end", outputs={"text": "alert.subject + ': ' + alert.message"})
                                      .link("start>end").as_map()))
    rules = s.post("/alert-rules/recommended", None, 200)
    assert len(rules) == 12 and s.post("/alert-rules/recommended", None, 200) == rules
    failures = next(r for r in rules if r["kind"] == "FAILED_EXECUTIONS")
    action = {"automationId": reported, "versionNumber": 1, "argument": "alert"}
    body = {k: failures[k] for k in ("name", "kind", "severity", "recipientRoleIds")} | {"threshold": 1}
    s.put(f"/alert-rules/{failures['id']}", {"rule": {**body, "action": {**action, "versionNumber": 7}},
                                             "version": failures["version"]}, 400)
    s.put(f"/alert-rules/{failures['id']}", {"rule": {**body, "action": action}, "version": failures["version"]})
    s.put(f"/alert-rules/{failures['id']}", {"rule": body, "version": failures["version"]}, 409)
    s.start(s.published("Payments", failing()), fail=True)
    look(s)
    s.run()
    [alert] = alerts(s)
    e = s.execution(json.loads(alert["actionResult"])["executionId"])
    assert (e["status"], e["triggerType"], e["outputs"]) == (
        "SUCCEEDED", "ALERT", {"text": "Payments: 1 failed execution in 1 hour"})

    workspace_only, user_id = s.member("operator")
    role = s.post("/roles", {"name": "Operator", "permissions": ["monitor:read", "monitor:manage"]})["id"]
    s.assign(role, userId=user_id, workspaceId=s.workspace)
    assert [r["kind"] for r in s.get("/alert-rules", user=workspace_only)] == []
    rule(s, "LONG_RUNNING", 403, workspace_only)
    assert rule(s, "LONG_RUNNING", user=workspace_only, workspaceId=s.workspace)["workspaceId"] == s.workspace
    assert "whole tenant" in rule(s, "WORKER_OFFLINE", 400, workspaceId=s.workspace, name="w")["detail"]
    rule(s, "NONSENSE", 400)
    assert len(s.get("/alerts", user=workspace_only)["items"]) == 1  # of its workspace
    s.delete(f"/alert-rules/{failures['id']}")
    assert alerts(s) == []


def test_service_levels(studio: Studio) -> None:
    s = studio
    a = s.published("Nightly", sleeper(600))
    level = {"automationId": a, "maxMinutes": 5, "targetPercent": 95}
    saved = s.post("/service-levels", level)
    s.post("/service-levels", level, 409)
    s.put(f"/service-levels/{saved['id']}", {"level": {**level, "dueTime": "06:00"}, "version": 0}, 400)
    for unknown in ("Mars/Base", "Europe"):  # the second is a folder of the time zone database
        s.put(f"/service-levels/{saved['id']}", {"level": {**level, "timeZone": unknown}, "version": 0}, 400)
    rule(s, "SERVICE_LEVEL")
    e = s.start(a)["id"]
    s.run()
    look(s, 301)
    [late] = alerts(s)
    assert (late["subjectId"], late["message"]) == (e, "Not finished after 6 minutes; promised: 5 minutes")
    look(s, 300)
    look(s)
    assert s.execution(e)["status"] == "SUCCEEDED" and alerts(s) == []  # late, but done
    [view] = s.get("/service-levels")
    assert (view["counted"], view["onTime"]) == (1, 0)
    for _ in range(4):
        s.start(a)
    s.run()
    look(s, 601)
    [missed] = alerts(s)
    assert "0 of 5 executions were on time in 30 days (0.0 %); promised: 95 %" == missed["message"]
    s.delete(f"/service-levels/{saved['id']}")
    look(s)
    assert alerts(s) == []


def test_a_missed_daily_deadline(studio: Studio) -> None:
    s = studio
    a = s.published("Balance", doubler())
    soon = (s.clock() + timedelta(hours=2)).astimezone(UTC).replace(second=0, microsecond=0)
    rule(s, "SERVICE_LEVEL")
    s.post("/service-levels", {"automationId": a, "maxMinutes": 60, "targetPercent": 50,
                               "dueTime": soon.strftime("%H:%M"), "dueWeekdays": [1, 2, 3, 4, 5, 6, 7]})
    look(s)
    assert alerts(s) == []  # the deadline before the promise does not count
    look(s, 2 * 3600)
    [alert] = alerts(s)
    assert alert["message"] == f"No success until {soon:%H:%M} on {soon:%Y-%m-%d} (UTC)"
    s.start(a, x=1)
    s.run()
    look(s)
    assert alerts(s) == []


def test_deadlines_follow_the_time_zone_and_the_chosen_days() -> None:
    from datetime import time
    from zoneinfo import ZoneInfo

    kolkata = ZoneInfo("Asia/Kolkata")
    now = datetime(2026, 12, 28, 0, 29, tzinfo=UTC)  # Monday 05:59 in India
    assert last_deadlines(time(6), [1, 2, 3, 4, 5], kolkata, now) == (
        datetime(2026, 12, 25, 6, tzinfo=kolkata), datetime(2026, 12, 24, 6, tzinfo=kolkata))
    assert last_deadlines(time(6), [1], kolkata, now + timedelta(minutes=1))[0] == datetime(2026, 12, 28, 6,
                                                                                            tzinfo=kolkata)


def test_a_changed_audit_history_is_noticed(studio: Studio) -> None:
    s = studio
    rule(s, "AUDIT_HISTORY", severity="CRITICAL")
    look(s)
    assert alerts(s) == []
    # Someone with full rights on the database removes the newest entry, which leaves the chain itself intact.
    s.owner("alter table audit_event disable trigger audit_event_no_update_delete")
    try:
        s.owner("delete from audit_event where tenant_id = %s and chain_seq = (select max(chain_seq) from audit_event "
                "where tenant_id = %s)", s.id, s.id)
    finally:
        s.owner("alter table audit_event enable trigger audit_event_no_update_delete")
    assert s.get("/audit-events/verification")["valid"] is True
    look(s)
    [alert] = alerts(s)
    assert alert["severity"] == "CRITICAL" and "is missing or was replaced" in alert["message"]


# Retention


def age(studio: Studio, execution_id: str, days: int) -> None:
    studio.owner("update execution set created_at = created_at - make_interval(days => %s), "
                 "ended_at = ended_at - make_interval(days => %s) where id = %s", days, days, execution_id)


def test_retention_deletes_details_but_keeps_the_figures(studio: Studio) -> None:
    s = studio
    robot = new_worker(s)
    automation = s.published("Register vendor", register_vendor())

    def done() -> str:
        e = start(s, automation)
        finish(robot)
        s.run()
        assert s.execution(e)["status"] == "SUCCEEDED"
        return e

    old, held, fresh = done(), done(), done()
    for e in (old, held):
        age(s, e, 100)
    assert s.get("/retention")["rules"]["executionDays"] is None
    s.run(86_400)
    assert len(s.get(f"/executions/{old}/evidence")) == 1  # without a rule nothing is deleted

    auditor = s.with_role(AUDITOR)
    s.put("/retention", {"executionDays": 60, "version": 0}, 403, auditor)
    s.put("/retention", {"executionDays": 7, "version": 0}, 400)
    saved = s.put("/retention", {"executionDays": 60, "evidenceDays": 30, "version": 0})
    s.put("/retention", {"executionDays": 60, "version": 0}, 409)
    assert saved["rules"]["version"] == 1
    s.put(f"/executions/{held}/hold", {"reason": "Court case 17"}, 403, s.with_role(VIEWER))
    s.put(f"/executions/{held}/hold", {"reason": "Court case 17"}, 204)
    assert [h["reason"] for h in s.get("/retention", user=auditor)["holds"]] == ["Court case 17"]
    s.run(86_400)
    [run] = s.get("/retention")["runs"]
    assert run["deleted"] == {"evidence": 1, "executions": 1}

    e = s.execution(old)
    assert e["purgedAt"] and (e["status"], e["inputs"], e["outputs"]) == ("SUCCEEDED", {}, None)
    assert s.get(f"/executions/{old}/steps") == [] and s.get(f"/executions/{old}/evidence") == []
    assert s.get(f"/executions/{old}")["transitions"]
    for kept in (held, fresh):
        assert s.execution(kept)["purgedAt"] is None and len(s.get(f"/executions/{kept}/evidence")) == 1
    s.put(f"/executions/{old}/hold", {"reason": "late"}, 409)
    s.delete(f"/executions/{held}/hold")
    s.run(86_400)
    assert s.execution(held)["purgedAt"]
    assert {"RETENTION_RULES_CHANGED", "RETENTION_APPLIED", "EXECUTION_HOLD_PLACED",
            "EXECUTION_HOLD_ENDED"} <= set(s.audited())
    assert s.get("/audit-events/verification")["valid"] is True


def test_the_application_cannot_delete_what_the_database_protects(studio: Studio) -> None:
    db = studio.platform.db
    with TenantContext.run_as(None), pytest.raises(Exception, match="needs a tenant"):
        db.scalar("select retention_delete_evidence(400, 10)")
    from uuid import UUID
    with TenantContext.run_as(UUID(studio.id)):
        for call in ("retention_delete_evidence", "retention_clear_executions", "retention_delete_history"):
            with pytest.raises(Exception, match="last 30 days"):
                db.scalar(f"select {call}(29, 10)")
        for statement in ("delete from execution_evidence", "delete from execution_step", "delete from audit_event"):
            with pytest.raises(Exception, match="permission denied"):
                db.execute(statement)


# Evidence and status


def test_an_evidence_package_holds_everything_with_checksums(studio: Studio) -> None:
    s = studio
    robot = new_worker(s)
    e = start(s, s.published("Register vendor", register_vendor()))
    finish(robot)
    s.run()

    def package(user: str) -> zipfile.ZipFile:
        r = s.api.client.get(s.path(f"/executions/{e}/evidence-package"), headers=bearer(user))
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        return zipfile.ZipFile(io.BytesIO(r.content))

    found = package(s.admin)
    manifest = json.loads(found.read("manifest.json"))
    assert manifest["createdBy"] == s.admin and manifest["auditIncluded"]
    assert set(manifest["sha256"]) == set(found.namelist()) - {"manifest.json"} == {
        "execution.json", "steps.json", "log.txt", "worker-tasks.json", "audit.json", "evidence/001-final.png"}
    for name, digest in manifest["sha256"].items():
        assert hashlib.sha256(found.read(name)).hexdigest() == digest
    assert json.loads(found.read("execution.json"))["execution"]["id"] == e
    assert {a["action"] for a in json.loads(found.read("audit.json"))} == {"EXECUTION_CREATED", "EXECUTION_SUCCEEDED"}
    assert "audit.json" not in package(s.with_role(VIEWER)).namelist()
    s.get(f"/executions/{e}/evidence-package", 404, s.member("stranger")[0])
    assert "EVIDENCE_EXPORTED" in s.audited()


def test_only_platform_administrators_see_the_state_of_the_platform(studio: Studio, api: Api) -> None:
    status = api.get("/api/v1/platform/status", PLATFORM_ADMIN)
    newest = max(load(MIGRATIONS), key=lambda m: m.order).version
    assert status["schemaVersion"] == newest and status["database"].startswith("18")
    assert (status["secretStore"], status["tracing"]) == ("NOT_CONFIGURED", False)
    assert status["connections"]["mainMost"] == 10
    api.get("/api/v1/platform/status", studio.admin, 403)


def test_worker_time_is_counted_from_heartbeats(studio: Studio) -> None:
    robot = new_worker(studio, slots=2)
    studio.clock.advance(timedelta(seconds=20))
    robot.heartbeat(slots=2)
    start(studio, studio.published("Register vendor", register_vendor()))
    task = robot.claim()
    robot.post(f"/tasks/{task['taskId']}/start")
    studio.clock.advance(timedelta(seconds=30))
    robot.heartbeat(task["taskId"], slots=2)
    studio.clock.advance(timedelta(seconds=300))  # offline: does not count
    robot.heartbeat(slots=2)
    [slot] = studio.owner("select sum(slot_seconds) from worker_usage where worker_id = %s", robot.id)
    [busy] = studio.owner("select sum(busy_seconds) from worker_usage where worker_id = %s", robot.id)
    assert 100 <= slot <= 104 and 30 <= busy <= 31
