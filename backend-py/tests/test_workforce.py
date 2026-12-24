"""Workers and their tasks end to end (ADR-0007), with the test acting as the worker program. Ports WorkforceIT."""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from studio.shared.context import TenantContext
from tests.conftest import TENANT_ADMINISTRATOR, VIEWER, Api, MovableClock, Studio, bearer
from tests.wf import Wf

PNG = b"\x89PNG\r\n\x1a\n" + bytes([0, 0, 0, 13]) + b"IHDR" + bytes([1, 2])


def agent(*capabilities: str, **more: Any) -> dict[str, Any]:
    return {"capabilities": capabilities or ["browser"], "agentVersion": "0.1.0", "os": "Test OS",
            "hostName": "test-host", "sessionType": "UNATTENDED", "slots": 1, **more}


class Worker:
    """The worker program's side of the API."""

    def __init__(self, api: Api, worker_id: str, secret: str) -> None:
        self.api, self.id, self.secret = api, worker_id, secret

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Worker {self.id}.{self.secret}"}

    def post(self, path: str, body: Any = None, expected: int = 200) -> Any:
        r = self.api.client.post(f"/api/v1/worker{path}", headers=self.headers, **({"json": body} if body else {}))
        assert r.status_code == expected, f"{path}: {r.status_code} {r.text}"
        return r.json() if r.content else None

    def heartbeat(self, *running: str, **report: Any) -> Any:
        return self.post("/heartbeat", {"agent": agent(**report), "runningTaskIds": running})

    def claim(self, wait: int = 0) -> Any:
        r = self.api.client.post(f"/api/v1/worker/tasks/claim?waitSeconds={wait}", headers=self.headers)
        assert r.status_code in (200, 204), r.text
        return r.json() if r.status_code == 200 else None

    def claim_id(self) -> str:
        task_id: str = self.claim()["taskId"]
        return task_id

    def begin(self) -> str:
        """Claims a task and starts it."""
        task_id = self.claim_id()
        assert self.post(f"/tasks/{task_id}/start")["accepted"]
        return task_id

    def evidence(self, task: str, body: bytes, kind: str = "SCREENSHOT", type_: str = "image/png") -> int:
        return self.api.client.post(f"/api/v1/worker/tasks/{task}/evidence?kind={kind}&name=final", content=body,
                                    headers={**self.headers, "Content-Type": type_}).status_code

    def result(self, task: str, status: str = "SUCCEEDED", outputs: Any = None, code: str | None = None,
               infrastructure: bool = False) -> Any:
        return self.post(f"/tasks/{task}/result", {
            "status": status, "outputs": outputs or {}, "errorCode": code,
            "errorMessage": f"{code} happened" if code else None, "infrastructureFailure": infrastructure})


def register(api: Api, key: str, expected: int = 200) -> Any:
    r = api.client.post("/api/v1/worker/register", json={"registrationKey": key, "agent": agent()})
    assert r.status_code == expected, r.text
    return r.json()


def new_worker(studio: Studio, name: str = "Robot", pool: str = "default", **report: Any) -> Worker:
    created = studio.post("/workers", {"name": name, "pool": pool})
    registered = register(studio.api, created["registrationKey"])
    worker = Worker(studio.api, registered["workerId"], registered["secret"])
    worker.heartbeat(**report)
    return worker


def register_vendor(policy: dict[str, Any] | None = None, pool: str = "") -> dict[str, Any]:
    steps = [{"action": "fill", "selector": "#name", "value": "vendor + ' Ltd'"},
             {"action": "click", "selector": "#submit"},
             {"action": "expectText", "selector": "#result", "value": "'Registered'"},
             {"action": "extractText", "selector": "#reference", "name": "reference"}]
    return (Wf().arg("vendor", "STRING").out("reference", "STRING").var("page", "OBJECT", "{}").node("start", "start")
            .node("browse", "browserActions", policy, startUrl="'https://portal.example.test/vendors/new'", steps=steps,
                  browser="chrome", display="headless", pool=pool, resultVariable="page")
            .node("end", "end", outputs={"reference": "string(page.extracted.reference)"})
            .link("start>browse", "browse>end").as_map())


