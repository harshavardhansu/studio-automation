"""Executions for people: start, inspect and operate (cancel, pause, resume, re-run)."""

from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.orchestration.api import ExecutionResult, ExecutionStatus, ExecutionStory
from studio.orchestration.internal.factory import ExecutionFactory, Request, plain_json
from studio.orchestration.internal.idempotency import Idempotency
from studio.orchestration.internal.lifecycle import (
    EXECUTION_COLUMNS,
    Execution,
    ExecutionLifecycle,
    error_info,
    to_execution,
)
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import ApiError, bad_request, conflict, not_found
from studio.shared.models import ApiModel, Page, Timestamp, safe_paging

START_SCOPE = "execution.start"
MOST_COUNTED = 10_000  # entries of a list; a longer one takes longer to count than to read


class StartRequest(ApiModel):
    automation_id: UUID
    version_number: Annotated[int, Field(ge=1)] | None = None
    environment_id: UUID | None = None
    inputs: dict[str, Any] | None = None
    priority: Annotated[int, Field(ge=0, le=100)] | None = None


class ExecutionView(ApiModel):
    id: UUID
    workspace_id: UUID
    automation_id: UUID
    automation_name: str
    version_number: int
    environment_id: UUID | None
    environment_name: str | None
    status: ExecutionStatus
    trigger_type: str
    trigger_id: UUID | None
    work_item_id: UUID | None
    rerun_of: UUID | None
    chain_depth: int
    priority: int
    paused: bool
    inputs: dict[str, Any]
    outputs: dict[str, Any] | None
    error: dict[str, Any] | None
    run_as_user_id: UUID | None
    created_by: UUID | None
    created_at: Timestamp
    queued_at: Timestamp | None
    started_at: Timestamp | None
    ended_at: Timestamp | None
    deadline_at: Timestamp | None
    updated_at: Timestamp
    replays: int
    trace_parent: str | None
    hold_reason: str | None
    purged_at: Timestamp | None
    duration_millis: int | None
    allowed_actions: list[str]


class TransitionView(ApiModel):
    from_status: str | None
    to_status: str
    reason: str
    actor: str
    occurred_at: Timestamp


class WaitView(ApiModel):
    id: UUID
    key: str
    kind: str
    node_id: str
    label: str
    status: str
    due_at: Timestamp | None
    request: dict[str, Any]
    resolution: dict[str, Any] | None
    created_at: Timestamp
    resolved_at: Timestamp | None


class ExecutionDetail(ApiModel):
    execution: ExecutionView
    transitions: list[TransitionView]
    waits: list[WaitView]


class StepView(ApiModel):
    seq: int
    key: str
    depth: int
    workflow: str
    node_id: str
    node_type: str
    label: str
    status: str
    context: str
    port: str | None
    detail: str | None
    variables: dict[str, Any]
    error: dict[str, Any] | None
    duration_micros: int
    started_at: Timestamp
    updated_at: Timestamp


class LogView(ApiModel):
    seq: int
    depth: int
    node_id: str
    level: str
    message: str
    logged_at: Timestamp


class ExecutionSummary(ApiModel):
    active: int = 0
    waiting_for_approval: int = 0
    succeeded_24h: Annotated[int, Field(alias="succeeded24h")] = 0
    failed_24h: Annotated[int, Field(alias="failed24h")] = 0
    needs_review: int = 0


