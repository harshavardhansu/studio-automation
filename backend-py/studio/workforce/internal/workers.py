"""Workers (ADR-0007): management by tenant administrators, registration with one-time keys,
authentication of worker requests, heartbeats, and automatic quarantine.

Only SHA-256 hashes of registration keys and worker secrets are stored. Both are 256-bit random
values, so a fast hash is sufficient.
"""

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import Field

from studio.identity import AccessControl, CurrentUser, CurrentUserProvider, Permission
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext, current_request
from studio.shared.db import Database, Row
from studio.shared.errors import ApiError, bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, Timestamp
from studio.shared.settings import WorkforceSettings
from studio.workforce.api import AgentReport, MachineReport, WorkerPrincipal, WorkerState

QUARANTINE_AFTER_FAILURES = 3
REGISTRATION_KEY_VALIDITY = timedelta(hours=1)
_POOL = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_CAPABILITY = re.compile(r"[a-z][a-z0-9:-]{0,39}")
_VERSION = re.compile(r"([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?:[-.+][A-Za-z0-9.-]+)?")
_ENGINE = Actor(None, "engine")


class WorkerInput(ApiModel):
    name: str | None = None
    description: str | None = None
    pool: str | None = None


class WorkerView(ApiModel):
    id: UUID
    name: str
    description: str
    pool: str
    registration: str
    state: str
    maintenance: bool
    quarantined: bool
    quarantine_reason: str | None
    consecutive_failures: int
    capabilities: list[str]
    agent_version: str | None
    os: str | None
    host_name: str | None
    session_type: str | None
    slots: int
    machine: MachineReport
    registered_at: Timestamp | None
    heartbeat_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class CreatedWorker(ApiModel):
    """The registration key is shown once; only its hash is kept."""

    worker: WorkerView
    registration_key: str = Field(repr=False)
    registration_key_expires_at: Timestamp


class WorkerEventView(ApiModel):
    id: UUID
    event: str
    message: str
    details: dict[str, Any]
    actor: str
    occurred_at: Timestamp


class Registration(ApiModel):
    worker_id: UUID
    tenant_id: UUID
    name: str
    pool: str
    secret: str = Field(repr=False)


_SELECT = """
    select id, name, description, pool, status as registration, maintenance, quarantined, quarantine_reason,
           consecutive_failures, capabilities, agent_version, os, host_name, session_type, slots, machine,
           registered_at, heartbeat_at, created_at, updated_at, version
      from worker where tenant_id = :t"""