def start(studio: Studio, automation: str) -> str:
    execution_id: str = studio.start(automation, vendor="Acme")["id"]
    studio.run()
    return execution_id


def events(studio: Studio, worker: Worker) -> list[str]:
    return [e["event"] for e in studio.get(f"/workers/{worker.id}/events")]


def test_a_registered_worker_runs_a_browser_task_and_its_evidence_is_kept(studio: Studio, postgres: str) -> None:
    api = studio.api
    viewer = studio.with_role(VIEWER)
    studio.post("/workers", {"name": "nope"}, 403, viewer)
    studio.post("/workers", {"name": " "}, 400)
    studio.post("/workers", {"name": "x", "pool": "Not Valid"}, 400)

    # Registration: the key works once; only hashes are stored.
    created = studio.post("/workers", {"name": "Robot 1", "pool": "default"})
    assert created["worker"]["state"] == "PENDING_REGISTRATION"
    studio.post("/workers", {"name": "robot 1"}, 409)
    register(api, "wrk_reg_wrong", 401)
    registered = register(api, created["registrationKey"])
    register(api, created["registrationKey"], 401)
    w = Worker(api, registered["workerId"], registered["secret"])
    with psycopg.connect(postgres) as connection:
        stored = connection.execute("select secret_hash, registration_key_hash from worker_credential "
                                    "where worker_id = %s", [w.id]).fetchone()
    assert stored and len(stored[0]) == 64 and w.secret not in stored[0] and stored[1] is None

    # Worker credentials only work on worker endpoints, and user tokens do not work there.
    beat = {"agent": agent()}
    for headers in ({}, bearer(studio.admin), {"Authorization": f"Worker {w.id}.wrong"},
                    {"Authorization": "Worker nonsense"}, {"Authorization": f"Worker {uuid.uuid4()}.{w.secret}"}):
        assert api.client.post("/api/v1/worker/heartbeat", json=beat, headers=headers).status_code == 401
    assert api.client.get(studio.path("/workers"), headers=w.headers).status_code == 401
    outdated = w.post("/heartbeat", {"agent": agent(agentVersion="0.0.1")}, 400)
    assert outdated["type"].endswith(":agent-outdated")
    w.heartbeat()
    [listed] = studio.get("/workers", user=viewer)
    assert (listed["state"], listed["capabilities"]) == ("ONLINE", ["browser"])

    # The execution waits for a worker; the task carries evaluated values only.
    e = start(studio, studio.published("Register vendor", register_vendor()))
    assert studio.execution(e)["status"] == "RUNNING"
    task = w.claim()
    assert task["payload"]["steps"][0]["value"] == "Acme Ltd"
    assert task["payload"]["startUrl"] == "https://portal.example.test/vendors/new"
    assert w.claim() is None

    # Evidence only while running, PNG only, at most 5 MB.
    t = task["taskId"]
    assert w.evidence(t, PNG) == 409
    assert w.post(f"/tasks/{t}/start")["accepted"]
    assert w.evidence(t, b"not a png") == 400
    assert w.evidence(t, PNG + bytes(5 * 1024 * 1024)) == 400
    assert w.evidence(t, PNG, type_="application/pdf") == 415
    assert w.evidence(t, PNG) == 200
    assert w.evidence(t, b"opened the page", "LOG", "text/plain; charset=utf-8") == 200

    outputs = {"extracted": {"reference": "VEN-1042"}, "url": "https://portal.example.test/1042", "title": "Vendor"}
    assert w.result(t, outputs=outputs)["accepted"]
    assert not w.result(t)["accepted"]
    studio.run()
    done = studio.execution(e)
    assert (done["status"], done["outputs"]) == ("SUCCEEDED", {"reference": "VEN-1042"})
    kept = studio.get(f"/executions/{e}/evidence", user=viewer)
    assert [k["kind"] for k in kept] == ["SCREENSHOT", "LOG"] and len(kept[0]["sha256"]) == 64
    content = api.client.get(studio.path(f"/executions/{e}/evidence/{kept[0]['id']}/content"), headers=bearer(viewer))
    assert (content.headers["content-type"], content.content) == ("image/png", PNG)
    assert content.headers["cache-control"] == "no-store"
    [seen] = studio.get(f"/executions/{e}/worker-tasks", user=viewer)
    assert (seen["status"], seen["result"]["evidenceCount"]) == ("SUCCEEDED", 2)
    assert len(studio.get(f"/workers/{w.id}/tasks")) == 1
    assert {"CREATED", "REGISTERED", "TASK_ASSIGNED", "TASK_SUCCEEDED"} <= set(events(studio, w))

    # Evidence is immutable, even for the schema owner.
    with pytest.raises(psycopg.errors.RaiseException, match="immutable"):
        studio.owner("delete from execution_evidence where execution_id = %s", e)

    # Revoked workers are refused.
    assert studio.post(f"/workers/{w.id}/revoke", None, 200)["state"] == "REVOKED"
    w.post("/heartbeat", beat, 401)


