"""The state of the platform itself, for platform administrators."""

from collections.abc import Callable
from datetime import datetime, timedelta

from studio import __version__
from studio.identity import AccessControl
from studio.shared import telemetry
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.models import ApiModel, Timestamp


class NodeView(ApiModel):
    host: str
    started_at: Timestamp
    heartbeat_at: Timestamp
    stopped_at: Timestamp | None
    alive: bool


class FailingTask(ApiModel):
    kind: str
    tenant: str
    subject_id: str
    attempts: int
    last_error: str
    due_at: Timestamp


class SystemStatus(ApiModel):
    """``overdue``: tasks of the engine that should have started; ``oldest_overdue_seconds``: for how long."""

    version: str
    schema_version: str
    database: str
    database_bytes: int
    connections: dict[str, int]
    nodes: list[NodeView]
    overdue: int
    oldest_overdue_seconds: float
    failing: list[FailingTask]
    secret_store: str
    tracing: bool


class StatusService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl, node_timeout: int,
                 secret_store: Callable[[], str]) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._timeout = timedelta(seconds=node_timeout)
        self._secret_store = secret_store

    def get(self) -> SystemStatus:
        self._access.require_platform_admin()
        now = self._now()
        with TenantContext.run_as(None), self._db.tx(readonly=True):
            facts = self._db.one(
                """
                select current_setting('server_version') as database,
                      pg_database_size(current_database()) as database_bytes,
                       count(*) filter (where due_at < :late and lease_until is null) as overdue,
                       coalesce(extract(epoch from :now - min(due_at) filter (where due_at < :late
                                                                               and lease_until is null)), 0) as oldest
                  from engine_task""",
                now=now,
                late=now - timedelta(seconds=2),
            )
            nodes = self._db.all("""
                select host, started_at, heartbeat_at, stopped_at from engine_node
                 where heartbeat_at > :since order by started_at desc limit 50""", since=now - timedelta(days=1))
            failing = self._db.all("""
                select k.kind, t.name as tenant, k.subject_id::text, k.attempts, k.last_error, k.due_at
                  from engine_task k join tenant t on t.id = k.tenant_id
                 where k.attempts > 0 and k.last_error is not null order by k.attempts desc limit 20""")
        return SystemStatus(
            version=__version__, schema_version=self._db.schema_version, database=facts["database"],
            database_bytes=facts["database_bytes"], connections=self._db.connections(),
            nodes=[NodeView(**n, alive=n["stopped_at"] is None and n["heartbeat_at"] > now - self._timeout)
                   for n in nodes],
            overdue=facts["overdue"], oldest_overdue_seconds=round(float(facts["oldest"]), 1),
            failing=[FailingTask(**f) for f in failing], secret_store=self._secret_store(),
            tracing=telemetry.enabled())
