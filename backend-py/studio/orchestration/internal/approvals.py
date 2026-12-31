"""Human approvals: the inbox of decisions waiting for the current member, and the decision itself.

A member may decide an approval if they hold its approver role for the whole tenant or for the
execution's workspace. This is checked again when they decide.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.documents import Decision, DocumentDirectory
from studio.identity import CurrentUserProvider, MemberDirectory
from studio.orchestration.internal.factory import plain_json
from studio.orchestration.internal.lifecycle import Execution, ExecutionLifecycle, jsonb
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import conflict, forbidden, not_found
from studio.shared.events import EventBus, Settled
from studio.shared.models import ApiModel, Timestamp


class ApprovalView(ApiModel):
    """``kind``: APPROVAL, or REVIEW for a document that a person has to check."""

    id: UUID
    kind: str
    document_id: UUID | None
    execution_id: UUID
    automation_id: UUID
    automation_name: str
    version_number: int
    node_id: str
    title: str
    instructions: str
    assignee_role_id: UUID | None
    status: str
    requested_at: Timestamp
    due_at: Timestamp | None
    resolution: dict[str, Any] | None
    resolved_at: Timestamp | None


class DecisionRequest(ApiModel):
    decision: Literal["APPROVED", "REJECTED"]
    comment: Annotated[str, Field(max_length=4000)] | None = None


class ReviewRequest(ApiModel):
    """All values as the reviewer leaves them; a value that is not sent counts as empty."""

    decision: Literal["ACCEPTED", "REJECTED"]
    fields: dict[str, Any]
    tables: dict[str, Annotated[list[dict[str, Any]], Field(max_length=2000)]] = Field(default_factory=dict)
    comment: Annotated[str, Field(max_length=4000)] = ""


class ReviewView(ApiModel):
    """A review and its document. ``pages``: pictures of the pages, in order."""

    review: ApprovalView
    document: Any
    pages: list[UUID]


_SELECT = """
    select w.id, w.kind, cast(w.request->>'documentId' as uuid) as document_id, w.execution_id, e.workspace_id,
           e.automation_id, e.version_number, w.node_id,
           coalesce(w.request->>'title', '') as title, coalesce(w.request->>'instructions', '') as instructions,
           w.assignee_role_id, w.status, w.created_at as requested_at, w.due_at, w.resolution, w.resolved_at
      from execution_wait w join execution e on e.id = w.execution_id
     where w.tenant_id = :t and w.kind in ('APPROVAL', 'REVIEW')"""


class ApprovalService:
    def __init__(self, db: Database, current_user: CurrentUserProvider, members: MemberDirectory,
                 directory: AutomationDirectory, lifecycle: ExecutionLifecycle, tasks: EngineTasks,
                 documents: DocumentDirectory, audit: AuditPublisher, events: EventBus) -> None:
        self._db = db
        self._current_user = current_user
        self._members = members
        self._directory = directory
        self._lifecycle = lifecycle
        self._tasks = tasks
        self._documents = documents
        self._audit = audit
        self._events = events

    def inbox(self) -> list[ApprovalView]:
        """Pending approvals the current member may decide, oldest first."""
        with self._db.tx(readonly=True):
            rows = self._db.all(_SELECT + " and w.status = 'PENDING' order by w.created_at", t=TenantContext.require())
            may_decide = {key: self._may_decide(*key) for key in {(r["assignee_role_id"], r["workspace_id"])
                                                                  for r in rows}}
            return self._views([r for r in rows if may_decide[r["assignee_role_id"], r["workspace_id"]]])

    def _may_decide(self, role_id: UUID | None, workspace_id: UUID) -> bool:
        return role_id is not None and self._members.holds_role(self._current_user.get().id, role_id, workspace_id)

    def decide(self, approval_id: UUID, r: DecisionRequest) -> ApprovalView:
        with self._db.tx():
            user = self._current_user.get()
            e, row = self._open(approval_id, "APPROVAL")
            self._resolve(e, row, {"decision": r.decision, "comment": (r.comment or "").strip(),
                                   "decidedBy": user.email}, r.decision)
            self._audit.record(user.actor, "APPROVAL_DECIDED", "approval", approval_id, {
                "executionId": str(e.id), "decision": r.decision, "nodeId": row["node_id"]})
            return self._views([self._find(approval_id)])[0]

    def _open(self, wait_id: UUID, kind: str) -> tuple[Execution, Row]:
        """The waiting execution, locked, if the current member may decide."""
        row = self._find(wait_id, kind)
        if not self._may_decide(row["assignee_role_id"], row["workspace_id"]):
            raise forbidden("Only members of the approver role can decide this.")
        e = self._lifecycle.lock(row["execution_id"])
        # Read again under the lock: the engine may have timed it out or cancelled it meanwhile.
        if e is None or e.status.terminal or self._find(wait_id, kind)["status"] != "PENDING":
            raise conflict("This is no longer waiting for a decision.")
        return e, row

    def _resolve(self, e: Execution, row: Row, resolution: dict[str, Any], decision: str) -> None:
        user, now = self._current_user.get(), self._lifecycle.now()
        self._db.execute("""
            update execution_wait
               set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now, resolved_by = :u
             where id = :id and status = 'PENDING'""", now=now, u=user.id, id=row["id"], r=jsonb(resolution))
        self._events.publish(Settled(e.tenant_id, [row["id"]]))
        self._lifecycle.note(e, f"{decision.capitalize()} by {user.email}", user.actor)
        if not e.paused:
            self._tasks.request_by("ADVANCE", e.tenant_id, e.id, now, e.priority)

    # Reviews of documents. A reviewer sees the document through the review, so the role is enough.

    def review(self, review_id: UUID) -> ReviewView:
        row = self._find(review_id, "REVIEW")
        if not self._may_decide(row["assignee_role_id"], row["workspace_id"]):
            raise forbidden("Only members of the reviewer role can see this review.")
        return ReviewView(review=self._views([row])[0], document=self._documents.detail(row["document_id"]),
                          pages=self._pages(row))

    def page(self, review_id: UUID, page_id: UUID) -> bytes:
        row = self._find(review_id, "REVIEW")
        if not self._may_decide(row["assignee_role_id"], row["workspace_id"]) or page_id not in self._pages(row):
            raise not_found("Page")
        content: bytes = self._db.scalar("select content from execution_evidence where tenant_id = :t and id = :id",
                                         t=TenantContext.require(), id=page_id)
        return bytes(content)

    def _pages(self, row: Row) -> list[UUID]:
        return self._db.scalars("""
            select v.id from execution_evidence v join execution_wait w
                on w.tenant_id = v.tenant_id and w.execution_id = v.execution_id
             where w.tenant_id = :t and w.id = :id and v.worker_task_id = cast(w.request->>'workerTaskId' as uuid)
               and v.kind = 'SCREENSHOT' order by v.created_at, v.id""", t=TenantContext.require(), id=row["id"])

    def decide_review(self, review_id: UUID, r: ReviewRequest) -> ApprovalView:
        with self._db.tx():
            user = self._current_user.get()
            e, row = self._open(review_id, "REVIEW")
            result = self._documents.decide(row["document_id"], e.id, Decision(
                r.decision, plain_json(r.fields, "The fields"), plain_json(r.tables, "The tables"), r.comment,
                user.email))
            self._resolve(e, row, result, r.decision)
            self._audit.record(user.actor, "DOCUMENT_REVIEWED", "document", row["document_id"], {
                "executionId": str(e.id), "decision": r.decision, "reading": result["reading"]})
            return self._views([self._find(review_id)])[0]

    def for_execution(self, execution_id: UUID) -> list[ApprovalView]:
        """Approvals of one execution in any status. Callers check read access."""
        return self._views(self._db.all(_SELECT + " and w.execution_id = :e order by w.created_at",
                                        t=TenantContext.require(), e=execution_id))

    def _find(self, wait_id: UUID, kind: str | None = None) -> Row:
        row = self._db.optional(_SELECT + " and w.id = :id", t=TenantContext.require(), id=wait_id)
        if row is None or (kind and row["kind"] != kind):
            raise not_found("Review" if kind == "REVIEW" else "Approval")
        return row

    def _views(self, rows: list[Row]) -> list[ApprovalView]:
        names = self._directory.automation_names({r["automation_id"] for r in rows})
        return [ApprovalView(**{k: v for k, v in r.items() if k != "workspace_id"},
                             automation_name=names.get(r["automation_id"], "Automation")) for r in rows]
