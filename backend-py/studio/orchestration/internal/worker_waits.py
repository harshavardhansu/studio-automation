"""The engine's side of worker tasks: queued and cancelled with the wait they belong to, inside the
transaction that advances the execution. ``worker_tasks`` holds the workers' side."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from studio.shared.db import Database
from studio.workflow import WaitRequest, json_safe, to_json

if TYPE_CHECKING:
    from studio.orchestration.internal.lifecycle import Execution


def create(db: Database, e: "Execution", request: WaitRequest, now: datetime) -> None:
    d = request.details
    db.execute("""
        insert into worker_task (tenant_id, execution_id, wait_key, node_id, label, capability, pool, interactive,
                                 priority, payload, status, created_at, connection_id, operations_per_minute,
                                 session)
        values (:t, :e, :k, :node, :label, :cap, :pool, :interactive, :p, cast(:payload as jsonb), 'QUEUED', :now,
                cast(:connection as uuid), :rate, :session)
        on conflict (execution_id, wait_key) do nothing""",
               t=e.tenant_id, e=e.id, k=request.key, node=request.node_id, label=request.label, cap=d["capability"],
               pool=d.get("pool") or None, interactive=d.get("interactive") is True, p=e.priority,
               connection=d.get("connectionId"), rate=d.get("operationsPerMinute"), session=d["task"].get("session"),
               payload=to_json(json_safe(d["task"]), plain_numbers=True), now=now)


_CANCEL = """
    update worker_task set status = 'CANCELLED', cancel_requested = true, finished_at = :now, lease_until = null
     where execution_id = :e and status in ('QUEUED', 'ASSIGNED', 'RUNNING')"""


def cancel_for_wait(db: Database, execution_id: UUID, wait_key: str, now: datetime) -> None:
    db.execute(_CANCEL + " and wait_key = :k", now=now, e=execution_id, k=wait_key)


def cancel_for_execution(db: Database, execution_id: UUID, now: datetime) -> None:
    db.execute(_CANCEL, now=now, e=execution_id)