def test_an_expired_lease_requeues_unstarted_tasks_and_makes_started_ones_unknown(studio: Studio) -> None:
    w = new_worker(studio)
    e = start(studio, studio.published("Register vendor", register_vendor()))
    # Claimed but never started: nothing was done, so the task is queued again.
    first = w.claim_id()
    studio.run(61)
    assert w.heartbeat(first)["abort"] == [first]
    second = w.begin()
    assert second == first
    assert "TASK_RETURNED" in events(studio, w)

    # Started, then the worker disappears: the outcome is unknown and never retried.
    studio.run(61)
    ended = studio.execution(e)
    assert (ended["status"], ended["error"]["code"]) == ("UNKNOWN", "OutcomeUnknown")
    assert "stopped reporting" in ended["error"]["message"]
    assert not w.result(second)["accepted"]
    w.heartbeat()
    assert w.claim() is None


def test_a_worker_that_restarts_does_not_keep_its_lost_task_alive(studio: Studio) -> None:
    w = new_worker(studio)
    e = start(studio, studio.published("Register vendor", register_vendor()))
    lost = w.begin()
    # Heartbeats that name the task keep it; the restarted program no longer runs it.
    studio.run(40)
    assert w.heartbeat(lost)["abort"] == []
    studio.run(40)
    assert studio.execution(e)["status"] == "RUNNING"
    w.heartbeat()
    studio.run(30)
    assert studio.execution(e)["status"] == "UNKNOWN"


def test_waiting_workers_are_sent_away_when_the_server_ends(studio: Studio) -> None:
    """Otherwise it could not end for up to 25 seconds, because it answers all open requests first."""
    worker, ending = new_worker(studio), studio.platform.ending
    asked = threading.Timer(0.7, ending.set)
    asked.start()
    begin = time.monotonic()
    try:
        assert worker.claim(20) is None
        assert time.monotonic() - begin < 5
    finally:
        asked.join()
        ending.clear()


def test_a_lost_worker_ends_an_execution_that_also_waits_for_an_approval(studio: Studio) -> None:
    w = new_worker(studio)
    definition = (Wf().arg("vendor", "STRING").node("start", "start").node("both", "parallel", branches=2)
                  .node("browse", "browserActions", startUrl="'https://portal.example.test/'", steps=[
                      {"action": "click", "selector": "#go"}], browser="chrome", display="headless")
                  .node("approve", "humanApproval", title="'Check'", assigneeRoleId=TENANT_ADMINISTRATOR)
                  .node("end", "end", outputs={})
                  .link("start>both", "both:branch-1>browse", "both:branch-2>approve", "both>end").as_map())
    e = start(studio, studio.published("Both", definition))
    assert studio.execution(e)["status"] == "WAITING_FOR_APPROVAL"
    w.begin()
    studio.run(61)
    assert studio.execution(e)["status"] == "UNKNOWN"
    assert studio.get("/approvals") == []


