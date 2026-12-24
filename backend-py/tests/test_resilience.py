"""Connections that rest while they fail, and a limit for open executions (ADR-0020)."""

from datetime import datetime, timedelta
from typing import Any

import pytest

from studio.secrets.internal.vault import VaultSecretStore
from tests.conftest import Studio
from tests.test_connections import SQL, body, credential, finish, workflow  # noqa: F401 - fixture
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_workforce import Worker, new_worker
from tests.wf import Wf


class Outage:
    """A connection with many waiting tasks and a worker that can take several."""

    def __init__(self, studio: Studio, credential_id: str, tasks: int = 14) -> None:
        self.studio = studio
        self.path = f"/connections/{studio.post('/connections', body(credential_id))['id']}"
        self.w = new_worker(studio, capabilities=[SQL], slots=10)
        automation = studio.published("Read", workflow().as_map())
        self.executions = [studio.start(automation, id=n)["id"] for n in range(tasks)]
        studio.run()

    def take(self) -> str | None:
        task = self.w.claim()
        if task is None:
            return None
        self.w.post(f"/tasks/{task['taskId']}/start")
        return str(task["taskId"])

    def fail(self, task: str | None, code: str = "ConnectionFailed") -> None:
        assert task
        assert self.w.result(task, "FAILED", code=code)["accepted"]

    def wait(self, seconds: float) -> dict[str, Any]:
        self.studio.clock.advance(timedelta(seconds=seconds))
        beat: dict[str, Any] = self.w.heartbeat(capabilities=[SQL], slots=10)
        return beat

    @property
    def view(self) -> dict[str, Any]:
        found: dict[str, Any] = self.studio.get(self.path)
        return found

    def waits_for(self) -> set[str]:
        """What the tasks that nobody has yet say about themselves."""
        return {t["waitsFor"] for e in self.executions for t in self.studio.get(f"/executions/{e}/worker-tasks")
                if t["status"] == "QUEUED"}

    def rest(self) -> float:
        """How many seconds the connection still rests."""
        until = datetime.fromisoformat(self.view["restsUntil"])
        return (until - self.studio.clock()).total_seconds()


@pytest.fixture
def outage(studio: Studio, store: VaultSecretStore, credential: str) -> Outage:  # noqa: F811
    return Outage(studio, credential)


def test_a_connection_that_keeps_failing_rests_and_is_tried_carefully(outage: Outage) -> None:
    for _ in range(4):
        outage.fail(outage.take())
    assert (outage.view["failuresInRow"], outage.view["restsUntil"], outage.view["checking"]) == (4, None, False)
    outage.fail(outage.take())
    assert outage.view["failuresInRow"] == 5 and 25 < outage.rest() <= 30
    assert outage.view["checking"], "a test was asked for, so that people hear about it"
    # The other tasks wait. Nothing fails.
    assert outage.take() is None
    outage.studio.run()
    states = [outage.studio.execution(e)["status"] for e in outage.executions]
    assert (states.count("FAILED"), states.count("RUNNING")) == (5, 9)
    assert outage.waits_for() == {"The connection 'erp' rests, because it failed several times in a row."}

    # After the rest one task tries; the others still wait. The rest doubles when it fails too.
    [check] = outage.wait(31)["connectionChecks"]
    trial = outage.take()
    assert trial and outage.take() is None
    assert ["One task at a time" in reason for reason in outage.waits_for()] == [True]
    outage.fail(trial)
    assert outage.view["failuresInRow"] == 6 and 55 < outage.rest() <= 60
    finish(outage.w, check, "FAILED", "still down")
    assert outage.view["failuresInRow"] == 6 and outage.view["health"] == "FAILED"

    # One that gets through opens the connection for all.
    outage.wait(61)
    trial = outage.take()
    assert trial and outage.w.result(trial, outputs={"rows": [{"n": 1}]})["accepted"]
    assert (outage.view["failuresInRow"], outage.view["restsUntil"]) == (0, None)
    assert all([outage.take() for _ in range(7)]) and outage.take() is None


