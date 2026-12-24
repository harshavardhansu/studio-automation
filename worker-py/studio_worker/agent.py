"""The worker loop (ADR-0007): heartbeats, claiming tasks for each slot, running them, uploading
evidence and reporting results. Stops gracefully: no new claims, and running tasks may finish
within the grace period."""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from studio_worker.control_plane import ApiError, ControlPlane
from studio_worker.results import Context, Credential, CredentialUnavailable, Evidence, Result

log = logging.getLogger("studio-worker")
CLAIM_SECONDS = 20

Runner = Callable[[dict[str, Any], Context], Result]
# Tests a connection: whether it works, and a message for people.
Checker = Callable[[dict[str, Any], Callable[[], Credential]], tuple[bool, str]]


class Agent:
    """``report`` describes the worker. It is asked before every heartbeat, because its abilities change:
    desktop tasks need an unlocked session. ``runners``: what this worker can run, by task type.
    ``sessions``: browsers kept open; the control plane says when their executions are over."""

    def __init__(self, control_plane: ControlPlane, report: Callable[[], dict[str, Any]],
                 runners: Mapping[str, Runner], *,
                 checker: Checker = lambda *_: (False, "This worker has no connectors."),
                 sessions: Callable[[], list[str]] = list, end_sessions: Callable[[list[str]], None] = lambda _: None,
                 heartbeat_interval: float = 10, grace: float = 60, report_for: float = 120) -> None:
        self._control_plane = control_plane
        self._report = report
        self._runners = runners
        self._checker = checker
        self._sessions = sessions
        self._end_sessions = end_sessions
        self._heartbeat_interval = heartbeat_interval
        self._grace = grace
        self._report_for = report_for
        self._running: dict[str, threading.Event] = {}
        self._stopping = threading.Event()

    def run(self) -> None:
        """Works until ``stop`` is called. Raises ApiError if the control plane refuses this worker."""
        try:
            self._heartbeat()
        except ApiError as e:
            if e.status in (400, 401):
                raise
            log.warning("First heartbeat failed: %s", e)
        except httpx.HTTPError as e:
            log.warning("First heartbeat failed: %s", e)
        beat = threading.Thread(target=self._heartbeats, name="heartbeat", daemon=True)
        beat.start()
        report = self._report()
        slots = [threading.Thread(target=self._slot, name=f"slot-{i}", daemon=True)
                 for i in range(1, report["slots"] + 1)]
        for slot in slots:
            slot.start()
        log.info("Worker running with %d slot(s), capabilities %s", len(slots), report["capabilities"])
        while not self._stopping.wait(1):  # short waits, so Windows delivers Ctrl+C
            pass
        log.info("Stopping: no new tasks; waiting up to %g s for %d running task(s)", self._grace, len(self._running))
        # Heartbeats go on meanwhile, so the control plane does not give the running tasks up.
        deadline = time.monotonic() + self._grace
        while self._running and time.monotonic() < deadline:
            time.sleep(0.1)
        if self._running:
            log.warning("Grace period over; unfinished tasks will be reported UNKNOWN by the control plane")

    def stop(self) -> None:
        self._stopping.set()

    def _heartbeats(self) -> None:
        while True:
            time.sleep(self._heartbeat_interval)
            try:
                self._heartbeat()
            except Exception as e:
                log.warning("Heartbeat failed: %s", e)

    def _heartbeat(self) -> None:
        response = self._control_plane.heartbeat(self._report(), list(self._running), self._sessions())
        if ended := response.get("endSessions"):
            self._end_sessions(ended)
        for task_id in response.get("abort", []):
            cancelled = self._running.get(task_id)
            if cancelled and not cancelled.is_set():
                log.info("Task %s was cancelled by the control plane", task_id)
                cancelled.set()
        for check in response.get("connectionChecks", []):
            threading.Thread(target=self._check, args=(check["id"], check["payload"]), name="connection-check",
                             daemon=True).start()
        for question in response.get("questions", []):
            threading.Thread(target=self._ask, args=(question["id"], question["payload"]), name="question",
                             daemon=True).start()

    def _check(self, check_id: str, payload: dict[str, Any]) -> None:
        """Tests a connection. Runs beside the slots, so a busy worker still answers."""
        begin = time.monotonic()
        try:
            works, message = self._checker(payload, lambda: _credential(self._control_plane.check_credential, check_id))
            self._control_plane.check_result(check_id, works, message, int((time.monotonic() - begin) * 1000))
            log.info("Connection test %s: %s", check_id, "OK" if works else "FAILED")
        except Exception as e:
            log.warning("Connection test %s could not be reported: %s", check_id, e)

    def _ask(self, question_id: str, payload: dict[str, Any]) -> None:
        """A question of the platform's assistants to a language model. Changes nothing, so it runs beside
        the slots, and a lost answer only means asking again."""
        try:
            result = self._runners[str(payload["type"])](payload, Context(lambda: False, lambda: _credential(
                self._control_plane.question_credential, question_id)))
            self._control_plane.question_result(question_id, result.body())
            log.info("Question %s: %s", question_id, result.body()["status"])
        except Exception as e:
            log.warning("Question %s could not be answered: %s", question_id, e)

    def _slot(self) -> None:
        while not self._stopping.is_set():
            try:
                task = self._control_plane.claim(CLAIM_SECONDS)
                if task and self._stopping.is_set():
                    # Not started, so nothing was done: its lease expires and another worker takes it.
                    return
                if task:
                    self._execute(task)
            except Exception as e:
                log.warning("Claiming or running a task failed: %s", e)
                self._stopping.wait(5)

    def _execute(self, task: dict[str, Any]) -> None:
        task_id, payload = task["taskId"], task["payload"]
        cancelled = self._running[task_id] = threading.Event()
        self._control_plane.trace(task_id, task.get("traceParent"))
        try:
            started = self._control_plane.start(task_id)
            if not started.get("accepted"):
                log.info("Task %s not started: %s", task_id, started.get("message"))
                return
            log.info("Task %s '%s' started", task_id, task["label"])
            begin = time.monotonic()
            result = self._run(task, payload, cancelled)
            evidence = list(result.evidence)
            if result.log:
                evidence.append(Evidence("LOG", "worker-log", "\n".join(result.log).encode()))
            for item in evidence:
                try:
                    self._control_plane.evidence(task_id, item.kind, item.name, item.content)
                except (ApiError, httpx.HTTPError) as e:
                    log.warning("Evidence '%s' for task %s was not stored: %s", item.name, task_id, e)
            response = self._send_result(task_id, result.body())
            log.info("Task %s %s in %.1f s%s%s", task_id, result.body()["status"], time.monotonic() - begin,
                     f": {result.error_message}" if result.error_message else "",
                     "" if response.get("accepted") else f" (not used: {response.get('message')})")
        finally:
            del self._running[task_id]
            self._control_plane.trace(task_id, None)

    def _run(self, task: dict[str, Any], payload: dict[str, Any], cancelled: threading.Event) -> Result:
        task_id = task["taskId"]
        runner = self._runners.get(str(payload.get("type")))
        if runner is None:
            return Result(error_code="UnsupportedTask",
                          error_message=f"This worker cannot run task type '{payload.get('type')}'.")
        try:
            return runner(payload, Context(cancelled.is_set, lambda: _credential(
                self._control_plane.credential, task_id), lambda: self._control_plane.document(task_id),
                task["executionId"]))
        except Exception as e:
            log.exception("The task ended with an unexpected error")
            return Result(error_code="WorkerInfrastructureFailure", infrastructure_failure=True,
                          error_message=f"The worker failed: {type(e).__name__}: {e}"[:500])

    def _send_result(self, task_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Repeats the report while the control plane is unreachable: a lost report would make a
        finished task UNKNOWN. Reporting twice is safe, because only the first one counts."""
        deadline, pause = time.monotonic() + self._report_for, 1.0
        while True:
            try:
                return self._control_plane.result(task_id, body)
            except (ApiError, httpx.HTTPError) as e:
                if isinstance(e, ApiError) and e.status == 400 and body["errorCode"] != "ResultRefused":
                    # For example too large. The work is done, so say so instead of leaving it open.
                    body = Result(error_code="ResultRefused", error_message="The task ran, but the control plane "
                                  f"refused its result: {str(e)[:500]}", unknown=body["status"] == "UNKNOWN").body()
                    continue
                if (isinstance(e, ApiError) and e.status < 500) or time.monotonic() + pause > deadline:
                    raise
                log.warning("Reporting task %s failed, trying again in %g s: %s", task_id, pause, e)
                time.sleep(pause)
                pause = min(pause * 2, 15)


def _credential(fetch: Callable[[str], dict[str, Any]], item_id: str) -> Credential:
    try:
        c = fetch(item_id)
    except (ApiError, httpx.HTTPError) as e:
        raise CredentialUnavailable(f"The control plane did not provide the credential: {str(e)[:300]}") from None
    return Credential(c["type"], c["headerName"], c["allowedHosts"], c["values"], c.get("tokenUrl"), c.get("scope"))