def test_failures_quarantine_cancellation_pools_and_maintenance(studio: Studio) -> None:
    w = new_worker(studio)
    policy = {"timeoutSeconds": 300, "retry": {"maxAttempts": 2, "initialIntervalSeconds": 0,
                                               "backoffCoefficient": 1.0}}
    automation = studio.published("Register vendor", register_vendor(policy))

    # Two infrastructure failures: the retries are used up and the error is a normal workflow error.
    e = start(studio, automation)
    for _ in range(2):
        w.result(w.begin(), "FAILED", code="WorkerInfrastructureFailure", infrastructure=True)
        studio.run()
    failed = studio.execution(e)
    assert (failed["status"], failed["error"]["code"]) == ("FAILED", "WorkerInfrastructureFailure")

    # The third consecutive infrastructure failure quarantines the worker.
    e = start(studio, automation)
    w.result(w.begin(), "FAILED", code="WorkerInfrastructureFailure", infrastructure=True)
    studio.run()
    quarantined = studio.get(f"/workers/{w.id}")
    assert quarantined["state"] == "QUARANTINED" and "3 consecutive" in quarantined["quarantineReason"]
    assert w.claim() is None
    assert studio.post(f"/workers/{w.id}/release", None, 200)["state"] == "ONLINE"

    # Cancelling the execution aborts the running task; its late result is ignored.
    t = w.begin()
    studio.post(f"/executions/{e}/cancel", {"reason": "test"}, 200)
    assert w.heartbeat(t)["abort"] == [t]
    assert not w.result(t)["accepted"]

    # Maintenance stops new claims.
    e = start(studio, automation)
    studio.post(f"/workers/{w.id}/maintenance", {"enabled": True}, 200)
    assert w.claim() is None
    studio.post(f"/workers/{w.id}/maintenance", {"enabled": False}, 200)

    # The activity's time limit cancels the task and fails the attempt; the retry fails too.
    t = w.begin()
    for _ in range(6):
        studio.clock.advance(timedelta(seconds=50))
        w.heartbeat(t)
    studio.run(1)
    assert w.heartbeat(t)["abort"] == [t]
    w.result(w.begin(), "FAILED", code="ExpectationFailed")
    studio.run()
    assert studio.execution(e)["error"]["code"] == "ExpectationFailed"

    # Tasks for another pool are not taken by this worker.
    start(studio, studio.published("Pool only", register_vendor(pool="finance")))
    assert w.claim() is None
    assert new_worker(studio, "Finance robot", "finance").claim() is not None


def test_simultaneous_claims_respect_slots_and_waiting_claims_get_new_work(studio: Studio) -> None:
    w = new_worker(studio, slots=2)
    automation = studio.published("Register vendor", register_vendor())
    for _ in range(4):
        start(studio, automation)
    with ThreadPoolExecutor(6) as threads:
        claimed = [t for t in threads.map(lambda _: w.claim(), range(6)) if t]
        assert len({t["taskId"] for t in claimed}) == len(claimed) == 2
        for task in claimed:
            w.post(f"/tasks/{task['taskId']}/start")
            w.result(task["taskId"], outputs={"extracted": {"reference": "1"}})
        for task in (w.claim(), w.claim()):
            w.post(f"/tasks/{task['taskId']}/start")
            w.result(task["taskId"], outputs={"extracted": {"reference": "1"}})
        # A claim that waits is answered soon after a task appears.
        waiting = threads.submit(w.claim, 20)
        time.sleep(0.3)
        assert not waiting.done()
        begin = time.monotonic()
        start(studio, automation)
        assert waiting.result(10) is not None
        assert time.monotonic() - begin < 5


