"""Worker tasks (ADR-0007): one per ``WORKER`` wait. Workers claim them (QUEUED to ASSIGNED), start
them right before touching the target system (RUNNING) and report the result, which resolves the
wait and advances the execution.

Heartbeats renew the leases of the tasks a worker reports as running. When a lease expires, an
ASSIGNED task is queued again (nothing was done yet) and a RUNNING task becomes UNKNOWN (something
may have been done), which ends the execution as UNKNOWN.

Locks are always taken in this order: execution, task, engine task, worker.
"""

import hashlib
import re
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from studio.connections import CheckAssignment, ConnectionDirectory, ModelUsage, UsageSource
from studio.documents import DocumentDirectory
from studio.identity import AccessControl, Permission
from studio.orchestration.api import QuestionAssignment, QuestionSource
from studio.orchestration.internal.factory import plain_json
from studio.orchestration.internal.lifecycle import ENGINE, Execution, ExecutionLifecycle, error_info, jsonb
from studio.orchestration.internal.tasks import EngineTasks
from studio.secrets import CredentialDirectory, CredentialMaterial
from studio.shared import telemetry
from studio.shared.audit import Actor
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found
from studio.shared.models import ApiModel, Timestamp
from studio.workforce import AgentReport, WorkerPrincipal, WorkerRegistry, WorkerState

MAX_EVIDENCE_PER_TASK = 40  # a document has up to 30 pages
MAX_EVIDENCE_BYTES = 5 * 1024 * 1024
MAX_OUTPUT_CHARACTERS = 65_536
MAX_RESPONSE_CHARACTERS = 2_000_000  # API requests return whole responses
_PNG = b"\x89PNG\r\n\x1a\n"
_LEASE_PRIORITY = 90


class Assignment(ApiModel):
    task_id: UUID
    execution_id: UUID
    label: str
    payload: dict[str, Any]
    lease_seconds: int
    trace_parent: str | None  # W3C trace context, sent back with every request about the task


class HeartbeatResponse(ApiModel):
    """``abort``: tasks the worker reported as running that are no longer its own."""

    worker: WorkerState
    abort: list[UUID]
    lease_seconds: int
    connection_checks: list[CheckAssignment]
    questions: list[QuestionAssignment]
    end_sessions: list[str]  # browsers to close, because their executions are over


class ResultRequest(ApiModel):
    # UNKNOWN: something was sent to the target system, but not whether it took effect.
    status: Literal["SUCCEEDED", "FAILED", "UNKNOWN"]
    outputs: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    infrastructure_failure: bool = False
    # Answers of language models, reported even when the operation failed: they are billed all the same.
    usage: Annotated[list[ModelUsage], Field(max_length=20)] | None = None


class ResultResponse(ApiModel):
    accepted: bool
    task_status: str
    message: str


class EvidenceResponse(ApiModel):
    id: UUID
    sha256: str
    size_bytes: int


class WorkerTaskView(ApiModel):
    """``waits_for``: why nobody gets the task at the moment, if the platform knows."""

    id: UUID
    execution_id: UUID
    node_id: str
    label: str
    capability: str
    pool: str | None
    status: str
    worker_id: UUID | None
    assignments: int
    payload: Any
    result: Any
    created_at: Timestamp
    assigned_at: Timestamp | None
    started_at: Timestamp | None
    finished_at: Timestamp | None
    waits_for: str | None = None


class EvidenceView(ApiModel):
    id: UUID
    worker_task_id: UUID
    worker_id: UUID
    kind: str
    name: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: Timestamp


_TASK = """
    select id, execution_id, wait_key, label, status, worker_id, payload, lease_until, connection_id, capability,
           created_at, started_at
      from worker_task where tenant_id = :t and id = :id"""
_COLUMNS = ", ".join(name for name in WorkerTaskView.model_fields if name != "waits_for")
_VIEW = f"select {_COLUMNS}, connection_id from worker_task where tenant_id = :t"


