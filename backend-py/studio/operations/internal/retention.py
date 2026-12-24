"""Retention (ADR-0017): how long details are kept, and holds that keep them longer.

The database decides what may be deleted at all (see migration V11): nothing of the last 30 days, no audit
history, nothing on hold. The figures of an execution stay: which version ran, where, when and how it ended.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field

from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import conflict, not_found, stale_version
from studio.shared.models import ApiModel, Timestamp

BATCH = 500
NIGHT = time(1, 30, tzinfo=UTC)
Days = Annotated[int, Field(ge=30, le=3650)] | None
_ENGINE = Actor(None, "retention")


class RetentionRules(ApiModel):
    """Days after which details are deleted; null: kept. ``evidence``: pictures and logs of workers.
    ``execution``: inputs, results, steps, logs and payloads of ended executions, and technical history."""

    evidence_days: Days = None
    execution_days: Days = None
    document_days: Days = None
    notification_days: Days = None
    version: int = 0


class RetentionRun(ApiModel):
    finished_at: Timestamp
    deleted: dict[str, int]


class HoldView(ApiModel):
    execution_id: UUID
    automation_name: str
    created_at: Timestamp
    reason: str


class RetentionView(ApiModel):
    rules: RetentionRules
    runs: list[RetentionRun]
    holds: list[HoldView]


class RetentionService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit

    def get(self) -> RetentionView:
        with self._db.tx(readonly=True):
            self._access.require(Permission.GOVERNANCE_READ)
            t = TenantContext.require()
            return RetentionView(rules=self._rules(), runs=[RetentionRun(**r) for r in self._db.all("""
                select finished_at, deleted from retention_run where tenant_id = :t
                 order by finished_at desc limit 30""", t=t)], holds=[HoldView(**r) for r in self._db.all("""
                select e.id as execution_id, a.name as automation_name, e.created_at, e.hold_reason as reason
                  from execution e join automation a on a.id = e.automation_id
                 where e.tenant_id = :t and e.hold_reason is not null order by e.created_at desc limit 200""", t=t)])

    def set(self, r: RetentionRules) -> RetentionView:
        with self._db.tx():
            self._access.require(Permission.GOVERNANCE_MANAGE)
            user, t, before = self._current_user.get(), TenantContext.require(), self._rules()
            values = r.model_dump(exclude={"version"})
            if before.version != r.version or not self._db.execute("""
                    insert into retention_policy (tenant_id, evidence_days, execution_days, document_days,
                                                  notification_days, updated_by, updated_at)
                    values (:t, :evidence_days, :execution_days, :document_days, :notification_days, :u, :now)
                    on conflict (tenant_id) do update
                       set evidence_days = excluded.evidence_days, execution_days = excluded.execution_days,
                           document_days = excluded.document_days, notification_days = excluded.notification_days,
                           updated_by = excluded.updated_by, updated_at = excluded.updated_at,
                           version = retention_policy.version + 1
                     where retention_policy.version = :v""", t=t, u=user.id, now=self._now(), v=r.version, **values):
                raise stale_version("The retention rules")
            self._audit.record(user.actor, "RETENTION_RULES_CHANGED", "tenant", t, {
                "before": before.model_dump(by_alias=True, exclude={"version"}),
                "after": r.model_dump(by_alias=True, exclude={"version"})})
            return self.get()

    def hold(self, execution_id: UUID, reason: str | None) -> None:
        """Keeps the details of an execution, for example for an investigation. Without a reason: ends the hold."""
        with self._db.tx():
            t = TenantContext.require()
            row = self._db.optional(
                "select workspace_id, purged_at, hold_reason from execution where tenant_id = :t and "
                "id = :id for update",
                t=t,
                id=execution_id,
            )
            if row is None or not self._access.has(Permission.EXECUTION_READ, row["workspace_id"]):
                raise not_found("Execution")
            self._access.require(Permission.GOVERNANCE_MANAGE)
            if reason and row["purged_at"]:
                raise conflict("The details of this execution were already deleted.")
            self._db.execute("update execution set hold_reason = :r where id = :id",
                             r=reason.strip() if reason else None, id=execution_id)
            self._audit.record(self._current_user.get().actor,
                               "EXECUTION_HOLD_PLACED" if reason else "EXECUTION_HOLD_ENDED", "execution", execution_id,
                               {"reason": reason.strip() if reason else row["hold_reason"] or ""})

    def _rules(self) -> RetentionRules:
        row = self._db.optional("""
            select evidence_days, execution_days, document_days, notification_days, version from retention_policy
             where tenant_id = :t""", t=TenantContext.require())
        return RetentionRules(**row) if row else RetentionRules()

    # Engine side

    def apply(self) -> datetime:
        """Engine task RETENTION: deletes one batch of everything that is old enough. Returns when to go on."""
        rules, now, t = self._rules(), self._now(), TenantContext.require()
        deleted: dict[str, int] = {}

        def clean(name: str, days: int | None, sql: str, **params: Any) -> None:
            if days is not None:
                deleted[name] = int(self._db.scalar(sql, days=days, most=BATCH, **params) or 0)

        clean("evidence", rules.evidence_days, "select retention_delete_evidence(:days, :most)")
        clean("executions", rules.execution_days, "select retention_clear_executions(:days, :most)")
        clean("history", rules.execution_days, "select retention_delete_history(:days, :most)")
        clean("documents", rules.document_days, """
            with old as (delete from document where id in (
                select d.id from document d left join execution e on e.id = d.execution_id
                 where d.tenant_id = :t and d.created_at < now() - make_interval(days => :days)
                   and e.hold_reason is null and (e.id is null or e.ended_at is not null) limit :most) returning 1)
            select count(*) from old""", t=t)
        clean("notifications", rules.notification_days, """
            with old as (delete from notification where id in (
                select id from notification where tenant_id = :t and created_at < now() - make_interval(days => :days)
                 limit :most) returning 1)
            select count(*) from old""", t=t)
        deleted = {name: n for name, n in deleted.items() if n}
        if deleted:
            with self._db.tx():
                self._db.execute("""
                    insert into retention_run (tenant_id, deleted, finished_at) values (:t, cast(:d as jsonb), :now)""",
                                 t=t, d=json.dumps(deleted), now=now)
                self._audit.record(_ENGINE, "RETENTION_APPLIED", "tenant", t, deleted)
        if any(n >= BATCH for n in deleted.values()):
            return now + timedelta(seconds=5)
        night = datetime.combine(now.date(), NIGHT)
        return night if night > now else night + timedelta(days=1)

