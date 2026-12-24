"""The worker loop against a scripted control plane, the stored registration, and secret protection."""

import json
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from studio_worker import dpapi, main
from studio_worker.agent import Agent
from studio_worker.config import WorkerConfig
from studio_worker.control_plane import ApiError, ControlPlane
from studio_worker.results import Context, CredentialUnavailable, Evidence, Result

REPORT = {"capabilities": ["browser"], "slots": 1}


class Server:
    """Hands out the given tasks and records what the worker sends."""

    def __init__(self, *tasks: dict[str, Any], result_failures: int = 0) -> None:
        self.tasks = list(tasks)
        self.result_failures = result_failures
        self.calls: list[tuple[str, Any]] = []
        self.traces: list[tuple[str, str | None]] = []
        self.abort: list[str] = []
        self.refuse_outputs = self.no_credential = False
        self.checks: list[dict[str, Any]] = []
        self.questions: list[dict[str, Any]] = []
        self.checked = threading.Event()
        self.finished = threading.Event()
        self.plane = ControlPlane("http://control", "w1", "secret")
        self.plane._http = httpx.Client(base_url=self.plane._http.base_url, headers=self.plane._http.headers,
                                        transport=httpx.MockTransport(self.answer))

    def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Worker w1.secret"
        name = request.url.path.rsplit("/", 1)[1]
        is_json = request.headers.get("content-type") == "application/json"
        self.calls.append((name, json.loads(request.content) if is_json else request.content))
        self.traces.append((name, request.headers.get("traceparent")))
        if name == "claim":
            if self.tasks:
                return httpx.Response(200, json=self.tasks.pop(0))
            time.sleep(0.02)
            return httpx.Response(204)
        if name == "credential":
            return httpx.Response(409) if self.no_credential else httpx.Response(200, json={
                "type": "BEARER_TOKEN", "headerName": None, "allowedHosts": ["a.test"], "values": {"token": "geheim"}})
        if name == "heartbeat":
            checks, self.checks = self.checks, []
            questions, self.questions = self.questions, []
            return httpx.Response(200, json={"abort": self.abort, "connectionChecks": checks, "questions": questions})
        if ("/connection-checks/" in request.url.path or "/questions/" in request.url.path) and name == "result":
            self.checked.set()
            return httpx.Response(204)
        if name == "result":
            if self.refuse_outputs and json.loads(request.content)["outputs"]:
                return httpx.Response(400, json={"detail": "too large"})
            if self.result_failures:
                self.result_failures -= 1
                return httpx.Response(503)
            self.finished.set()
        return httpx.Response(200, json={"accepted": True})

    def sent(self, name: str) -> list[Any]:
        return [body for call, body in self.calls if call == name]


def work(server: Server, runner: Callable[..., Result], **settings: Any) -> None:
    """Runs an agent until the first result is reported."""
    agent = Agent(server.plane, lambda: REPORT, {"browser": runner}, heartbeat_interval=0.05, **settings)
    thread = threading.Thread(target=agent.run, daemon=True)
    thread.start()
    assert server.finished.wait(10)
    agent.stop()
    thread.join(5)
    assert not thread.is_alive()


def task(type_: str = "browser") -> dict[str, Any]:
    return {"taskId": "t1", "executionId": "e1", "label": "Register", "payload": {"type": type_}}


def test_a_task_is_started_run_and_reported_with_its_evidence() -> None:
    server = Server(task())
    work(server, lambda payload, context: Result({"n": 1}, evidence=[Evidence("SCREENSHOT", "final", b"png")],
                                                   log=["a", "b"]))
    names = [name for name, _ in server.calls if name not in ("heartbeat", "claim")]
    assert names == ["start", "evidence", "evidence", "result"]
    assert server.sent("evidence") == [b"png", b"a\nb"]
    assert server.sent("result") == [{"status": "SUCCEEDED", "outputs": {"n": 1}, "errorCode": None,
                                      "errorMessage": None, "infrastructureFailure": False}]


def test_requests_about_a_task_belong_to_its_trace() -> None:
    parent = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    server = Server({**task(), "traceParent": parent})
    work(server, lambda payload, context: Result({"n": 1}, evidence=[Evidence("SCREENSHOT", "final", b"png")]))
    traces = dict(server.traces)
    assert {traces[name] for name in ("start", "evidence", "result")} == {parent}
    assert traces["claim"] is None and traces["heartbeat"] is None


def test_the_worker_reports_how_its_machine_is_doing(tmp_path: Path) -> None:
    machine = main.describe(tmp_path / "not-there-yet", 1, "unattended")["machine"]
    assert 0 <= machine["cpuPercent"] <= 100 and 0 < machine["memoryPercent"] <= 100 and machine["diskFreeMb"] > 0


def test_running_tasks_are_reported_and_cancelled_on_request() -> None:
    server = Server(task())
    server.abort = ["t1", "unknown"]

    def runner(payload: Any, context: Context) -> Result:
        deadline = time.monotonic() + 5
        while not context.cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)
        return Result(error_code="Cancelled" if context.cancelled() else "NotCancelled")

    work(server, runner)
    assert {"agent": REPORT, "runningTaskIds": ["t1"], "sessions": []} in server.sent("heartbeat")
    assert server.sent("result")[0]["errorCode"] == "Cancelled"