class WorkerTasks:
    def __init__(self, db: Database, lifecycle: ExecutionLifecycle, tasks: EngineTasks, workers: WorkerRegistry,
                 credentials: CredentialDirectory, connections: ConnectionDirectory, documents: DocumentDirectory,
                 access: AccessControl, lease_seconds: int) -> None:
        self._db = db
        self._lifecycle = lifecycle
        self._tasks = tasks
        self._workers = workers
        self._credentials = credentials
        self._connections = connections
        self._documents = documents
        self._access = access
        self._lease = timedelta(seconds=lease_seconds)
        self.questions: QuestionSource | None = None  # the assistants, which are assembled later

    # Worker API (in the worker's tenant context)

    def heartbeat(self, worker: WorkerPrincipal, report: AgentReport | None, running: list[UUID],
                  sessions: list[str] | None = None) -> HeartbeatResponse:
        """Renews only what the worker says it is running. A worker that crashed and restarted no
        longer runs its earlier tasks, so their leases expire. ``sessions``: the browsers it keeps open."""
        with self._db.tx():
            until = self._lifecycle.now() + self._lease
            renewed = set(self._db.scalars("""
                update worker_task set lease_until = :until
                 where tenant_id = :t and worker_id = :w and status in ('ASSIGNED', 'RUNNING') and id = any(:ids)
                returning id""", until=until, t=worker.tenant_id, w=worker.id, ids=running[:100]))
            for task_id in sorted(renewed):
                self._tasks.schedule("WORKER_LEASE", worker.tenant_id, task_id, until, _LEASE_PRIORITY)
            abort = [task_id for task_id in dict.fromkeys(running[:100]) if task_id not in renewed]
            state = self._workers.heartbeat(worker, report, len(renewed))
            ended = self._ended(worker, sessions or [])
        # Apart from the heartbeat, so a problem with a connection cannot make a worker look offline.
        return HeartbeatResponse(worker=state, abort=abort, lease_seconds=self._lease.seconds,
                                 connection_checks=self._connections.assign_checks(worker, state),
                                 questions=self.questions.assign(worker, state) if self.questions else [],
                                 end_sessions=ended)

    def _ended(self, worker: WorkerPrincipal, sessions: list[str]) -> list[str]:
        """Sessions are named ``execution id:name``. Those of finished or unknown executions are over."""
        executions: dict[str, UUID] = {}
        for session in sessions[:100]:
            with suppress(ValueError):
                executions[session] = UUID(session.partition(":")[0])
        going_on = set(self._db.scalars("""
            select id from execution where tenant_id = :t and id = any(:ids) and ended_at is null""",
                                        t=worker.tenant_id, ids=list(executions.values())))
        return [s for s in sessions[:100] if executions.get(s) not in going_on]

    def claim(self, worker: WorkerPrincipal) -> Assignment | None:
        """Assigns the most urgent queued task this worker may take, if it has a free slot."""
        with self._db.tx():
            state = self._workers.state(worker.id)
            if state is None or not state.available or not state.capabilities:
                return None
            now = self._lifecycle.now()
            minute = {"minute_ago": now - timedelta(minutes=1)}
            rests = self._connections.rests()
            found = self._db.optional("""
                select id, connection_id, execution_id, session from worker_task q
                 where tenant_id = :t and status = 'QUEUED' and capability = any(:capabilities)
                   and (pool is null or pool = :pool) and (not interactive or :interactive)
                   and (operations_per_minute is null or operations_per_minute > (
                        select count(*) from worker_task r
                         where r.tenant_id = q.tenant_id and r.connection_id = q.connection_id
                           and r.assigned_at > :minute_ago))
                   and (connection_id is null or connection_id <> all(:resting))
                   and (connection_id is null or connection_id <> all(:trying) or not exists (
                        select 1 from worker_task r
                         where r.tenant_id = q.tenant_id and r.connection_id = q.connection_id
                           and r.status in ('ASSIGNED', 'RUNNING')))
                   and not exists (select 1 from worker_task o  -- the open browser is on another machine
                                    where o.tenant_id = q.tenant_id and o.execution_id = q.execution_id
                                      and o.session = q.session and o.worker_id <> :w)
                 order by priority desc, created_at limit 1 for update skip locked""",
                                      t=worker.tenant_id, capabilities=state.capabilities, pool=state.pool,
                                      interactive=state.interactive_session, w=worker.id,
                                      resting=[c for c, closed in rests.items() if closed],
                                      trying=[c for c, closed in rests.items() if not closed], **minute)
            if found is None:
                return None
            task_id = found["id"]
            if found["connection_id"] and not self._within_limit(worker.tenant_id, found["connection_id"], minute,
                                                                 1 if found["connection_id"] in rests else None):
                return None
            if found["session"] and not self._same_worker(worker, found):
                return None
            # Simultaneous claims of one worker must not take more tasks than it has slots.
            self._workers.lock(worker.id)
            busy = self._db.scalar("""
                select count(*) from worker_task
                 where tenant_id = :t and worker_id = :w and status in ('ASSIGNED', 'RUNNING')""",
                                   t=worker.tenant_id, w=worker.id)
            if busy >= state.slots:
                return None
            task = self._db.one("""
                update worker_task set status = 'ASSIGNED', worker_id = :w, assignments = assignments + 1,
                       assigned_at = :now, lease_until = :until
                 where id = :id returning id, execution_id, label, payload, capability, created_at""",
                                w=worker.id, now=now, until=now + self._lease, id=task_id)
            self._tasks.schedule("WORKER_LEASE", worker.tenant_id, task_id, now + self._lease, _LEASE_PRIORITY)
            self._workers.event(worker.id, "TASK_ASSIGNED", f"Assigned '{task['label']}'", _references(task),
                                ENGINE.label)
            telemetry.WORKER_WAIT.record((now - task["created_at"]).total_seconds(),
                                         {"studio.capability": task["capability"]})
            return Assignment(task_id=task_id, execution_id=task["execution_id"], label=task["label"],
                              payload=task["payload"], lease_seconds=self._lease.seconds,
                              trace_parent=self._lifecycle.get(task["execution_id"]).trace_parent)

    def _same_worker(self, worker: WorkerPrincipal, task: Row) -> bool:
        """Checks again while no other worker can take a task of the same session."""
        self._db.scalar("select pg_advisory_xact_lock(hashtextextended(:c, 0))",
                        c=f"session:{task['execution_id']}:{task['session']}")
        return self._db.scalar("""
            select not exists (select 1 from worker_task where tenant_id = :t and execution_id = :e
                                                           and session = :s and worker_id <> :w)""",
                               t=worker.tenant_id, e=task["execution_id"], s=task["session"], w=worker.id) is True

    def _within_limit(self, tenant_id: UUID, connection_id: UUID, minute: dict[str, Any], most: int | None) -> bool:
        """Checks the limit again while no other worker can take a task of the same connection. ``most``: so many
        at the same time."""
        self._db.scalar("select pg_advisory_xact_lock(hashtextextended(:c, 0))", c=f"connection:{connection_id}")
        return self._db.scalar("""
            select coalesce(min(operations_per_minute) filter (where status = 'QUEUED'), 2147483647)
                   > count(*) filter (where assigned_at > :minute_ago)
                   and (cast(:most as int) is null or count(*) filter (where status in ('ASSIGNED', 'RUNNING')) < :most)
              from worker_task where tenant_id = :t and connection_id = :c""", t=tenant_id, c=connection_id,
                               most=most, **minute) is True

    def start(self, worker: WorkerPrincipal, task_id: UUID) -> ResultResponse:
        """Called right before the worker touches the target system."""
        with self._db.tx():
            e, task = self._own(worker, task_id)
            if task["status"] == "RUNNING":
                return ResultResponse(accepted=True, task_status="RUNNING", message="Already started.")
            if task["status"] != "ASSIGNED":
                return ResultResponse(accepted=False, task_status=task["status"],
                                      message=f"The task is {task['status'].lower()} and must not be started.")
            now = self._lifecycle.now()
            self._db.execute("""
                update worker_task set status = 'RUNNING', started_at = :now, lease_until = :until where id = :id""",
                             now=now, until=now + self._lease, id=task_id)
            self._tasks.schedule("WORKER_LEASE", worker.tenant_id, task_id, now + self._lease, _LEASE_PRIORITY)
            self._lifecycle.note(e, f"Worker {worker.name} started '{task['label']}'", Actor(None, worker.label))
            return ResultResponse(accepted=True, task_status="RUNNING", message="Started.")

    def add_evidence(self, worker: WorkerPrincipal, task_id: UUID, kind: str, name: str, content_type: str,
                     content: bytes) -> EvidenceResponse:
        types = {"SCREENSHOT": "image/png", "LOG": "text/plain"}
        if kind not in types:
            raise bad_request("kind must be SCREENSHOT or LOG.")
        if not content_type.startswith(types[kind]):
            raise bad_request(f"{kind} evidence must be {types[kind]}.")
        if not 0 < len(content) <= MAX_EVIDENCE_BYTES:
            raise bad_request("Evidence must be between 1 byte and 5 MB.")
        if kind == "SCREENSHOT" and not content.startswith(_PNG):
            raise bad_request("The screenshot is not a PNG image.")
        name = name.strip() or kind.lower()
        if len(name) > 200:
            raise bad_request("name may be at most 200 characters.")
        with self._db.tx():
            e, task = self._own(worker, task_id)
            if task["status"] != "RUNNING":
                raise conflict("Evidence can only be added while the task is running; it is "
                               f"{task['status'].lower()}.")
            if self._evidence_count(e, task_id) >= MAX_EVIDENCE_PER_TASK:
                raise conflict(f"A task may keep at most {MAX_EVIDENCE_PER_TASK} evidence files.")
            digest = hashlib.sha256(content).hexdigest()
            evidence_id = self._db.scalar("""
                insert into execution_evidence (tenant_id, execution_id, worker_task_id, worker_id, kind, name,
                                                content_type, size_bytes, sha256, content, created_at)
                values (:t, :e, :task, :w, :kind, :name, :type, :size, :hash, :content, :now) returning id""",
                                          t=e.tenant_id, e=e.id, task=task_id, w=worker.id, kind=kind, name=name,
                                          type=types[kind], size=len(content), hash=digest, content=content,
                                          now=self._lifecycle.now())
            return EvidenceResponse(id=evidence_id, sha256=digest, size_bytes=len(content))

    def credential(self, worker: WorkerPrincipal, task_id: UUID) -> CredentialMaterial:
        """The value of the credential the task refers to, only while this worker is running the task."""
        with self._db.tx():
            e, task = self._own(worker, task_id)
            reference = task["payload"].get("credential")
            if reference is None:
                raise not_found("Credential")
            if task["status"] != "RUNNING":
                raise conflict(f"The task is {task['status'].lower()}, not running.")
        connection = task["payload"].get("connection")
        if connection and not self._connections.enabled(UUID(connection["id"])):
            raise conflict("The connection was disabled or deleted.")
        # Outside the transaction: the secret store may be slow, and the execution must not stay locked.
        return self._credentials.reveal(UUID(reference["id"]), worker.label, {
            "taskId": str(task_id), "executionId": str(e.id)})

    def document(self, worker: WorkerPrincipal, task_id: UUID) -> bytes:
        """The file the task is about, only while this worker is running the task."""
        with self._db.tx():
            _, task = self._own(worker, task_id)
            if task["payload"].get("type") != "document":
                raise not_found("Document")
            if task["status"] != "RUNNING":
                raise conflict(f"The task is {task['status'].lower()}, not running.")
            return self._documents.content(UUID(task["payload"]["document"]["id"]))

    def result(self, worker: WorkerPrincipal, task_id: UUID, r: ResultRequest) -> ResultResponse:
        outputs = plain_json(r.outputs or {}, "The outputs")
        with self._db.tx():
            e, task = self._own(worker, task_id)
            large = task["payload"].get("type") in ("http", "connector", "document")
            limit = MAX_RESPONSE_CHARACTERS if large else MAX_OUTPUT_CHARACTERS
            if len(jsonb(outputs) or "") > limit:
                raise bad_request(f"outputs may be at most {limit} characters.")
            if r.usage and task["connection_id"]:
                payload = task["payload"]
                self._connections.record_usage(UsageSource(
                    task_id, payload["operation"], task["connection_id"], payload["connection"]["name"],
                    payload["config"], e.id), r.usage)
            if task["status"] != "RUNNING":
                return ResultResponse(accepted=False, task_status=task["status"],
                                      message=f"The task is {task['status'].lower()}; the result was not used.")
            error = None
            if r.status != "SUCCEEDED":
                code = r.error_code or ""
                error = error_info(code if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", code) else "BrowserActionFailed",
                                   (r.error_message or "The worker reported a failure.")[:2000])
            self._finish(e, task, worker.name, r.status, outputs, error)
            message = error["message"] if error else ""
            self._workers.task_finished(worker.id, task_id, r.status == "FAILED" and r.infrastructure_failure, message)
            self._workers.event(worker.id, f"TASK_{r.status}", f"'{task['label']}' {r.status.lower()}"
                                + (f": {message}" if message else ""), _references(task), worker.label)
            if task["connection_id"]:
                self._connections.report(task["connection_id"], error["code"] if error else None)
            return ResultResponse(accepted=True, task_status=r.status, message="Recorded.")

    # Engine side

    def check_lease(self, task_id: UUID) -> None:
        """Engine task WORKER_LEASE: handles an expired lease, or waits for the current one."""
        with self._db.tx():
            e, task = self._lock(task_id)
            if e is None or task is None or task["status"] not in ("ASSIGNED", "RUNNING"):
                self._tasks.cancel("WORKER_LEASE", task_id)
                return
            if task["lease_until"] > self._lifecycle.now():
                self._tasks.schedule("WORKER_LEASE", e.tenant_id, task_id, task["lease_until"], _LEASE_PRIORITY)
                return
            worker_id = task["worker_id"]
            if task["status"] == "ASSIGNED":
                # The worker never started it: nothing was done, so another worker may take it.
                self._db.execute("""
                    update worker_task set status = 'QUEUED', worker_id = null, lease_until = null, assigned_at = null
                     where id = :id""", id=task_id)
                self._tasks.cancel("WORKER_LEASE", task_id)
                self._workers.event(worker_id, "TASK_RETURNED",
                                    f"'{task['label']}' was not started before its lease expired and was queued again",
                                    _references(task), ENGINE.label)
                return
            state = self._workers.state(worker_id)
            name = state.name if state else "the worker"
            message = f"Worker {name} stopped reporting while '{task['label']}' was running."
            self._finish(e, task, name, "UNKNOWN", {}, error_info("WorkerLost", message))
            self._workers.event(worker_id, "TASK_UNKNOWN", message, _references(task), ENGINE.label)

    def _finish(self, e: Execution, task: Row, worker_name: str, status: str, outputs: dict[str, Any],
                error: dict[str, Any] | None) -> None:
        now = self._lifecycle.now()
        resolution = jsonb({"status": status, "outputs": outputs, "error": error, "workerId": str(task["worker_id"]),
                            "workerName": worker_name, "taskId": str(task["id"]),
                            "evidenceCount": self._evidence_count(e, task["id"])})
        self._db.execute("""
            update worker_task set status = :s, result = cast(:r as jsonb), finished_at = :now, lease_until = null
             where id = :id""", s=status, r=resolution, now=now, id=task["id"])
        self._tasks.cancel("WORKER_LEASE", task["id"])
        self._db.after_commit(lambda: _measure(e, task, worker_name, status, now))
        if self._db.execute("""
                update execution_wait set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now
                 where tenant_id = :t and execution_id = :e and wait_key = :k and status = 'PENDING'""",
                            r=resolution, now=now, t=e.tenant_id, e=e.id, k=task["wait_key"]):
            self._lifecycle.note(e, f"Worker {worker_name}: '{task['label']}' {status.lower()}",
                                 Actor(None, f"worker:{worker_name}"))
            if not e.paused:
                self._tasks.request_by("ADVANCE", e.tenant_id, e.id, now, e.priority)

    def _own(self, worker: WorkerPrincipal, task_id: UUID) -> tuple[Execution, Row]:
        """Locks a task assigned to this worker, and its execution."""
        e, task = self._lock(task_id)
        if e is None or task is None or task["worker_id"] != worker.id:
            raise not_found("Task")
        return e, task

    def _lock(self, task_id: UUID) -> tuple[Execution | None, Row | None]:
        t = TenantContext.require()
        peek = self._db.optional(_TASK, t=t, id=task_id)
        if peek is None:
            return None, None
        return self._lifecycle.lock(peek["execution_id"]), self._db.one(_TASK + " for update", t=t, id=task_id)

    def _evidence_count(self, e: Execution, task_id: UUID) -> int:
        count: int = self._db.scalar("""
            select count(*) from execution_evidence where tenant_id = :t and worker_task_id = :id""",
                                     t=e.tenant_id, id=task_id)
        return count

    # Views for members

    def for_execution(self, execution_id: UUID) -> list[WorkerTaskView]:
        e, rests = self._readable(execution_id), self._connections.rests()
        return [_view(r, rests) for r in self._db.all(_VIEW + " and execution_id = :e order by created_at",
                                                      t=e.tenant_id, e=e.id)]

    def for_worker(self, worker_id: UUID, limit: int) -> list[WorkerTaskView]:
        self._access.require(Permission.WORKER_READ)
        if self._workers.state(worker_id) is None:
            raise not_found("Worker")
        return [_view(r, {}) for r in self._db.all(
            _VIEW + " and worker_id = :w order by created_at desc limit :l", t=TenantContext.require(), w=worker_id,
            l=min(max(limit, 1), 500))]

    def evidence(self, execution_id: UUID) -> list[EvidenceView]:
        e = self._readable(execution_id)
        return [EvidenceView(**r) for r in self._db.all(
            f"select {', '.join(EvidenceView.model_fields)} from execution_evidence "
            "where tenant_id = :t and execution_id = :e order by created_at, id", t=e.tenant_id, e=e.id)]

    def evidence_content(self, execution_id: UUID, evidence_id: UUID) -> Row:
        """``content_type``, ``name`` and ``content``."""
        e = self._readable(execution_id)
        row = self._db.optional("""
            select content_type, name, content from execution_evidence
             where tenant_id = :t and execution_id = :e and id = :id""", t=e.tenant_id, e=e.id, id=evidence_id)
        if row is None:
            raise not_found("Evidence")
        return row

    def _readable(self, execution_id: UUID) -> Execution:
        e = self._lifecycle.find(execution_id)
        if e is None:
            raise not_found("Execution")
        self._access.require(Permission.EXECUTION_READ, e.workspace_id)
        return e


def _view(row: Row, rests: dict[UUID, bool]) -> WorkerTaskView:
    connection_id = row.pop("connection_id")
    waits_for = None
    if row["status"] == "QUEUED" and connection_id in rests:
        name = row["payload"]["connection"]["name"]
        waits_for = (f"The connection '{name}' rests, because it failed several times in a row." if rests[connection_id]
                     else f"The connection '{name}' failed several times in a row. One task at a time tries it again.")
    return WorkerTaskView(**row, waits_for=waits_for)


def _measure(e: Execution, task: Row, worker_name: str, status: str, end: datetime) -> None:
    kind = {"studio.capability": task["capability"], "studio.status": status}
    telemetry.WORKER_TASK.record((end - task["started_at"]).total_seconds(), kind)
    telemetry.completed("worker task", e.trace_parent, task["started_at"], end, status != "SUCCEEDED",
                        tenant_id=str(e.tenant_id), execution_id=str(e.id), task_id=str(task["id"]),
                        capability=task["capability"], worker=worker_name, status=status)


def _references(task: Row) -> dict[str, str]:
    return {"taskId": str(task["id"]), "executionId": str(task["execution_id"])}
