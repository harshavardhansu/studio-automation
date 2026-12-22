"""Human approvals: the inbox of decisions waiting for the current member, and the decision itself.

A member may decide an approval if they hold its approver role for the whole tenant or for the
execution's workspace. This is checked again when they decide.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import CurrentUserProvider, MemberDirectory
from studio.orchestration.internal.lifecycle import ExecutionLifecycle, jsonb
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import conflict, forbidden, not_found
from studio.shared.models import ApiModel, Timestamp


class ApprovalView(ApiModel):
    id: UUID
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


_SELECT = """
    select w.id, w.execution_id, e.workspace_id, e.automation_id, e.version_number, w.node_id,
           coalesce(w.request->>'title', '') as title, coalesce(w.request->>'instructions', '') as instructions,
           w.assignee_role_id, w.status, w.created_at as requested_at, w.due_at, w.resolution, w.resolved_at
      from execution_wait w join execution e on e.id = w.execution_id
     where w.tenant_id = :t and w.kind = 'APPROVAL'"""


class ApprovalService:
    def __init__(self, db: Database, current_user: CurrentUserProvider, members: MemberDirectory,
                 directory: AutomationDirectory, lifecycle: ExecutionLifecycle, tasks: EngineTasks,
                 audit: AuditPublisher) -> None:
        self._db = db
        self._current_user = current_user
        self._members = members
        self._directory = directory
        self._lifecycle = lifecycle
        self._tasks = tasks
        self._audit = audit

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
            row = self._find(approval_id)
            if not self._may_decide(row["assignee_role_id"], row["workspace_id"]):
                raise forbidden("Only members of the approver role can decide this approval.")
            e = self._lifecycle.lock(row["execution_id"])
            # Read again under the lock: the engine may have timed it out or cancelled it meanwhile.
            if e is None or e.status.terminal or self._find(approval_id)["status"] != "PENDING":
                raise conflict("This approval is no longer waiting for a decision.")
            now = self._lifecycle.now()
            self._db.execute("""
                update execution_wait
                   set status = 'RESOLVED', resolution = cast(:r as jsonb), resolved_at = :now, resolved_by = :u
                 where id = :id and status = 'PENDING'""", now=now, u=user.id, id=approval_id, r=jsonb(
                {"decision": r.decision, "comment": (r.comment or "").strip(), "decidedBy": user.email}))
            self._lifecycle.note(e, f"{r.decision.capitalize()} by {user.email}", user.actor)
            if not e.paused:
                self._tasks.request_by("ADVANCE", e.tenant_id, e.id, now, e.priority)
            self._audit.record(user.actor, "APPROVAL_DECIDED", "approval", approval_id, {
                "executionId": str(e.id), "decision": r.decision, "nodeId": row["node_id"]})
            return self._views([self._find(approval_id)])[0]

    def for_execution(self, execution_id: UUID) -> list[ApprovalView]:
        """Approvals of one execution in any status. Callers check read access."""
        return self._views(self._db.all(_SELECT + " and w.execution_id = :e order by w.created_at",
                                        t=TenantContext.require(), e=execution_id))

    def _find(self, approval_id: UUID) -> Row:
        row = self._db.optional(_SELECT + " and w.id = :id", t=TenantContext.require(), id=approval_id)
        if row is None:
            raise not_found("Approval")
        return row

    def _views(self, rows: list[Row]) -> list[ApprovalView]:
        names = self._directory.automation_names({r["automation_id"] for r in rows})
        return [ApprovalView(**{k: v for k, v in r.items() if k != "workspace_id"},
                             automation_name=names.get(r["automation_id"], "Automation")) for r in rows]
