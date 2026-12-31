"""The orchestration engine end to end (ADR-0006). Ports OrchestrationIT.

The engine loop is off; each test drives the engine with ``run_due_tasks()`` and moves the clock.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from studio.orchestration import ExecutionStatus
from studio.orchestration.internal.engine import Engine, new_node_id
from studio.shared.context import TenantContext
from studio.shared.settings import EngineSettings
from tests.conftest import (
    AUTOMATION_DEVELOPER,
    PLATFORM_ADMIN,
    TENANT_ADMINISTRATOR,
    VIEWER,
    Api,
    Studio,
    Tenant,
    bearer,
)
from tests.wf import Wf


def doubler() -> dict[str, Any]:
    return (Wf().arg("x", "INTEGER").out("y", "INTEGER").node("start", "start")
            .node("log", "log", message="'doubling ' + string(x)").node("end", "end", outputs={"y": "x * 2"})
            .link("start>log", "log>end").as_map())


def sleeper(seconds: int, timeout: int | None = None) -> dict[str, Any]:
    definition = (Wf().out("done", "BOOLEAN").node("start", "start").node("wait", "delay", seconds=str(seconds))
                  .node("end", "end", outputs={"done": "true"}).link("start>wait", "wait>end").as_map())
    return {**definition, "settings": {"timeoutSeconds": timeout}} if timeout else definition


def delay_then_approval() -> dict[str, Any]:
    return (Wf().out("result", "STRING").var("comment", "STRING", "''").node("start", "start")
            .node("wait", "delay", seconds="60")
            .node("approve", "humanApproval", title="'Pay invoice'", assigneeRoleId=TENANT_ADMINISTRATOR,
                  commentVariable="comment")
            .node("yes", "end", outputs={"result": "'approved: ' + comment"})
            .node("no", "end", outputs={"result": "'rejected: ' + comment"})
            .link("start>wait", "wait>approve", "approve:approved>yes", "approve:rejected>no").as_map())


def item_processor() -> dict[str, Any]:
    return (Wf().arg("item", "OBJECT").out("handled", "STRING").node("start", "start")
            .node("wait", "delay", seconds="int(item.seconds)")
            .node("kind", "switch", value="string(item.mode)", cases=[{"port": "business", "match": "'business'"},
                                                                      {"port": "flaky", "match": "'flaky'"}])
            .node("business", "throw", code="BusinessRuleViolated", message="'invoice is not payable'")
            .node("flaky", "throw", code="Flaky", message="'temporary failure'")
            .node("end", "end", outputs={"handled": "string(item.ref)"})
            .link("start>wait", "wait>kind", "kind:business>business", "kind:flaky>flaky", "kind:default>end").as_map())


def test_manual_execution_runs_through_the_lifecycle_with_idempotent_start(studio: Studio) -> None:
    a = studio.published("Doubler", doubler())
    first = studio.start_with_key("run-1", {"automationId": a, "inputs": {"x": 21}})
    assert first.status_code == 201
    assert (first.json()["status"], first.json()["versionNumber"]) == ("QUEUED", 1)
    # Same key and body: the same execution. Same key, other body: rejected.
    again = studio.start_with_key("run-1", {"inputs": {"x": 21}, "automationId": a})
    assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])
    reused = studio.start_with_key("run-1", {"automationId": a, "inputs": {"x": 22}})
    assert reused.status_code == 422 and reused.json()["type"].endswith(":idempotency-key-reused")

    studio.run()
    e = first.json()["id"]
    detail = studio.get(f"/executions/{e}")
    assert (detail["execution"]["status"], detail["execution"]["outputs"]) == ("SUCCEEDED", {"y": 42})
    assert [t["toStatus"] for t in detail["transitions"]] == [
        "CREATED", "VALIDATING", "QUEUED", "DISPATCHED", "RUNNING", "SUCCEEDED"]
    assert detail["execution"]["allowedActions"] == ["RERUN"]
    steps = studio.get(f"/executions/{e}/steps")
    assert [(s["nodeId"], s["status"]) for s in steps] == [
        ("start", "COMPLETED"), ("log", "COMPLETED"), ("end", "COMPLETED")]
    assert studio.get(f"/executions/{e}/logs")[0]["message"] == "doubling 21"
    assert {"EXECUTION_CREATED", "EXECUTION_SUCCEEDED"} <= set(studio.audited())

    # Re-run creates a new execution with the same inputs.
    rerun = studio.post(f"/executions/{e}/rerun")
    studio.run()
    done = studio.execution(rerun["id"])
    assert (done["triggerType"], done["rerunOf"], done["outputs"]) == ("RERUN", e, {"y": 42})
    assert studio.get(f"/executions?automationId={a}&status=SUCCEEDED")["totalItems"] == 2
    assert studio.get("/executions?status=FAILED,SUCCEEDED&status=CANCELLED")["totalItems"] == 2
    studio.get("/executions?status=DONE", 400)
    assert studio.get("/executions/summary") == {"active": 0, "waitingForApproval": 0, "succeeded24h": 2,
                                                 "failed24h": 0, "needsReview": 0}


def test_simultaneous_starts_with_one_key_create_one_execution(studio: Studio) -> None:
    a = studio.published("Doubler", doubler())
    with ThreadPoolExecutor(6) as threads:
        responses = list(threads.map(
            lambda _: studio.start_with_key("same", {"automationId": a, "inputs": {"x": 1}}), range(6)))
    assert sorted(r.status_code for r in responses) == [200] * 5 + [201]
    assert len({r.json()["id"] for r in responses}) == 1


def test_invalid_inputs_fail_before_queueing_and_viewers_cannot_start(studio: Studio) -> None:
    a = studio.published("Doubler", doubler())
    failed = studio.start(a)
    assert (failed["status"], failed["error"]["code"]) == ("FAILED", "ValidationFailed")
    assert "x" in failed["error"]["problems"][0]
    viewer = studio.with_role(VIEWER)
    studio.post("/executions", {"automationId": a, "inputs": {"x": 1}}, 403, viewer)
    # Viewers can read executions.
    assert studio.get(f"/executions/{failed['id']}", user=viewer)["execution"]["allowedActions"] == []
    studio.post(f"/executions/{failed['id']}/rerun", None, 403, viewer)
    # A number too large to be stored is refused, not changed.
    huge = studio.api.client.post(studio.path("/executions"), headers=bearer(studio.admin),
                                  content=f'{{"automationId": "{a}", "inputs": {{"x": 1e999}}}}')
    assert huge.status_code == 400


def test_timers_and_approvals_are_durable_waits(studio: Studio) -> None:
    a = studio.published("Pay invoice", delay_then_approval())
    e = studio.start(a)["id"]
    studio.run()
    detail = studio.get(f"/executions/{e}")
    assert detail["execution"]["status"] == "RUNNING"
    assert (detail["waits"][0]["kind"], detail["waits"][0]["status"]) == ("TIMER", "PENDING")
    # Nothing happens before the timer is due.
    studio.run()
    assert studio.execution(e)["status"] == "RUNNING"

    studio.run(61)
    assert studio.execution(e)["status"] == "WAITING_FOR_APPROVAL"
    [approval] = studio.get("/approvals")
    assert (approval["executionId"], approval["title"]) == (e, "Pay invoice")
    assert studio.notifications("APPROVAL") == ["INFO"]

    # Only members of the approver role may decide.
    viewer = studio.with_role(VIEWER)
    assert studio.get("/approvals", user=viewer) == []
    decision = f"/approvals/{approval['id']}/decision"
    studio.post(decision, {"decision": "APPROVED"}, 403, viewer)
    studio.post(decision, {"decision": "MAYBE"}, 400)
    studio.post(decision, {"decision": "APPROVED", "comment": "ok to pay"}, 200)
    studio.post(decision, {"decision": "REJECTED"}, 409)
    studio.run()
    done = studio.execution(e)
    assert (done["status"], done["outputs"]) == ("SUCCEEDED", {"result": "approved: ok to pay"})
    assert "APPROVAL_DECIDED" in studio.audited()
    assert [(s["nodeId"], s["status"]) for s in studio.get(f"/executions/{e}/steps")] == [
        (n, "COMPLETED") for n in ("start", "wait", "approve", "yes")]
    assert [x["resolution"]["decision"] for x in studio.get(f"/executions/{e}/approvals")] == ["APPROVED"]


def test_a_reminder_ends_with_the_decision(studio: Studio) -> None:
    colleague = studio.with_role(TENANT_ADMINISTRATOR)

    def open_reminders(user: str | None = None) -> list[tuple[str, str]]:
        found = studio.get("/notifications?unreadOnly=true", user=user)["items"]
        return [(n["resourceType"], n["resourceId"]) for n in found if n["category"] in ("APPROVAL", "RELEASE")]

    a = studio.published("Pay invoice", delay_then_approval())
    decided, cancelled = studio.start(a)["id"], studio.start(a)["id"]
    studio.run()
    studio.run(61)
    waiting = {w["executionId"]: w["id"] for w in studio.get("/approvals")}
    # The reminder leads to the decision, not only to the execution.
    assert sorted(open_reminders(colleague)) == sorted(("approval", i) for i in waiting.values())
    studio.post(f"/approvals/{waiting[decided]}/decision", {"decision": "APPROVED"}, 200)
    assert open_reminders() == open_reminders(colleague) == [("approval", waiting[cancelled])]
    studio.post(f"/executions/{cancelled}/cancel", None, 200)
    assert open_reminders() == open_reminders(colleague) == []

    # The same for releases.
    production = studio.post("/environments", {"name": "Live", "type": "PRODUCTION"})["id"]
    request = {"automationId": a, "versionNumber": 1, "environmentId": production, "notes": "", "moveTriggers": False}
    release = studio.post("/releases", request)
    assert open_reminders(colleague) == [("release", release["id"])]
    studio.post(f"/releases/{release['id']}/cancel", None, 200)
    assert open_reminders(colleague) == []


def test_nothing_new_starts_in_a_suspended_tenant(studio: Studio) -> None:
    """Its members cannot stop anything, because they have no access. What runs already comes to its end."""
    path = f"/api/v1/platform/tenants/{studio.id}"

    def become(status: str) -> None:
        [version] = [t["version"] for t in studio.api.get("/api/v1/platform/tenants", PLATFORM_ADMIN)
                     if t["id"] == studio.id]
        studio.api.patch(path, PLATFORM_ADMIN, {"status": status, "version": version})

    a = studio.published("Doubler", doubler())
    schedule = studio.post("/triggers", {"name": "Often", "automationId": a, "versionNumber": 1, "kind": "SCHEDULE",
                                         "scheduleType": "CRON", "cron": "* * * * *", "inputs": {"x": 2}})["id"]
    slow = studio.published("Sleeper", sleeper(30))
    studio.post("/triggers", {"name": "Then", "automationId": a, "versionNumber": 1, "kind": "COMPLETION",
                              "sourceAutomationId": slow, "sourceStatuses": ["SUCCEEDED"], "inputs": {"x": 3}})
    q = studio.post("/queues", {"name": "Work", "automationId": studio.published("Item", item_processor()),
                                "versionNumber": 1, "itemArgument": "item", "maxConcurrency": 1, "maxAttempts": 1,
                                "retryInitialSeconds": 1, "retryBackoff": 1})["id"]
    running = studio.start(slow)["id"]
    studio.run()
    item = studio.post(f"/queues/{q}/items", {"payload": {"ref": "1", "seconds": 0, "mode": "ok"}})["id"]

    become("SUSPENDED")
    studio.run(61)
    become("ACTIVE")
    assert studio.execution(running)["status"] == "SUCCEEDED"
    assert studio.item(item)["status"] == "NEW"
    assert studio.get(f"/executions?automationId={a}")["totalItems"] == 0
    event = studio.get(f"/triggers/{schedule}/events")[0]
    assert (event["event"], event["detail"]) == ("FAILED", "This tenant is suspended.")

    studio.run(301)  # at the latest then, the queue looks again
    assert studio.item(item)["status"] == "SUCCEEDED"
    studio.run(61)
    assert {e["status"] for e in studio.get(f"/executions?automationId={a}")["items"]} == {"SUCCEEDED"}


def test_pause_resume_and_cancel(studio: Studio) -> None:
    a = studio.published("Sleeper", sleeper(30))
    e = studio.start(a)["id"]
    studio.run()
    studio.post(f"/executions/{e}/pause", None, 200)
    studio.run(31)
    paused = studio.execution(e)
    assert (paused["status"], paused["paused"], paused["allowedActions"]) == ("RUNNING", True, ["CANCEL", "RESUME"])
    studio.post(f"/executions/{e}/resume", None, 200)
    studio.run()
    assert studio.execution(e)["status"] == "SUCCEEDED"

    second = studio.start(a)["id"]
    studio.run()
    assert studio.post(f"/executions/{second}/cancel", {"reason": "not needed"}, 200)["status"] == "CANCELLED"
    detail = studio.get(f"/executions/{second}")
    assert detail["waits"][0]["status"] == "CANCELLED"
    assert detail["execution"]["error"]["message"] == f"Cancelled by {studio.admin}: not needed"
    studio.post(f"/executions/{second}/cancel", None, 409)
    studio.run(31)
    assert studio.execution(second)["status"] == "CANCELLED"
    assert {"EXECUTION_PAUSED", "EXECUTION_RESUMED", "EXECUTION_CANCELLED"} <= set(studio.audited())


def test_workflow_time_limit_ends_the_execution(studio: Studio) -> None:
    e = studio.start(studio.published("Too slow", sleeper(300, timeout=30)))["id"]
    studio.run()
    assert studio.execution(e)["deadlineAt"]
    studio.run(31)
    ended = studio.execution(e)
    assert (ended["status"], ended["error"]["code"]) == ("TIMED_OUT", "ExecutionTimedOut")
    assert studio.notifications("EXECUTION") == ["WARNING"]


def test_tasks_of_a_dead_engine_node_are_taken_over(studio: Studio) -> None:
    e = studio.start(studio.published("Doubler", doubler()), x=5)["id"]
    # Another node claimed the task, moved the execution to DISPATCHED and died without a trace.
    dead, now = uuid.uuid4(), studio.clock()
    studio.owner("insert into engine_node (id, host, started_at, heartbeat_at) values (%s, 'dead', %s, %s)", dead,
                 now - timedelta(minutes=5), now - timedelta(minutes=2))
    assert studio.owner("update engine_task set lease_owner = %s, lease_until = %s where subject_id = %s", dead,
                        now + timedelta(minutes=30), e) == [1]
    studio.owner("update execution set status = 'DISPATCHED' where id = %s", e)
    # The dead node's lease is released at this node's heartbeat and the execution finishes.
    studio.run()
    assert (studio.execution(e)["status"], studio.execution(e)["outputs"]) == ("SUCCEEDED", {"y": 10})


def queue(studio: Studio, automation: str, **settings: Any) -> str:
    created = studio.post("/queues", {
        "name": "Invoices", "automationId": automation, "versionNumber": 1, "itemArgument": "item",
        "maxConcurrency": 1, "maxAttempts": 2, "retryInitialSeconds": 10, "retryBackoff": 2, **settings})
    queue_id: str = created["id"]
    return queue_id


def test_work_queue_runs_items_with_concurrency_retries_and_dead_letters(studio: Studio) -> None:
    q = queue(studio, studio.published("Process item", item_processor()))

    def add(ref: str, mode: str, seconds: int, **more: Any) -> str:
        item_id: str = studio.post(f"/queues/{q}/items", {
            "reference": ref, "payload": {"ref": ref, "mode": mode, "seconds": seconds}, **more})["id"]
        return item_id

    slow, ok = add("INV-1", "ok", 30), add("INV-2", "ok", 0)
    business, flaky = add("INV-3", "business", 0), add("INV-4", "flaky", 0)
    # A business reference is accepted once per queue.
    duplicate = studio.post(f"/queues/{q}/items", {"reference": "INV-1", "payload": {}}, 409)
    assert duplicate["duplicateReference"] == "INV-1"

    # Concurrency 1: the slow item holds the only slot.
    studio.run()
    counts = studio.get(f"/queues/{q}")["counts"]
    assert (counts["IN_PROGRESS"], counts["NEW"]) == (1, 3)
    studio.run(31)
    assert (studio.item(slow)["status"], studio.item(slow)["result"]) == ("SUCCEEDED", {"handled": "INV-1"})
    assert studio.item(ok)["status"] == "SUCCEEDED"
    failed = studio.item(business)
    assert (failed["status"], failed["attempts"], failed["lastError"]["code"]) == ("FAILED", 1, "BusinessRuleViolated")
    assert studio.item(flaky)["status"] == "RETRY_PENDING"

    studio.run(11)
    assert (studio.item(flaky)["status"], studio.item(flaky)["attempts"]) == ("DEAD_LETTER", 2)
    history = studio.get(f"/work-items/{flaky}")["events"]
    assert [h["toStatus"] for h in history] == ["NEW", "IN_PROGRESS", "RETRY_PENDING", "IN_PROGRESS", "DEAD_LETTER"]
    first_execution = history[2]["executionId"]

    # Requeue gives a fresh attempt budget, and the item really runs again.
    requeued = studio.post(f"/work-items/{flaky}/requeue", None, 200)
    assert (requeued["status"], requeued["attempts"]) == ("NEW", 0)
    studio.run()
    again = studio.item(flaky)
    assert (again["status"], again["attempts"]) == ("RETRY_PENDING", 1)
    assert again["executionId"] != first_execution

    # Cancelling an item in progress cancels its execution.
    waiting = add("INV-5", "ok", 600, priority=100)
    studio.run()
    in_progress = studio.item(waiting)
    assert in_progress["status"] == "IN_PROGRESS"
    assert studio.post(f"/work-items/{waiting}/cancel", None, 200)["status"] == "CANCELLED"
    assert studio.execution(in_progress["executionId"])["status"] == "CANCELLED"
    studio.post(f"/work-items/{waiting}/cancel", None, 409)
    assert studio.get(f"/queues/{q}/items?status=CANCELLED")["totalItems"] == 1


def test_queue_settings_are_checked_and_versioned(studio: Studio) -> None:
    a = studio.published("Process item", item_processor())
    q = queue(studio, a)
    body = {"name": "Renamed", "automationId": a, "versionNumber": 1, "itemArgument": "item", "maxConcurrency": 3,
            "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1.5}
    paused = studio.patch(f"/queues/{q}", {"queue": body, "status": "PAUSED", "version": 0})
    assert (paused["name"], paused["status"], paused["retryBackoff"], paused["version"]) == (
        "Renamed", "PAUSED", 1.5, 1)
    studio.patch(f"/queues/{q}", {"queue": body, "status": "ACTIVE", "version": 0}, 409)
    studio.post("/queues", {**body, "name": "renamed"}, 409)
    studio.post("/queues", {**body, "name": "Other", "versionNumber": 9}, 400)
    # A paused queue keeps its items until it is active again.
    item = studio.post(f"/queues/{q}/items", {"payload": {"ref": "1", "mode": "ok", "seconds": 0}})["id"]
    studio.run()
    assert studio.item(item)["status"] == "NEW"
    studio.patch(f"/queues/{q}", {"queue": body, "status": "ACTIVE", "version": 1})
    studio.run()
    assert studio.item(item)["status"] == "SUCCEEDED"


def test_an_archived_queue_takes_nothing_and_waiting_items_can_be_cancelled(studio: Studio) -> None:
    a = studio.published("Process item", item_processor())
    q = queue(studio, a)
    body = {"name": "Old", "automationId": a, "versionNumber": 1, "itemArgument": "item", "maxConcurrency": 1,
            "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1}
    item = {"payload": {"ref": "1", "mode": "business", "seconds": 0}}
    failed = studio.post(f"/queues/{q}/items", item)["id"]
    studio.run()
    assert studio.item(failed)["status"] == "FAILED"
    studio.patch(f"/queues/{q}", {"queue": body, "status": "PAUSED", "version": 0})
    waiting = studio.post(f"/queues/{q}/items", item)["id"]
    studio.post(f"/work-items/{waiting}/requeue", None, 409)
    assert studio.post(f"/work-items/{waiting}/cancel", None, 200)["status"] == "CANCELLED"
    assert [e["event"] for e in studio.get(f"/work-items/{waiting}")["events"]] == ["ADDED", "CANCELLED"]

    # Nothing would ever work on an item in an archived queue.
    studio.patch(f"/queues/{q}", {"queue": body, "status": "ARCHIVED", "version": 1})
    studio.post(f"/queues/{q}/items", item, 409)
    studio.post(f"/work-items/{failed}/requeue", None, 409)
    studio.patch(f"/queues/{q}", {"queue": {**body, "environmentId": str(uuid.uuid4())}, "status": "ACTIVE",
                                  "version": 2}, 400)


def test_a_queue_whose_items_the_workflow_cannot_take_is_not_saved(studio: Studio) -> None:
    a = studio.published("Doubler", doubler())
    body = {"name": "Numbers", "automationId": a, "versionNumber": 1, "itemArgument": "x", "maxConcurrency": 1,
            "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1}
    refused = studio.post("/queues", {**body, "itemArgument": "item"}, 400)
    assert refused["detail"] == "The workflow has no input 'item'."
    two = studio.published("Two", (Wf().arg("a", "STRING").arg("b", "STRING").node("start", "start").node("end", "end")
                                   .link("start>end").as_map()))
    refused = studio.post("/queues", {**body, "automationId": two, "itemArgument": "a"}, 400)
    assert refused["detail"] == "Input 'b' is required."
    path = f"/queues/{studio.post('/queues', body)['id']}"
    assert "'item'" in studio.patch(path, {"queue": {**body, "itemArgument": "item"}, "status": "ACTIVE",
                                           "version": 0}, 400)["detail"]

    # After its version has been retired, a queue can still be paused and archived, but not started.
    [version] = studio.get(f"/automations/{a}/versions")
    studio.post(f"/automations/{a}/versions/{version['id']}/retire", None, 200)
    studio.patch(path, {"queue": body, "status": "PAUSED", "version": 0})
    assert "not published" in studio.patch(path, {"queue": body, "status": "ACTIVE", "version": 1}, 400)["detail"]
    studio.patch(path, {"queue": body, "status": "ARCHIVED", "version": 1})


def test_only_people_who_may_run_an_automation_learn_what_it_needs(studio: Studio) -> None:
    """The reason why a queue is refused names the inputs of its automation."""
    body = {"name": "Numbers", "automationId": studio.published("Doubler", doubler()), "versionNumber": 1,
            "itemArgument": "item", "maxConcurrency": 1, "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1}
    # Somebody who manages the queues of another workspace.
    sales = studio.post("/workspaces", {"name": "Sales"})["id"]
    studio.project = studio.post(f"/workspaces/{sales}/projects", {"name": "Leads"})["id"]
    own = {**body, "automationId": studio.published("Own", doubler()), "itemArgument": "x"}
    outsider, user_id = studio.member("outsider")
    studio.assign(AUTOMATION_DEVELOPER, userId=user_id, workspaceId=sales)
    studio.post("/queues", body, 403, outsider)
    queue_id = studio.post("/queues", own, user=outsider)["id"]
    studio.patch(f"/queues/{queue_id}", {"queue": body, "status": "ACTIVE", "version": 0}, 403, outsider)


def test_schedules_fire_once_miss_fires_and_honour_excluded_dates(studio: Studio) -> None:
    a = studio.published("Doubler", doubler())
    preview = studio.post("/triggers/cron-preview", {"cron": "*/5 * * * *", "timeZone": "Asia/Kolkata"}, 200)
    assert len(preview) == 5 and all(t.endswith("+05:30") for t in preview)
    studio.post("/triggers/cron-preview", {"cron": "61 * * * *"}, 400)
    studio.post("/triggers/cron-preview", {"cron": "* * * * * *"}, 400)
    studio.post("/triggers/cron-preview", {"cron": "0 0 * * *", "timeZone": "Mars/Base"}, 400)

    schedule = {"automationId": a, "versionNumber": 1, "kind": "SCHEDULE"}
    cron = studio.post("/triggers", {**schedule, "name": "Every 5 minutes", "inputs": {"x": 3}, "scheduleType": "CRON",
                                     "cron": "*/5 * * * *", "timeZone": "UTC", "misfirePolicy": "SKIP"})
    trigger = f"/triggers/{cron['id']}"
    following = datetime.fromisoformat(cron["nextFireAt"])
    assert following.minute % 5 == 0
    studio.run((following - studio.clock()).total_seconds() + 1)
    events = studio.get(f"{trigger}/events")
    assert events[0]["event"] == "FIRED"
    e = studio.execution(events[0]["executionId"])
    assert (e["triggerType"], e["status"], e["outputs"]) == ("SCHEDULE", "SUCCEEDED", {"y": 6})
    # Processing the same fire again changes nothing.
    studio.run()
    assert [x["event"] for x in studio.get(f"{trigger}/events")] == ["FIRED", "CREATED"]

    # The engine was "down" for 20 minutes: the missed fire is skipped, not made up.
    studio.run(1200)
    assert studio.get(f"{trigger}/events")[0]["event"] == "MISSED"
    assert datetime.fromisoformat(studio.get(trigger)["nextFireAt"]) > studio.clock()
    assert studio.post(f"{trigger}/disable", None, 200)["nextFireAt"] is None
    assert studio.post(f"{trigger}/enable", None, 200)["nextFireAt"]
    studio.post(f"{trigger}/disable", None, 200)

    # A one-time schedule on an excluded date does not run.
    run_at = (studio.clock() + timedelta(hours=1)).astimezone(UTC)
    once = studio.post("/triggers", {**schedule, "name": "Once", "inputs": {"x": 1}, "scheduleType": "ONCE",
                                     "runAt": run_at.isoformat(), "timeZone": "UTC",
                                     "excludedDates": [run_at.date().isoformat()]})
    studio.run(3601)
    assert studio.get(f"/triggers/{once['id']}/events")[0]["event"] == "SKIPPED_CALENDAR"
    assert studio.get(f"/triggers/{once['id']}")["nextFireAt"] is None


def test_a_schedule_is_changed_and_then_runs_as_whoever_changed_it(studio: Studio) -> None:
    a, b = studio.published("Doubler", doubler()), studio.published("Other", doubler())
    schedule = {"name": "Daily", "automationId": a, "versionNumber": 1, "kind": "SCHEDULE", "inputs": {"x": 1},
                "scheduleType": "CRON", "cron": "0 5 * * *", "timeZone": "UTC"}
    trigger = studio.post("/triggers", schedule)
    path, developer = f"/triggers/{trigger['id']}", studio.with_role(AUTOMATION_DEVELOPER)
    soon = (studio.clock() + timedelta(minutes=30)).astimezone(UTC).replace(second=0, microsecond=0)
    changed = {**schedule, "name": "Now and then", "automationId": b, "inputs": {"x": 5},
               "cron": f"{soon.minute} {soon.hour} * * *"}

    def put(version: int, expected: int = 200, user: str | None = None, **more: Any) -> Any:
        return studio.put(path, {"trigger": {**changed, **more}, "version": version}, expected, user=user)

    # What cannot work is refused, and the schedule stays as it was.
    put(0, 400, kind="COMPLETION", sourceAutomationId=a, sourceStatuses=["SUCCEEDED"])
    put(0, 400, scheduleType=None)
    put(0, 400, scheduleType="ONCE", cron=None)
    put(0, 400, scheduleType="ONCE", runAt="2020-01-01T00:00:00Z")
    put(0, 400, startAt="2030-01-02T00:00:00Z", endAt="2030-01-01T00:00:00Z")
    put(0, 400, startAt="2030-01-01T06:00:00Z", endAt="2030-01-01T07:00:00Z", cron="0 5 * * *")
    put(0, 400, startAt="2030-01-01T06:00:00")  # without an offset nobody knows which moment is meant
    put(0, 400, cron="61 * * * *")
    put(0, 400, timeZone="Europe")
    put(0, 400, versionNumber=2)
    put(0, 403, user=studio.with_role(VIEWER))
    assert studio.get(path)["nextFireAt"] == trigger["nextFireAt"]

    after = put(0, user=developer)
    assert (after["name"], after["automationId"], after["version"]) == ("Now and then", b, 1)
    assert datetime.fromisoformat(after["nextFireAt"]) == soon
    put(0, 409)
    studio.run((soon - studio.clock()).total_seconds() + 1)
    events = studio.get(f"{path}/events")
    assert [e["event"] for e in events] == ["FIRED", "UPDATED", "CREATED"]
    e = studio.execution(events[0]["executionId"])
    who = next(m["userId"] for m in studio.get("/members")["items"] if m["email"] == developer)
    assert (e["automationId"], e["outputs"], e["runAsUserId"]) == (b, {"y": 10}, who)

    # A schedule that is switched off can be changed, and waits until somebody switches it on.
    studio.post(f"{path}/disable", None, 200)
    version = studio.get(path)["version"]
    assert put(version)["nextFireAt"] is None
    assert studio.post(f"{path}/enable", None, 200)["nextFireAt"]

    # Whoever loses the right to run the automation, stops their schedules.
    version = studio.get(path)["version"]
    due = datetime.fromisoformat(put(version, user=developer)["nextFireAt"])
    [assignment] = [r["id"] for r in studio.get("/role-assignments") if r["userEmail"] == developer]
    studio.delete(f"/role-assignments/{assignment}")
    studio.run((due - studio.clock()).total_seconds() + 1)
    last = studio.get(f"{path}/events")[0]
    assert last["event"] == "FAILED" and "execution:run" in last["detail"]


def test_a_trigger_whose_inputs_the_workflow_refuses_is_not_saved(studio: Studio) -> None:
    """Otherwise it would look fine until the first night, when its run fails."""
    a = studio.published("Doubler", doubler())
    schedule = {"name": "Nightly", "automationId": a, "versionNumber": 1, "kind": "SCHEDULE", "scheduleType": "CRON",
                "cron": "0 2 * * *", "timeZone": "UTC"}

    def refused(body: dict[str, Any], reason: str) -> None:
        assert reason in studio.post("/triggers", body, 400)["detail"]

    refused(schedule, "Input 'x' is required.")
    refused({**schedule, "inputs": {"x": "three"}}, "Input 'x'")
    refused({**schedule, "inputs": {"x": 1, "z": 2}}, "The workflow has no input 'z'")
    trigger = studio.post("/triggers", {**schedule, "inputs": {"x": 1}})
    changed = {"trigger": {**schedule, "inputs": {}}, "version": 0}
    assert "Input 'x' is required." in studio.put(f"/triggers/{trigger['id']}", changed, 400)["detail"]

    # After another automation: one input can take that automation's result.
    b = studio.published("Follower", (
        Wf().arg("upstream", "OBJECT", constraint="value.status == 'SUCCEEDED'").arg("count", "INTEGER")
        .node("start", "start").node("end", "end").link("start>end").as_map()))
    after = {"name": "After", "automationId": b, "versionNumber": 1, "kind": "COMPLETION", "sourceAutomationId": a,
             "sourceStatuses": ["SUCCEEDED"], "inputs": {"count": 1}}
    refused(after, "Input 'upstream' is required.")
    refused({**after, "upstreamArgument": "result"}, "The workflow has no input 'result'")
    refused({**after, "upstreamArgument": "count"}, "'count' cannot take a result: it is an integer.")
    refused({**after, "upstreamArgument": "upstream", "inputs": {}}, "Input 'count' is required.")
    studio.post("/triggers", {**after, "upstreamArgument": "upstream"})


def test_completion_triggers_chain_executions_up_to_the_depth_limit(studio: Studio) -> None:
    source = studio.published("Doubler", doubler())
    target = studio.published("Follower", (
        Wf().arg("upstream", "OBJECT").out("seen", "STRING").node("start", "start")
        .node("end", "end", outputs={"seen": "string(upstream.outputs.y)"}).link("start>end").as_map()))
    completion = {"versionNumber": 1, "kind": "COMPLETION", "sourceStatuses": ["SUCCEEDED"]}
    studio.post("/triggers", {**completion, "name": "After doubler", "automationId": target,
                              "sourceAutomationId": source, "upstreamArgument": "upstream"})
    studio.start(source, x=4)
    studio.run()
    [follower] = studio.get(f"/executions?automationId={target}")["items"]
    assert (follower["triggerType"], follower["chainDepth"], follower["outputs"]) == (
        "AUTOMATION_COMPLETED", 1, {"seen": "8"})

    # A trigger on itself stops at depth 10.
    loop = studio.published("Loop", sleeper(0))
    again = studio.post("/triggers", {**completion, "name": "Again", "automationId": loop, "sourceAutomationId": loop})
    studio.start(loop)
    studio.run()
    assert studio.get(f"/executions?automationId={loop}&size=50")["totalItems"] == 11
    last = studio.get(f"/triggers/{again['id']}/events")[0]
    assert last["event"] == "FAILED" and "depth 10" in last["detail"]


def test_executions_and_queues_are_isolated_between_tenants(studio: Studio, api: Api) -> None:
    a = studio.published("Doubler", doubler())
    e = studio.start(a, x=1)["id"]
    studio.run()
    queue(studio, a, itemArgument="x")
    other = Tenant(api)
    other.get(f"/executions/{e}", 404)
    # A non-member is told the tenant does not exist.
    studio.get(f"/executions/{e}", 404, other.admin)
    assert other.get("/executions")["totalItems"] == 0
    assert other.get("/queues") == []
    db = studio.platform.db
    filled = ["execution", "execution_transition", "execution_step", "execution_log", "work_queue"]
    for table in [*filled, "execution_wait", "automation_trigger", "idempotency_key"]:
        with TenantContext.run_as(uuid.UUID(other.id)):
            assert db.scalar(f"select count(*) from {table}") == 0, table
        if table in filled:
            with TenantContext.run_as(uuid.UUID(studio.id)):
                assert db.scalar(f"select count(*) from {table}") > 0, table


def test_members_without_execution_read_do_not_learn_that_an_execution_exists(studio: Studio) -> None:
    e = studio.start(studio.published("Doubler", doubler()), x=1)["id"]
    outsider, _ = studio.member("nobody")
    studio.get(f"/executions/{e}", 404, outsider)
    assert studio.get("/executions", user=outsider)["totalItems"] == 0
    studio.post(f"/executions/{e}/cancel", None, 404, outsider)
    studio.post(f"/executions/{e}/cancel", None, 403, studio.with_role(VIEWER))


def test_altered_definition_stops_the_execution_for_review(studio: Studio) -> None:
    a = studio.published("Sleeper", sleeper(30))
    e = studio.start(a)["id"]
    studio.run()
    # Published versions are immutable; only the database owner can get around the trigger that says so.
    studio.owner("""
        with off as (select set_config('session_replication_role', 'replica', false))
        update automation_version set definition = jsonb_set(definition, '{nodes,1,config,seconds}', '"1"')
          from off where automation_id = %s""", a)
    studio.run(31)
    ended = studio.execution(e)
    assert (ended["status"], ended["error"]["code"]) == ("NEEDS_REVIEW", "DefinitionChanged")
    assert studio.notifications("EXECUTION") == ["CRITICAL"]


def test_repeated_engine_failures_end_in_review(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    e = studio.start(studio.published("Doubler", doubler()), x=1)["id"]

    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("studio.orchestration.internal.advancer.run", broken)
    for _ in range(7):
        studio.run(301)
    assert studio.execution(e)["status"] == "DISPATCHED"
    studio.run(301)
    ended = studio.execution(e)
    assert (ended["status"], ended["error"]["code"]) == ("NEEDS_REVIEW", "EngineFailure")
    assert "disk on fire" in ended["error"]["message"]


def test_several_engine_nodes_with_running_loops_do_every_task_once(studio: Studio) -> None:
    a = studio.published("Process item", item_processor())
    q = queue(studio, a, maxConcurrency=5)
    items = [studio.post(f"/queues/{q}/items", {"payload": {"ref": str(n), "mode": "ok", "seconds": 0}})["id"]
             for n in range(20)]
    first = studio.platform.engine
    settings = EngineSettings(poll_interval=0.02)
    nodes = [Engine(first._db, first._tasks, studio.clock, settings, first._handlers, first._on_advance_failed,
                    new_node_id(), 2) for _ in range(2)]
    for node in nodes:
        node.start()
    try:
        deadline = datetime.now(UTC) + timedelta(seconds=30)
        while studio.get(f"/queues/{q}")["counts"]["SUCCEEDED"] < 20 and datetime.now(UTC) < deadline:
            pass
    finally:
        for node in nodes:
            node.stop()
    assert [studio.item(i)["attempts"] for i in items] == [1] * 20
    assert studio.get(f"/queues/{q}")["counts"]["SUCCEEDED"] == 20
    assert studio.get(f"/executions?automationId={a}")["totalItems"] == 20
    assert studio.owner("select count(*) from engine_node where id = any(%s) and stopped_at is not null",
                        [n.node_id for n in nodes]) == [2]


def test_a_lost_worker_can_end_an_execution_that_also_waits() -> None:
    for waiting in (ExecutionStatus.WAITING_FOR_APPROVAL, ExecutionStatus.RETRYING, ExecutionStatus.RUNNING):
        assert waiting.can_move_to(ExecutionStatus.UNKNOWN)
    assert not ExecutionStatus.SUCCEEDED.can_move_to(ExecutionStatus.RUNNING)
