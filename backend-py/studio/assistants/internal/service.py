"""Questions to the assistants. A worker asks the model, because workers reach the outside world and hold the
connectors; questions travel with its heartbeat, like connection tests."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field

from studio.assistants.internal.helpers import (
    ASSISTANTS,
    AssistantInfo,
    Draft,
    FailureAnalyst,
    Task,
    Unusable,
    WorkflowDesigner,
    WorkflowReviewer,
)
from studio.assistants.known import KnownCause, known_cause
from studio.connections import ConnectionDirectory, ModelUsage, UsageSource
from studio.connectors import CONNECTORS
from studio.controlcenter import AutomationDirectory
from studio.documents import DocumentDirectory
from studio.identity import AccessControl, CurrentUserProvider, Permission, RoleDirectory
from studio.orchestration import ExecutionReader, QuestionAssignment
from studio.secrets import CredentialDirectory, CredentialMaterial
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found
from studio.shared.models import ApiModel, Timestamp
from studio.workflow import Advice, InvalidDefinition, advise, json_safe, read_definition, to_json, to_tree
from studio.workforce import WorkerPrincipal, WorkerState

MOST_ROUNDS = 3
_TO_START, _TO_ANSWER = timedelta(seconds=60), timedelta(seconds=400)
SECONDS = 300


class AskRequest(ApiModel):
    """``executionId`` for the failure analyst; ``automationId`` for the others, with the workflow as it
    is in the editor, or the author's ``wish``."""

    connection_id: UUID
    execution_id: UUID | None = None
    automation_id: UUID | None = None
    definition: dict[str, Any] | None = None
    wish: Annotated[str, Field(max_length=5000)] = ""


class QuestionView(ApiModel):
    """``status``: QUEUED, RUNNING, DONE or FAILED. ``answer`` was written by a language model and checked
    by the platform as the assistant's description says."""

    id: UUID
    assistant: str
    subject_id: UUID
    status: str
    round: int
    answer: dict[str, Any] | None
    error: str | None
    model: str | None
    requested_by: UUID
    created_at: Timestamp
    finished_at: Timestamp | None


class QuestionResult(ApiModel):
    status: str
    outputs: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    usage: Annotated[list[ModelUsage], Field(max_length=20)] | None = None


_COLUMNS = ", ".join(QuestionView.model_fields)


