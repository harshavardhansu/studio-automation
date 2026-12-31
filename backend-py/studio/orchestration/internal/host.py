"""The engine's ``ExecutionHost`` for one replay (ADR-0006)."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from studio.connections import ConnectionDirectory
from studio.documents import DocumentDirectory, MachineReading
from studio.orchestration.internal import worker_waits
from studio.orchestration.internal.lifecycle import Execution, error_info, jsonb
from studio.shared.db import Database
from studio.shared.models import iso_instant
from studio.workflow import WaitRequest

# Parts of a review's request that are stored with the document instead of with the wait.
_READING = frozenset(["kind", "read", "ai", "notes", "reference"])


class NonDeterminism(Exception):
    """A replay asked for a wait that an earlier one had given up: the history no longer fits."""


@dataclass(frozen=True)
class Services:
    """What waits need from other modules."""

    connections: ConnectionDirectory
    documents: DocumentDirectory


@dataclass
class Wait:
    id: UUID
    wait_key: str
    kind: str
    status: str
    due_at: datetime | None
    resolution: dict[str, Any] | None


class DurableHost:
    """Answers waits from the execution's stored waits, registers new ones, and resolves timers,
    deadlines and approval timeouts whose time has come. Used inside the advancing transaction,
    which holds the execution's row lock."""

    def __init__(self, db: Database, execution: Execution, now: datetime, services: "Services") -> None:
        self._db = db
        self._execution = execution
        self._now = now
        self._services = services
        self._requested: set[str] = set()
        self.new_approvals: list[UUID] = []
        self.closed: list[UUID] = []
        self._waits = {row["wait_key"]: Wait(**row) for row in db.all("""
            select id, wait_key, kind, status, due_at, resolution from execution_wait
             where tenant_id = :t and execution_id = :e""", t=execution.tenant_id, e=execution.id)}

    def wait(self, request: WaitRequest) -> dict[str, Any] | None:
        self._requested.add(request.key)
        wait = self._waits.get(request.key)
        if wait is None:
            return self._register(request)
        if wait.kind != request.kind:
            raise NonDeterminism(f"Wait '{request.key}' was a {wait.kind} and is now a {request.kind}.")
        if wait.status == "CANCELLED":
            if wait.kind == "DEADLINE":
                return None
            raise NonDeterminism(
                f"The execution asked again for {wait.kind.lower()} '{request.label}' ({request.key}), which an "
                "earlier run of it had cancelled. The stored history no longer matches the workflow.")
        if wait.status == "PENDING" and wait.due_at and wait.due_at <= self._now:
            wait.resolution = {"decision": "TIMED_OUT", "comment": "", "decidedBy": "engine"} \
                if wait.kind == "APPROVAL" else {"firedAt": iso_instant(self._now)}
            wait.status = "RESOLVED"
            self._db.execute("""
                update execution_wait set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now
                 where id = :id and status = 'PENDING'""", r=jsonb(wait.resolution), now=self._now, id=wait.id)
            self.closed.append(wait.id)
        return wait.resolution

    def release(self, key: str) -> None:
        wait = self._waits.get(key)
        if wait and wait.status == "PENDING":
            self._cancel(wait)

    def _register(self, request: WaitRequest) -> dict[str, Any] | None:
        e, now = self._execution, self._now
        due = now + timedelta(seconds=request.delay_seconds) if request.delay_seconds > 0 else None
        resolution = self._immediate(request)
        immediate = resolution is not None
        status = "RESOLVED" if immediate else "PENDING"
        person = request.kind in ("APPROVAL", "REVIEW")
        role = request.details.get("assigneeRoleId") if person else None
        details = {k: v for k, v in request.details.items() if request.kind != "REVIEW" or k not in _READING}
        wait_id = self._db.scalar("""
            insert into execution_wait (tenant_id, execution_id, wait_key, kind, node_id, label, status, due_at,
                                        request, resolution, created_at, resolved_at, assignee_role_id)
            values (:t, :e, :k, :kind, :node, :label, :s, :due, cast(:req as jsonb), cast(:res as jsonb), :now,
                    :resolved, :role)
            returning id""", t=e.tenant_id, e=e.id, k=request.key, kind=request.kind, node=request.node_id,
                                  label=request.label, s=status, due=due,
                                  req=jsonb({**details, "delaySeconds": request.delay_seconds}),
                                  res=jsonb(resolution), now=now, resolved=now if immediate else None,
                                  role=UUID(role) if role else None)
        self._waits[request.key] = Wait(wait_id, request.key, request.kind, status, due, resolution)
        if person and not immediate:
            self.new_approvals.append(wait_id)
        if request.kind == "WORKER" and not immediate:
            worker_waits.create(self._db, e, request, now)
        return resolution

    def _immediate(self, request: WaitRequest) -> dict[str, Any] | None:
        """The answer of a wait that need not wait at all."""
        connection = request.details.get("connectionId")
        if request.kind == "TIMER" and request.delay_seconds <= 0:
            return {"firedAt": iso_instant(self._now)}
        if request.kind == "WORKER" and connection:
            problem = self._services.connections.budget_problem(UUID(connection))
            if problem:
                return {"status": "FAILED", "outputs": {}, "workerName": "the platform",
                        "error": error_info("BudgetExceeded", problem)}
        if request.kind == "REVIEW":
            d, task = request.details, request.details["workerTaskId"]
            return self._services.documents.record(MachineReading(
                UUID(d["documentId"]), self._execution.id, UUID(task) if task else None, d["kind"], d["read"], d["ai"],
                d["notes"], d["reference"], d["review"]))
        return None

    def _cancel(self, wait: Wait) -> None:
        self._db.execute("update execution_wait set status = 'CANCELLED' where id = :id and status = 'PENDING'",
                         id=wait.id)
        self.closed.append(wait.id)
        wait.status = "CANCELLED"
        if wait.kind == "WORKER":
            worker_waits.cancel_for_wait(self._db, self._execution.id, wait.wait_key, self._now)

    def cancel_unrequested(self) -> None:
        """Cancels pending waits this replay did not ask for: the path that needed them has moved on."""
        for wait in self.pending():
            if wait.wait_key not in self._requested:
                self._cancel(wait)

    def pending(self) -> list[Wait]:
        return [w for w in self._waits.values() if w.status == "PENDING"]
