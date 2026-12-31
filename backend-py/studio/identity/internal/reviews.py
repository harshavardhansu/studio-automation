"""Access reviews (ADR-0017): somebody confirms regularly that every role is still needed.

A review takes down all role assignments as they are. For each one, a member with ``governance:manage``
decides to keep or to remove it, but never for their own. Completing the review removes what was decided.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from psycopg.errors import UniqueViolation

from studio.identity.api import AccessControl, CurrentUserProvider, Permission
from studio.identity.internal.administration import ensure_administrator_remains
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, forbidden, not_found
from studio.shared.models import ApiModel, Timestamp
from studio.shared.words import many

UNUSED_AFTER = timedelta(days=90)
_POWERFUL = {
    "role:manage": "gives roles to others", "user:manage": "adds members", "credential:manage": "enters credentials",
    "release:approve": "approves releases", "worker:manage": "manages workers",
    "governance:manage": "sets governance rules", "migration:accept": "accepts migrated bots"}
_CONFLICTS = [({"migration:manage", "migration:accept"}, "can convert bots and accept them"),
              ({"automation:manage", "credential:manage"}, "can build workflows and enter the credentials they use")]


class ReviewView(ApiModel):
    id: UUID
    name: str
    status: str
    due_at: Timestamp
    created_by: str
    created_at: Timestamp
    completed_by: str | None
    completed_at: Timestamp | None
    items: int
    undecided: int
    to_remove: int


class ReviewItemView(ApiModel):
    """``own``: it concerns the current member, who therefore cannot decide."""

    id: UUID
    subject: str
    is_group: bool
    role_name: str
    workspace_name: str | None
    member_count: int
    assigned_at: Timestamp
    last_sign_in_at: Timestamp | None
    hints: list[str]
    decision: str | None
    comment: str
    decided_by: str | None
    decided_at: Timestamp | None
    result: str | None
    own: bool


class ReviewDetail(ApiModel):
    review: ReviewView
    items: list[ReviewItemView]


_REVIEW = """
    select r.id, r.name, r.status, r.due_at, c.email as created_by, r.created_at, d.email as completed_by,
           r.completed_at, count(i.id) as items, count(i.id) filter (where i.decision is null) as undecided,
           count(i.id) filter (where i.decision = 'REVOKE') as to_remove
      from access_review r
      join app_user c on c.id = r.created_by
      left join app_user d on d.id = r.completed_by
      left join access_review_item i on i.review_id = r.id
     where r.tenant_id = :t{where}
     group by r.id, c.email, d.email order by r.created_at desc"""
_OWN = """coalesce(i.user_id = :u, i.group_id in (select group_id from group_member
                                                where tenant_id = :t and user_id = :u))"""


class AccessReviewService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit

    def reviews(self) -> list[ReviewView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.GOVERNANCE_READ)
            return [ReviewView(**r) for r in self._db.all(_REVIEW.format(where=""), t=TenantContext.require())]

    def get(self, review_id: UUID) -> ReviewDetail:
        with self._db.tx(readonly=True):
            self._access.require(Permission.GOVERNANCE_READ)
            review = self._review(review_id)
            rows = self._db.all(f"""
                select i.id, i.subject, i.group_id is not null as is_group, i.role_name, i.workspace_name,
                       i.member_count, i.assigned_at, i.last_sign_in_at, i.hints, i.decision, i.comment,
                       u.email as decided_by, i.decided_at, i.result, {_OWN} as own
                  from access_review_item i left join app_user u on u.id = i.decided_by
                 where i.tenant_id = :t and i.review_id = :r order by i.subject, i.role_name, i.workspace_name""",
                                t=TenantContext.require(), r=review_id, u=self._current_user.get().id)
            return ReviewDetail(review=review, items=[ReviewItemView(**r) for r in rows])

    def begin(self, name: str, due_at: datetime) -> ReviewDetail:
        with self._db.tx():
            self._access.require(Permission.GOVERNANCE_MANAGE)
            user, now, t = self._current_user.get(), self._now(), TenantContext.require()
            if due_at <= now:
                raise bad_request("The review has to be due in the future.")
            try:
                review_id: UUID = self._db.scalar("""
                    insert into access_review (tenant_id, name, status, due_at, created_by, created_at)
                    values (:t, :n, 'OPEN', :due, :u, :now) returning id""", t=t, n=name.strip(), due=due_at, u=user.id,
                                                  now=now)
            except UniqueViolation:
                raise conflict("A review is still open. Complete or cancel it first.") from None
            self._db.execute_many("""
                insert into access_review_item (tenant_id, review_id, assignment_id, user_id, group_id, subject,
                                                role_name, workspace_name, member_count, assigned_at, last_sign_in_at,
                                                hints)
                values (:t, :r, :id, :user_id, :group_id, :subject, :role_name, :workspace_name, :member_count,
                        :assigned_at, :last_sign_in_at, cast(:hints as text[]))""",
                                  [{**a, "t": t, "r": review_id} for a in self._assignments(now)])
            self._audit.record(user.actor, "ACCESS_REVIEW_STARTED", "access_review", review_id, {"name": name.strip()})
            return self.get(review_id)

    def decide(self, review_id: UUID, item_ids: list[UUID], keep: bool, comment: str) -> ReviewDetail:
        with self._db.tx():
            self._access.require(Permission.GOVERNANCE_MANAGE)
            self._open(review_id)
            user, t = self._current_user.get(), TenantContext.require()
            ids = list(dict.fromkeys(item_ids))
            if self._db.scalar(f"select exists (select 1 from access_review_item i where i.id = any(:ids) and {_OWN})",
                               ids=ids, t=t, u=user.id):
                raise forbidden("Somebody else has to decide on your own access.")
            changed = self._db.execute("""
                update access_review_item set decision = :d, comment = :c, decided_by = :u, decided_at = :now
                 where tenant_id = :t and review_id = :r and id = any(:ids)""", d="KEEP" if keep else "REVOKE",
                                       c=comment.strip(), u=user.id, now=self._now(), t=t, r=review_id, ids=ids)
            if changed != len(ids):
                raise not_found("Review item")
            return self.get(review_id)

    def complete(self, review_id: UUID) -> ReviewDetail:
        """Removes what was decided to be removed."""
        with self._db.tx():
            self._access.require(Permission.GOVERNANCE_MANAGE)
            review = self._open(review_id)
            if review.undecided:
                raise conflict(f"{many(review.undecided, 'assignment')} without a decision.")
            user, t = self._current_user.get(), TenantContext.require()
            removed: list[Row] = []
            for item in self._db.all("""
                    select id, assignment_id, subject, role_name from access_review_item
                     where tenant_id = :t and review_id = :r and decision = 'REVOKE' order by id""", t=t, r=review_id):
                ensure_administrator_remains(self._db, removed_assignment=item["assignment_id"])
                gone = not self._db.execute("delete from role_assignment where tenant_id = :t and id = :id", t=t,
                                            id=item["assignment_id"])
                self._db.execute("update access_review_item set result = :r where id = :id", id=item["id"],
                                 r="Was already gone" if gone else "Removed")
                if not gone:
                    removed.append(item)
            self._end(review_id, "COMPLETED", user.id)
            for item in removed:
                self._audit.record(user.actor, "ROLE_UNASSIGNED", "role_assignment", item["assignment_id"], {
                    "role": item["role_name"], "subject": item["subject"], "accessReviewId": str(review_id)})
            self._audit.record(user.actor, "ACCESS_REVIEW_COMPLETED", "access_review", review_id, {
                "name": review.name, "kept": review.items - review.to_remove, "removed": len(removed)})
            return self.get(review_id)

    def cancel(self, review_id: UUID) -> ReviewDetail:
        with self._db.tx():
            self._access.require(Permission.GOVERNANCE_MANAGE)
            review, user = self._open(review_id), self._current_user.get()
            self._end(review_id, "CANCELLED", user.id)
            self._audit.record(user.actor, "ACCESS_REVIEW_CANCELLED", "access_review", review_id, {"name": review.name})
            return self.get(review_id)

    def _end(self, review_id: UUID, status: str, user_id: UUID) -> None:
        self._db.execute("""
            update access_review set status = :s, completed_by = :u, completed_at = :now where id = :id""", s=status,
                         u=user_id, now=self._now(), id=review_id)

    def _open(self, review_id: UUID) -> ReviewView:
        self._db.scalar("select id from access_review where tenant_id = :t and id = :id for update",
                        t=TenantContext.require(), id=review_id)
        review = self._review(review_id)
        if review.status != "OPEN":
            raise conflict("The review is over.")
        return review

    def _review(self, review_id: UUID) -> ReviewView:
        row = self._db.optional(_REVIEW.format(where=" and r.id = :id"), t=TenantContext.require(), id=review_id)
        if row is None:
            raise not_found("Access review")
        return ReviewView(**row)

    def _assignments(self, now: datetime) -> list[Row]:
        rows = self._db.all("""
            select ra.id, ra.user_id, ra.group_id, coalesce(u.email, g.name) as subject, r.name as role_name,
                   w.name as workspace_name, ra.created_at as assigned_at, u.last_sign_in_at,
                   m.status = 'DISABLED' or u.status = 'DISABLED' as disabled,
                   case when ra.group_id is null then 1 else
                       (select count(*) from group_member gm where gm.group_id = ra.group_id) end as member_count,
                   array(select permission_code from role_permission p where p.role_id = ra.role_id) as permissions
              from role_assignment ra
              join role r on r.id = ra.role_id
              left join app_user u on u.id = ra.user_id
              left join tenant_membership m on m.tenant_id = ra.tenant_id and m.user_id = ra.user_id
              left join user_group g on g.id = ra.group_id
              left join workspace w on w.id = ra.workspace_id
             where ra.tenant_id = :t""", t=TenantContext.require())
        return [{**{k: v for k, v in r.items() if k not in ("disabled", "permissions")}, "hints": _hints(r, now)}
                for r in rows]


def _hints(a: Row, now: datetime) -> list[str]:
    """What a reviewer should know about an assignment."""
    hints, codes = [], set(a["permissions"])
    if a["group_id"] and not a["member_count"]:
        hints.append("The group has no members.")
    elif a["disabled"]:
        hints.append("The member is disabled.")
    elif a["user_id"] and a["last_sign_in_at"] is None:
        hints.append("Has never signed in.")
    elif a["user_id"] and a["last_sign_in_at"] < now - UNUSED_AFTER:
        hints.append(f"Has not signed in for {(now - a['last_sign_in_at']).days} days.")
    if codes >= _POWERFUL.keys():
        return [*hints, "Full control."]
    if powers := [text for code, text in _POWERFUL.items() if code in codes]:
        hints.append(f"Powerful: {', '.join(powers)}.")
    return hints + [f"One person {text}." for needed, text in _CONFLICTS if codes >= needed]
