"""Triggers and queues use the version that is released for their environment (ADR-0017)."""

from studio.controlcenter import EnvironmentOpened, LiveVersionChanged, VersionsInUse
from studio.orchestration.internal.lifecycle import Clock
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.events import EventBus


class ReleaseFollower:
    def __init__(self, db: Database, clock: Clock, tasks: EngineTasks, events: EventBus) -> None:
        self._db = db
        self._now = clock
        self._tasks = tasks
        events.subscribe(LiveVersionChanged, self._version_changed)
        events.subscribe(VersionsInUse, self._in_use)
        events.subscribe(EnvironmentOpened, lambda e: self._wake("environment_id = :e", e=e.environment_id))

    def _version_changed(self, event: LiveVersionChanged) -> None:
        params = {"t": TenantContext.require(), "a": event.automation_id, "e": event.environment_id,
                  "v": event.version_number}
        if event.version_number is not None:
            for kind, table in (("trigger", "automation_trigger"), ("queue", "work_queue")):
                for row in self._db.all(f"""
                        update {table} set version_number = :v, updated_at = now(), version = version + 1
                         where tenant_id = :t and automation_id = :a and environment_id = :e and version_number <> :v
                           and (:all or id = any(cast(:ids as uuid[])))
                        returning id, name, old.version_number as before""", **params, all=event.follow is None,
                                        ids=list(event.follow or ())):
                    event.moved.append({"kind": kind, "id": str(row["id"]), "name": row["name"],
                                        "fromVersion": row["before"]})
                    if kind == "trigger":
                        self._db.execute("""
                            insert into trigger_event (tenant_id, trigger_id, event, detail, occurred_at)
                            values (:t, :id, 'UPDATED', :d, :now)""", t=params["t"], id=row["id"], now=self._now(),
                                         d=f"Uses version {event.version_number} since its release")
        self._wake("automation_id = :a and environment_id = :e", a=event.automation_id, e=event.environment_id)

    def _in_use(self, event: VersionsInUse) -> None:
        for row in self._db.all("""
                select automation_id, max(version_number) as version_number
                  from (select automation_id, version_number, environment_id from automation_trigger
                         where tenant_id = :t and enabled
                        union all
                        select automation_id, version_number, environment_id from work_queue
                         where tenant_id = :t and status = 'ACTIVE') used
                 where environment_id = :e group by automation_id""", t=TenantContext.require(),
                                e=event.environment_id):
            event.versions[row["automation_id"]] = row["version_number"]

    def _wake(self, where: str, **params: object) -> None:
        """Queues whose rules may have changed look for work again."""
        for queue_id in self._db.scalars(f"""
                select id from work_queue where tenant_id = :t and status = 'ACTIVE' and {where} order by id""",
                                         t=TenantContext.require(), **params):
            self._tasks.request_by("DISPATCH_QUEUE", TenantContext.require(), queue_id, self._now(), 60)