class WorkerService:
    """Implements ``WorkerRegistry``."""

    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher, settings: WorkforceSettings) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._offline_after = timedelta(seconds=settings.offline_after)
        self._minimum_version = settings.minimum_agent_version

    # Management (tenant members)

    def workers(self) -> list[WorkerView]:
        self._access.require(Permission.WORKER_READ)
        return [self._view(r) for r in self._db.all(_SELECT + " order by name", t=TenantContext.require())]

    def get(self, worker_id: UUID) -> WorkerView:
        self._access.require(Permission.WORKER_READ)
        return self._worker(worker_id)

    def events(self, worker_id: UUID, limit: int) -> list[WorkerEventView]:
        self._access.require(Permission.WORKER_READ)
        self._worker(worker_id)
        return [WorkerEventView(**r) for r in self._db.all("""
            select id, event, message, details, actor_label as actor, occurred_at from worker_event
             where tenant_id = :t and worker_id = :w order by occurred_at desc, id desc limit :l""",
                                                           t=TenantContext.require(), w=worker_id,
                                                           l=min(max(limit, 1), 500))]

    def create(self, r: WorkerInput) -> CreatedWorker:
        with self._db.tx():
            user = self._manager()
            name, description, pool = _clean(r)
            self._check_name(name, None)
            now, tenant_id = self._now(), TenantContext.require()
            worker_id: UUID = self._db.scalar("""
                insert into worker (tenant_id, name, description, pool, status, created_by, created_at, updated_at)
                values (:t, :n, :d, :p, 'PENDING_REGISTRATION', :u, :now, :now) returning id""",
                                              t=tenant_id, n=name, d=description, p=pool, u=user.id, now=now)
            self._db.execute("insert into worker_credential (worker_id, tenant_id, updated_at) values (:w, :t, :now)",
                             w=worker_id, t=tenant_id, now=now)
            created = self._new_key(worker_id, now)
            self.event(worker_id, "CREATED", f"Created by {user.email}", {"pool": pool}, user.email)
            self._audit.record(user.actor, "WORKER_CREATED", "worker", worker_id, {"name": name, "pool": pool})
            return created

    def issue_registration_key(self, worker_id: UUID) -> CreatedWorker:
        with self._db.tx():
            user = self._manager()
            worker = self._worker(worker_id)
            if worker.registration == "REVOKED":
                raise conflict("The worker is revoked. Create a new worker instead.")
            created = self._new_key(worker_id, self._now())
            self.event(worker_id, "REGISTRATION_KEY_ISSUED", f"New registration key issued by {user.email}", {},
                       user.email)
            self._audit.record(user.actor, "WORKER_REGISTRATION_KEY_ISSUED", "worker", worker_id,
                               {"name": worker.name})
            return created

    def _new_key(self, worker_id: UUID, now: datetime) -> CreatedWorker:
        key, expires = f"wrk_reg_{secrets.token_urlsafe(32)}", now + REGISTRATION_KEY_VALIDITY
        self._db.execute("""
            update worker_credential set registration_key_hash = :h, registration_expires_at = :exp, updated_at = :now
             where worker_id = :w""", h=_hash(key), exp=expires, now=now, w=worker_id)
        return CreatedWorker(worker=self._worker(worker_id), registration_key=key, registration_key_expires_at=expires)

    def update(self, worker_id: UUID, r: WorkerInput, version: int) -> WorkerView:
        with self._db.tx():
            user = self._manager()
            before = self._worker(worker_id)
            name, description, pool = _clean(r)
            self._check_name(name, worker_id)
            if not self._db.execute("""
                    update worker set name = :n, description = :d, pool = :p, updated_at = :now, version = version + 1
                     where tenant_id = :t and id = :id and version = :v""", n=name, d=description, p=pool,
                                    now=self._now(), t=TenantContext.require(), id=worker_id, v=version):
                raise stale_version("The worker")
            details = {"before": {"name": before.name, "pool": before.pool}, "after": {"name": name, "pool": pool}}
            self.event(worker_id, "UPDATED", f"Updated by {user.email}", details, user.email)
            self._audit.record(user.actor, "WORKER_UPDATED", "worker", worker_id, details)
            return self._worker(worker_id)

    def set_maintenance(self, worker_id: UUID, enabled: bool) -> WorkerView:
        with self._db.tx():
            user = self._manager()
            worker = self._worker(worker_id)
            if worker.maintenance == enabled:
                return worker
            event = "MAINTENANCE_ON" if enabled else "MAINTENANCE_OFF"
            return self._change(user, worker, event, f"Maintenance {'started' if enabled else 'ended'} by {user.email}",
                                {}, "maintenance = :enabled", enabled=enabled)

    def quarantine(self, worker_id: UUID, reason: str | None) -> WorkerView:
        with self._db.tx():
            user = self._manager()
            why = (reason or "").strip() or f"Quarantined by {user.email}"
            if len(why) > 1000:
                raise bad_request("The reason may be at most 1000 characters.")
            return self._change(user, self._worker(worker_id), "QUARANTINED", why, {"reason": why},
                                "quarantined = true, quarantine_reason = :why", why=why)

    def release(self, worker_id: UUID) -> WorkerView:
        with self._db.tx():
            user = self._manager()
            worker = self._worker(worker_id)
            if not worker.quarantined:
                return worker
            return self._change(user, worker, "RELEASED", f"Released from quarantine by {user.email}", {},
                                "quarantined = false, quarantine_reason = null, consecutive_failures = 0")

    def revoke(self, worker_id: UUID) -> WorkerView:
        with self._db.tx():
            user = self._manager()
            worker = self._worker(worker_id)
            if worker.registration == "REVOKED":
                return worker
            self._db.execute("""
                update worker_credential set revoked_at = :now, secret_hash = null, registration_key_hash = null,
                       registration_expires_at = null, updated_at = :now where worker_id = :w""",
                             now=self._now(), w=worker_id)
            return self._change(user, worker, "REVOKED", f"Credentials revoked by {user.email}", {},
                                "status = 'REVOKED'")

    def _change(self, user: CurrentUser, worker: WorkerView, event: str, message: str, details: dict[str, Any],
                assignments: str, **params: Any) -> WorkerView:
        self._db.execute(f"update worker set {assignments}, updated_at = :now, version = version + 1 "
                         "where tenant_id = :t and id = :id", now=self._now(), t=TenantContext.require(), id=worker.id,
                         **params)
        self.event(worker.id, event, message, {}, user.email)
        self._audit.record(user.actor, f"WORKER_{event}", "worker", worker.id, {"name": worker.name, **details})
        return self._worker(worker.id)

    def _manager(self) -> CurrentUser:
        self._access.require(Permission.WORKER_MANAGE)
        return self._current_user.get()

    def _check_name(self, name: str, own_id: UUID | None) -> None:
        if self._db.scalar("""
                select exists (select 1 from worker where tenant_id = :t and lower(name) = lower(:n)
                                  and id is distinct from cast(:id as uuid))""",
                           t=TenantContext.require(), n=name, id=own_id):
            raise conflict(f"A worker named '{name}' already exists.")

    # Registration and authentication (worker program)

    def register(self, key: str | None, report: AgentReport | None) -> Registration:
        """Exchanges a one-time registration key for the worker's secret."""
        key_hash, now = _hash((key or "").strip()), self._now()
        found = self._db.optional("""
            select worker_id, tenant_id from worker_credential
             where registration_key_hash = :h and registration_expires_at > :now and revoked_at is null""",
                                  h=key_hash, now=now)
        if found is None:
            raise _unauthorized("The registration key is invalid, already used or expired.")
        worker_id, tenant_id = found["worker_id"], found["tenant_id"]
        clean = self._clean_report(report)
        with TenantContext.run_as(tenant_id), self._db.tx():
            secret = f"wrk_{secrets.token_urlsafe(32)}"
            if not self._db.execute("""
                    update worker_credential set secret_hash = :s, registration_key_hash = null,
                           registration_expires_at = null, updated_at = :now
                     where worker_id = :w and registration_key_hash = :h""",
                                    s=_hash(secret), now=now, w=worker_id, h=key_hash):
                raise _unauthorized("The registration key was used by another request.")
            self._db.execute("""
                update worker set status = 'ACTIVE', registered_at = :now, updated_at = :now, version = version + 1
                 where tenant_id = :t and id = :id and status <> 'REVOKED'""", now=now, t=tenant_id, id=worker_id)
            self._store_report(worker_id, clean, now)
            worker = self._worker(worker_id)
            label = WorkerPrincipal(worker_id, tenant_id, worker.name, worker.pool).label
            self.event(worker_id, "REGISTERED",
                       f"Registered from {clean['host']} ({clean['os']}), agent {clean['version']}",
                       {"capabilities": clean["capabilities"]}, label)
            self._audit.record(Actor(None, label), "WORKER_REGISTERED", "worker", worker_id,
                               {"hostName": clean["host"], "agentVersion": clean["version"]})
            return Registration(worker_id=worker_id, tenant_id=tenant_id, name=worker.name, pool=worker.pool,
                                secret=secret)

    def authenticate(self, header: str | None) -> WorkerPrincipal | None:
        """Checks ``Authorization: Worker <workerId>.<secret>``."""
        scheme, _, token = (header or "").partition(" ")
        worker_id, dot, secret = token.strip().partition(".")
        if scheme != "Worker" or not dot or len(token) > 300:
            return None
        try:
            found = self._db.optional("""
                select tenant_id, secret_hash from worker_credential
                 where worker_id = :w and secret_hash is not null and revoked_at is null""", w=UUID(worker_id))
        except ValueError:
            return None
        if found is None or not hmac.compare_digest(_hash(secret), found["secret_hash"]):
            return None
        with TenantContext.run_as(found["tenant_id"]):
            row = self._db.optional("""
                select id, tenant_id, name, pool from worker
                 where tenant_id = :t and id = :id and status = 'ACTIVE'""", t=found["tenant_id"], id=UUID(worker_id))
        return WorkerPrincipal(**row) if row else None

    def sign_in(self, header: str | None) -> None:
        """Authenticates a worker request and binds the worker's tenant to it, so row-level security
        applies to everything the request touches."""
        worker = self.authenticate(header)
        if worker is None:
            raise _unauthorized("Worker credentials are required.")
        request = current_request()
        assert request is not None
        request.tenant_id = worker.tenant_id
        request.cache[WorkerPrincipal] = worker

    # WorkerRegistry

    def current(self) -> WorkerPrincipal:
        request = current_request()
        worker = request.cache.get(WorkerPrincipal) if request else None
        if not isinstance(worker, WorkerPrincipal):
            raise _unauthorized("Worker credentials are required.")
        return worker

    def heartbeat(self, worker: WorkerPrincipal, report: AgentReport | None, busy: int) -> WorkerState:
        with self._db.tx():
            now, clean = self._now(), self._clean_report(report)
            before = self._worker(worker.id)
            self._store_report(worker.id, clean, now)
            if before.heartbeat_at and self._online(before.heartbeat_at):
                self._count_usage(worker.id, (now - before.heartbeat_at).total_seconds(), clean["slots"], busy, now)
            else:
                self.event(worker.id, "ONLINE", f"Online from {clean['host']}, agent {clean['version']}",
                           {"capabilities": clean["capabilities"], "sessionType": clean["session"]}, worker.label)
            state = self.state(worker.id)
            assert state is not None
            return state

    def _count_usage(self, worker_id: UUID, seconds: float, slots: int, busy: int, now: datetime) -> None:
        """The time since the last heartbeat counts for the hour in which it ends."""
        self._db.execute("""
            insert into worker_usage (tenant_id, worker_id, hour, slot_seconds, busy_seconds)
            values (:t, :w, date_trunc('hour', cast(:now as timestamptz)), :slots, :busy)
            on conflict (tenant_id, worker_id, hour) do update
               set slot_seconds = worker_usage.slot_seconds + excluded.slot_seconds,
                   busy_seconds = worker_usage.busy_seconds + excluded.busy_seconds""",
                         t=TenantContext.require(), w=worker_id, now=now, slots=round(seconds * slots),
                         busy=round(seconds * min(busy, slots)))

    def state(self, worker_id: UUID) -> WorkerState | None:
        row = self._db.optional(_SELECT + " and id = :id", t=TenantContext.require(), id=worker_id)
        if row is None:
            return None
        w = self._view(row)
        return WorkerState(id=w.id, name=w.name, pool=w.pool, capabilities=w.capabilities, slots=w.slots,
                           interactive_session=w.session_type == "ATTENDED", available=w.state == "ONLINE")

    def lock(self, worker_id: UUID) -> None:
        self._db.scalar("select id from worker where tenant_id = :t and id = :id for update",
                        t=TenantContext.require(), id=worker_id)

    def task_finished(self, worker_id: UUID, task_id: UUID, infrastructure_failure: bool, message: str) -> None:
        tenant_id = TenantContext.require()
        failures = self._db.scalar("""
            update worker set consecutive_failures = case when :failed then consecutive_failures + 1 else 0 end
             where tenant_id = :t and id = :id returning consecutive_failures""",
                                   failed=infrastructure_failure, t=tenant_id, id=worker_id)
        if failures < QUARANTINE_AFTER_FAILURES:
            return
        reason = (f"Quarantined automatically after {failures} consecutive infrastructure failures. "
                  f"Last: {message[:500]}")
        if self._db.execute("""
                update worker set quarantined = true, quarantine_reason = :r, updated_at = :now, version = version + 1
                 where tenant_id = :t and id = :id and not quarantined""",
                            r=reason, now=self._now(), t=tenant_id, id=worker_id):
            self.event(worker_id, "QUARANTINED", reason, {"taskId": str(task_id)}, _ENGINE.label)
            self._audit.record(_ENGINE, "WORKER_QUARANTINED", "worker", worker_id, {"reason": reason})

    def event(self, worker_id: UUID, event: str, message: str, details: Mapping[str, Any], actor_label: str) -> None:
        self._db.execute("""
            insert into worker_event (tenant_id, worker_id, event, message, details, actor_label, occurred_at)
            values (:t, :w, :e, :m, cast(:d as jsonb), :a, :now)""", t=TenantContext.require(), w=worker_id, e=event,
                         m=message.strip()[:2000], d=json.dumps(details), a=actor_label, now=self._now())

    # Helpers

    def _store_report(self, worker_id: UUID, r: dict[str, Any], now: datetime) -> None:
        self._db.execute("""
            update worker set capabilities = cast(:capabilities as text[]), agent_version = :version, os = :os,
                   host_name = :host, session_type = :session, slots = :slots, machine = cast(:machine as jsonb),
                   heartbeat_at = :now
             where tenant_id = :t and id = :id""", now=now, t=TenantContext.require(), id=worker_id, **r)

    def _clean_report(self, r: AgentReport | None) -> dict[str, Any]:
        if r is None:
            raise bad_request("The worker report is required.")
        version = (r.agent_version or "").strip()
        match = _VERSION.fullmatch(version)
        if match is None:
            raise bad_request("agentVersion must be a version such as 1.2.3.")
        minimum = _VERSION.fullmatch(self._minimum_version)
        assert minimum is not None
        if tuple(map(int, match.groups())) < tuple(map(int, minimum.groups())):
            raise ApiError(400, "agent-outdated", "Worker program outdated",
                           f"Worker program {version} is older than the minimum supported version "
                           f"{self._minimum_version}. Install a newer worker program.")
        capabilities = dict.fromkeys(c for c in r.capabilities or [] if c and _CAPABILITY.fullmatch(c))
        return {"capabilities": list(capabilities)[:32], "version": version, "os": (r.os or "").strip()[:200],
                "host": (r.host_name or "").strip()[:200], "slots": min(max(r.slots or 1, 1), 16),
                "machine": (r.machine or MachineReport()).model_dump_json(by_alias=True, exclude_none=True),
                "session": "ATTENDED" if r.session_type == "ATTENDED" else "UNATTENDED"}

    def _worker(self, worker_id: UUID) -> WorkerView:
        row = self._db.optional(_SELECT + " and id = :id", t=TenantContext.require(), id=worker_id)
        if row is None:
            raise not_found("Worker")
        return self._view(row)

    def _view(self, r: Row) -> WorkerView:
        if r["registration"] != "ACTIVE":
            state = r["registration"]
        elif r["quarantined"]:
            state = "QUARANTINED"
        elif not self._online(r["heartbeat_at"]):
            state = "OFFLINE"
        else:
            state = "MAINTENANCE" if r["maintenance"] else "ONLINE"
        return WorkerView(**r, state=state)

    def _online(self, heartbeat: datetime | None) -> bool:
        return heartbeat is not None and heartbeat > self._now() - self._offline_after


def _clean(r: WorkerInput) -> tuple[str, str, str]:
    name, description = (r.name or "").strip(), (r.description or "").strip()
    pool = (r.pool or "").strip() or "default"
    if not name:
        raise bad_request("name is required.")
    if len(name) > 100:
        raise bad_request("name may be at most 100 characters.")
    if len(description) > 2000:
        raise bad_request("description may be at most 2000 characters.")
    if not _POOL.fullmatch(pool):
        raise bad_request("pool must be 1-40 lowercase letters, digits or '-', starting with a letter or digit.")
    return name, description, pool


def _unauthorized(detail: str) -> ApiError:
    return ApiError(401, "unauthorized", "Unauthorized", detail)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()
