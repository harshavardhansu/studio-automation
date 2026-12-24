"""The figures of a period, counted from what the platform recorded.

An execution belongs to the day it was created. Rates and assumptions never change a measured number.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from studio.identity import AccessControl, Permission
from studio.insights.internal.assumptions import AssumptionService, BusinessCaseView, RatesView
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, forbidden
from studio.shared.models import ApiModel, Timestamp

MAX_DAYS = 400
MONTH = 30.4375  # days
FAILED = "('FAILED', 'TIMED_OUT')"
UNCLEAR = "('UNKNOWN', 'NEEDS_REVIEW')"


class Totals(ApiModel):
    """``success_rate``: share of successes among executions that succeeded, failed or ended unclear, in percent;
    None without any. Times in seconds; ``run``: from the first step to the end, of successes."""

    executions: int
    succeeded: int
    failed: int
    unclear: int
    cancelled: int
    open: int
    success_rate: float | None
    run_median: float | None
    run_p95: float | None
    wait_median: float | None
    wait_p95: float | None
    worker_seconds: float
    ai_cost: float | None
    ai_answers_without_price: int


class DayFigures(ApiModel):
    day: date
    succeeded: int
    failed: int
    unclear: int
    cancelled: int
    open: int


class CostFigures(ApiModel):
    """Measured time and use, multiplied by the rates. ``platform``: the share of the monthly cost."""

    worker: float | None
    ai: float | None
    platform: float | None
    total: float
    per_execution: float | None
    per_item: float | None


class AutomationFigures(Totals):
    automation_id: UUID
    name: str
    workspace_id: UUID
    items_done: int
    cost: CostFigures | None


class FailureFigures(ApiModel):
    """One cause: the same error of the same activity. ``before``: in the period before."""

    automation_id: UUID
    automation_name: str
    code: str
    activity: str | None
    count: int
    before: int
    last_at: Timestamp
    example_id: UUID


class QueueFigures(ApiModel):
    queue_id: UUID
    name: str
    added: int
    done: int
    failed: int
    waiting: int
    wait_median: float | None
    wait_p95: float | None


class WorkerFigures(ApiModel):
    """``utilization``: share of the online time in which the slots had work, in percent."""

    worker_id: UUID
    name: str
    online_hours: float
    busy_hours: float
    utilization: float | None
    tasks: int
    failed_tasks: int


class LevelFigures(ApiModel):
    level_id: UUID
    automation_name: str
    environment_name: str | None
    max_minutes: int
    target_percent: float
    counted: int
    on_time: int


class Estimate(ApiModel):
    """What an automation saves if the assumptions are right. Months are projected from the period."""

    automation_id: UUID
    name: str
    units: int
    hours_saved: float
    saved: float
    month_saved: float
    month_cost: float
    month_net: float
    payback_months: float | None
    year_cost: float
    year_roi: float | None
    assumption: BusinessCaseView


class MigrationFigures(ApiModel):
    project: str
    bots: int
    converted: int
    accepted: int
    live: int
    excluded: int


class Insights(ApiModel):
    first_day: date
    last_day: date
    time_zone: str
    totals: Totals
    before: Totals
    items_done: int
    days: list[DayFigures]
    automations: list[AutomationFigures]
    failures: list[FailureFigures]
    queues: list[QueueFigures]
    workers: list[WorkerFigures] | None
    workers_measured_since: Timestamp | None
    levels: list[LevelFigures]
    rates: RatesView | None
    cost: CostFigures | None
    estimates: list[Estimate]
    migration: list[MigrationFigures] | None


@dataclass(frozen=True)
class Question:
    first_day: date
    last_day: date
    time_zone: str = "UTC"
    workspace_id: UUID | None = None
    environment_id: UUID | None = None
    automation_id: UUID | None = None


_WHERE = """ e.tenant_id = :t and e.created_at >= :first and e.created_at < :end and (:all
or e.workspace_id = any(:ids))
         and (cast(:ws as uuid) is null or e.workspace_id = :ws)
         and (cast(:env as uuid) is null or e.environment_id = :env)
         and (cast(:a as uuid) is null or e.automation_id = :a)"""
_TOTALS = f"""
    with e as (
        select e.id, e.automation_id, e.status, e.ended_at,
               extract(epoch from e.ended_at - e.started_at) as run, extract(epoch
               from e.started_at - e.created_at) as wait
          from execution e where {_WHERE}),
    w as (select k.execution_id, sum(extract(epoch from k.finished_at - k.started_at)) as busy
            from worker_task k join e on e.id = k.execution_id
           where k.tenant_id = :t and k.started_at is not null and k.finished_at is not null group by 1),
    m as (select u.execution_id, sum(u.cost) as cost, count(*) filter (where u.cost is null) as unpriced
            from model_usage u join e on e.id = u.execution_id where u.tenant_id = :t group by 1)
    select e.automation_id, count(*) as executions,
           count(*) filter (where e.status = 'SUCCEEDED') as succeeded,
           count(*) filter (where e.status in {FAILED}) as failed,
           count(*) filter (where e.status in {UNCLEAR}) as unclear,
           count(*) filter (where e.status = 'CANCELLED') as cancelled,
           count(*) filter (where e.ended_at is null) as open,
           percentile_cont(0.5) within group (order by e.run) filter (where e.status = 'SUCCEEDED') as run_median,
           percentile_cont(0.95) within group (order by e.run) filter (where e.status = 'SUCCEEDED') as run_p95,
           percentile_cont(0.5) within group (order by e.wait) as wait_median,
           percentile_cont(0.95) within group (order by e.wait) as wait_p95,
           coalesce(sum(w.busy), 0) as worker_seconds, sum(m.cost) as ai_cost,
           coalesce(sum(m.unpriced), 0) as ai_answers_without_price
      from e left join w on w.execution_id = e.id left join m on m.execution_id = e.id
     group by grouping sets ((e.automation_id), ())"""
_NOTHING: Row = {"executions": 0, "succeeded": 0, "failed": 0, "unclear": 0, "cancelled": 0, "open": 0,
"run_median": None,
                 "run_p95": None, "wait_median": None, "wait_p95": None, "worker_seconds": 0, "ai_cost": None,
                 "ai_answers_without_price": 0}


class FigureService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 assumptions: AssumptionService) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._assumptions = assumptions

    def answer(self, q: Question) -> Insights:
        scope = self._access.scope(Permission.INSIGHT_READ)
        if scope.is_empty:
            raise forbidden("You do not have the 'insight:read' permission.")
        if q.last_day < q.first_day or (q.last_day - q.first_day).days >= MAX_DAYS:
            raise bad_request(f"Choose a period of 1 to {MAX_DAYS} days.")
        try:
            tz = ZoneInfo(q.time_zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise bad_request(f"Unknown time zone: {q.time_zone}") from None
        days = (q.last_day - q.first_day).days + 1
        params: dict[str, Any] = {
            "t": TenantContext.require(), "first": datetime.combine(q.first_day, time(), tz),
            "end": datetime.combine(q.last_day + timedelta(days=1), time(), tz), "all": scope.all_workspaces,
            "ids": list(scope.workspace_ids), "ws": q.workspace_id, "env": q.environment_id, "a": q.automation_id}
        former = {**params, "first": datetime.combine(q.first_day - timedelta(days=days), time(), tz),
                  "end": params["first"]}
        with self._db.tx(readonly=True):
            rows = {r["automation_id"]: r for r in self._db.all(_TOTALS, **params)}
            before = next((r for r in self._db.all(_TOTALS, **former) if r["automation_id"] is None), _NOTHING)
            total = rows.pop(None, _NOTHING)
            rates = self._assumptions.rates()
            items = self._items(params)
            names = {r["id"]: r for r in self._db.all("""
                select id, name, workspace_id from automation where tenant_id = :t and id = any(:rows)""",
                                                      t=params["t"], rows=list(rows))}
            all_items = sum(items.values())
            automations = [AutomationFigures(
                **_totals(r), automation_id=a, name=names[a]["name"], workspace_id=names[a]["workspace_id"],
                items_done=items.get(a, 0), cost=_cost(rates, r, days, r["executions"] / total["executions"],
                                                      items.get(a, 0))) for a, r in rows.items()]
            automations.sort(key=lambda a: (-a.executions, a.name.lower()))
            workers, since = self._workers(params) if self._access.has(Permission.WORKER_READ) else (None, None)
            return Insights(
                first_day=q.first_day, last_day=q.last_day, time_zone=q.time_zone, totals=Totals(**_totals(total)),
                before=Totals(**_totals(before)), items_done=all_items, days=self._days(q.first_day, days, tz, params),
                automations=automations, failures=self._failures(params, former), queues=self._queues(params),
                workers=workers, workers_measured_since=since, levels=self._levels(params), rates=rates,
                cost=_cost(rates, total, days, 1, all_items), estimates=self._estimates(automations, days),
                migration=self._migration() if self._access.has(Permission.MIGRATION_READ) else None)

    def _days(self, first: date, count: int, tz: ZoneInfo, params: Row) -> list[DayFigures]:
        """The platform says when each day begins: databases do not know every name of a time zone that a
        browser sends."""
        every = [first + timedelta(days=n) for n in range(count)]
        starts = [datetime.combine(d, time(), tz) for d in every]
        found = {r["number"]: r for r in self._db.all(f"""
            select width_bucket(e.created_at, cast(:starts as timestamptz[])) - 1 as number,
                   count(*) filter (where e.status = 'SUCCEEDED') as succeeded,
                   count(*) filter (where e.status in {FAILED}) as failed,
                   count(*) filter (where e.status in {UNCLEAR}) as unclear,
                   count(*) filter (where e.status = 'CANCELLED') as cancelled,
                   count(*) filter (where e.ended_at is null) as open
              from execution e where {_WHERE} group by 1""", starts=starts, **params)}
        none = {"succeeded": 0, "failed": 0, "unclear": 0, "cancelled": 0, "open": 0}
        return [DayFigures(day=d, **{k: v for k, v in found.get(n, none).items() if k != "number"})
                for n, d in enumerate(every)]

    def _failures(self, params: Row, former: Row) -> list[FailureFigures]:
        groups = f"""
            select e.automation_id, coalesce(e.error ->> 'code', e.status) as code, e.error ->> 'nodeId' as node,
                   count(*) as count, max(e.ended_at) as last_at, (array_agg(e.id
                   order by e.ended_at desc))[1] as example_id
              from execution e where {_WHERE} and (e.status in {FAILED} or e.status in {UNCLEAR}) group by 1, 2, 3"""
        earlier = {(r["automation_id"], r["code"], r["node"]): r["count"] for r in self._db.all(groups, **former)}
        rows = self._db.all(f"""
            select g.*, a.name as automation_name, (
                       select s.label from execution_step s where s.execution_id = g.example_id and s.node_id = g.node
                        order by s.seq desc limit 1) as activity
              from ({groups}) g join automation a on a.id = g.automation_id
             order by g.count desc, g.last_at desc limit 50""", **params)
        return [FailureFigures(**{k: v for k, v in r.items() if k in FailureFigures.model_fields},
                               before=earlier.get((r["automation_id"], r["code"], r["node"]), 0)) for r in rows]

    def _items(self, params: Row) -> dict[UUID, int]:
        """Successful work items by automation, counted on the day of their execution."""
        return {r["automation_id"]: r["n"] for r in self._db.all(f"""
            select e.automation_id, count(*) as n from work_item i join execution e on e.id = i.execution_id
             where i.tenant_id = :t and i.status = 'SUCCEEDED' and {_WHERE} group by 1""", **params)}

    def _queues(self, params: Row) -> list[QueueFigures]:
        rows = self._db.all("""
            select q.id as queue_id, q.name, count(i.id) as added,
                   count(i.id) filter (where i.status = 'SUCCEEDED') as done,
                   count(i.id) filter (where i.status in ('FAILED', 'DEAD_LETTER')) as failed,
                   count(i.id) filter (where i.status in ('NEW', 'RETRY_PENDING', 'IN_PROGRESS')) as waiting,
                   percentile_cont(0.5) within group (order by s.wait) as wait_median,
                   percentile_cont(0.95) within group (order by s.wait) as wait_p95
              from work_queue q
              join work_item i on i.queue_id = q.id and i.created_at >= :first and i.created_at < :end
              left join lateral (select extract(epoch from min(v.occurred_at) - i.created_at) as wait
                                   from work_item_event v where v.work_item_id = i.id and v.event = 'STARTED') s on true
             where q.tenant_id = :t and (:all or q.workspace_id = any(:ids))
               and (cast(:ws as uuid) is null or q.workspace_id = :ws)
               and (cast(:env as uuid) is null or q.environment_id = :env)
               and (cast(:a as uuid) is null or q.automation_id = :a)
             group by q.id order by count(i.id) desc, lower(q.name)""", **params)
        return [QueueFigures(**r) for r in rows]

    def _workers(self, params: Row) -> tuple[list[WorkerFigures], datetime | None]:
        """Of the whole tenant: a worker does not belong to a workspace."""
        since: datetime | None = self._db.scalar("select min(hour) from worker_usage where tenant_id = :t",
        t=params["t"])
        rows = self._db.all("""
            select w.id as worker_id, w.name, coalesce(u.slots, 0) as slots, coalesce(u.busy, 0) as busy,
                   coalesce(k.tasks, 0) as tasks, coalesce(k.failed, 0) as failed_tasks
              from worker w
              left join (select worker_id, sum(slot_seconds) as slots, sum(busy_seconds) as busy from worker_usage
                          where tenant_id = :t and hour >= :first and hour < :end group by 1) u on u.worker_id = w.id
              left join (select worker_id, count(*) as tasks, count(*) filter (where status <> 'SUCCEEDED') as failed
                           from worker_task where tenant_id = :t and finished_at >= :first and finished_at < :end
                          group by 1) k on k.worker_id = w.id
             where w.tenant_id = :t and (u.slots is not null or k.tasks is not null)
             order by coalesce(u.busy, 0) desc, lower(w.name)""", **{k: params[k] for k in ("t", "first", "end")})
        return [WorkerFigures(worker_id=r["worker_id"], name=r["name"], online_hours=round(r["slots"] / 3600, 2),
                              busy_hours=round(r["busy"] / 3600, 2), tasks=r["tasks"], failed_tasks=r["failed_tasks"],
                              utilization=round(100 * r["busy"] / r["slots"], 1) if r["slots"] else None)
                for r in rows], since

    def _levels(self, params: Row) -> list[LevelFigures]:
        rows = self._db.all("""
            select l.id as level_id, a.name as automation_name, env.name as environment_name, l.max_minutes,
                   l.target_percent, count(e.id) filter (where e.status <> 'CANCELLED' and (e.ended_at is not null
                       or e.created_at + make_interval(mins => l.max_minutes) < :now)) as counted,
                   count(e.id) filter (where e.status = 'SUCCEEDED' and e.ended_at
                                           <= e.created_at + make_interval(mins => l.max_minutes)) as on_time
              from service_level l
              join automation a on a.id = l.automation_id
              left join environment env on env.id = l.environment_id
              left join execution e on e.tenant_id = l.tenant_id and e.automation_id = l.automation_id
                   and (l.environment_id is null or e.environment_id = l.environment_id)
                   and e.created_at >= :first and e.created_at < :end
             where l.tenant_id = :t and (:all or l.workspace_id = any(:ids))
               and (cast(:ws as uuid) is null or l.workspace_id = :ws)
               and (cast(:env as uuid) is null or l.environment_id is null or l.environment_id = :env)
               and (cast(:a as uuid) is null or l.automation_id = :a)
             group by l.id, a.name, env.name order by lower(a.name), env.name nulls first""", now=self._now(), **params)
        return [LevelFigures(**r) for r in rows]

    def _estimates(self, automations: list[AutomationFigures], days: int) -> list[Estimate]:
        cases = {c.automation_id: c for c in self._assumptions.cases()}
        found = []
        for a in automations:
            if case := cases.get(a.automation_id):
                units = a.succeeded if case.unit == "EXECUTION" else a.items_done
                hours = units * case.minutes_per_unit / 60
                saved, per_month = hours * case.person_hour, MONTH / days
                month_cost = (a.cost.total if a.cost else 0) * per_month + case.month_cost
                net, year_cost = saved * per_month - month_cost, case.build_cost + 12 * month_cost
                found.append(Estimate(
                    automation_id=a.automation_id, name=a.name, units=units, hours_saved=round(hours, 1),
                    saved=round(saved, 2), month_saved=round(saved * per_month, 2), month_cost=round(month_cost, 2),
                    month_net=round(net, 2), payback_months=round(case.build_cost / net, 1) if net > 0 else None,
                    year_cost=round(year_cost, 2), assumption=case,
                    year_roi=round(100 * (12 * saved * per_month - year_cost) / year_cost, 1) if year_cost else None))
        return found

    def _migration(self) -> list[MigrationFigures]:
        scope = self._access.scope(Permission.MIGRATION_READ)
        rows = self._db.all("""
            select p.name as project, count(b.id) as bots,
                   count(b.id) filter (where b.status in ('CONVERTED', 'ACCEPTED', 'LIVE', 'ROLLED_BACK')) as converted,
                   count(b.id) filter (where b.status in ('ACCEPTED', 'LIVE')) as accepted,
                   count(b.id) filter (where b.status = 'LIVE') as live,
                   count(b.id) filter (where b.status = 'EXCLUDED') as excluded
              from migration_project p left join migration_bot b on b.project_id = p.id
             where p.tenant_id = :t and (:all or p.workspace_id = any(:ids))
             group by p.id order by lower(p.name)""", t=TenantContext.require(), all=scope.all_workspaces,
                            ids=list(scope.workspace_ids))
        return [MigrationFigures(**r) for r in rows if r["bots"]]


def _totals(r: Row) -> dict[str, Any]:
    decided = r["succeeded"] + r["failed"] + r["unclear"]
    values = {k: v for k, v in r.items() if k in Totals.model_fields}
    for name in ("run_median", "run_p95", "wait_median", "wait_p95"):
        values[name] = None if r[name] is None else round(max(0.0, float(r[name])), 2)
    return {**values, "worker_seconds": round(float(r["worker_seconds"]), 1),
            "success_rate": round(100 * r["succeeded"] / decided, 1) if decided else None}


def _cost(rates: RatesView | None, r: Row, days: int, share: float, items: int) -> CostFigures | None:
    """None without rates: an unknown cost is not shown as zero."""
    if rates is None or not r["executions"]:
        return None
    worker = None if rates.worker_hour is None else float(r["worker_seconds"]) / 3600 * rates.worker_hour
    platform = None if rates.platform_month is None else rates.platform_month * days / MONTH * share
    ai = None if r["ai_cost"] is None else float(r["ai_cost"])
    total = sum(x for x in (worker, platform, ai) if x is not None)
    done = r["executions"] - r["open"]
    return CostFigures(worker=_round(worker), ai=_round(ai), platform=_round(platform), total=round(total, 2),
                       per_execution=round(total / done, 4) if done else None,
                       per_item=round(total / items, 4) if items else None)


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 2)
