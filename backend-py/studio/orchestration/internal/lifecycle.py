"""Loads executions and moves them through the lifecycle."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from studio.controlcenter import AutomationDirectory
from studio.orchestration.api import ExecutionFinished, ExecutionStatus
from studio.orchestration.internal import worker_waits
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared import telemetry
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.events import EventBus, Settled
from studio.workflow import json_safe, to_json

# The engine acting on its own: timers, retries, recovery.
ENGINE = Actor(None, "engine")
Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


def jsonb(value: Any) -> str | None:
    """Text for a ``jsonb`` parameter. Decimals stay decimals; NaN and infinity become text."""
    return None if value is None else to_json(json_safe(value), plain_numbers=True)


def error_info(code: str, message: str, node_id: str | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, **({"nodeId": node_id} if node_id else {})}


@dataclass(frozen=True)
class Execution:
    """One execution as stored."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    automation_id: UUID
    automation_version_id: UUID
    version_number: int
    definition_hash: str
    environment_id: UUID | None
    status: ExecutionStatus
    trigger_type: str
    trigger_id: UUID | None
    work_item_id: UUID | None
    rerun_of: UUID | None
    chain_depth: int
    priority: int
    inputs: dict[str, Any]
    outputs: dict[str, Any] | None
    error: dict[str, Any] | None
    snapshot: dict[str, Any]
    paused: bool
    run_as_user_id: UUID | None
    created_by: UUID | None
    created_at: datetime
    queued_at: datetime | None
    started_at: datetime | None
    ended_at: datetime | None
    deadline_at: datetime | None
    updated_at: datetime
    replays: int
    next_step_seq: int
    trace_parent: str | None
    hold_reason: str | None
    purged_at: datetime | None


EXECUTION_COLUMNS = ", ".join(f.name for f in fields(Execution))


def to_execution(row: dict[str, Any]) -> Execution:
    return Execution(**{**row, "status": ExecutionStatus(row["status"])})


@dataclass(frozen=True)
class ExecutionEnding:
    """Published before ``ExecutionFinished`` and before the audit entry, for work queues only.

    Writing an audit entry locks the tenant's audit chain. A queue that is being dispatched holds
    its own task row while it writes audit entries, so an ending execution must ask for that row
    before it takes the audit lock; the other order could deadlock.
    """

    execution: Execution
    error_message: str | None


