"""In-app messages to users about events that concern them. Users only see their own."""

from uuid import UUID

from fastapi import APIRouter

from studio.connections import ConnectionFailed
from studio.controlcenter import ReleaseDecided, ReleaseRequested
from studio.identity import CurrentUserProvider, MemberAdded, RoleAssigned
from studio.orchestration import ApprovalRequested, ExecutionFinished, ExecutionStatus
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import not_found
from studio.shared.events import EventBus, Notice, Settled
from studio.shared.models import ApiModel, Page, Timestamp, safe_paging


class NotificationView(ApiModel):
    id: UUID
    category: str
    severity: str
    title: str
    body: str
    resource_type: str | None
    resource_id: str | None
    created_at: Timestamp
    read_at: Timestamp | None


class UnreadCount(ApiModel):
    unread: int


_SEVERITIES = {ExecutionStatus.FAILED: "WARNING", ExecutionStatus.TIMED_OUT: "WARNING",
               ExecutionStatus.NEEDS_REVIEW: "CRITICAL", ExecutionStatus.UNKNOWN: "CRITICAL"}


class NotificationProducer:
    """Turns domain events into notifications, inside the transaction that produced the event."""

    def __init__(self, db: Database, events: EventBus) -> None:
        self._db = db
        events.subscribe(MemberAdded, self._member_added)
        events.subscribe(RoleAssigned, self._role_assigned)
        events.subscribe(ExecutionFinished, self._execution_finished)
        events.subscribe(ApprovalRequested, self._approval_requested)
        events.subscribe(ConnectionFailed, self._connection_failed)
        events.subscribe(ReleaseRequested, self._release_requested)
        events.subscribe(ReleaseDecided, self._release_decided)
        events.subscribe(Notice, self._notice)
        events.subscribe(Settled, self._settled)

    def _member_added(self, event: MemberAdded) -> None:
        self._insert(event.tenant_id, event.user_id, "ACCESS", "INFO", f"You were added to {event.tenant_name}",
                     f"Added by {event.added_by}.", "tenant", event.tenant_id)

    def _role_assigned(self, event: RoleAssigned) -> None:
        scope = "for the whole tenant" if event.workspace_id is None else "for one workspace"
        for user_id in event.affected_user_ids:
            self._insert(event.tenant_id, user_id, "ACCESS", "INFO", f"You were given the {event.role_name} role",
                         f"Assigned {scope} by {event.assigned_by}.", "role_assignment", event.assignment_id)

    def _execution_finished(self, event: ExecutionFinished) -> None:
        """Failed, timed-out and stuck executions are reported to the member they ran as. Successes are not."""
        severity = _SEVERITIES.get(event.status)
        if severity and event.notify_user_id:
            self._insert(event.tenant_id, event.notify_user_id, "EXECUTION", severity,
                         f"{event.automation_name} v{event.version_number} {event.status.lower().replace('_', ' ')}",
                         event.error_message or "", "execution", event.execution_id)

    def _approval_requested(self, event: ApprovalRequested) -> None:
        for user_id in event.approver_user_ids:
            self._insert(event.tenant_id, user_id, "APPROVAL", "INFO",
                         event.title if event.is_review else f"Approval needed: {event.title}",
                         f"{event.automation_name} is waiting for your decision.",
                         "review" if event.is_review else "approval", event.approval_id)

    def _connection_failed(self, event: ConnectionFailed) -> None:
        if event.notify_user_id:
            self._insert(event.tenant_id, event.notify_user_id, "CONNECTION", "WARNING",
                         f"The connection {event.name} stopped working", event.message, "connection",
                         event.connection_id)

    def _release_requested(self, event: ReleaseRequested) -> None:
        for user_id in event.approver_user_ids:
            self._insert(event.tenant_id, user_id, "RELEASE", "INFO", f"Release to approve: {event.title}",
                         f"Asked for by {event.requested_by}.", "release", event.release_id)

    def _release_decided(self, event: ReleaseDecided) -> None:
        word = "released" if event.approved else "rejected"
        self._insert(event.tenant_id, event.requester_user_id, "RELEASE", "INFO" if event.approved else "WARNING",
                     f"{event.title}: {word}", f"By {event.decided_by}. {event.comment}".strip(), "release",
                     event.release_id)

    def _notice(self, n: Notice) -> None:
        for user_id in n.user_ids:
            self._insert(n.tenant_id, user_id, n.category, n.severity, n.title, n.body, n.resource_type, n.resource_id)

    def _settled(self, event: Settled) -> None:
        self._db.execute("""
            update notification set read_at = now()
             where tenant_id = :t and resource_id = any(:ids) and read_at is null""", t=event.tenant_id,
                         ids=[str(i) for i in event.resource_ids])

    def _insert(self, tenant_id: UUID, user_id: UUID, category: str, severity: str, title: str, body: str,
                resource_type: str, resource_id: UUID | str) -> None:
        self._db.execute("""
            insert into notification (tenant_id, recipient_user_id, category, severity, title, body, resource_type,
                                      resource_id)
            values (:t, :u, :c, :sev, :title, :body, :rt, :rid)""",
                         t=tenant_id, u=user_id, c=category, sev=severity, title=title[:300], body=body,
                         rt=resource_type, rid=str(resource_id))


_MINE = " from notification where tenant_id = :t and recipient_user_id = :u"


def tenant_routes(router: APIRouter, db: Database, current_user: CurrentUserProvider) -> None:
    def mine() -> dict[str, UUID]:
        return {"t": TenantContext.require(), "u": current_user.get().id}

    @router.get("/notifications")
    def list_notifications(unreadOnly: bool = False, page: int = 0, size: int = 25) -> Page[NotificationView]:
        page, size = safe_paging(page, size)
        where = _MINE + (" and read_at is null" if unreadOnly else "")
        with db.tx(readonly=True):
            total = db.scalar("select count(*)" + where, **mine())
            rows = db.all("select id, category, severity, title, body, resource_type, resource_id, created_at, read_at"
                          + where + " order by created_at desc limit :limit offset :offset",
                          limit=size, offset=page * size, **mine())
        return Page(items=[NotificationView(**r) for r in rows], page=page, size=size, total_items=total)

    @router.get("/notifications/unread-count")
    def unread_count() -> UnreadCount:
        return UnreadCount(unread=db.scalar("select count(*)" + _MINE + " and read_at is null", **mine()))

    @router.post("/notifications/{notification_id}/read", status_code=204)
    def mark_read(notification_id: UUID) -> None:
        if not db.execute("""
                update notification set read_at = coalesce(read_at, now())
                 where id = :id and tenant_id = :t and recipient_user_id = :u""", id=notification_id, **mine()):
            raise not_found("Notification")

    @router.post("/notifications/read-all", status_code=204)
    def mark_all_read() -> None:
        db.execute("""
            update notification set read_at = now()
             where tenant_id = :t and recipient_user_id = :u and read_at is null""", **mine())
