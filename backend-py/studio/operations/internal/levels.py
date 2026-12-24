"""Service levels: how long an automation may take, and until when it has to be done every day."""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, Timestamp

PERIOD = timedelta(days=30)
# On time: a success within the promised time. Cancelled executions do not count. Executions that are not
# over count once they are late.
ATTAINMENT = """
    count(*) filter (where e.status <> 'CANCELLED' and (e.ended_at is not null
                        or e.created_at + make_interval(mins => l.max_minutes) < :now)) as counted,
    count(*) filter (where e.status = 'SUCCEEDED'
                       and e.ended_at <= e.created_at + make_interval(mins => l.max_minutes)) as on_time"""


class LevelInput(ApiModel):
    """``due_time`` with ``due_weekdays`` (1 Monday to 7 Sunday): on these days, one execution has to have
    succeeded by then since the deadline before."""

    automation_id: UUID
    environment_id: UUID | None = None
    max_minutes: Annotated[int, Field(ge=1, le=43_200)]
    target_percent: Annotated[float, Field(ge=1, le=100)]
    due_time: time | None = None
    due_weekdays: Annotated[list[Annotated[int, Field(ge=1, le=7)]], Field(max_length=7, default_factory=list)]
    time_zone: Annotated[str, Field(max_length=64)] = "UTC"


class LevelView(LevelInput):
    """``counted`` and ``on_time``: executions of the last 30 days."""

    id: UUID
    workspace_id: UUID
    automation_name: str
    environment_name: str | None
    counted: int
    on_time: int
    updated_by: str
    updated_at: Timestamp
    version: int


_SELECT = f"""
    select l.id, l.workspace_id, l.automation_id, a.name as automation_name, l.environment_id,
           env.name as environment_name, l.max_minutes, l.target_percent, l.due_time, l.due_weekdays, l.time_zone,
           u.email as updated_by, l.updated_at, l.version, {ATTAINMENT}
      from service_level l
      join automation a on a.id = l.automation_id
      join app_user u on u.id = l.updated_by
      left join environment env on env.id = l.environment_id
      left join execution e on e.tenant_id = l.tenant_id and e.automation_id = l.automation_id
           and (l.environment_id is null or e.environment_id = l.environment_id) and e.created_at > :since
     where l.tenant_id = :t{{where}}
     group by l.id, a.name, env.name, u.email order by lower(a.name), env.name nulls first"""


class ServiceLevels:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, directory: AutomationDirectory, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._directory = directory
        self._audit = audit

    def levels(self) -> list[LevelView]:
        scope = self._access.scope(Permission.MONITOR_READ)
        with self._db.tx(readonly=True):
            return [LevelView(**r) for r in self.rows() if scope.includes(r["workspace_id"])]

    def rows(self, where: str = "", **params: Any) -> list[Row]:
        """Does not check permissions."""
        now = self._now()
        return self._db.all(
            _SELECT.format(where=where), t=TenantContext.require(), now=now, since=now - PERIOD, **params
        )

    def save(self, level_id: UUID | None, r: LevelInput, version: int) -> LevelView:
        with self._db.tx():
            automation = self._directory.automation(r.automation_id)
            if automation is None:
                raise bad_request("The automation does not exist.")
            self._access.require(Permission.MONITOR_MANAGE, automation.workspace_id)
            if r.environment_id and self._directory.environment(r.environment_id) is None:
                raise bad_request("The environment does not exist.")
            if (r.due_time is None) != (not r.due_weekdays):
                raise bad_request("A daily deadline needs a time and at least one day of the week.")
            zone(r.time_zone)
            user, t = self._current_user.get(), TenantContext.require()
            values = {**r.model_dump(), "due_weekdays": sorted(set(r.due_weekdays)), "ws": automation.workspace_id,
                      "u": user.id, "now": self._now(), "t": t}
            if self._db.scalar(
                """
                    select exists (select 1 from service_level where tenant_id = :t and automation_id = :a
                       and environment_id is not distinct from cast(:e as uuid) and id is distinct
                       from cast(:id as uuid))
                    """,
                t=t,
                a=r.automation_id,
                e=r.environment_id,
                id=level_id,
            ):
                raise conflict("There is already a service level for this automation and environment.")
            if level_id is None:
                level_id = self._db.scalar(
                    """
                    insert into service_level (tenant_id, workspace_id, automation_id, environment_id, max_minutes,
                                               target_percent, due_time, due_weekdays, time_zone, updated_by,
                                               created_at,
                                               updated_at)
                    values (:t, :ws, :automation_id, :environment_id, :max_minutes, :target_percent, :due_time,
                            cast(:due_weekdays as integer[]), :time_zone, :u, :now, :now) returning id""",
                    **values,
                )
            else:
                self._level(level_id, Permission.MONITOR_MANAGE)
                if not self._db.execute("""
                        update service_level set workspace_id = :ws, automation_id = :automation_id,
                               environment_id = :environment_id, max_minutes = :max_minutes,
                               target_percent = :target_percent, due_time = :due_time,
                               due_weekdays = cast(:due_weekdays as integer[]), time_zone = :time_zone, updated_by = :u,
                               updated_at = :now, version = version + 1
                         where id = :id and version = :v""", **values, id=level_id, v=version):
                    raise stale_version("The service level")
            self._audit.record(user.actor, "SERVICE_LEVEL_SAVED", "service_level", level_id, {
                "automation": automation.name, "maxMinutes": r.max_minutes, "targetPercent": r.target_percent,
                "dueTime": str(r.due_time or "")})
            assert level_id is not None
            return self._level(level_id, Permission.MONITOR_READ)

    def delete(self, level_id: UUID) -> None:
        with self._db.tx():
            level = self._level(level_id, Permission.MONITOR_MANAGE)
            self._db.execute("delete from service_level where id = :id", id=level_id)
            self._audit.record(self._current_user.get().actor, "SERVICE_LEVEL_DELETED", "service_level", level_id,
                               {"automation": level.automation_name})

    def _level(self, level_id: UUID, permission: Permission) -> LevelView:
        rows = self.rows(" and l.id = :id", id=level_id)
        if not rows:
            raise not_found("Service level")
        self._access.require(permission, rows[0]["workspace_id"])
        return LevelView(**rows[0])


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise bad_request(f"Unknown time zone: {name}") from None


def last_deadlines(due_time: time, weekdays: list[int], tz: ZoneInfo, now: datetime) -> tuple[datetime, datetime]:
    """The latest deadline that has passed, and the one before it."""
    found: list[datetime] = []
    day: date = now.astimezone(tz).date()
    while len(found) < 2:
        at = datetime.combine(day, due_time, tz)
        if day.isoweekday() in weekdays and at <= now:
            found.append(at)
        day -= timedelta(days=1)
    return found[0], found[1]
