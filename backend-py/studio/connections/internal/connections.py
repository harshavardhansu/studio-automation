"""Connections: management, resolution for executions, and health checks run by workers."""

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from studio.connections.api import CheckAssignment, ConnectionFailed, ModelUsage, UsageSource
from studio.connectors import CONNECTORS, OUTAGES, Connector
from studio.controlcenter import AutomationDirectory
from studio.identity import AccessControl, CurrentUser, CurrentUserProvider, Permission
from studio.secrets import CredentialBinding, CredentialDirectory, CredentialMaterial
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.events import EventBus
from studio.shared.hosts import host_allowed
from studio.shared.models import ApiModel, Timestamp
from studio.workflow import to_json
from studio.workforce import WorkerPrincipal, WorkerState

CHECK_WAIT = timedelta(seconds=60)  # for a worker to take a test, and again to finish it
# After so many failures in a row a connection rests. The rest doubles with every trial that fails too.
REST_AFTER, FIRST_REST, LONGEST_REST = 5, 30, 900  # seconds
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_POOL = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_MONITOR = Actor(None, "monitoring")


class ConnectionInput(ApiModel):
    """``name``, ``connector`` and ``environmentId`` cannot change later."""

    name: str
    connector: str
    environment_id: UUID | None = None
    description: str | None = None
    config: dict[str, Any]
    credential_id: UUID | None = None
    pool: str | None = None
    operations_per_minute: int | None = None
    check_interval_minutes: int | None = None
    enabled: bool = True


class ConnectionUpdate(ApiModel):
    connection: ConnectionInput
    version: int


class ConnectionView(ApiModel):
    """``failures_in_row``: how often tasks could not reach the system since it last answered. ``rests_until``:
    until then no task is handed out; afterwards one at a time, until one gets through."""

    id: UUID
    name: str
    description: str
    connector: str
    connector_version: int
    environment_id: UUID | None
    environment_name: str | None
    config: dict[str, Any]
    credential_id: UUID | None
    pool: str | None
    operations_per_minute: int | None
    check_interval_minutes: int | None
    enabled: bool
    health: str
    health_message: str
    health_at: Timestamp | None
    checking: bool
    failures_in_row: int
    rests_until: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class CheckView(ApiModel):
    id: UUID
    status: str
    requested_by: str
    message: str
    duration_ms: int | None
    created_at: Timestamp
    finished_at: Timestamp | None


class CheckResult(ApiModel):
    status: Literal["OK", "FAILED"]
    message: str = ""
    duration_ms: int = 0


class UsageRow(ApiModel):
    """``cost``: the sum of the answers whose price is known; None when no price is known."""

    month: str
    connection_id: UUID
    connection_name: str
    model: str
    purpose: str
    answers: int
    input_tokens: int
    output_tokens: int
    cost: str | None
    answers_without_price: int


_SELECT = """
    select c.id, c.name, c.description, c.connector, c.connector_version, c.environment_id, c.config, c.credential_id,
           c.pool, c.operations_per_minute, c.check_interval_minutes, c.enabled, c.health, c.health_message,
           c.health_at, c.created_at, c.updated_at, c.version, c.updated_by, r.rests_until,
           coalesce(r.failures, 0) as failures_in_row,
           exists (select 1 from connection_check k where k.connection_id = c.id and k.tenant_id = c.tenant_id
                      and k.status in ('QUEUED', 'RUNNING')) as checking
      from connection c left join connection_rest r on r.tenant_id = c.tenant_id and r.connection_id = c.id
     where c.tenant_id = :t"""


