"""Schedules (once or cron, in a time zone, with excluded dates and a misfire policy) and completion
triggers (run when another automation ends with chosen statuses).

A trigger runs with its owner's authority, checked again at every fire. Each fire has a unique trigger
key, so a fire processed twice creates one execution. Completion chains stop at depth 10.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from studio.controlcenter import AutomationDirectory, AutomationRef
from studio.identity import AccessControl, CurrentUserProvider, MemberDirectory, Permission
from studio.orchestration.api import ExecutionFinished
from studio.orchestration.internal.cron import Cron, zone_of
from studio.orchestration.internal.factory import ExecutionFactory, Request, plain_json
from studio.orchestration.internal.lifecycle import ExecutionLifecycle, jsonb
from studio.orchestration.internal.queues import ARGUMENT, published_target
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, not_found, stale_version
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, NotBlank, Timestamp

MAX_CHAIN_DEPTH = 10
FINISHED_STATUSES = ("SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT", "UNKNOWN", "NEEDS_REVIEW")


class TriggerRequest(ApiModel):
    name: Annotated[NotBlank, Field(max_length=100)]
    automation_id: UUID
    version_number: Annotated[int, Field(ge=1)]
    environment_id: UUID | None = None
    kind: Literal["SCHEDULE", "COMPLETION"]
    inputs: dict[str, Any] | None = None
    schedule_type: Literal["ONCE", "CRON"] | None = None
    run_at: AwareDatetime | None = None
    cron: Annotated[str, Field(max_length=200)] | None = None
    time_zone: Annotated[str, Field(max_length=64)] | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    excluded_dates: Annotated[list[date], Field(max_length=366)] | None = None
    misfire_policy: Literal["SKIP", "RUN_ONCE"] | None = None
    source_automation_id: UUID | None = None
    source_statuses: Annotated[list[str], Field(max_length=6)] | None = None
    upstream_argument: Annotated[str, Field(pattern=ARGUMENT)] | None = None

    def columns(self) -> dict[str, Any]:
        """Settings that do not belong to the trigger's kind are dropped."""
        schedule = self.kind == "SCHEDULE"
        cron = schedule and self.schedule_type == "CRON"
        return {
            "name": self.name.strip(), "automation_id": self.automation_id, "version_number": self.version_number,
            "environment_id": self.environment_id, "inputs": jsonb(plain_json(self.inputs or {}, "The inputs")),
            "schedule_type": self.schedule_type if schedule else None, "run_at": self.run_at if schedule else None,
            "cron": normalize_cron(self.cron) if cron else None,
            "time_zone": (self.time_zone or "UTC") if schedule else None, "start_at": self.start_at,
            "end_at": self.end_at, "excluded_dates": sorted(set(self.excluded_dates or [])),
            "misfire_policy": self.misfire_policy or "SKIP",
            "source_automation_id": None if schedule else self.source_automation_id,
            "source_statuses": [] if schedule else self.source_statuses or [],
            "upstream_argument": None if schedule else self.upstream_argument}


class TriggerView(ApiModel):
    id: UUID
    workspace_id: UUID
    automation_id: UUID
    automation_name: str
    version_number: int
    environment_id: UUID | None
    name: str
    kind: str
    enabled: bool
    inputs: dict[str, Any]
    owner_user_id: UUID
    schedule_type: str | None
    run_at: Timestamp | None
    cron: str | None
    time_zone: str | None
    start_at: Timestamp | None
    end_at: Timestamp | None
    excluded_dates: list[date]
    misfire_policy: str
    next_fire_at: Timestamp | None
    last_fired_at: Timestamp | None
    source_automation_id: UUID | None
    source_automation_name: str | None
    source_statuses: list[str]
    upstream_argument: str | None
    created_at: Timestamp
    updated_at: Timestamp
    version: int
    problem: str | None  # why it would not start anything now


class TriggerEventView(ApiModel):
    event: str
    fire_time: Timestamp | None
    execution_id: UUID | None
    detail: str
    occurred_at: Timestamp


_COLUMNS = ", ".join(TriggerView.model_fields.keys() - {"automation_name", "source_automation_name", "problem"})
_SELECT = f"select {_COLUMNS} from automation_trigger where tenant_id = :t"


