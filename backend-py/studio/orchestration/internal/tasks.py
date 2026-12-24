"""The durable task queue (``engine_task``). One row per kind and subject: requesting a task that
already exists moves its due time instead of adding a duplicate.

Tasks for an execution are only changed by transactions that hold the execution's row lock, so a
request for an advance can never be overwritten by a concurrent advance.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from studio.shared.db import Database

Kind = Literal["ADVANCE", "TIMEOUT", "FIRE_TRIGGER", "DISPATCH_QUEUE", "WORKER_LEASE", "MONITOR", "RETENTION"]


@dataclass(frozen=True)
class Task:
    id: UUID
    kind: Kind
    tenant_id: UUID
    subject_id: UUID
    attempts: int
    due_at: datetime


class EngineTasks:
    def __init__(self, db: Database) -> None:
        self._db = db

    def request_by(self, kind: Kind, tenant_id: UUID, subject_id: UUID, due: datetime, priority: int) -> None:
        """Ensures the task is due no later than ``due``; an earlier due time is kept."""
        self._db.execute("""
            insert into engine_task (kind, tenant_id, subject_id, due_at, priority, updated_at)
            values (:k, :t, :s, :d, :p, :d)
            on conflict (kind, subject_id) do update
               set due_at = least(engine_task.due_at, excluded.due_at), priority = excluded.priority,
                   updated_at = excluded.updated_at""", k=kind, t=tenant_id, s=subject_id, d=due, p=priority)

    def schedule(self, kind: Kind, tenant_id: UUID, subject_id: UUID, due: datetime, priority: int) -> None:
        """Sets the due time exactly; for the transaction that holds the subject's lock."""
        self._db.execute("""
            insert into engine_task (kind, tenant_id, subject_id, due_at, priority, updated_at)
            values (:k, :t, :s, :d, :p, now())
            on conflict (kind, subject_id) do update
               set due_at = excluded.due_at, priority = excluded.priority, updated_at = now()""",
                         k=kind, t=tenant_id, s=subject_id, d=due, p=priority)

    def cancel(self, kind: Kind, subject_id: UUID) -> None:
        self._db.execute("delete from engine_task where kind = :k and subject_id = :s", k=kind, s=subject_id)

    def claim(self, node: UUID, now: datetime, lease_until: datetime, limit: int) -> list[Task]:
        """Leases due tasks that no live node holds, highest priority first."""
        rows = self._db.all("""
            with due as (
                select id from engine_task
                 where due_at <= :now and (lease_until is null or lease_until < :now)
                 order by priority desc, due_at
                 limit :n
                 for update skip locked)
            update engine_task t set lease_owner = :node, lease_until = :until, updated_at = :now
              from due where t.id = due.id
            returning t.id, t.kind, t.tenant_id, t.subject_id, t.attempts, t.due_at""",
                            now=now, n=limit, node=node, until=lease_until)
        return [Task(**r) for r in rows]

    def release(self, task_id: UUID, node: UUID) -> None:
        """Gives a processed task back, if it still exists; its due time is what processing set."""
        self._db.execute("""
            update engine_task set lease_owner = null, lease_until = null, attempts = 0, last_error = null,
                   updated_at = now()
             where id = :id and lease_owner = :node""", id=task_id, node=node)

    def drop(self, task_id: UUID) -> None:
        self._db.execute("delete from engine_task where id = :id", id=task_id)

    def failed(self, task_id: UUID, node: UUID, error: str, retry_at: datetime) -> None:
        self._db.execute("""
            update engine_task set lease_owner = null, lease_until = null, attempts = attempts + 1, last_error = :e,
                   due_at = greatest(due_at, :retry), updated_at = now()
             where id = :id and lease_owner = :node""", id=task_id, node=node, e=error, retry=retry_at)

    def release_node(self, node: UUID) -> None:
        self._db.execute("update engine_task set lease_owner = null, lease_until = null where lease_owner = :id",
                         id=node)

    def release_dead_nodes(self, heartbeat_before: datetime) -> int:
        """Releases the leases of nodes that stopped or sent no heartbeat, so others take over at once."""
        return self._db.execute("""
            update engine_task set lease_owner = null, lease_until = null, updated_at = now()
             where lease_owner in (select id from engine_node
                                    where heartbeat_at < :before or stopped_at is not null)""",
                                before=heartbeat_before)