class AssistantService:
    """Implements ``QuestionSource``."""

    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher, connections: ConnectionDirectory,
                 credentials: CredentialDirectory, automations: AutomationDirectory, executions: ExecutionReader,
                 roles: RoleDirectory, documents: DocumentDirectory) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._connections = connections
        self._credentials = credentials
        self._automations = automations
        self._executions = executions
        self._roles = roles
        self._documents = documents

    # Members

    def assistants(self) -> list[AssistantInfo]:
        """Describes the product, so every member may see it."""
        self._current_user.get()
        return [a.info for a in ASSISTANTS.values()]

    def cause(self, execution_id: UUID) -> KnownCause | None:
        """What the platform itself knows about the execution's error."""
        error = self._executions.story(execution_id).error
        return known_cause(error.get("code")) if error else None

    def advice(self, automation_id: UUID, definition: dict[str, Any]) -> list[Advice]:
        """Rule-based recommendations for a workflow."""
        self._readable(automation_id, Permission.AUTOMATION_READ)
        try:
            return advise(read_definition(definition))
        except InvalidDefinition as e:
            raise bad_request(str(e)) from None

    def ask(self, key: str, r: AskRequest) -> QuestionView:
        assistant = ASSISTANTS.get(key)
        if assistant is None:
            raise not_found("Assistant")
        with self._db.tx():
            workspace_id, subject_id, task = self._task(key, r)
            self._access.require(Permission.ASSISTANT_USE, workspace_id)
            self._access.require(assistant.permission, workspace_id)
            user, t = self._current_user.get(), TenantContext.require()
            connection = self._connections.by_id(r.connection_id)
            if connection is None or connection["connector"] != "ai":
                raise bad_request("Choose an enabled connection to an AI model.")
            if problem := self._connections.budget_problem(r.connection_id):
                raise conflict(problem)
            question = {"facts": task.facts, "connection": {k: v for k, v in connection.items() if k != "id"},
                        "inputs": {"system": task.rules, "answer": task.schema,
                                   "messages": [{"role": "user", "text": task.message}]}}
            now = self._now()
            question_id = self._db.scalar("""
                insert into assistant_request (tenant_id, workspace_id, assistant, subject_id, connection_id, status,
                                               question, requested_by, created_at, expires_at)
                values (:t, :w, :a, :s, :c, 'QUEUED', cast(:q as jsonb), :u, :now, :until) returning id""",
                                          t=t, w=workspace_id, a=key, s=subject_id, c=r.connection_id,
                                          q=to_json(json_safe(question)), u=user.id, now=now, until=now + _TO_START)
            self._audit.record(user.actor, "ASSISTANT_ASKED", "assistantRequest", question_id, {
                "assistant": key, "subjectId": str(subject_id), "connection": connection["name"]})
            return self.get(question_id)

    def _task(self, key: str, r: AskRequest) -> tuple[UUID, UUID, Task]:
        """The workspace, the subject and what the model is asked. Reads only what the member may read."""
        assistant = ASSISTANTS[key]
        if isinstance(assistant, FailureAnalyst):
            if r.execution_id is None:
                raise bad_request("Which execution?")
            story = self._executions.story(r.execution_id)
            if not story.ended or story.error is None:
                raise conflict("Only executions that ended with an error can be explained.")
            hint = known_cause(story.error.get("code"))
            told = {k: v for k, v in asdict(story).items() if k not in ("workspace_id", "ended")}
            return story.workspace_id, r.execution_id, assistant.task(told, hint.model_dump() if hint else None)
        if r.automation_id is None:
            raise bad_request("Which automation?")
        workspace_id = self._readable(r.automation_id, assistant.permission)
        if isinstance(assistant, WorkflowReviewer):
            try:
                definition = read_definition(r.definition)
            except InvalidDefinition as e:
                raise bad_request(str(e)) from None
            return workspace_id, r.automation_id, assistant.task(to_tree(definition),
                                                                 [a.message for a in advise(definition)])
        assert isinstance(assistant, WorkflowDesigner)
        if len(r.wish.strip()) < 10:
            raise bad_request("Describe in a sentence or more what the workflow should do.")
        kinds = [{"key": k["key"], "name": k["name"], "fields": [f["name"] for f in k["definition"]["fields"]]}
                 for k in self._documents.kinds(None)]
        usable = [{"name": c["name"], "connector": c["connector"], "version": CONNECTORS[c["connector"]].major}
                  for c in self._connections.available()]
        return workspace_id, r.automation_id, assistant.task(
            r.wish.strip(), usable, {n: str(i) for n, i in self._roles.role_names().items()}, kinds)

    def _readable(self, automation_id: UUID, permission: Permission) -> UUID:
        automation = self._automations.automation(automation_id)
        if automation is None or not self._access.has(Permission.AUTOMATION_READ, automation.workspace_id):
            raise not_found("Automation")
        self._access.require(permission, automation.workspace_id)
        return automation.workspace_id

    def get(self, question_id: UUID) -> QuestionView:
        """Only for the member who asked: the answer may contain what others may not see."""
        self._expire()
        row = self._db.optional(f"select {_COLUMNS} from assistant_request where tenant_id = :t and id = :id "
                                "and requested_by = :u", t=TenantContext.require(), id=question_id,
                                u=self._current_user.get().id)
        if row is None:
            raise not_found("Question")
        return QuestionView(**row)

    def mine(self, subject_id: UUID) -> list[QuestionView]:
        """The member's own questions about an execution or automation, newest first."""
        self._expire()
        return [QuestionView(**r) for r in self._db.all(
            f"select {_COLUMNS} from assistant_request where tenant_id = :t and subject_id = :s and requested_by = :u "
            "order by created_at desc, id desc limit 20", t=TenantContext.require(), s=subject_id,
            u=self._current_user.get().id)]

    # Workers

    def assign(self, worker: WorkerPrincipal, state: WorkerState) -> list[QuestionAssignment]:
        capability = CONNECTORS["ai"].capability
        if not state.available or capability not in state.capabilities:
            return []
        with self._db.tx():
            self._expire()
            rows = self._db.all("""
                update assistant_request set status = 'RUNNING', worker_id = :w, expires_at = :until
                 where id in (select id from assistant_request where tenant_id = :t and status = 'QUEUED'
                                 and (question->'connection'->>'pool' is null
                                      or question->'connection'->>'pool' = :pool)
                               order by created_at limit 3 for update skip locked)
                returning id, connection_id, question""", w=worker.id, t=worker.tenant_id, pool=state.pool,
                                until=self._now() + _TO_ANSWER)
            return [QuestionAssignment(id=r["id"], payload=_payload(r)) for r in rows]

    def credential(self, worker: WorkerPrincipal, question_id: UUID) -> CredentialMaterial:
        row = self._running(worker, question_id)
        reference = row["question"]["connection"]["credential"]
        if not self._connections.enabled(row["connection_id"]):
            raise conflict("The connection was disabled or deleted.")
        return self._credentials.reveal(UUID(reference["id"]), worker.label, {
            "assistantRequestId": str(question_id)})

    def finish(self, worker: WorkerPrincipal, question_id: UUID, r: QuestionResult) -> None:
        with self._db.tx():
            row = self._running(worker, question_id)
            connection = row["question"]["connection"]
            if r.usage:
                # Every round is a report of its own; the position keeps them apart.
                self._connections.record_usage(UsageSource(
                    question_id, f"assistant {row['assistant']}", row["connection_id"], connection["name"],
                    connection["config"]), r.usage, first=100 * (row["round"] - 1) + 1)
            if r.status != "SUCCEEDED":
                self._end(question_id, None, (r.error_message or "The model gave no answer.")[:1000], None)
                return
            outputs = r.outputs or {}
            model = str(outputs.get("model") or "")[:200]
            try:
                answer = ASSISTANTS[row["assistant"]].check(outputs["answer"], row["question"]["facts"],
                                                            self._roles.role_exists)
                self._end(question_id, answer, None, model)
            except (KeyError, TypeError) as e:
                self._end(question_id, None, f"The answer could not be used ({type(e).__name__}).", model)
            except Unusable as e:
                if row["round"] < MOST_ROUNDS:
                    self._again(row, outputs["message"], str(e))
                elif isinstance(e, Draft):
                    self._end(question_id, e.result, None, model)
                else:
                    self._end(question_id, None, str(e)[:1000], model)

    def _again(self, row: Row, message: dict[str, Any], problem: str) -> None:
        """Sends the problem back to the model. The conversation only grows."""
        question = row["question"]
        question["inputs"]["messages"] += [message, {"role": "user", "text": problem}]
        self._db.execute("""
            update assistant_request set status = 'QUEUED', round = round + 1, worker_id = null, expires_at = :until,
                   question = cast(:q as jsonb) where id = :id""", id=row["id"], q=to_json(json_safe(question)),
                         until=self._now() + _TO_START)

    def _end(self, question_id: UUID, answer: dict[str, Any] | None, error: str | None, model: str | None) -> None:
        self._db.execute("""
            update assistant_request set status = :s, answer = cast(:a as jsonb), error = :e, model = :m,
                   finished_at = :now where id = :id""", s="FAILED" if error else "DONE",
                         a=to_json(json_safe(answer)) if answer is not None else None, e=error, m=model,
                         now=self._now(), id=question_id)

    def _running(self, worker: WorkerPrincipal, question_id: UUID) -> Row:
        row = self._db.optional("""
            select id, assistant, connection_id, round, question, status from assistant_request
             where tenant_id = :t and id = :id and worker_id = :w""", t=worker.tenant_id, id=question_id, w=worker.id)
        if row is None:
            raise not_found("Question")
        if row["status"] != "RUNNING":
            raise conflict("The question has ended.")
        return row

    def _expire(self) -> None:
        """Ends questions that no worker took or answered in time."""
        self._db.execute("""
            update assistant_request set status = 'FAILED', finished_at = :now,
                   error = case when status = 'QUEUED' then 'No online worker with the AI connector took the question.'
                                else 'The worker did not answer in time.' end
             where tenant_id = :t and status in ('QUEUED', 'RUNNING') and expires_at <= :now""", now=self._now(),
                         t=TenantContext.require())


def _payload(row: Row) -> dict[str, Any]:
    connection = row["question"]["connection"]
    return {"type": "connector", "connector": "ai", "version": CONNECTORS["ai"].major, "operation": "converse",
            "connection": {"id": str(row["connection_id"]), "name": connection["name"]}, "config": connection["config"],
            "credential": connection["credential"], "inputs": row["question"]["inputs"], "timeoutSeconds": SECONDS}
