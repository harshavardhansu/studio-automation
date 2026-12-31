"""Releases (ADR-0017): which version of an automation runs in an environment, and who agreed to it.

One version of an automation is live in an environment at a time. A new release replaces it; a rollback
brings it back without a new approval, because it had one. Neither whoever asks for a release nor whoever
published the version can approve it.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from studio.controlcenter.api import LiveVersionChanged, ReleaseDecided, ReleaseRequested
from studio.controlcenter.internal.directory import AutomationDirectoryService
from studio.identity import AccessControl, CurrentUser, CurrentUserProvider, MemberDirectory, Permission
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, forbidden, not_found
from studio.shared.events import EventBus, Settled
from studio.shared.models import ApiModel, Page, Timestamp, safe_paging
from studio.workflow import read_definition, to_json


class ReleaseDecisionView(ApiModel):
    user: str
    approved: bool
    comment: str
    decided_at: Timestamp


class MovedItem(ApiModel):
    """A trigger or queue that changed to the released version."""

    kind: str
    id: UUID
    name: str
    from_version: int


class ReleaseView(ApiModel):
    id: UUID
    workspace_id: UUID
    automation_id: UUID
    automation_name: str
    version_number: int
    change_notes: str
    environment_id: UUID
    environment_name: str
    status: str
    notes: str
    move_triggers: bool
    moved: list[MovedItem]
    approvals_required: int
    decisions: list[ReleaseDecisionView]
    replaces_id: UUID | None
    replaces_version: int | None
    requested_by: str
    published_by: str
    requested_at: Timestamp
    activated_at: Timestamp | None
    ended_at: Timestamp | None
    ended_by: str | None
    end_reason: str
    allowed_actions: list[str]


class IncludedVersion(ApiModel):
    """A workflow that the released one calls. Its version is fixed, so the release covers it."""

    automation_id: UUID
    name: str
    version_number: int


class ReleaseDetail(ApiModel):
    release: ReleaseView
    includes: list[IncludedVersion]
    # Members who may still approve it.
    approvers: list[str]


_SELECT = """
    select r.id, r.workspace_id, r.automation_id, a.name as automation_name, r.version_number, v.change_notes,
           r.environment_id, env.name as environment_name, r.status, r.notes, r.move_triggers, r.moved,
           r.approvals_required, r.replaces_id, p.version_number as replaces_version,
           r.requested_by as requester_id, ru.email as requested_by, v.created_by as publisher_id,
           pu.email as published_by, r.requested_at, r.activated_at, r.ended_at, eu.email as ended_by, r.end_reason,
           coalesce((select jsonb_agg(jsonb_build_object('userId', d.user_id, 'user', du.email, 'approved', d.approved,
                                                         'comment', d.comment, 'decidedAt', d.decided_at)
                                      order by d.decided_at)
                       from release_decision d join app_user du on du.id = d.user_id
                      where d.release_id = r.id), '[]') as decisions
      from release r
      join automation a on a.id = r.automation_id
      join automation_version v on v.automation_id = r.automation_id and v.version_number = r.version_number
      join environment env on env.id = r.environment_id
      join app_user ru on ru.id = r.requested_by
      join app_user pu on pu.id = v.created_by
      left join app_user eu on eu.id = r.ended_by
      left join release p on p.id = r.replaces_id
     where r.tenant_id = :t"""


class ReleaseService:
    """Audit entries come last in every transaction: they lock the tenant's audit history, and the engine
    takes the rows of queues and triggers before that lock."""

    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, members: MemberDirectory, directory: AutomationDirectoryService,
                 audit: AuditPublisher, events: EventBus) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._members = members
        self._directory = directory
        self._audit = audit
        self._events = events

    # Read

    def search(self, automation_id: UUID | None, environment_id: UUID | None, status: str | None, page: int,
               size: int) -> Page[ReleaseView]:
        scope = self._access.scope(Permission.AUTOMATION_READ)
        page, size = safe_paging(page, size)
        where, params = "", {"t": TenantContext.require(), "all": scope.all_workspaces, "ws": list(scope.workspace_ids)}
        for column, value in {"automation_id": automation_id, "environment_id": environment_id,
                              "status": status}.items():
            if value is not None:
                where += f" and r.{column} = :{column}"
                params[column] = value
        where += " and (:all or r.workspace_id = any(:ws))"
        with self._db.tx(readonly=True):
            total = self._db.scalar("select count(*) from release r where r.tenant_id = :t" + where, **params)
            rows = self._db.all(_SELECT + where + " order by r.requested_at desc, r.id desc limit :l offset :o",
                                l=size, o=page * size, **params)
            return Page(items=[self._view(r) for r in rows], page=page, size=size, total_items=total)

    def get(self, release_id: UUID) -> ReleaseDetail:
        with self._db.tx(readonly=True):
            row = self._row(release_id)
            waiting = row["status"] == "REQUESTED"
            return ReleaseDetail(release=self._view(row), includes=self._includes(row),
                                 approvers=self._approvers(row) if waiting else [])

    # Change

    def request(self, automation_id: UUID, version_number: int, environment_id: UUID, notes: str,
                move_triggers: bool) -> ReleaseView:
        with self._db.tx():
            automation = self._directory.automation(automation_id)
            if automation is None:
                raise not_found("Automation")
            self._access.require(Permission.RELEASE_REQUEST, automation.workspace_id)
            environment = self._directory.environment(environment_id)
            if environment is None:
                raise bad_request("The environment does not exist.")
            version = self._directory.version(automation_id, version_number)
            if version is None:
                raise bad_request(f"The automation has no version {version_number} with a workflow.")
            if automation.status != "ACTIVE" or environment.status != "ACTIVE" or version.status != "PUBLISHED":
                raise conflict("The automation, the version and the environment have to be active.")
            live = self._directory.released_version(automation_id, environment_id)
            if live == version_number:
                raise conflict(f"Version {version_number} is already released for {environment.name}.")
            user = self._current_user.get()
            needed = environment.approvals_required if environment.release_required else 0
            try:
                release_id: UUID = self._db.scalar("""
                    insert into release (tenant_id, workspace_id, automation_id, version_number, environment_id, status,
                                         notes, move_triggers, approvals_required, requested_by, requested_at)
                    values (:t, :ws, :a, :v, :env, 'REQUESTED', :notes, :move, :needed, :u, :now) returning id""",
                                                   t=TenantContext.require(), ws=automation.workspace_id,
                                                   a=automation_id, v=version_number, env=environment_id,
                                                   notes=notes.strip(), move=move_triggers, needed=needed, u=user.id,
                                                   now=self._now())
            except UniqueViolation:
                raise conflict(f"There is already an open request for {environment.name}. Decide on it or cancel it "
                               "first.") from None
            row = self._row(release_id)
            if needed == 0:
                self._activate(row, user)
            else:
                self._events.publish(ReleaseRequested(TenantContext.require(), release_id, _title(row), user.email,
                                                      self._approver_ids(row)))
            self._record(user, "RELEASE_REQUESTED", row, {"notes": notes.strip(), "approvalsRequired": needed})
            return self._view(self._row(release_id))

    def decide(self, release_id: UUID, approved: bool, comment: str) -> ReleaseView:
        with self._db.tx():
            row = self._locked(release_id, "REQUESTED")
            self._access.require(Permission.RELEASE_APPROVE, row["workspace_id"])
            user = self._current_user.get()
            if reason := _not_independent(row, user.id):
                raise forbidden(reason)
            if not approved and not comment.strip():
                raise bad_request("Say why you reject the release.")
            if not self._db.execute("""
                    insert into release_decision (tenant_id, release_id, user_id, approved, comment, decided_at)
                    values (:t, :r, :u, :a, :c, :now) on conflict do nothing""", t=TenantContext.require(),
                                    r=release_id, u=user.id, a=approved, c=comment.strip(), now=self._now()):
                raise conflict("You have already decided on this release.")
            given = sum(d["approved"] for d in row["decisions"]) + 1
            if not approved:
                self._end(release_id, "REJECTED", user, comment.strip())
            elif given >= row["approvals_required"]:
                self._activate(row, user)
            if not approved or given >= row["approvals_required"]:
                self._events.publish(Settled(TenantContext.require(), [release_id]))
                self._events.publish(ReleaseDecided(TenantContext.require(), release_id, _title(row), approved,
                                                    user.email, comment.strip(), row["requester_id"]))
            self._record(user, "RELEASE_APPROVED" if approved else "RELEASE_REJECTED", row,
                         {"comment": comment.strip()})
            return self._view(self._row(release_id))

    def cancel(self, release_id: UUID) -> ReleaseView:
        with self._db.tx():
            row = self._locked(release_id, "REQUESTED")
            user = self._current_user.get()
            if user.id != row["requester_id"]:
                self._access.require(Permission.RELEASE_APPROVE, row["workspace_id"])
            self._end(release_id, "CANCELLED", user, "")
            self._events.publish(Settled(TenantContext.require(), [release_id]))
            self._record(user, "RELEASE_CANCELLED", row)
            return self._view(self._row(release_id))

    def withdraw(self, release_id: UUID, reason: str, roll_back: bool) -> ReleaseView:
        """``roll_back``: the version that was live before is live again, for the triggers and queues too
        that this release had changed."""
        with self._db.tx():
            row = self._locked(release_id, "ACTIVE")
            self._access.require(Permission.RELEASE_APPROVE, row["workspace_id"])
            if roll_back:
                if row["replaces_id"] is None:
                    raise conflict("There is no earlier release to go back to.")
                former = self._directory.version(row["automation_id"], row["replaces_version"])
                if former is None or former.status != "PUBLISHED":
                    raise conflict(f"Version {row['replaces_version']} was retired.")
            user = self._current_user.get()
            self._end(release_id, "WITHDRAWN", user, reason.strip())
            if roll_back:
                self._db.execute("""
                    update release set status = 'ACTIVE', ended_at = null, ended_by = null, end_reason = '',
                           activated_at = :now where id = :id""", now=self._now(), id=row["replaces_id"])
            self._events.publish(LiveVersionChanged(
                row["automation_id"], row["environment_id"], row["replaces_version"] if roll_back else None,
                {UUID(m["id"]) for m in row["moved"]} if roll_back else set()))
            self._record(user, "RELEASE_ROLLED_BACK" if roll_back else "RELEASE_WITHDRAWN", row,
                         {"reason": reason.strip()})
            return self._view(self._row(release_id))

    def adopt(self, environment_id: UUID, versions: dict[UUID, int]) -> None:
        """What runs in an environment when releases become necessary there counts as released."""
        user = self._current_user.get()
        for automation_id, number in versions.items():
            automation, version = self._directory.automation(automation_id), self._directory.version(automation_id,
                                                                                                     number)
            if automation is None or version is None or version.status != "PUBLISHED" \
                    or self._directory.released_version(automation_id, environment_id):
                continue
            release_id = self._db.scalar("""
                insert into release (tenant_id, workspace_id, automation_id, version_number, environment_id, status,
                                     notes, move_triggers, approvals_required, requested_by, requested_at, activated_at)
                values (:t, :ws, :a, :v, :env, 'ACTIVE', :notes, false, 0, :u, :now, :now) returning id""",
                                         t=TenantContext.require(), ws=automation.workspace_id, a=automation_id,
                                         v=number, env=environment_id, u=user.id, now=self._now(),
                                         notes="In use when releases became necessary here. Nobody approved it.")
            self._record(user, "RELEASE_ADOPTED", self._row(release_id))

    def _activate(self, row: Row, user: CurrentUser) -> None:
        now, t = self._now(), TenantContext.require()
        former = self._db.optional("""
            update release set status = 'REPLACED', ended_at = :now, ended_by = :u, end_reason = :why
             where tenant_id = :t and automation_id = :a and environment_id = :env and status = 'ACTIVE'
            returning id""", now=now, u=user.id, t=t, a=row["automation_id"], env=row["environment_id"],
                                   why=f"Replaced by version {row['version_number']}")
        self._db.execute("""
            update release set status = 'ACTIVE', activated_at = :now, replaces_id = :former where id = :id""",
                         now=now, former=former["id"] if former else None, id=row["id"])
        event = LiveVersionChanged(row["automation_id"], row["environment_id"], row["version_number"],
                                   None if row["move_triggers"] else set())
        self._events.publish(event)
        self._db.execute("update release set moved = cast(:m as jsonb) where id = :id", m=to_json(event.moved),
                         id=row["id"])
        self._record(user, "RELEASE_ACTIVATED", row, {"moved": len(event.moved)})

    def _end(self, release_id: UUID, status: str, user: CurrentUser, reason: str) -> None:
        self._db.execute("""
            update release set status = :s, ended_at = :now, ended_by = :u, end_reason = :r where id = :id""",
                         s=status, now=self._now(), u=user.id, r=reason, id=release_id)

    # Helpers

    def _row(self, release_id: UUID) -> Row:
        row = self._db.optional(_SELECT + " and r.id = :id", t=TenantContext.require(), id=release_id)
        if row is None or not self._access.has(Permission.AUTOMATION_READ, row["workspace_id"]):
            raise not_found("Release")
        return row

    def _locked(self, release_id: UUID, status: str) -> Row:
        self._db.scalar("select id from release where tenant_id = :t and id = :id for update",
                        t=TenantContext.require(), id=release_id)
        row = self._row(release_id)
        if row["status"] != status:
            raise conflict(f"The release is {row['status'].lower()}.")
        return row

    def _approver_ids(self, row: Row) -> list[UUID]:
        decided = {UUID(d["userId"]) for d in row["decisions"]}
        return [u for u in self._members.holders(Permission.RELEASE_APPROVE, row["workspace_id"])
                if u not in decided and not _not_independent(row, u)]

    def _approvers(self, row: Row) -> list[str]:
        return sorted(e for u in self._approver_ids(row) if (e := self._members.active_member_email(u)))

    def _includes(self, row: Row) -> list[IncludedVersion]:
        found: dict[tuple[UUID, int], IncludedVersion] = {}
        pending = [(row["automation_id"], row["version_number"])]
        while pending:
            version = self._directory.version(*pending.pop())
            for call in read_definition(version.definition).calls if version else ():
                called = self._directory.version(*call)
                if called and call not in found:
                    found[call] = IncludedVersion(automation_id=call[0], name=called.automation_name,
                                                  version_number=call[1])
                    pending.append(call)
        return sorted(found.values(), key=lambda i: (i.name, i.version_number))

    def _view(self, row: Row) -> ReleaseView:
        user = self._current_user.get()
        approver = self._access.has(Permission.RELEASE_APPROVE, row["workspace_id"])
        actions = []
        if row["status"] == "REQUESTED":
            if approver and not _not_independent(row, user.id) and str(user.id) not in {
                    d["userId"] for d in row["decisions"]}:
                actions += ["APPROVE", "REJECT"]
            if approver or user.id == row["requester_id"]:
                actions.append("CANCEL")
        elif row["status"] == "ACTIVE" and approver:
            actions += ["WITHDRAW", *(["ROLL_BACK"] if row["replaces_id"] else [])]
        return ReleaseView(**{k: v for k, v in row.items() if k in ReleaseView.model_fields}, allowed_actions=actions)

    def _record(self, user: CurrentUser, action: str, row: Row, details: dict[str, Any] | None = None) -> None:
        self._audit.record(user.actor, action, "release", row["id"], {
            "automation": row["automation_name"], "versionNumber": row["version_number"],
            "environment": row["environment_name"], **{k: v for k, v in (details or {}).items() if v != ""}})


def _title(row: Row) -> str:
    return f"{row['automation_name']} v{row['version_number']} for {row['environment_name']}"


def _not_independent(row: Row, user_id: UUID) -> str | None:
    if user_id == row["requester_id"]:
        return "You asked for this release, so somebody else has to approve it."
    if user_id == row["publisher_id"]:
        return "You published this version, so somebody else has to approve it."
    return None
