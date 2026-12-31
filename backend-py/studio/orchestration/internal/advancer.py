"""Advances executions (ADR-0006).

Each advance is one transaction holding the execution's row lock: it replays the published definition
from the start against the stored waits, persists the steps and logs it reached, and either ends the
execution or records what it waits for and when the engine should look at it again. Callers establish
the execution's tenant context.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from studio.controlcenter import AutomationDirectory
from studio.identity import MemberDirectory
from studio.orchestration.api import ApprovalRequested, ExecutionStatus
from studio.orchestration.internal.factory import ExecutionFactory
from studio.orchestration.internal.host import DurableHost, NonDeterminism, Services
from studio.orchestration.internal.lifecycle import Execution, ExecutionLifecycle, error_info, jsonb
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.db import Database
from studio.shared.events import EventBus, Settled
from studio.shared.models import iso_instant
from studio.workflow import Options, Trace, content_hash, read_definition, run

# Step variables larger than this are stored as a size marker instead of their values.
MAX_STEP_VARIABLES = 32_768


class Advancer:
    def __init__(self, db: Database, lifecycle: ExecutionLifecycle, factory: ExecutionFactory, tasks: EngineTasks,
                 directory: AutomationDirectory, members: MemberDirectory, events: EventBus, services: Services,
                 max_attempts: int) -> None:
        self._db = db
        self._lifecycle = lifecycle
        self._factory = factory
        self._tasks = tasks
        self._directory = directory
        self._members = members
        self._events = events
        self._services = services
        self._max_attempts = max_attempts

    def run(self, execution_id: UUID, node: UUID) -> None:
        if self._dispatch(execution_id, node):
            self._advance(execution_id)

    def _dispatch(self, execution_id: UUID, node: UUID) -> bool:
        """QUEUED to DISPATCHED, committed on its own so the hand-over to an engine node is visible
        even if the node dies while running the execution. False if there is nothing to advance."""
        with self._db.tx():
            e = self._lifecycle.lock(execution_id)
            if e is None or e.status.terminal or e.paused:
                # Resuming a paused execution asks for a new advance.
                self._tasks.cancel("ADVANCE", execution_id)
                return False
            if e.status == ExecutionStatus.QUEUED:
                self._lifecycle.transition(e, ExecutionStatus.DISPATCHED, f"Dispatched to engine node {node}")
            return True

    def _advance(self, execution_id: UUID) -> None:
        with self._db.tx():
            e = self._lifecycle.lock(execution_id)
            if e is None or e.status.terminal or e.paused:
                self._tasks.cancel("ADVANCE", execution_id)
                return
            now = self._lifecycle.now()
            version = self._directory.version_by_id(e.automation_version_id)
            if version is None:
                self._review(e, "DefinitionMissing", "The published version this execution runs is gone.",
                             "Published version missing")
                return
            definition = read_definition(version.definition)
            if content_hash(definition) != e.definition_hash:
                self._review(e, "DefinitionChanged",
                             "The stored definition no longer matches the hash recorded when the execution started.",
                             "Definition hash mismatch")
                return
            if e.status == ExecutionStatus.DISPATCHED:
                e = self._lifecycle.transition(e, ExecutionStatus.RUNNING, "Running")
                if timeout := definition.settings.timeout_seconds:
                    deadline = now + timedelta(seconds=timeout)
                    self._db.execute("update execution set deadline_at = :d where id = :id", d=deadline, id=e.id)
                    self._tasks.schedule("TIMEOUT", e.tenant_id, e.id, deadline, 100)
            environment = self._factory.environment(e.snapshot, e)
            host = DurableHost(self._db, e, now, self._services)
            try:
                trace = run(definition, e.inputs, environment, Options(
                    e.environment_id, host=host, about={"id": str(e.id), "startedAt": iso_instant(e.created_at)}))
            except NonDeterminism as problem:
                self._review(e, "NonDeterminism", str(problem), "Replay did not match the stored history")
                return
            if environment.changed:
                self._db.execute("update execution set snapshot = cast(:s as jsonb) where id = :id",
                                 s=jsonb(environment.snapshot), id=e.id)
            next_seq = self._persist(e, trace, now)
            self._db.execute("""
                update execution set replays = replays + 1, engine_attempts = 0, next_step_seq = :n where id = :id""",
                             n=next_seq, id=e.id)
            if trace.status == "COMPLETED":
                self._lifecycle.finish(e, ExecutionStatus.SUCCEEDED, "Completed", outputs=trace.outputs)
            elif trace.error:
                failure = trace.error
                # A worker lost during a step: the target system may have changed (ADR-0007).
                end = ExecutionStatus.UNKNOWN if failure.code == "OutcomeUnknown" else ExecutionStatus.FAILED
                self._lifecycle.finish(e, end, f"{failure.code}: {failure.message}",
                                       error=error_info(failure.code, failure.message, failure.node_id))
            else:
                self._suspend(e, trace, host)
            if host.closed:
                self._events.publish(Settled(e.tenant_id, host.closed))

    def _review(self, e: Execution, code: str, message: str, reason: str) -> None:
        self._lifecycle.finish(e, ExecutionStatus.NEEDS_REVIEW, reason, error=error_info(code, message))

    def _suspend(self, e: Execution, trace: Trace, host: DurableHost) -> None:
        host.cancel_unrequested()
        pending = host.pending()
        if any(w.kind in ("APPROVAL", "REVIEW") for w in pending):
            target = ExecutionStatus.WAITING_FOR_APPROVAL
        elif any("#retry" in w.wait_key for w in pending):
            target = ExecutionStatus.RETRYING
        else:
            target = ExecutionStatus.RUNNING
        if target != e.status:
            reason = next((s.detail for s in trace.steps if s.status == "WAITING" and s.detail), "Waiting")
            self._lifecycle.transition(e, target, reason)
        due = min((w.due_at for w in pending if w.due_at), default=None)
        if due:
            self._tasks.schedule("ADVANCE", e.tenant_id, e.id, due, e.priority)
        else:
            self._tasks.cancel("ADVANCE", e.id)
        if host.new_approvals:
            self._announce(e, host.new_approvals)

    def _announce(self, e: Execution, approvals: list[UUID]) -> None:
        for row in self._db.all("""
                select id, kind, assignee_role_id as role, request->>'title' as title from execution_wait
                 where id = any(:ids) and status = 'PENDING'""", ids=approvals):
            approvers = self._members.role_holders(row["role"], e.workspace_id) if row["role"] else []
            self._events.publish(ApprovalRequested(e.tenant_id, row["id"], e.id, self._lifecycle.automation_name(e),
                                                   row["title"] or "", approvers, row["kind"] == "REVIEW"))

    def _persist(self, e: Execution, trace: Trace, now: datetime) -> int:
        """Stores the steps the replay reached and new log entries. Finished steps never change.
        Returns the next free step number."""
        stored = {row["step_key"]: row for row in self._db.all(
            "select step_key, seq, status from execution_step where tenant_id = :t and execution_id = :e",
            t=e.tenant_id, e=e.id)}
        next_seq = e.next_step_seq
        seq_by_key: dict[str, int] = {}
        steps: list[dict[str, Any]] = []
        for s in trace.steps:
            if s.key in seq_by_key:
                continue
            old = stored.get(s.key)
            if old:
                seq_by_key[s.key] = old["seq"]
                if old["status"] in ("COMPLETED", "FAILED", "SKIPPED"):
                    continue
            else:
                seq_by_key[s.key] = next_seq
                next_seq += 1
            variables = jsonb(s.variables) or "{}"
            if len(variables) > MAX_STEP_VARIABLES:
                variables = jsonb({"_truncated": True, "_bytes": len(variables)}) or "{}"
            steps.append({
                "t": e.tenant_id, "e": e.id, "k": s.key, "seq": seq_by_key[s.key], "depth": s.depth, "wf": s.workflow,
                "node": s.node_id, "type": s.node_type, "label": s.label, "status": s.status, "ctx": s.context,
                "port": s.port, "detail": s.detail, "vars": variables, "dur": s.duration_micros, "now": now,
                "err": jsonb(error_info(s.error.code, s.error.message, s.error.node_id)) if s.error else None})
        if steps:
            self._db.execute_many("""
                insert into execution_step (tenant_id, execution_id, step_key, seq, depth, workflow, node_id, node_type,
                                            label, status, context, port, detail, variables, error, duration_micros,
                                            started_at, updated_at)
                values (:t, :e, :k, :seq, :depth, :wf, :node, :type, :label, :status, :ctx, :port, :detail,
                        cast(:vars as jsonb), cast(:err as jsonb), :dur, :now, :now)
                on conflict (execution_id, step_key) do update
                   set status = excluded.status, port = excluded.port, detail = excluded.detail,
                       variables = excluded.variables, error = excluded.error,
                       duration_micros = excluded.duration_micros, updated_at = excluded.updated_at""", steps)
        if trace.logs:
            self._db.execute_many("""
                insert into execution_log (tenant_id, execution_id, step_key, seq, depth, node_id, level, message,
                                           logged_at)
                values (:t, :e, :k, :seq, :depth, :node, :level, :msg, :now)
                on conflict (execution_id, step_key) do nothing""", [
                {"t": e.tenant_id, "e": e.id, "k": entry.key, "seq": seq_by_key.get(entry.key, 0), "depth": entry.depth,
                 "node": entry.node_id, "level": entry.level, "msg": entry.message, "now": now}
                for entry in trace.logs])
        return next_seq

    def timeout(self, execution_id: UUID) -> None:
        """The execution's overall time limit has passed."""
        with self._db.tx():
            e = self._lifecycle.lock(execution_id)
            self._tasks.cancel("TIMEOUT", execution_id)
            if e is None or e.status.terminal:
                return
            if e.deadline_at and e.deadline_at > self._lifecycle.now():
                self._tasks.schedule("TIMEOUT", e.tenant_id, e.id, e.deadline_at, 100)
                return
            self._lifecycle.finish(e, ExecutionStatus.TIMED_OUT, "Time limit reached", error=error_info(
                "ExecutionTimedOut", "The execution did not finish within the workflow's time limit."))

    def failed(self, execution_id: UUID, message: str) -> bool:
        """An advance raised an error. After ``max_attempts`` in a row the execution needs review.
        True if the engine should not try again."""
        with self._db.tx():
            e = self._lifecycle.lock(execution_id)
            if e is None or e.status.terminal:
                return True
            attempts = self._db.scalar("""
                update execution set engine_attempts = engine_attempts + 1 where id = :id returning engine_attempts""",
                                       id=e.id)
            if attempts < self._max_attempts:
                return False
            self._review(e, "EngineFailure", f"The engine failed to advance this execution {attempts} times: {message}",
                         "Engine failures")
            return True