def test_a_result_is_reported_again_until_the_control_plane_answers() -> None:
    server = Server(task(), result_failures=1)
    work(server, lambda payload, context: Result({"n": 1}))
    assert len(server.sent("result")) == 2


def test_a_refused_result_is_reported_as_a_failure() -> None:
    server = Server(task())
    server.refuse_outputs = True
    work(server, lambda payload, context: Result({"n": 1}))
    assert [r["errorCode"] for r in server.sent("result")] == [None, "ResultRefused"]


def test_runners_get_the_credential_of_their_task() -> None:
    seen: list[Any] = []

    def runner(payload: Any, context: Context) -> Result:
        try:
            seen.append(context.credential())
        except CredentialUnavailable as e:
            seen.append(str(e))
        return Result()

    work(Server(task()), runner)
    refused = Server(task())
    refused.no_credential = True
    work(refused, runner)
    assert seen[0].values == {"token": "geheim"} and "geheim" not in repr(seen[0])
    assert "did not provide the credential: HTTP 409" in seen[1]


def test_connections_are_tested_even_while_the_only_slot_is_busy() -> None:
    server, seen = Server(task()), []
    server.checks = [{"id": "c1", "payload": {"connector": "sql"}}]

    def checker(payload: dict[str, Any], credential: Callable[[], Any]) -> tuple[bool, str]:
        seen.append((payload, credential().values))
        return False, "no route"

    work(server, lambda payload, context: Result({"answered": server.checked.wait(5)}), checker=checker)
    assert seen == [({"connector": "sql"}, {"token": "geheim"})]
    results = server.sent("result")
    assert (results[0]["status"], results[0]["message"]) == ("FAILED", "no route")
    assert results[1]["outputs"] == {"answered": True}


def test_unknown_task_types_and_crashing_runners_are_failures() -> None:
    server = Server(task("telepathy"))
    work(server, lambda payload, context: Result())
    assert server.sent("result")[0]["errorCode"] == "UnsupportedTask"

    def crash(payload: Any, context: Any) -> Result:
        raise KeyError("bug")

    server = Server(task())
    work(server, crash)
    assert (server.sent("result")[0]["errorCode"], server.sent("result")[0]["infrastructureFailure"]) == (
        "WorkerInfrastructureFailure", True)


def test_stopping_lets_the_running_task_finish() -> None:
    server, begun = Server(task()), threading.Event()

    def slow(payload: Any, context: Any) -> Result:
        begun.set()
        time.sleep(1.5)
        return Result({"done": True})

    agent = Agent(server.plane, lambda: REPORT, {"browser": slow}, heartbeat_interval=0.05)
    thread = threading.Thread(target=agent.run, daemon=True)
    thread.start()
    assert begun.wait(5)
    agent.stop()
    thread.join(10)
    assert server.finished.is_set() and not thread.is_alive()


def test_a_refused_worker_does_not_start() -> None:
    plane = ControlPlane("http://control", "w1", "wrong")
    plane._http = httpx.Client(base_url="http://control", transport=httpx.MockTransport(lambda _: httpx.Response(401)))
    with pytest.raises(ApiError, match="HTTP 401"):
        Agent(plane, lambda: REPORT, {}).run()


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI exists only on Windows")
def test_the_stored_registration_keeps_the_secret_encrypted(tmp_path: Path) -> None:
    config = WorkerConfig("http://control", "w1", "t1", "Robot", "default", dpapi.protect("wrk_geheim-ü"))
    file = config.save(tmp_path / "home")
    assert "geheim" not in file.read_text(encoding="utf-8") and "protected_secret" not in repr(config)
    assert dpapi.unprotect(WorkerConfig.load(tmp_path / "home").protected_secret) == "wrk_geheim-ü"
    with pytest.raises(OSError, match="Windows account"):
        dpapi.unprotect("AAAA")
    with pytest.raises(FileNotFoundError, match="not registered yet"):
        WorkerConfig.load(tmp_path)


def test_questions_are_answered_beside_the_tasks() -> None:
    """Even while every slot is busy, and with the credential of the question."""
    server = Server()
    server.questions = [{"id": "q1", "payload": {"type": "browser", "inputs": {"system": "Rules"}}},
                        {"id": "q2", "payload": {"type": "nothing this worker knows"}}]
    seen: list[str] = []

    def runner(payload: dict[str, Any], context: Context) -> Result:
        seen.append(context.credential().values["token"])
        return Result({"answer": payload["inputs"]["system"]}, usage=[{"model": "m"}])

    agent = Agent(server.plane, lambda: REPORT, {"browser": runner}, heartbeat_interval=0.05)
    thread = threading.Thread(target=agent.run, daemon=True)
    thread.start()
    assert server.checked.wait(10)
    agent.stop()
    thread.join(5)
    [sent] = server.sent("result")
    assert seen == ["geheim"] and (sent["status"], sent["outputs"]) == ("SUCCEEDED", {"answer": "Rules"})
    assert sent["usage"] == [{"model": "m"}]