class ExecutionService:
    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 directory: AutomationDirectory, factory: ExecutionFactory, lifecycle: ExecutionLifecycle,
                 tasks: EngineTasks) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._directory = directory
        self._factory = factory
        self._lifecycle = lifecycle
        self._tasks = tasks
        self._idempotency = Idempotency(db)

    # Start

    def start(self, r: StartRequest, idempotency_key: str | None) -> tuple[ExecutionView, bool]:
        """The execution, and whether this request created it (False: a repeat with the same key)."""
        with self._db.tx():
            user = self._current_user.get()
            automation = self._directory.automation(r.automation_id)
            if automation is None:
                raise not_found("Automation")
            self._access.require(Permission.EXECUTION_RUN, automation.workspace_id)
            request_hash = ""
            if idempotency_key is not None:
                body = r.model_dump(mode="json", by_alias=True)
                request_hash = self._idempotency.hash(plain_json(body, "The inputs"))
                existing = self._idempotency.lookup(START_SCOPE, idempotency_key, request_hash)
                if existing:
                    return self._view(self._lifecycle.get(existing)), False
            number = r.version_number or self._directory.latest_published_version(automation.id)
            if number is None:
                raise conflict("This automation has no published version to run.")
            if self._directory.version(automation.id, number) is None:
                raise not_found(f"Version {number}")
            self._require_room()
            e, _ = self._factory.create(Request(
                automation.id, number, "MANUAL", user.id, user.actor, environment_id=r.environment_id,
                inputs=r.inputs or {}, priority=50 if r.priority is None else r.priority, created_by=user.id))
            if idempotency_key is not None:
                self._idempotency.remember(START_SCOPE, idempotency_key, request_hash, e.id)
            return self._view(e), True

    def _require_room(self) -> None:
        if full := self._factory.full():
            raise ApiError(429, "too-many-executions", "Too many open executions", full)

    def launch(self, automation_id: UUID, version_number: int, environment_id: UUID, inputs: dict[str, Any]) -> UUID:
        return self.start(StartRequest(automation_id=automation_id, version_number=version_number,
                                       environment_id=environment_id, inputs=inputs), None)[0].id

    def launch_for(self, member_id: UUID, by: str, automation_id: UUID, version_number: int,
                   environment_id: UUID | None, inputs: dict[str, Any], key: str) -> UUID:
        with self._db.tx():
            return self._factory.create(Request(
                automation_id, version_number, "ALERT", member_id, Actor(None, by), environment_id=environment_id,
                inputs=inputs, trigger_key=key))[0].id

    def outcome(self, execution_id: UUID) -> ExecutionResult:
        e = self._lifecycle.get(execution_id)
        took = (e.ended_at - e.started_at).total_seconds() if e.ended_at and e.started_at else None
        return ExecutionResult(e.id, e.status, e.outputs, e.error, took)

    # Read

    def search(self, automation_id: UUID | None, statuses: list[str], workspace_id: UUID | None, page: int,
               size: int) -> Page[ExecutionView]:
        scope = self._access.scope(Permission.EXECUTION_READ)
        page, size = safe_paging(page, size)
        if any(s not in ExecutionStatus.__members__ for s in statuses):
            raise bad_request("Unknown execution status.")
        if scope.is_empty or (workspace_id is not None and not scope.includes(workspace_id)):
            return Page(items=[], page=page, size=size, total_items=0)
        where = " from execution where tenant_id = :t"
        params: dict[str, Any] = {"t": TenantContext.require()}
        if not scope.all_workspaces:
            where += " and workspace_id = any(:scope)"
            params["scope"] = list(scope.workspace_ids)
        for column, value in {"workspace_id": workspace_id, "automation_id": automation_id}.items():
            if value is not None:
                where += f" and {column} = :{column}"
                params[column] = value
        if statuses:
            where += " and status = any(:statuses)"
            params["statuses"] = statuses
        with self._db.tx(readonly=True):
            total = self._db.scalar(f"select count(*) from (select 1 {where} limit {MOST_COUNTED}) x", **params)
            rows = self._db.all(f"select {EXECUTION_COLUMNS}{where} order by created_at desc, id desc "
                                "limit :limit offset :offset", limit=size, offset=page * size, **params)
            return Page(items=self._views([to_execution(r) for r in rows]), page=page, size=size, total_items=total)

    def get(self, execution_id: UUID) -> ExecutionDetail:
        with self._db.tx(readonly=True):
            e = self._readable(execution_id)
            transitions = self._db.all("""
                select from_status, to_status, reason, actor_label as actor, occurred_at from execution_transition
                 where tenant_id = :t and execution_id = :e order by occurred_at, id""", t=e.tenant_id, e=e.id)
            waits = self._db.all("""
                select id, wait_key as key, kind, node_id, label, status, due_at, request, resolution, created_at,
                       resolved_at
                  from execution_wait where tenant_id = :t and execution_id = :e order by created_at, id""",
                                 t=e.tenant_id, e=e.id)
            return ExecutionDetail(execution=self._view(e), transitions=[TransitionView(**r) for r in transitions],
                                   waits=[WaitView(**r) for r in waits])

    def steps(self, execution_id: UUID) -> list[StepView]:
        with self._db.tx(readonly=True):
            e = self._readable(execution_id)
            rows = self._db.all("""
                select seq, step_key as key, depth, workflow, node_id, node_type, label, status, context, port, detail,
                       variables, error, duration_micros, started_at, updated_at
                  from execution_step where tenant_id = :t and execution_id = :e order by seq""", t=e.tenant_id, e=e.id)
            return [StepView(**r) for r in rows]

    def logs(self, execution_id: UUID) -> list[LogView]:
        with self._db.tx(readonly=True):
            e = self._readable(execution_id)
            rows = self._db.all("""
                select seq, depth, node_id, level, message, logged_at from execution_log
                 where tenant_id = :t and execution_id = :e order by seq, step_key""", t=e.tenant_id, e=e.id)
            return [LogView(**r) for r in rows]

    def story(self, execution_id: UUID) -> ExecutionStory:
        """Implements ``ExecutionReader``."""
        with self._db.tx(readonly=True):
            view = self.get(execution_id).execution
            steps = [s for s in self.steps(execution_id) if s.status != "SKIPPED"][-60:]
            return ExecutionStory(
                view.workspace_id, view.ended_at is not None, view.automation_name, view.version_number, view.status,
                view.error, [{"activity": s.node_id, "type": s.node_type, "label": s.label, "workflow": s.workflow,
                              "status": s.status, "where": s.context, "detail": (s.detail or "")[:500],
                              "error": s.error, "variables": sorted(s.variables)} for s in steps],
                [{"level": entry.level, "message": entry.message[:500]} for entry in self.logs(execution_id)[-40:]])

    def summary(self) -> ExecutionSummary:
        scope = self._access.scope(Permission.EXECUTION_READ)
        if scope.is_empty:
            return ExecutionSummary()
        return ExecutionSummary(**self._db.one("""
            select count(*) filter (where ended_at is null) as active,
                   count(*) filter (where status = 'WAITING_FOR_APPROVAL') as waiting_for_approval,
                   count(*) filter (where status = 'SUCCEEDED' and ended_at > :since) as succeeded_24h,
                   count(*) filter (where status in ('FAILED', 'TIMED_OUT') and ended_at > :since) as failed_24h,
                   count(*) filter (where status in ('NEEDS_REVIEW', 'UNKNOWN') and ended_at > :since) as needs_review
              from execution where tenant_id = :t and (:all or workspace_id = any(:ids))""",
                                               t=TenantContext.require(), all=scope.all_workspaces,
                                               ids=list(scope.workspace_ids),
                                               since=self._lifecycle.now() - timedelta(hours=24)))

    # Operate

    def cancel(self, execution_id: UUID, reason: str | None) -> ExecutionView:
        with self._db.tx():
            e = self._manageable(execution_id)
            if e.status.terminal:
                raise conflict(f"The execution has already ended ({e.status}).")
            user = self._current_user.get()
            why = f"Cancelled by {user.email}" + (f": {reason.strip()}" if reason and reason.strip() else "")
            return self._view(self._lifecycle.finish(e, ExecutionStatus.CANCELLED, why, user.actor,
                                                     error=error_info("Cancelled", why)))

    def pause(self, execution_id: UUID) -> ExecutionView:
        with self._db.tx():
            e = self._manageable(execution_id)
            if not e.status.active:
                raise conflict("Only queued or running executions can be paused.")
            if e.paused:
                return self._view(e)
            self._tasks.cancel("ADVANCE", e.id)
            return self._set_paused(e, True)

    def resume(self, execution_id: UUID) -> ExecutionView:
        with self._db.tx():
            e = self._manageable(execution_id)
            if e.status.terminal or not e.paused:
                raise conflict("Only paused executions can be resumed.")
            self._tasks.request_by("ADVANCE", e.tenant_id, e.id, self._lifecycle.now(), e.priority)
            return self._set_paused(e, False)

    def _set_paused(self, e: Execution, paused: bool) -> ExecutionView:
        user, word = self._current_user.get(), "Paused" if paused else "Resumed"
        self._db.execute("""
            update execution set paused = :p, updated_at = :now, version = version + 1 where id = :id""",
                         p=paused, now=self._lifecycle.now(), id=e.id)
        self._lifecycle.note(e, f"{word} by {user.email}", user.actor)
        self._audit.record(user.actor, f"EXECUTION_{word.upper()}", "execution", e.id, {"status": e.status})
        return self._view(self._lifecycle.get(e.id))

    def rerun(self, execution_id: UUID) -> ExecutionView:
        with self._db.tx():
            source = self._readable(execution_id)
            self._access.require(Permission.EXECUTION_RUN, source.workspace_id)
            if not source.status.terminal:
                raise conflict("Only ended executions can be re-run.")
            self._require_room()
            user = self._current_user.get()
            e, _ = self._factory.create(Request(
                source.automation_id, source.version_number, "RERUN", user.id, user.actor,
                environment_id=source.environment_id, inputs=source.inputs, priority=source.priority,
                created_by=user.id, rerun_of=source.id))
            return self._view(e)

    # Helpers

    def _readable(self, execution_id: UUID) -> Execution:
        e = self._lifecycle.find(execution_id)
        # Members who may not see an execution are not told that it exists.
        if e is None or not self._access.has(Permission.EXECUTION_READ, e.workspace_id):
            raise not_found("Execution")
        return e

    def _manageable(self, execution_id: UUID) -> Execution:
        e = self._readable(execution_id)
        self._access.require(Permission.EXECUTION_MANAGE, e.workspace_id)
        locked = self._lifecycle.lock(e.id)
        assert locked is not None
        return locked

    def _view(self, e: Execution) -> ExecutionView:
        return self._views([e])[0]

    def _views(self, executions: list[Execution]) -> list[ExecutionView]:
        automations = self._directory.automation_names({e.automation_id for e in executions})
        environments = self._directory.environment_names({e.environment_id for e in executions if e.environment_id})
        views = []
        for e in executions:
            end = e.ended_at or self._lifecycle.now()
            views.append(ExecutionView(
                **{name: getattr(e, name) for name in _COPIED},
                automation_name=automations.get(e.automation_id, "Automation"),
                environment_name=environments.get(e.environment_id) if e.environment_id else None,
                duration_millis=(end - e.started_at) // timedelta(milliseconds=1) if e.started_at else None,
                allowed_actions=self._actions(e)))
        return views

    def _actions(self, e: Execution) -> list[str]:
        actions = []
        if not e.status.terminal and self._access.has(Permission.EXECUTION_MANAGE, e.workspace_id):
            actions.append("CANCEL")
            if e.paused:
                actions.append("RESUME")
            elif e.status.active:
                actions.append("PAUSE")
        if e.status.terminal and self._access.has(Permission.EXECUTION_RUN, e.workspace_id):
            actions.append("RERUN")
        return actions


_COPIED = ExecutionView.model_fields.keys() - {"automation_name", "environment_name", "duration_millis",
                                               "allowed_actions"}