def test_a_kept_browser_stays_on_its_worker_until_the_execution_ends(studio: Studio) -> None:
    def visit(name: str, url: str = "") -> dict[str, Any]:
        return {"session": name, "startUrl": url, "steps": [{"action": "click", "selector": "#next"}]}

    automation = studio.published("Two browsers", (
        Wf().node("start", "start").node("split", "parallel", branches=2)
        .node("one", "browserActions", **visit("a", "'https://a.test/'")).node("two", "browserActions", **visit("a"))
        .node("other", "browserActions", **visit("b", "'https://b.test/'")).node("end", "end")
        .link("start>split", "split:branch-1>one", "one>two", "split:branch-2>other", "split>end")).as_map())
    left, right = new_worker(studio, "Left"), new_worker(studio, "Right")
    execution: str = studio.start(automation)["id"]
    studio.run()
    first = left.claim()
    second = right.claim()
    assert [first["payload"]["session"], second["payload"]["session"]] == ["a", "b"]
    for worker, task in ((left, first["taskId"]), (right, second["taskId"])):
        worker.post(f"/tasks/{task}/start")
        worker.result(task)
    studio.run()
    assert right.claim() is None, "only the worker with the open browser can go on"
    last = left.claim()
    assert (last["payload"]["session"], last["payload"]["startUrl"]) == ("a", "")
    # The worker names its open browsers and learns which ones are no longer needed.
    kept = [f"{execution}:a", f"{uuid.uuid4()}:gone", "nonsense"]
    report = {"agent": agent(), "runningTaskIds": [last["taskId"]], "sessions": kept}
    assert left.post("/heartbeat", report)["endSessions"] == kept[1:]
    left.post(f"/tasks/{last['taskId']}/start")
    left.result(last["taskId"])
    studio.run()
    assert studio.execution(execution)["status"] == "SUCCEEDED"
    assert left.post("/heartbeat", {**report, "runningTaskIds": []})["endSessions"] == kept


def test_management_changes_are_recorded(studio: Studio, clock: MovableClock) -> None:
    w = new_worker(studio)
    path = f"/workers/{w.id}"
    version = studio.get(path)["version"]
    renamed = studio.patch(path, {"worker": {"name": "Robo", "pool": "finance"}, "version": version})
    assert (renamed["name"], renamed["pool"]) == ("Robo", "finance")
    studio.patch(path, {"worker": {"name": "Other"}, "version": version}, 409)
    assert studio.post(f"{path}/quarantine", {"reason": "odd results"}, 200)["quarantineReason"] == "odd results"
    studio.post(f"{path}/release", None, 200)
    # A new key lets the machine register again; the earlier secret then stops working.
    again = register(studio.api, studio.post(f"{path}/registration-key", None, 200)["registrationKey"])
    w.post("/heartbeat", {"agent": agent()}, 401)
    w.secret = again["secret"]
    w.heartbeat()
    clock.advance(timedelta(seconds=46))
    assert studio.get(path)["state"] == "OFFLINE"
    # Registration keys expire after an hour.
    late = studio.post(f"{path}/registration-key", None, 200)["registrationKey"]
    clock.advance(timedelta(seconds=3601))
    register(studio.api, late, 401)
    assert {"WORKER_CREATED", "WORKER_REGISTERED", "WORKER_UPDATED", "WORKER_QUARANTINED", "WORKER_RELEASED",
            "WORKER_REGISTRATION_KEY_ISSUED"} <= set(studio.audited())


def test_workers_and_their_tasks_are_isolated_between_tenants(studio: Studio, api: Api) -> None:
    other = Studio(api, studio.platform, studio.clock, studio.owner_url)
    mine = new_worker(studio)
    new_worker(other)
    e = start(other, other.published("Register vendor", register_vendor()))
    # A worker of one tenant must not see the other's tasks.
    assert mine.claim() is None
    assert len(studio.get("/workers")) == 1
    other.get(f"/executions/{e}/evidence", 404, studio.admin)
    theirs = other.owner("select id from worker_task where tenant_id = %s", other.id)[0]
    mine.post(f"/tasks/{theirs}/start", expected=404)
    db = studio.platform.db
    for table in ("worker", "worker_event", "worker_task", "execution_evidence"):
        with TenantContext.run_as(uuid.UUID(studio.id)):
            assert db.scalar(f"select count(*) from {table} where tenant_id = :t", t=uuid.UUID(other.id)) == 0, table