def test_only_failures_to_reach_the_system_count(outage: Outage) -> None:
    for _ in range(4):
        outage.fail(outage.take())
    outage.fail(outage.take(), "SqlError")  # the database answered
    assert outage.view["failuresInRow"] == 0
    # Tasks that ran at the same time do not make the rest longer.
    together = [outage.take() for _ in range(9)]
    for task in together:
        outage.fail(task)
    assert outage.view["failuresInRow"] == 5 and 25 < outage.rest() <= 30


def test_a_successful_test_or_new_settings_end_the_rest(outage: Outage, credential: str) -> None:  # noqa: F811
    for _ in range(5):
        outage.fail(outage.take())
    assert outage.take() is None
    [check] = outage.wait(1)["connectionChecks"]
    finish(outage.w, check)
    assert outage.view["restsUntil"] is None
    for _ in range(5):
        outage.fail(outage.take())
    assert outage.take() is None
    outage.studio.patch(outage.path, {"version": 0, "connection": body(credential, description="moved")})
    assert outage.view["failuresInRow"] == 0 and outage.take()


def test_the_longest_rest_is_a_quarter_of_an_hour(outage: Outage) -> None:
    for _ in range(5):
        outage.fail(outage.take())
    rests = []
    for _ in range(7):
        outage.wait(outage.rest() + 1)
        outage.fail(outage.take())
        rests.append(round(outage.rest() / 30) * 30)
    assert rests == [60, 120, 240, 480, 900, 900, 900]


def waiting() -> dict[str, Any]:
    return (Wf().arg("item", "ANY", required=False).node("start", "start").node("wait", "delay", seconds="3600")
            .node("end", "end").link("start>wait", "wait>end").as_map())


def test_a_tenant_cannot_open_executions_without_end(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(studio.platform.executions._factory, "_most_open", 3)
    automation = studio.published("Wait", waiting())
    first = [studio.start(automation) for _ in range(3)]
    refused = studio.post("/executions", {"automationId": automation}, 429)
    assert refused["type"].endswith(":too-many-executions") and "3 executions are open" in refused["detail"]
    # A repeat of an earlier request still gets its answer.
    studio.post(f"/executions/{first[0]['id']}/cancel", {}, 200)
    body_ = {"automationId": automation, "inputs": {}}
    assert studio.start_with_key("k1", body_).status_code == 201
    assert studio.start_with_key("k1", body_).status_code == 200
    assert studio.start_with_key("k2", body_).status_code == 429

    # Items of a queue wait; a schedule says why it did not start anything.
    queue = studio.post("/queues", {"name": "Q", "automationId": automation, "versionNumber": 1, "itemArgument": "item",
                                    "maxConcurrency": 5, "maxAttempts": 1, "retryInitialSeconds": 0,
                                    "retryBackoff": 2})["id"]
    item = studio.post(f"/queues/{queue}/items", {"payload": {"n": 1}})["id"]
    fire = (studio.clock() + timedelta(seconds=20)).isoformat()
    trigger = studio.post("/triggers", {"automationId": automation, "versionNumber": 1, "name": "Once",
                                        "kind": "SCHEDULE", "scheduleType": "ONCE", "runAt": fire})["id"]
    studio.run()
    assert studio.item(item)["status"] == "NEW"
    assert "executions are open" in next(q for q in studio.get("/queues") if q["id"] == queue)["blocked"]
    studio.run(21)
    assert "executions are open" in studio.get(f"/triggers/{trigger}/events")[0]["detail"]
    studio.post(f"/executions/{first[1]['id']}/cancel", {}, 200)
    studio.run(16)
    assert studio.item(item)["status"] == "IN_PROGRESS"


def test_workers_have_no_influence_on_connections_of_others(outage: Outage, studio: Studio) -> None:
    """The rest belongs to one connection. Another connection to the same system keeps working."""
    studio.post("/connections", body(studio.get("/credentials")[0]["id"], name="erp2"))
    for _ in range(5):
        outage.fail(outage.take())
    assert outage.take() is None
    studio.start(studio.published("Other", workflow(connection="erp2").as_map()), id=1)
    studio.run()
    other: Worker = outage.w
    task = other.claim()
    assert task and task["payload"]["connection"]["name"] == "erp2"