def normalize_cron(text: str | None) -> str:
    """Six fields; standard five-field cron gets a leading 0 for the seconds."""
    fields = (text or "").split()
    return " ".join(["0", *fields] if len(fields) == 5 else fields)


def parse_cron(text: str | None) -> Cron:
    try:
        cron = Cron(normalize_cron(text))
    except ValueError as e:
        raise bad_request(f"Invalid cron expression: {e}") from None
    if len(cron.seconds) > 1:
        raise bad_request("Schedules may fire at most once a minute; the seconds field must be 0.")
    return cron


class TriggerService:
    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider,
                 members: MemberDirectory, audit: AuditPublisher, directory: AutomationDirectory,
                 factory: ExecutionFactory, lifecycle: ExecutionLifecycle, tasks: EngineTasks, events: EventBus,
                 misfire_grace: int) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._members = members
        self._audit = audit
        self._directory = directory
        self._factory = factory
        self._lifecycle = lifecycle
        self._tasks = tasks
        self._misfire_grace = timedelta(seconds=misfire_grace)
        events.subscribe(ExecutionFinished, self._execution_finished)

    # Management

    def triggers(self, automation_id: UUID | None) -> list[TriggerView]:
        scope = self._access.scope(Permission.EXECUTION_READ)
        with self._db.tx(readonly=True):
            rows = self._db.all(_SELECT + " and (cast(:a as uuid) is null or automation_id = :a) order by lower(name)",
                                t=TenantContext.require(), a=automation_id)
            return self._views([r for r in rows if scope.includes(r["workspace_id"])])

    def get(self, trigger_id: UUID) -> TriggerView:
        with self._db.tx(readonly=True):
            return self._views([self._readable(trigger_id)])[0]

    def events(self, trigger_id: UUID) -> list[TriggerEventView]:
        with self._db.tx(readonly=True):
            self._readable(trigger_id)
            rows = self._db.all("""
                select event, fire_time, execution_id, detail, occurred_at from trigger_event
                 where tenant_id = :t and trigger_id = :id order by occurred_at desc, id desc limit 200""",
                                t=TenantContext.require(), id=trigger_id)
            return [TriggerEventView(**r) for r in rows]

    def create(self, r: TriggerRequest) -> TriggerView:
        with self._db.tx():
            user = self._current_user.get()
            automation = self._check(r)
            now = self._lifecycle.now()
            following = self._first_fire(r, now) if r.kind == "SCHEDULE" else None
            trigger_id: UUID = self._db.scalar("""
                insert into automation_trigger (tenant_id, workspace_id, automation_id, version_number, environment_id,
                                                name, kind, enabled, inputs, owner_user_id, schedule_type, run_at, cron,
                                                time_zone, start_at, end_at, excluded_dates, misfire_policy,
                                                next_fire_at, source_automation_id, source_statuses, upstream_argument,
                                                created_by)
                values (:t, :ws, :automation_id, :version_number, :environment_id, :name, :kind, true,
                        cast(:inputs as jsonb), :u, :schedule_type, :run_at, :cron, :time_zone, :start_at, :end_at,
                        cast(:excluded_dates as date[]), :misfire_policy, :next, :source_automation_id,
                        cast(:source_statuses as text[]), :upstream_argument, :u)
                returning id""", t=TenantContext.require(), ws=automation.workspace_id, kind=r.kind, u=user.id,
                                               next=following, **r.columns())
            self._event(trigger_id, "CREATED", f"Created by {user.email}", now)
            self._schedule(trigger_id, following)
            self._audit.record(user.actor, "TRIGGER_CREATED", "trigger", trigger_id, {
                "name": r.name.strip(), "kind": r.kind, "automationId": str(automation.id)})
            return self.get(trigger_id)

    def update(self, trigger_id: UUID, r: TriggerRequest, version: int) -> TriggerView:
        with self._db.tx():
            user = self._current_user.get()
            existing = self._readable(trigger_id, lock=True)
            self._access.require(Permission.TRIGGER_MANAGE, existing["workspace_id"])
            if existing["kind"] != r.kind:
                raise bad_request("A trigger's kind cannot change; create a new trigger instead.")
            automation = self._check(r)
            now = self._lifecycle.now()
            following = self._first_fire(r, now) if r.kind == "SCHEDULE" and existing["enabled"] else None
            if not self._db.execute("""
                    update automation_trigger
                       set name = :name, automation_id = :automation_id, workspace_id = :ws,
                           version_number = :version_number, environment_id = :environment_id,
                           inputs = cast(:inputs as jsonb), owner_user_id = :u, schedule_type = :schedule_type,
                           run_at = :run_at, cron = :cron, time_zone = :time_zone, start_at = :start_at,
                           end_at = :end_at, excluded_dates = cast(:excluded_dates as date[]),
                           misfire_policy = :misfire_policy,
                           next_fire_at = :next, source_automation_id = :source_automation_id,
                           source_statuses = cast(:source_statuses as text[]), upstream_argument = :upstream_argument,
                           updated_at = now(), version = version + 1
                     where tenant_id = :t and id = :id and version = :v""", t=TenantContext.require(), id=trigger_id,
                                    v=version, ws=automation.workspace_id, u=user.id, next=following, **r.columns()):
                raise stale_version("The trigger")
            self._event(trigger_id, "UPDATED", f"Updated by {user.email}; now runs as them", now)
            self._schedule(trigger_id, following)
            self._audit.record(user.actor, "TRIGGER_UPDATED", "trigger", trigger_id, {"name": r.name.strip()})
            return self.get(trigger_id)

    def set_enabled(self, trigger_id: UUID, enabled: bool) -> TriggerView:
        with self._db.tx():
            user = self._current_user.get()
            t = self._readable(trigger_id, lock=True)
            self._access.require(Permission.TRIGGER_MANAGE, t["workspace_id"])
            if t["enabled"] == enabled:
                return self.get(trigger_id)
            now, following = self._lifecycle.now(), None
            if enabled and t["schedule_type"] == "ONCE":
                following = t["run_at"] if t["run_at"] > now else None
            elif enabled and t["schedule_type"] == "CRON":
                following = _next(t["cron"], t["time_zone"], _not_before(now, t["start_at"]), t["end_at"])
            self._db.execute("""
                update automation_trigger set enabled = :e, next_fire_at = :next, updated_at = now(),
                       version = version + 1 where id = :id""", e=enabled, next=following, id=trigger_id)
            word = "Enabled" if enabled else "Disabled"
            self._event(trigger_id, word.upper(), f"{word} by {user.email}", now)
            self._schedule(trigger_id, following)
            self._audit.record(user.actor, f"TRIGGER_{word.upper()}", "trigger", trigger_id, {"name": t["name"]})
            return self.get(trigger_id)

    def preview(self, cron: str, time_zone: str | None, count: int = 5) -> list[datetime]:
        """The next fire times of a cron expression, in its time zone, for the editor."""
        expression, zone = parse_cron(cron), _zone(time_zone)
        times: list[datetime] = []
        at: datetime | None = self._lifecycle.now()
        while len(times) < count and at and (at := expression.next(at, zone)):
            times.append(at.astimezone(zone))
        return times

    def _check(self, r: TriggerRequest) -> AutomationRef:
        automation = published_target(self._directory, r.automation_id, r.version_number, r.environment_id)
        self._access.require(Permission.TRIGGER_MANAGE, automation.workspace_id)
        self._access.require(Permission.EXECUTION_RUN, automation.workspace_id)
        if r.kind == "SCHEDULE":
            if r.schedule_type is None:
                raise bad_request("scheduleType must be ONCE or CRON.")
            if r.schedule_type == "ONCE" and r.run_at is None:
                raise bad_request("A one-time schedule needs runAt.")
            if r.schedule_type == "CRON":
                parse_cron(r.cron)
            _zone(r.time_zone)
            if r.start_at and r.end_at and r.end_at <= r.start_at:
                raise bad_request("endAt must be after startAt.")
        else:
            if r.source_automation_id is None or self._directory.automation(r.source_automation_id) is None:
                raise bad_request("A completion trigger needs an existing source automation.")
            if not r.source_statuses or not set(r.source_statuses) <= set(FINISHED_STATUSES):
                raise bad_request(f"sourceStatuses must name end statuses: {', '.join(FINISHED_STATUSES)}")
        version = self._directory.version(r.automation_id, r.version_number)
        assert version
        if refused := self._factory.refused_inputs(version, r.inputs or {}, r.environment_id,
                                                   r.upstream_argument if r.kind == "COMPLETION" else None,
                                                   takes_a_result=True):
            raise bad_request(refused)
        return automation

    @staticmethod
    def _first_fire(r: TriggerRequest, now: datetime) -> datetime:
        if r.schedule_type == "ONCE":
            assert r.run_at is not None
            if r.run_at <= now:
                raise bad_request("runAt must be in the future.")
            return r.run_at
        following = _next(normalize_cron(r.cron), r.time_zone, _not_before(now, r.start_at), r.end_at)
        if following is None:
            raise bad_request("The schedule would never fire.")
        return following

    # Engine side

    def fire(self, trigger_id: UUID) -> None:
        """Fires a due schedule."""
        with self._db.tx():
            t = self._db.optional(_SELECT + " and id = :id for update", t=TenantContext.require(), id=trigger_id)
            if t is None or not t["enabled"] or t["next_fire_at"] is None:
                self._tasks.cancel("FIRE_TRIGGER", trigger_id)
                return
            now, fire_time = self._lifecycle.now(), t["next_fire_at"]
            if fire_time > now:
                self._schedule(trigger_id, fire_time)
                return
            late = fire_time + self._misfire_grace < now
            # After a misfire the schedule continues from now; missed fires in between are not made up.
            following = _next(t["cron"], t["time_zone"], now if late else fire_time, t["end_at"]) \
                if t["schedule_type"] == "CRON" else None
            day = fire_time.astimezone(_zone(t["time_zone"])).date()
            if t["end_at"] and fire_time > t["end_at"]:
                self._event(trigger_id, "MISSED", "After the schedule's end", now, fire_time)
                following = None
            elif late and t["misfire_policy"] == "SKIP":
                self._event(trigger_id, "MISSED",
                            f"Missed by {(now - fire_time) // timedelta(seconds=1)} s (engine was not running); "
                            "skipped by the misfire policy", now, fire_time)
            elif day in t["excluded_dates"]:
                self._event(trigger_id, "SKIPPED_CALENDAR", f"Excluded date {day}", now, fire_time)
            else:
                self._launch(t, fire_time, late, now)
            self._db.execute("""
                update automation_trigger set next_fire_at = :next, last_fired_at = :fired where id = :id""",
                             next=following, fired=fire_time, id=trigger_id)
            self._schedule(trigger_id, following)

    def _launch(self, t: Row, fire_time: datetime, late: bool, now: datetime) -> None:
        if problem := self._factory.stopped(t["environment_id"]) or self._owner_problem(t) or self._factory.full():
            self._event(t["id"], "FAILED", problem, now, fire_time)
            return
        owner = self._members.active_member_email(t["owner_user_id"])
        e, created = self._factory.create(Request(
            t["automation_id"], t["version_number"], "SCHEDULE", t["owner_user_id"],
            Actor(None, f"schedule {t['name']} (owner {owner})"), environment_id=t["environment_id"],
            inputs=t["inputs"], trigger_id=t["id"],
            trigger_key=f"schedule:{t['id']}:{fire_time.timestamp() * 1000:.0f}"))
        if created:
            self._event(t["id"], "FIRED", "Late fire (misfire policy RUN_ONCE)" if late else "", now, fire_time, e.id)

    def _owner_problem(self, t: Row) -> str | None:
        if self._members.active_member_email(t["owner_user_id"]) is None:
            return ("The trigger's owner is no longer an active member; a member with trigger:manage must save the "
                    "trigger to take it over.")
        if not self._members.has(t["owner_user_id"], Permission.EXECUTION_RUN, t["workspace_id"]):
            return "The trigger's owner no longer holds execution:run for the workspace."
        return None

    def _problem(self, t: Row) -> str | None:
        automation = self._directory.automation(t["automation_id"])
        return self._owner_problem(t) or (self._factory.blocked(
            automation, t["version_number"], t["environment_id"], t["owner_user_id"]) if automation else None)

    def _execution_finished(self, event: ExecutionFinished) -> None:
        """Completion triggers start in the transaction that ended the source execution."""
        triggers = self._db.all(_SELECT + """
             and kind = 'COMPLETION' and enabled and source_automation_id = :a and :status = any(source_statuses)
             order by created_at, id""", t=event.tenant_id, a=event.automation_id, status=event.status)
        if not triggers:
            return
        source, now = self._lifecycle.get(event.execution_id), self._lifecycle.now()
        for t in triggers:
            problem = self._factory.stopped(t["environment_id"]) or self._owner_problem(t) or self._factory.full()
            if source.chain_depth >= MAX_CHAIN_DEPTH:
                problem = (f"Not started: completion chains stop at depth {MAX_CHAIN_DEPTH} (source execution "
                           f"{source.id})")
            if problem:
                self._event(t["id"], "FAILED", problem, now)
                continue
            inputs = dict(t["inputs"])
            if t["upstream_argument"]:
                inputs[t["upstream_argument"]] = {
                    "executionId": str(source.id), "automationId": str(source.automation_id), "status": event.status,
                    "outputs": source.outputs or {}}
            e, created = self._factory.create(Request(
                t["automation_id"], t["version_number"], "AUTOMATION_COMPLETED", t["owner_user_id"],
                Actor(None, f"trigger {t['name']}"), environment_id=t["environment_id"], inputs=inputs,
                priority=source.priority, trigger_id=t["id"], trigger_key=f"completion:{t['id']}:{source.id}",
                chain_depth=source.chain_depth + 1))
            if created:
                self._event(t["id"], "FIRED", f"After execution {source.id} ended {event.status}", now, now, e.id)

    # Helpers

    def _schedule(self, trigger_id: UUID, following: datetime | None) -> None:
        if following is None:
            self._tasks.cancel("FIRE_TRIGGER", trigger_id)
        else:
            self._tasks.schedule("FIRE_TRIGGER", TenantContext.require(), trigger_id, following, 70)

    def _event(self, trigger_id: UUID, event: str, detail: str, at: datetime, fire_time: datetime | None = None,
               execution_id: UUID | None = None) -> None:
        self._db.execute("""
            insert into trigger_event (tenant_id, trigger_id, event, fire_time, execution_id, detail, occurred_at)
            values (:t, :id, :ev, :fire, :e, :d, :at)""", t=TenantContext.require(), id=trigger_id, ev=event,
                         fire=fire_time, e=execution_id, d=detail, at=at)

    def _readable(self, trigger_id: UUID, lock: bool = False) -> Row:
        row = self._db.optional(_SELECT + " and id = :id" + (" for update" if lock else ""),
                                t=TenantContext.require(), id=trigger_id)
        if row is None or not self._access.has(Permission.EXECUTION_READ, row["workspace_id"]):
            raise not_found("Trigger")
        return row

    def _views(self, rows: list[Row]) -> list[TriggerView]:
        ids = {r[c] for r in rows for c in ("automation_id", "source_automation_id") if r[c]}
        names = self._directory.automation_names(ids)
        return [TriggerView(**r, automation_name=names.get(r["automation_id"], "Automation"),
                            source_automation_name=names.get(r["source_automation_id"]), problem=self._problem(r))
                for r in rows]


def _zone(name: str | None) -> Any:
    try:
        return zone_of(name or "UTC")
    except ValueError as e:
        raise bad_request(str(e)) from None


def _not_before(now: datetime, start: datetime | None) -> datetime:
    """The moment to search from; a fire exactly at the schedule's start counts."""
    return now if start is None or now > start else start - timedelta(seconds=1)


def _next(cron: str, zone: str | None, after: datetime, end: datetime | None) -> datetime | None:
    following = Cron(cron).next(after, _zone(zone))
    return None if following is None or (end and following > end) else following.astimezone(UTC)
