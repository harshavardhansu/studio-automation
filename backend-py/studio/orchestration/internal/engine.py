"""The engine node (ADR-0006): claims due tasks with leases, processes each inside its tenant's
context, and records heartbeats so other nodes can take over the leases of a node that died. Any
number of nodes may run against the same database.

A task whose node dies is processed again by another node. Every handler is safe to repeat, because it
works under the subject's row lock and decides from stored state.
"""

import logging
import socket
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from uuid import UUID

from psycopg.errors import DeadlockDetected

from studio.orchestration.internal.lifecycle import Clock
from studio.orchestration.internal.tasks import EngineTasks, Kind, Task
from studio.shared import telemetry
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.settings import EngineSettings

log = logging.getLogger(__name__)
MAX_RETRY_DELAY = 300


class Engine:
    """``handlers`` process a task's subject; ``on_advance_failed`` counts failed advances and tells
    whether to give up. ``workers`` bounds the database connections the engine uses at once."""

    def __init__(self, db: Database, tasks: EngineTasks, clock: Clock, settings: EngineSettings,
                 handlers: Mapping[Kind, Callable[[UUID], None]], on_advance_failed: Callable[[UUID, str], bool],
                 node_id: UUID, workers: int) -> None:
        self.node_id = node_id
        self._db = db
        self._tasks = tasks
        self._now = clock
        self._settings = settings
        self._handlers = handlers
        self._on_advance_failed = on_advance_failed
        self._workers = ThreadPoolExecutor(workers, "engine")
        self._stopping = threading.Event()
        self._loop: threading.Thread | None = None
        self._last_heartbeat: datetime | None = None

    def start(self) -> None:
        if not self._settings.enabled:
            log.info("The orchestration engine is disabled in this process (STUDIO_ENGINE_ENABLED=false)")
            return
        self._heartbeat(force=True)
        self._loop = threading.Thread(target=self._run, name="engine-loop", daemon=True)
        self._loop.start()
        log.info("Orchestration engine node %s started", self.node_id)

    def stop(self) -> None:
        """Finishes the tasks in progress and hands back the rest."""
        self._stopping.set()
        if self._loop:
            self._loop.join(30)
        self._workers.shutdown()
        if self._last_heartbeat:
            self._db.execute("update engine_node set stopped_at = now() where id = :id", id=self.node_id)
            self._tasks.release_node(self.node_id)

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                self._heartbeat()
                if self._process_batch() == 0:
                    self._stopping.wait(self._settings.poll_interval)
            except Exception:
                log.exception("Engine loop error; continuing")
                self._stopping.wait(self._settings.poll_interval * 4)

    def _heartbeat(self, force: bool = False) -> None:
        now = self._now()
        if self._last_heartbeat is None:
            self._db.execute("""
                insert into engine_node (id, host, started_at, heartbeat_at) values (:id, :h, :now, :now)""",
                             id=self.node_id, h=socket.gethostname(), now=now)
        elif force or now >= self._last_heartbeat + timedelta(seconds=self._settings.heartbeat_interval):
            self._db.execute("update engine_node set heartbeat_at = :now where id = :id", now=now, id=self.node_id)
        else:
            return
        self._last_heartbeat = now
        released = self._tasks.release_dead_nodes(now - timedelta(seconds=self._settings.node_timeout))
        if released:
            log.warning("Released %d task lease(s) held by engine nodes without a heartbeat", released)

    def _process_batch(self) -> int:
        """Claims and processes one batch of due tasks; returns how many were claimed."""
        now = self._now()
        claimed = self._tasks.claim(self.node_id, now, now + timedelta(seconds=self._settings.lease),
                                    self._settings.batch_size)
        for done in [self._workers.submit(self._process, task) for task in claimed]:
            try:
                done.result()
            except Exception:
                log.exception("Task processing failed unexpectedly")
        return len(claimed)

    def run_due_tasks(self) -> int:
        """Processes due tasks until none is left, for tests and operators. Safe while the loop runs."""
        self._heartbeat(force=True)
        total = 0
        for _ in range(200):
            count = self._process_batch()
            if count == 0:
                break
            total += count
        return total

    def _process(self, task: Task) -> None:
        kind, begin = {"studio.kind": task.kind}, time.perf_counter()
        telemetry.ENGINE_DELAY.record(max(0, (self._now() - task.due_at).total_seconds()), kind)
        with TenantContext.run_as(task.tenant_id), telemetry.span(
                f"engine {task.kind.lower()}", self._trace_parent(task), tenant_id=str(task.tenant_id),
                subject_id=str(task.subject_id), attempt=task.attempts + 1):
            self._attempt(task)
        telemetry.ENGINE_TASK.record(time.perf_counter() - begin, kind)

    def _trace_parent(self, task: Task) -> str | None:
        """Work on an execution belongs to the trace of the request that created it."""
        if task.kind not in ("ADVANCE", "TIMEOUT") or not telemetry.enabled():
            return None
        found: str | None = self._db.scalar("select trace_parent from execution where id = :id", id=task.subject_id)
        return found

    def _attempt(self, task: Task) -> None:
        try:
            self._handle(task)
            self._tasks.release(task.id, self.node_id)
        except Exception as e:
            telemetry.failed(e)
            message = f"{type(e).__name__}: {e}"[:2000]
            log.warning("Engine task %s for %s failed (attempt %d)", task.kind, task.subject_id, task.attempts + 1,
                        exc_info=True)
            if task.kind == "ADVANCE" and self._give_up(task, message):
                self._tasks.drop(task.id)
                return
            delay = min(MAX_RETRY_DELAY, 2 ** min(task.attempts + 1, 20))
            self._tasks.failed(task.id, self.node_id, message, self._now() + timedelta(seconds=delay))

    def _handle(self, task: Task) -> None:
        for _ in range(2):
            try:
                self._handlers[task.kind](task.subject_id)
                return
            except DeadlockDetected:  # rolled back as a whole, so it can run again at once
                log.info("Engine task %s for %s met a deadlock; running it again", task.kind, task.subject_id)
        self._handlers[task.kind](task.subject_id)

    def _give_up(self, task: Task, message: str) -> bool:
        try:
            return self._on_advance_failed(task.subject_id, message)
        except Exception:
            log.exception("Could not record the engine failure of execution %s", task.subject_id)
            return False


def new_node_id() -> UUID:
    return uuid.uuid4()