class ExecutionLifecycle:
    """Every status change is checked against ``ExecutionStatus.can_move_to``, written to
    ``execution_transition`` and, for creation, ends and operator actions, to the audit chain, all in
    the caller's transaction."""

    def __init__(self, db: Database, clock: Clock, tasks: EngineTasks, audit: AuditPublisher, events: EventBus,
                 directory: AutomationDirectory) -> None:
        self._db = db
        self.now = clock
        self._tasks = tasks
        self._audit = audit
        self._events = events
        self._directory = directory

    def find(self, execution_id: UUID) -> Execution | None:
        return self._select(execution_id, "")

    def get(self, execution_id: UUID) -> Execution:
        execution = self.find(execution_id)
        if execution is None:
            raise LookupError(f"Execution {execution_id} does not exist")
        return execution

    def lock(self, execution_id: UUID) -> Execution | None:
        """Every change to an execution and its tasks happens under this row lock."""
        assert self._db.in_transaction()
        return self._select(execution_id, " for update")

    def _select(self, execution_id: UUID, suffix: str) -> Execution | None:
        row = self._db.optional(f"select {EXECUTION_COLUMNS} from execution where tenant_id = :t and id = :id{suffix}",
                                t=TenantContext.require(), id=execution_id)
        return to_execution(row) if row else None

    def transition(self, e: Execution, to: ExecutionStatus, reason: str, actor: Actor = ENGINE) -> Execution:
        assert self._db.in_transaction()
        if not e.status.can_move_to(to):
            raise RuntimeError(f"Execution {e.id} cannot move from {e.status} to {to}")
        # One statement for the change, its history and the new state: this happens several times per execution.
        return to_execution(self._db.one(f"""
            with moved as (
                update execution
                   set status = :s, updated_at = :now, version = version + 1,
                       queued_at = case when :s = 'QUEUED' then :now else queued_at end,
                       started_at = case when :s = 'RUNNING' and started_at is null then :now else started_at end,
                       ended_at = case when :terminal then :now else ended_at end
                 where id = :id returning {EXECUTION_COLUMNS}),
            noted as (
                insert into execution_transition (tenant_id, execution_id, from_status, to_status, reason,
                                                  actor_user_id, actor_label, occurred_at)
                values (:t, :id, :from, :s, :reason, :uid, :label, :now))
            select * from moved""", s=to, now=self.now(), terminal=to.terminal, id=e.id, t=e.tenant_id, reason=reason,
                                         uid=actor.user_id, label=actor.label, **{"from": e.status}))

    def note(self, e: Execution, reason: str, actor: Actor) -> None:
        """Records something that does not change the status, such as a pause."""
        self._history(e, e.status, reason, actor, self.now())

    def _history(self, e: Execution, to: ExecutionStatus, reason: str, actor: Actor, at: datetime) -> None:
        self._db.execute("""
            insert into execution_transition (tenant_id, execution_id, from_status, to_status, reason, actor_user_id,
                                              actor_label, occurred_at)
            values (:t, :e, :from, :to, :reason, :uid, :label, :at)""",
                         t=e.tenant_id, e=e.id, to=to, reason=reason, uid=actor.user_id, label=actor.label, at=at,
                         **{"from": e.status})

    def finish(self, e: Execution, to: ExecutionStatus, reason: str, actor: Actor = ENGINE, *,
               outputs: Mapping[str, Any] | None = None, error: Mapping[str, Any] | None = None) -> Execution:
        """Ends the execution: result, pending waits and worker tasks cancelled, engine tasks removed,
        audit entry and events, which queues and completion triggers react to in this transaction."""
        assert to.terminal
        self._db.execute("""
            update execution set outputs = cast(:o as jsonb), error = cast(:err as jsonb) where id = :id""",
                         o=jsonb(outputs), err=jsonb(error), id=e.id)
        ended = self.transition(e, to, reason, actor)
        if cancelled := self._db.scalars("""
                update execution_wait set status = 'CANCELLED'
                 where tenant_id = :t and execution_id = :e and status = 'PENDING' returning id""",
                                         t=e.tenant_id, e=e.id):
            self._events.publish(Settled(e.tenant_id, cancelled))
        worker_waits.cancel_for_execution(self._db, e.id, self.now())
        self._tasks.cancel("ADVANCE", e.id)
        self._tasks.cancel("TIMEOUT", e.id)
        message = str(error["message"]) if error else None
        self._events.publish(ExecutionEnding(ended, message))
        self._audit.record(actor, f"EXECUTION_{to}", "execution", e.id, {
            "automationId": str(e.automation_id), "versionNumber": e.version_number, "status": to,
            **({"errorCode": str(error["code"])} if error else {})})
        self._events.publish(ExecutionFinished(e.tenant_id, e.id, e.automation_id, self.automation_name(e),
                                               e.version_number, to, message, e.run_as_user_id))
        self._db.after_commit(lambda: self._measure(ended))
        return ended

    @staticmethod
    def _measure(e: Execution) -> None:
        assert e.ended_at is not None
        kind = {"studio.status": str(e.status), "studio.trigger": e.trigger_type}
        telemetry.EXECUTIONS.add(1, kind)
        telemetry.EXECUTION_TIME.record((e.ended_at - e.created_at).total_seconds(), kind)
        telemetry.completed("execution", e.trace_parent, e.created_at, e.ended_at,
                            e.status != ExecutionStatus.SUCCEEDED, tenant_id=str(e.tenant_id), execution_id=str(e.id),
                            automation_id=str(e.automation_id), version=e.version_number, status=str(e.status))

    def automation_name(self, e: Execution) -> str:
        automation = self._directory.automation(e.automation_id)
        return automation.name if automation else "Automation"
