"""Deployment environments and the rules for running automations in them (ADR-0017)."""

from collections.abc import Collection
from uuid import UUID

from psycopg.errors import UniqueViolation

from studio.controlcenter.api import EnvironmentOpened, VersionsInUse
from studio.controlcenter.internal.releases import ReleaseService
from studio.controlcenter.internal.support import trim
from studio.controlcenter.internal.workspaces import NamedRecords
from studio.identity import AccessControl, CurrentUserProvider, Permission, RoleDirectory
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, Timestamp


class EnvironmentView(ApiModel):
    id: UUID
    name: str
    type: str
    description: str
    status: str
    release_required: bool
    approvals_required: int
    runner_role_ids: list[UUID]
    stopped: bool
    stopped_reason: str
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class ExecutionPolicy(ApiModel):
    """``environment_required``: every execution needs an environment, so none escapes the rules for them."""

    environment_required: bool = False
    version: int = 0


_ENVIRONMENT = f"select {', '.join(EnvironmentView.model_fields)} from environment where tenant_id = :t"


class EnvironmentService(NamedRecords):
    """An environment's type is fixed at creation. New environments for production need releases unless
    somebody decides otherwise."""

    _DUPLICATE = "An environment with this name already exists."

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 roles: RoleDirectory, releases: ReleaseService, events: EventBus) -> None:
        super().__init__(db, access, current_user, audit)
        self._roles = roles
        self._releases = releases
        self._events = events

    def list(self) -> list[EnvironmentView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.ENVIRONMENT_READ)
            rows = self._db.all(_ENVIRONMENT + """
                order by case type when 'DEVELOPMENT' then 1 when 'TEST' then 2 when 'STAGING' then 3 else 4 end,
                         name""", t=TenantContext.require())
            return [EnvironmentView(**r) for r in rows]

    def create(self, name: str, type_: str, description: str | None,
               release_required: bool | None = None) -> EnvironmentView:
        with self._db.tx():
            self._access.require(Permission.ENVIRONMENT_MANAGE)
            actor = self._current_user.get()
            name = name.strip()
            required = type_ == "PRODUCTION" if release_required is None else release_required
            try:
                environment_id = self._db.scalar("""
                    insert into environment (tenant_id, name, type, description, release_required, created_by)
                    values (:t, :n, :type, :d, :r, :by) returning id""",
                                                 t=TenantContext.require(), n=name, type=type_, d=trim(description),
                                                 r=required, by=actor.id)
            except UniqueViolation:
                raise conflict(self._DUPLICATE) from None
            self._audit.record(actor.actor, "ENVIRONMENT_CREATED", "environment", environment_id,
                               {"name": name, "type": type_, "releaseRequired": required})
            return self._find(environment_id)

    def update(self, environment_id: UUID, name: str, description: str | None, status: str,
               version: int) -> EnvironmentView:
        with self._db.tx():
            self._access.require(Permission.ENVIRONMENT_MANAGE)
            before = self._find(environment_id)
            self._update("environment", before, name, description, status, version, self._DUPLICATE)
            return self._find(environment_id)

    def set_rules(self, environment_id: UUID, release_required: bool, approvals_required: int,
                  runner_role_ids: Collection[UUID], adopt: bool, version: int) -> EnvironmentView:
        """``adopt``: the versions that triggers and queues use here now count as released, so that new
        rules do not stop what is running."""
        with self._db.tx():
            self._access.require(Permission.ENVIRONMENT_MANAGE)
            before = self._find(environment_id)
            roles = tuple(sorted(set(runner_role_ids)))
            if not all(self._roles.role_exists(r) for r in roles):
                raise bad_request("There is no such role.")
            if not self._db.execute("""
                    update environment set release_required = :r, approvals_required = :a,
                           runner_role_ids = cast(:roles as uuid[]), updated_at = now(), version = version + 1
                     where id = :id and version = :v""", r=release_required, a=approvals_required, roles=[*roles],
                                    id=environment_id, v=version):
                raise stale_version("Environment")
            after = self._find(environment_id)
            self._events.publish(EnvironmentOpened(environment_id))
            rules = ("release_required", "approvals_required", "runner_role_ids")
            self._audit.record(self._current_user.get().actor, "ENVIRONMENT_RULES_CHANGED", "environment",
                               environment_id, {"name": before.name,
                                                "before": before.model_dump(mode="json", include=set(rules)),
                                                "after": after.model_dump(mode="json", include=set(rules))})
            if adopt and release_required and not before.release_required:
                used = VersionsInUse(environment_id)
                self._events.publish(used)
                self._releases.adopt(environment_id, used.versions)
            return after

    def stop(self, environment_id: UUID, reason: str) -> EnvironmentView:
        """No new executions start here. Those that run already continue."""
        with self._db.tx():
            self._access.require(Permission.ENVIRONMENT_MANAGE)
            before = self._find(environment_id)
            self._db.execute("""
                update environment set stopped = true, stopped_reason = :r, updated_at = now(), version = version + 1
                 where id = :id""", r=reason.strip(), id=environment_id)
            self._audit.record(self._current_user.get().actor, "ENVIRONMENT_STOPPED", "environment", environment_id,
                               {"name": before.name, "reason": reason.strip()})
            return self._find(environment_id)

    def resume(self, environment_id: UUID) -> EnvironmentView:
        with self._db.tx():
            self._access.require(Permission.ENVIRONMENT_MANAGE)
            before = self._find(environment_id)
            if before.stopped:
                self._db.execute("""
                    update environment set stopped = false, stopped_reason = '', updated_at = now(),
                           version = version + 1 where id = :id""", id=environment_id)
                self._events.publish(EnvironmentOpened(environment_id))
                self._audit.record(self._current_user.get().actor, "ENVIRONMENT_RESUMED", "environment",
                                   environment_id, {"name": before.name})
            return self._find(environment_id)

    def policy(self) -> ExecutionPolicy:
        with self._db.tx(readonly=True):
            self._access.require(Permission.ENVIRONMENT_READ)
            return self._policy()

    def set_policy(self, environment_required: bool, version: int) -> ExecutionPolicy:
        with self._db.tx():
            self._access.require(Permission.ENVIRONMENT_MANAGE)
            user = self._current_user.get()
            if not self._db.execute("""
                    insert into execution_policy (tenant_id, environment_required, updated_by, updated_at)
                    select :t, :r, :u, now()
                     where :v = 0 or exists (select 1 from execution_policy where tenant_id = :t)
                    on conflict (tenant_id) do update
                       set environment_required = excluded.environment_required, updated_by = excluded.updated_by,
                           updated_at = now(), version = execution_policy.version + 1
                     where execution_policy.version = :v""",
                                    t=TenantContext.require(), r=environment_required, u=user.id, v=version):
                raise stale_version("The rule")
            self._audit.record(user.actor, "EXECUTION_POLICY_CHANGED", "tenant", TenantContext.require(),
                               {"environmentRequired": environment_required})
            return self._policy()

    def _policy(self) -> ExecutionPolicy:
        row = self._db.optional("select environment_required, version from execution_policy where tenant_id = :t",
                                t=TenantContext.require())
        return ExecutionPolicy(**row) if row else ExecutionPolicy()

    def _find(self, environment_id: UUID) -> EnvironmentView:
        row = self._db.optional(_ENVIRONMENT + " and id = :id", t=TenantContext.require(), id=environment_id)
        if row is None:
            raise not_found("Environment")
        return EnvironmentView(**row)
