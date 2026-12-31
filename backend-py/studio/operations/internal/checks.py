"""What alert rules can look for. Each check is a query over what the platform recorded, for one tenant."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from studio.operations.internal.levels import PERIOD, ServiceLevels, last_deadlines
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.words import many
from studio.shared.zones import time_zone

ENOUGH = 5  # ended executions before a failure rate or an attainment says anything
FAILED = "('FAILED', 'TIMED_OUT')"


@dataclass(frozen=True)
class Finding:
    """A problem that exists now. ``subject_type`` and ``subject_id`` identify it between checks."""

    subject_type: str
    subject_id: str
    subject_name: str
    message: str
    workspace_id: UUID | None = None


@dataclass(frozen=True)
class Scope:
    """What a rule looks at. ``minutes`` and ``threshold`` mean what the kind says."""

    now: datetime
    minutes: int
    threshold: float
    workspace_id: UUID | None
    automation_id: UUID | None

    @property
    def since(self) -> datetime:
        return self.now - timedelta(minutes=self.minutes)


@dataclass(frozen=True)
class Kind:
    """``minutes``, ``threshold``: what they mean here and their usual value; None: not used. ``narrow``: a rule
    can be limited to a workspace or an automation. ``lasting``: the problem does not go away by itself, so a
    person closes the alert."""

    label: str
    description: str
    severity: str
    find: Callable[["Checks", Scope], list[Finding]]
    minutes: tuple[str, int] | None = None
    threshold: tuple[str, float] | None = None
    narrow: bool = True
    lasting: bool = False


class Checks:
    def __init__(self, db: Database, levels: ServiceLevels, audit_problem: Callable[[], str | None]) -> None:
        self._db = db
        self._levels = levels
        self._audit_problem = audit_problem

    def _rows(self, sql: str, s: Scope, **more: Any) -> list[dict[str, Any]]:
        return self._db.all(sql, t=TenantContext.require(), since=s.since, now=s.now, ws=s.workspace_id,
                            a=s.automation_id, **more)

    # Executions

    def failed(self, s: Scope) -> list[Finding]:
        rows = self._rows(
            f"""
            select a.id, a.name, a.workspace_id, count(*) as n from execution e join automation a
                  on a.id = e.automation_id
             where e.tenant_id = :t and e.status in {FAILED} and e.ended_at > :since{_NARROW}
             group by a.id having count(*) >= :n""",
            s,
            n=s.threshold,
        )
        return [Finding("automation", str(r["id"]), r["name"],
                        f"{many(r['n'], 'failed execution')} in {_span(s.minutes)}",
                        r["workspace_id"]) for r in rows]

    def failure_rate(self, s: Scope) -> list[Finding]:
        rows = self._rows(f"""
            select a.id, a.name, a.workspace_id, count(*) as total, count(*) filter (where e.status in {FAILED}) as n
              from execution e join automation a on a.id = e.automation_id
             where e.tenant_id = :t and e.ended_at > :since and e.status <> 'CANCELLED'{_NARROW}
             group by a.id
            having count(*) >= {ENOUGH} and 100.0 * count(*) filter (where e.status in {FAILED}) / count(*) >= :p""",
                          s, p=s.threshold)
        return [Finding("automation", str(r["id"]), r["name"], f"{100 * r['n'] / r['total']:.0f} % of {r['total']} "
                        f"executions failed in {_span(s.minutes)}", r["workspace_id"]) for r in rows]

    def long_running(self, s: Scope) -> list[Finding]:
        rows = self._rows(
            f"""
            select e.id, a.name, e.workspace_id, e.created_at from execution e join automation a
                  on a.id = e.automation_id
             where e.tenant_id = :t and e.ended_at is null and not e.paused and e.status <> 'WAITING_FOR_APPROVAL'
               and e.created_at < :since{_NARROW} order by e.created_at limit 100""",
            s,
        )
        return [Finding("execution", str(r["id"]), r["name"], f"Not finished after {_ago(s.now, r['created_at'])}",
                        r["workspace_id"]) for r in rows]

    def unclear(self, s: Scope) -> list[Finding]:
        rows = self._rows(f"""
            select e.id, a.name, e.workspace_id, e.error ->> 'message' as message
              from execution e join automation a on a.id = e.automation_id
             where e.tenant_id = :t and e.status in ('UNKNOWN', 'NEEDS_REVIEW') and e.ended_at > :week{_NARROW}
             order by e.ended_at desc limit 100""", s, week=s.now - timedelta(days=7))
        return [Finding("execution", str(r["id"]), r["name"], r["message"] or "It is not known what was done.",
                        r["workspace_id"]) for r in rows]

    def service_levels(self, s: Scope) -> list[Finding]:
        where = " and (cast(:ws as uuid) is null or l.workspace_id = :ws) and (cast(:a as uuid) is null or " \
                "l.automation_id = :a)"
        found = []
        for level in self._levels.rows(where, ws=s.workspace_id, a=s.automation_id):
            name, ws = level["automation_name"], level["workspace_id"]
            for e in self._rows("""
                    select id, created_at from execution
                     where tenant_id = :t and automation_id = :target and ended_at is null
                       and (cast(:env as uuid) is null or environment_id = :env)
                       and created_at < :now - make_interval(mins => :most) order by created_at limit 20""", s,
                                target=level["automation_id"], env=level["environment_id"], most=level["max_minutes"]):
                found.append(Finding("execution", str(e["id"]), name, f"Not finished after "
                                     f"{_ago(s.now, e['created_at'])}; promised: {_span(level['max_minutes'])}", ws))
            if level["due_time"]:
                due, before = last_deadlines(level["due_time"], level["due_weekdays"],
                                             time_zone(level["time_zone"]), s.now)
                if level["updated_at"] < due and not self._rows(
                    """
                        select 1 from execution where tenant_id = :t and automation_id = :target
                              and status = 'SUCCEEDED'
                           and (cast(:env as uuid) is null or environment_id = :env) and ended_at > :before limit 1""",
                    s,
                    target=level["automation_id"],
                    before=before,
                    env=level["environment_id"],
                ):
                    found.append(Finding("service_level", f"{level['id']}:{due:%Y-%m-%d}", name,
                                         f"No success until {due:%H:%M} on {due:%Y-%m-%d} ({level['time_zone']})", ws))
            if level["counted"] >= ENOUGH and 100 * level["on_time"] / level["counted"] < level["target_percent"]:
                found.append(Finding("service_level", str(level["id"]), name, f"{level['on_time']} of "
                                     f"{level['counted']} executions were on time in {PERIOD.days} days "
                                     f"({100 * level['on_time'] / level['counted']:.1f} %); promised: "
                                     f"{float(level['target_percent']):g} %", ws))
        return found

    def approvals(self, s: Scope) -> list[Finding]:
        rows = self._rows(
            f"""
            select e.id, a.name, e.workspace_id, min(w.created_at) as since
              from execution_wait w join execution e on e.id = w.execution_id join automation a
                    on a.id = e.automation_id
             where w.tenant_id = :t and w.kind in ('APPROVAL', 'REVIEW') and w.status = 'PENDING'
               and w.created_at < :since{_NARROW} group by e.id, a.name order by 4 limit 100""",
            s,
        )
        return [Finding("execution", str(r["id"]), r["name"], f"Waits for a person since {_ago(s.now, r['since'])}",
                        r["workspace_id"]) for r in rows]

    def triggers(self, s: Scope) -> list[Finding]:
        rows = self._rows(
            """
            select g.id, g.name, g.workspace_id, count(*) as n, (array_agg(v.detail
            order by v.occurred_at desc))[1] as why
              from trigger_event v join automation_trigger g on g.id = v.trigger_id
             where v.tenant_id = :t and v.event in ('FAILED', 'MISSED') and v.occurred_at > :since
               and (cast(:ws as uuid) is null or g.workspace_id = :ws)
               and (cast(:a as uuid) is null or g.automation_id = :a) group by g.id""",
            s,
        )
        return [Finding("trigger", str(r["id"]), r["name"],
                        f"Did not start {many(r['n'], 'time')} in {_span(s.minutes)}: "
                        f"{r['why']}", r["workspace_id"]) for r in rows]

    # Queues

    def queue_waiting(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select q.id, q.name, q.workspace_id, count(*) as n, min(i.created_at) as since
              from work_queue q join work_item i on i.queue_id = q.id
             where q.tenant_id = :t and q.status <> 'ARCHIVED' and i.status = 'NEW' and i.created_at < :since
               and (cast(:ws as uuid) is null or q.workspace_id = :ws)
               and (cast(:a as uuid) is null or q.automation_id = :a) group by q.id""", s)
        return [Finding("queue", str(r["id"]), r["name"],
                        f"{many(r['n'], 'item waits', 'items wait')} too long, the oldest for "
                        f"{_ago(s.now, r['since'])}", r["workspace_id"]) for r in rows]

    def dead_letters(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select q.id, q.name, q.workspace_id, count(*) as n from work_queue q join work_item i on i.queue_id = q.id
             where q.tenant_id = :t and q.status <> 'ARCHIVED' and i.status = 'DEAD_LETTER'
               and (cast(:ws as uuid) is null or q.workspace_id = :ws)
               and (cast(:a as uuid) is null or q.automation_id = :a)
             group by q.id having count(*) >= :n""", s, n=s.threshold)
        return [Finding("queue", str(r["id"]), r["name"],
                        f"{many(r['n'], 'item')} failed for good: a person has to decide",
                        r["workspace_id"]) for r in rows]

    # Workers, connections, security

    def workers_offline(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select id, name, heartbeat_at from worker
             where tenant_id = :t and status = 'ACTIVE' and not maintenance and heartbeat_at < :since""", s)
        return [Finding("worker", str(r["id"]), r["name"], f"No sign of life for {_ago(s.now, r['heartbeat_at'])}")
                for r in rows]

    def workers_quarantined(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select id, name, quarantine_reason from worker
             where tenant_id = :t and status = 'ACTIVE' and quarantined""", s)
        return [Finding("worker", str(r["id"]), r["name"], r["quarantine_reason"] or "Quarantined") for r in rows]

    def worker_disk(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select id, name, cast(machine ->> 'diskFreeMb' as bigint) as free from worker
             where tenant_id = :t and status = 'ACTIVE' and cast(machine ->> 'diskFreeMb' as bigint) < :n""", s,
                          n=s.threshold)
        return [Finding("worker", str(r["id"]), r["name"], f"Only {r['free']} MB are free on its disk") for r in rows]

    def tasks_waiting(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select capability, pool, count(*) as n, min(created_at) as since from worker_task
             where tenant_id = :t and status = 'QUEUED' and created_at < :since group by capability, pool""", s)
        return [Finding("capability", f"{r['capability']}/{r['pool'] or ''}", r["capability"] + (
            f" (pool {r['pool']})" if r["pool"] else ""),
            f"{many(r['n'], 'task finds', 'tasks find')} no worker, the oldest since "
            f"{_ago(s.now, r['since'])}") for r in rows]

    def connections(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select id, name, health_message from connection
             where tenant_id = :t and enabled and health = 'FAILED'""", s)
        return [Finding("connection", str(r["id"]), r["name"], r["health_message"] or "The last test failed")
                for r in rows]

    def ai_budget(self, s: Scope) -> list[Finding]:
        rows = self._rows(
            """
            select c.id, c.name, c.config ->> 'monthlyBudget' as budget, sum(u.cost) as spent
              from connection c join model_usage u on u.tenant_id = c.tenant_id and u.connection_id = c.id
             where c.tenant_id = :t and u.created_at >= date_trunc('month',
                   cast(:now as timestamptz) at time zone 'UTC')
                       at time zone 'UTC'
               and cast(c.config ->> 'monthlyBudget' as numeric) > 0
             group by c.id having 100 * sum(u.cost) >= :p * cast(c.config ->> 'monthlyBudget' as numeric)""",
            s,
            p=s.threshold,
        )
        return [Finding("connection", str(r["id"]), r["name"], f"{r['spent']:.2f} of the monthly budget of "
                        f"{r['budget']} are used") for r in rows]

    def denials(self, s: Scope) -> list[Finding]:
        rows = self._rows("""
            select actor_user_id as id, actor_label as name, count(*) as n from audit_event
             where tenant_id = :t and outcome = 'DENIED' and occurred_at > :since and actor_user_id is not null
             group by 1, 2 having count(*) >= :n""", s, n=s.threshold)
        return [Finding("user", str(r["id"]), r["name"], f"{r['n']} refused attempts in {_span(s.minutes)}")
                for r in rows]

    def audit_history(self, _: Scope) -> list[Finding]:
        problem = self._audit_problem()
        return [Finding("audit", "history", "Audit history", problem)] if problem else []