class ConnectionService:
    """Implements ``ConnectionDirectory``."""

    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher, events: EventBus,
                 directory: AutomationDirectory, credentials: CredentialDirectory) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._events = events
        self._directory = directory
        self._credentials = credentials

    # Management

    def connections(self) -> list[ConnectionView]:
        self._access.require(Permission.CONNECTION_READ)
        self._expire()
        return self._views(self._db.all(_SELECT + " order by c.name, c.created_at", t=TenantContext.require()))

    def get(self, connection_id: UUID) -> ConnectionView:
        self._access.require(Permission.CONNECTION_READ)
        self._expire()
        return self._views([self._row(connection_id)])[0]

    def checks(self, connection_id: UUID) -> list[CheckView]:
        self._access.require(Permission.CONNECTION_READ)
        self._expire()
        self._row(connection_id)
        return [CheckView(**r) for r in self._db.all("""
            select id, status, requested_by, message, duration_ms, created_at, finished_at from connection_check
             where tenant_id = :t and connection_id = :c order by created_at desc, id desc limit 50""",
                                                     t=TenantContext.require(), c=connection_id)]

    def create(self, r: ConnectionInput) -> ConnectionView:
        with self._db.tx():
            user, tenant_id = self._manager(), TenantContext.require()
            connector = CONNECTORS.get(r.connector)
            if connector is None:
                raise bad_request(f"There is no connector '{r.connector}'.")
            name = r.name.strip()
            if not _NAME.fullmatch(name):
                raise bad_request("The name must start with a letter or '_' and contain only letters, digits and '_' "
                                  "(at most 64).")
            if r.environment_id and self._directory.environment(r.environment_id) is None:
                raise bad_request("The environment does not exist.")
            clean = self._clean(connector, r, r.environment_id)
            if self._db.scalar("""
                    select exists (select 1 from connection where tenant_id = :t and name = :n
                                      and environment_id is not distinct from cast(:e as uuid))""",
                               t=tenant_id, n=name, e=r.environment_id):
                where = "this environment" if r.environment_id else "all environments"
                raise conflict(f"A connection named '{name}' already exists for {where}.")
            connection_id: UUID = self._db.scalar("""
                insert into connection (tenant_id, name, connector, connector_version, environment_id, description,
                                        config, credential_id, pool, operations_per_minute, check_interval_minutes,
                                        enabled, updated_by, created_at, updated_at)
                values (:t, :n, :k, :v, :e, :description, cast(:config as jsonb), :credential, :pool, :rate, :interval,
                        :enabled, :u, :now, :now) returning id""",
                                                  t=tenant_id, n=name, k=connector.key, v=connector.major,
                                                  e=r.environment_id, u=user.id, now=self._now(), **clean)
            self._audit.record(user.actor, "CONNECTION_CREATED", "connection", connection_id, {
                "name": name, "connector": connector.key, "hosts": connector.hosts(r.config)})
            return self.get(connection_id)

    def update(self, connection_id: UUID, r: ConnectionInput, version: int) -> ConnectionView:
        with self._db.tx():
            user, before = self._manager(), self._row(connection_id)
            if (r.name.strip(), r.connector, r.environment_id) != (
                    before["name"], before["connector"], before["environment_id"]):
                raise bad_request("The name, connector and environment of a connection cannot change. Create another.")
            connector = CONNECTORS[before["connector"]]
            # The settings changed, so the earlier health says nothing about them.
            if not self._db.execute("""
                    update connection set description = :description, config = cast(:config as jsonb),
                           credential_id = :credential, pool = :pool, operations_per_minute = :rate,
                           check_interval_minutes = :interval, enabled = :enabled, connector_version = :major,
                           health = 'UNKNOWN', health_message = '', health_at = null, updated_by = :u,
                           updated_at = :now, version = version + 1
                     where tenant_id = :t and id = :id and version = :v""",
                                    major=connector.major, u=user.id, now=self._now(), t=TenantContext.require(),
                                    id=connection_id, v=version,
                                    **self._clean(connector, r, before["environment_id"])):
                raise stale_version("The connection")
            self._wake(connection_id)
            after = self._row(connection_id)
            changed = [k for k in ("config", "credential_id", "pool", "operations_per_minute",
                                   "check_interval_minutes", "enabled", "description") if before[k] != after[k]]
            self._audit.record(user.actor, "CONNECTION_UPDATED", "connection", connection_id, {
                "name": before["name"], "changed": changed, "enabled": after["enabled"]})
            return self.get(connection_id)

    def delete(self, connection_id: UUID) -> None:
        with self._db.tx():
            user, row = self._manager(), self._row(connection_id)
            self._db.execute("delete from connection where tenant_id = :t and id = :id", t=TenantContext.require(),
                             id=connection_id)
            self._audit.record(user.actor, "CONNECTION_DELETED", "connection", connection_id, {"name": row["name"]})

    def _clean(self, connector: Connector, r: ConnectionInput, environment_id: UUID | None) -> dict[str, Any]:
        try:
            config = connector.check_config(r.config)
        except ValueError as e:
            raise bad_request(f"{e}.") from None
        description, pool = (r.description or "").strip(), (r.pool or "").strip() or None
        if len(description) > 2000:
            raise bad_request("The description may be at most 2000 characters.")
        if pool and not _POOL.fullmatch(pool):
            raise bad_request("The pool must be 1-40 lowercase letters, digits or '-'.")
        if r.operations_per_minute is not None and not 1 <= r.operations_per_minute <= 10_000:
            raise bad_request("The limit must be from 1 to 10000 operations per minute.")
        if r.check_interval_minutes is not None and not 5 <= r.check_interval_minutes <= 1440:
            raise bad_request("Regular checks may run every 5 to 1440 minutes.")
        if connector.credential_types and r.credential_id is None:
            raise bad_request(f"{connector.name} needs a credential.")
        if r.credential_id:
            credential = self._credentials.binding(r.credential_id)
            if credential is None:
                raise bad_request("The credential does not exist.")
            if credential.type not in connector.credential_types:
                raise bad_request(f"{connector.name} needs a credential of type "
                                  f"{' or '.join(connector.credential_types)}.")
            if credential.environment_id not in (None, environment_id):
                raise bad_request("The credential belongs to another environment.")
            for host in connector.hosts(config):
                if not host_allowed(credential.allowed_hosts, host):
                    raise bad_request(f"The credential '{credential.name}' may not be sent to {host}. Add the host to "
                                      "its allowed hosts first.")
        return {"config": to_json(config), "description": description, "pool": pool, "credential": r.credential_id,
                "rate": r.operations_per_minute, "interval": r.check_interval_minutes, "enabled": r.enabled}

    # ConnectionDirectory

    def resolve(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        row = self._db.optional(_SELECT + """
             and c.name = :n and (c.environment_id is null or c.environment_id = cast(:e as uuid))
             order by c.environment_id nulls last limit 1""", t=TenantContext.require(), n=name, e=environment_id)
        return self._usable(row)

    def _usable(self, row: Row | None) -> dict[str, Any] | None:
        if row is None or not row["enabled"]:
            return None
        return {"id": str(row["id"]), "name": row["name"], "pool": row["pool"],
                "operationsPerMinute": row["operations_per_minute"], **self._target(row)}

    def by_id(self, connection_id: UUID) -> dict[str, Any] | None:
        return self._usable(self._db.optional(_SELECT + " and c.id = :id", t=TenantContext.require(),
                                              id=connection_id))

    def available(self) -> list[dict[str, Any]]:
        return self._db.all("select id::text as id, name, connector from connection where tenant_id = :t and enabled "
                            "order by name", t=TenantContext.require())

    def enabled(self, connection_id: UUID) -> bool:
        return self._db.scalar("select enabled from connection where tenant_id = :t and id = :id",
                               t=TenantContext.require(), id=connection_id) is True

    def _target(self, row: Row) -> dict[str, Any]:
        """What the worker needs to reach the system."""
        binding = self._credentials.binding(row["credential_id"]) if row["credential_id"] else None
        return {"connector": row["connector"], "version": row["connector_version"], "config": row["config"],
                "credential": binding and _reference(binding)}

    # Rests

    def report(self, connection_id: UUID, error_code: str | None) -> None:
        if error_code not in OUTAGES:
            self._wake(connection_id)
            return
        now = self._now()
        # Tasks that were under way when the rest began say nothing new, so they do not prolong it.
        failures = self._db.scalar("""
            insert into connection_rest as r (connection_id, tenant_id, failures)
            select id, tenant_id, 1 from connection where tenant_id = :t and id = :c for key share
            on conflict (connection_id) do update set failures = r.failures + 1
             where r.rests_until is null or r.rests_until <= :now returning failures""",
                                   t=TenantContext.require(), c=connection_id, now=now)
        if failures is None or failures < REST_AFTER:
            return
        seconds = min(FIRST_REST * 2 ** min(failures - REST_AFTER, 10), LONGEST_REST)
        self._db.execute("update connection_rest set rests_until = :until where connection_id = :c",
                         until=now + timedelta(seconds=seconds), c=connection_id)
        self._queue(connection_id, _MONITOR.label)  # tells people, and may end the rest early

    def rests(self) -> dict[UUID, bool]:
        now = self._now()
        return {r["connection_id"]: r["rests_until"] > now for r in self._db.all("""
            select connection_id, rests_until from connection_rest
             where tenant_id = :t and rests_until is not null""", t=TenantContext.require())}

    def _wake(self, connection_id: UUID) -> None:
        self._db.execute("delete from connection_rest where tenant_id = :t and connection_id = :c",
                         t=TenantContext.require(), c=connection_id)

    # Language models

    def record_usage(self, source: UsageSource, usage: list[ModelUsage], first: int = 1) -> None:
        self._db.execute_many("""
            insert into model_usage (tenant_id, connection_id, connection_name, model, purpose, source_id, position,
                                     execution_id, input_tokens, output_tokens, cost, created_at)
            values (:t, :c, :name, :model, :purpose, :source, :position, :e, :input, :output, :cost, :now)
            on conflict (source_id, position) do nothing""", [
            {"t": TenantContext.require(), "c": source.connection_id, "name": source.connection_name,
             "model": u.model, "purpose": source.purpose, "source": source.id, "position": i,
             "e": source.execution_id, "input": u.input_tokens, "output": u.output_tokens,
             "cost": _cost(source.config, u), "now": self._now()} for i, u in enumerate(usage, first)])

    def budget_problem(self, connection_id: UUID) -> str | None:
        t = TenantContext.require()
        row = self._db.optional("select name, config->>'monthlyBudget' as budget from connection where tenant_id = :t "
                                "and id = :id", t=t, id=connection_id)
        if row is None or not row["budget"]:
            return None
        spent = self._db.scalar("""
            select coalesce(sum(cost), 0) from model_usage
             where tenant_id = :t and connection_id = :c and created_at >= :since""", t=t, c=connection_id,
                                since=_month(self._now()))
        if spent < Decimal(row["budget"]):
            return None
        return (f"The monthly budget of the connection '{row['name']}' ({row['budget']}) is used up. It starts again "
                "on the first of next month (UTC).")

    def usage(self, months: int) -> list[UsageRow]:
        """Per month, connection, model and purpose; newest month first."""
        self._access.require(Permission.CONNECTION_READ)
        since = _month(self._now())
        for _ in range(min(max(months, 1), 24) - 1):
            since = _month(since - timedelta(days=1))
        return [UsageRow(**r) for r in self._db.all("""
            select to_char(created_at at time zone 'UTC', 'YYYY-MM') as month, connection_id,
                   max(connection_name) as connection_name, model, purpose, count(*) as answers,
                   sum(input_tokens)::bigint as input_tokens, sum(output_tokens)::bigint as output_tokens,
                   sum(cost)::text as cost, count(*) filter (where cost is null) as answers_without_price
              from model_usage where tenant_id = :t and created_at >= :since
             group by 1, connection_id, model, purpose order by 1 desc, 3, model, purpose limit 1000""",
                                                    t=TenantContext.require(), since=since)]

    # Tests and monitoring

    def request_check(self, connection_id: UUID) -> ConnectionView:
        with self._db.tx():
            user = self._manager()
            self._expire()
            row = self._row(connection_id)
            if self._queue(connection_id, user.email):
                self._audit.record(user.actor, "CONNECTION_TESTED", "connection", connection_id, {"name": row["name"]})
            return self.get(connection_id)

    def _queue(self, connection_id: UUID, requested_by: str) -> bool:
        """False when a test is already waiting or running."""
        now = self._now()
        return self._db.execute("""
            insert into connection_check (tenant_id, connection_id, status, requested_by, created_at, expires_at)
            values (:t, :c, 'QUEUED', :by, :now, :until) on conflict do nothing""",
                                t=TenantContext.require(), c=connection_id, by=requested_by, now=now,
                                until=now + CHECK_WAIT) == 1

    def assign_checks(self, worker: WorkerPrincipal, state: WorkerState) -> list[CheckAssignment]:
        if not state.available:
            return []
        now, t = self._now(), worker.tenant_id
        mine = """
            select c.id from connection c where c.tenant_id = :t and (c.pool is null or c.pool = :pool)
               and 'connector:' || c.connector || ':' || c.connector_version = any(:capabilities)"""
        scope = {"t": t, "pool": state.pool, "capabilities": state.capabilities, "now": now}
        with self._db.tx():
            self._expire()
            for connection_id in self._db.scalars(mine + """
                    and c.enabled and c.check_interval_minutes is not null
                    and not exists (select 1 from connection_check k where k.connection_id = c.id
                                       and k.created_at > :now - make_interval(mins => c.check_interval_minutes))
                    limit 20""", **scope):
                self._queue(connection_id, _MONITOR.label)
            taken = self._db.all(f"""
                update connection_check set status = 'RUNNING', worker_id = :w, expires_at = :until
                 where id in (select id from connection_check where tenant_id = :t and status = 'QUEUED'
                                 and connection_id in ({mine}) order by created_at limit 5 for update skip locked)
                returning id, connection_id""", w=worker.id, until=now + CHECK_WAIT, **scope)
            return [CheckAssignment(id=c["id"], payload=self._target(self._row(c["connection_id"]))) for c in taken]

    def check_credential(self, worker: WorkerPrincipal, check_id: UUID) -> CredentialMaterial:
        row = self._row(self._running(worker, check_id))
        if row["credential_id"] is None:
            raise not_found("Credential")
        return self._credentials.reveal(row["credential_id"], worker.label, {"connectionCheckId": str(check_id)})

    def finish_check(self, worker: WorkerPrincipal, check_id: UUID, r: CheckResult) -> None:
        with self._db.tx():
            self._running(worker, check_id)
            self._finish(check_id, r.status, r.message, max(0, min(r.duration_ms, 2**31 - 1)))

    def _running(self, worker: WorkerPrincipal, check_id: UUID) -> UUID:
        found = self._db.optional("""
            select connection_id, status from connection_check where tenant_id = :t and id = :id and worker_id = :w""",
                                  t=worker.tenant_id, id=check_id, w=worker.id)
        if found is None:
            raise not_found("Connection test")
        if found["status"] != "RUNNING":
            raise conflict("The connection test has ended.")
        connection_id: UUID = found["connection_id"]
        return connection_id

    def _expire(self) -> None:
        """Ends tests that no worker took or finished in time."""
        with self._db.tx():
            for check in self._db.all("""
                    select id, status from connection_check where tenant_id = :t and status in ('QUEUED', 'RUNNING')
                       and expires_at <= :now for update skip locked""", t=TenantContext.require(), now=self._now()):
                self._finish(check["id"], "FAILED", "No online worker with this connector and pool took the test."
                             if check["status"] == "QUEUED" else "The worker did not finish the test in time.", None)

    def _finish(self, check_id: UUID, status: str, message: str, duration_ms: int | None) -> None:
        now, t, message = self._now(), TenantContext.require(), message.replace("\0", "")[:1000]
        check = self._db.one("""
            update connection_check set status = :s, message = :m, duration_ms = :d, finished_at = :now
             where id = :id returning connection_id, created_at""", s=status, m=message, d=duration_ms, now=now,
                             id=check_id)
        row = self._db.one(_SELECT + " and c.id = :id for update of c", t=t, id=check["connection_id"])
        if check["created_at"] < row["updated_at"]:
            return  # it tested settings that have changed since
        self._db.execute("""
            update connection set health = :s, health_message = :m, health_at = :now
             where tenant_id = :t and id = :id""",
                         s=status, m=message, now=now, t=t, id=row["id"])
        if status == "OK":
            self._wake(row["id"])
        # Keep the history bounded.
        self._db.execute("""
            delete from connection_check where tenant_id = :t and connection_id = :c and id not in (
                select id from connection_check where tenant_id = :t and connection_id = :c
                 order by created_at desc, id desc limit 200)""", t=t, c=row["id"])
        if (row["health"], status) == ("OK", "FAILED"):
            self._audit.record(_MONITOR, "CONNECTION_FAILED", "connection", row["id"],
                               {"name": row["name"], "message": message})
            self._events.publish(ConnectionFailed(t, row["id"], row["name"], message, row["updated_by"]))
        elif (row["health"], status) == ("FAILED", "OK"):
            self._audit.record(_MONITOR, "CONNECTION_RECOVERED", "connection", row["id"], {"name": row["name"]})

    # Helpers

    def _manager(self) -> CurrentUser:
        self._access.require(Permission.CONNECTION_MANAGE)
        return self._current_user.get()

    def _row(self, connection_id: UUID) -> Row:
        row = self._db.optional(_SELECT + " and c.id = :id", t=TenantContext.require(), id=connection_id)
        if row is None:
            raise not_found("Connection")
        return row

    def _views(self, rows: list[Row]) -> list[ConnectionView]:
        names = self._directory.environment_names({r["environment_id"] for r in rows if r["environment_id"]})
        now, views = self._now(), []
        for r in rows:
            interval = r["check_interval_minutes"]
            if interval and r["health_at"] and r["health_at"] < now - timedelta(minutes=3 * interval):
                # Regular checks stopped, for example because no worker is online.
                r = {**r, "health": "UNKNOWN", "health_message": "No recent check. Is a worker online?"}
            views.append(ConnectionView(**{k: v for k, v in r.items() if k != "updated_by"},
                                        environment_name=names.get(r["environment_id"])))
        return views


def _month(at: datetime) -> datetime:
    return at.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _cost(config: dict[str, Any], u: ModelUsage) -> Decimal | None:
    """None when the connection has no price for the model that was asked for."""
    names = {config.get("fallbackModel"): ("fallbackInputPrice", "fallbackOutputPrice"),
             config.get("model"): ("inputPrice", "outputPrice")}
    prices = [config.get(name) for name in names.get(u.requested, ())]
    if len(prices) != 2 or None in prices:
        return None
    return (u.input_tokens * Decimal(str(prices[0])) + u.output_tokens * Decimal(str(prices[1]))) / 1_000_000


def _reference(c: CredentialBinding) -> dict[str, Any]:
    return {"id": str(c.id), "name": c.name, "type": c.type, "headerName": c.header_name,
            "allowedHosts": c.allowed_hosts}