_NARROW = """
               and (cast(:ws as uuid) is null or e.workspace_id = :ws)
               and (cast(:a as uuid) is null or e.automation_id = :a)"""


def _span(minutes: int) -> str:
    for size, unit in ((1440, "day"), (60, "hour")):
        if minutes % size == 0:
            n = minutes // size
            return f"{n} {unit}{'s' if n > 1 else ''}"
    return f"{minutes} minute{'s' if minutes > 1 else ''}"


def _ago(now: datetime, then: datetime) -> str:
    minutes = max(1, int((now - then).total_seconds() // 60))
    return f"{minutes // 1440} days" if minutes >= 2880 else f"{minutes // 60} hours" if minutes >= 120 \
        else f"{minutes} minutes"


KINDS: dict[str, Kind] = {
    "UNCLEAR_OUTCOME": Kind(
        "Unclear outcome", "An execution ended without it being certain what was done in the other system. "
        "Somebody has to look there.", "CRITICAL", Checks.unclear, lasting=True),
    "FAILED_EXECUTIONS": Kind(
        "Failed executions", "An automation fails several times within a period.", "WARNING", Checks.failed,
        ("Period in minutes", 60), ("Failures", 3)),
    "FAILURE_RATE": Kind(
        "Failure rate", f"A share of an automation's executions fails, counted from {ENOUGH} executions on.", "WARNING",
        Checks.failure_rate, ("Period in minutes", 1440), ("Percent", 20)),
    "SERVICE_LEVEL": Kind(
        "Service level", "An execution takes longer than promised, a daily deadline passed without a success, or fewer "
        "executions than promised are on time.", "WARNING", Checks.service_levels),
    "LONG_RUNNING": Kind(
        "Long running", "An execution is not finished after a time. Those that wait for a person do not count.",
        "WARNING", Checks.long_running, ("Minutes", 240)),
    "APPROVAL_WAITING": Kind(
        "Waiting for a person", "An approval or review is open for long.", "INFO", Checks.approvals, ("Minutes", 1440)),
    "TRIGGER_FAILED": Kind(
        "Trigger without effect", "A schedule or trigger was missed or could not start its automation.", "WARNING",
        Checks.triggers, ("Period in minutes", 1440)),
    "QUEUE_WAITING": Kind(
        "Queue too slow", "Items wait too long in a work queue.", "WARNING", Checks.queue_waiting, ("Minutes", 60)),
    "DEAD_LETTERS": Kind(
        "Items failed for good", "Items of a work queue used up their attempts.", "WARNING", Checks.dead_letters,
        threshold=("Items", 1)),
    "WORKER_OFFLINE": Kind(
        "Worker offline", "A worker that is not in maintenance does not report.", "WARNING", Checks.workers_offline,
        ("Minutes", 5), narrow=False),
    "WORKER_QUARANTINED": Kind(
        "Worker quarantined", "A worker was taken out of service after repeated technical failures or by a person.",
        "WARNING", Checks.workers_quarantined, narrow=False),
    "WORKER_DISK": Kind(
        "Worker's disk nearly full", "Little space is left where a worker keeps its files.", "WARNING",
        Checks.worker_disk, threshold=("Free megabytes", 2048), narrow=False),
    "TASKS_WAITING": Kind(
        "No worker for a task", "A task waits because no worker can take it.", "WARNING", Checks.tasks_waiting,
        ("Minutes", 15), narrow=False),
    "CONNECTION_FAILED": Kind(
        "Connection does not work", "The last test of a connection failed.", "WARNING", Checks.connections,
        narrow=False),
    "AI_BUDGET": Kind(
        "AI budget", "A share of the monthly budget of a connection to an AI model is used.", "INFO",
        Checks.ai_budget, threshold=("Percent", 80), narrow=False),
    "ACCESS_DENIED": Kind(
        "Refused access", "A member is refused many times, for example because somebody tries things out.", "WARNING",
        Checks.denials, ("Period in minutes", 10), ("Refusals", 20), narrow=False),
    "AUDIT_HISTORY": Kind(
        "Audit history changed", "The audit history no longer matches its checksums. It is checked bit by bit, all the "
        "time.", "CRITICAL", Checks.audit_history, narrow=False),
}
