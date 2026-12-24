"""Alerts: rules say what is a problem, the engine looks for it every minute, and members are told.

A problem that lasts is one alert. It closes by itself when the problem is gone, except where only a person
can say so. An alert can start an automation, for example one that sends a mail.
"""

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from psycopg.errors import UniqueViolation
from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import AccessControl, CurrentUserProvider, MemberDirectory, Permission, RoleDirectory
from studio.operations.internal.checks import KINDS, Checks, Finding, Kind, Scope
from studio.orchestration import ExecutionRunner
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.events import EventBus, Notice
from studio.shared.models import ApiModel, NotBlank, Page, Timestamp, iso_instant, safe_paging

log = logging.getLogger(__name__)
INTERVAL = timedelta(seconds=60)
MAX_RULES = 200
MAX_OPENED = 50  # per rule and check, so one bad day does not send thousands of messages
TENANT_ADMINISTRATOR = UUID("00000000-0000-7000-8000-000000000001")
RECOMMENDED = ("UNCLEAR_OUTCOME", "FAILED_EXECUTIONS", "SERVICE_LEVEL", "TRIGGER_FAILED", "DEAD_LETTERS",
               "TASKS_WAITING", "WORKER_OFFLINE", "WORKER_QUARANTINED", "WORKER_DISK", "CONNECTION_FAILED",
               "ACCESS_DENIED", "AUDIT_HISTORY")


class KindView(ApiModel):
    code: str
    label: str
    description: str
    severity: str
    minutes_label: str | None
    minutes: int | None
    threshold_label: str | None
    threshold: float | None
    narrow: bool
    lasting: bool


class AlertAction(ApiModel):
    """An automation to start when an alert opens. ``argument`` receives what the alert says."""

    automation_id: UUID
    version_number: Annotated[int, Field(ge=1)]
    environment_id: UUID | None = None
    argument: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]


class RuleInput(ApiModel):
    name: Annotated[NotBlank, Field(max_length=100)]
    kind: str
    workspace_id: UUID | None = None
    automation_id: UUID | None = None
    minutes: Annotated[int, Field(ge=1, le=43_200)] | None = None
    threshold: Annotated[float, Field(ge=0, le=1_000_000_000)] | None = None
    severity: Literal["INFO", "WARNING", "CRITICAL"]
    recipient_role_ids: Annotated[list[UUID], Field(max_length=20)]
    enabled: bool = True
    action: AlertAction | None = None


class RuleView(RuleInput):
    id: UUID
    kind_label: str
    automation_name: str | None
    owner: str
    open_alerts: int
    last_checked_at: Timestamp | None
    last_error: str | None
    version: int


class AlertView(ApiModel):
    id: UUID
    rule_id: UUID
    rule_name: str
    kind: str
    workspace_id: UUID | None
    subject_type: str
    subject_id: str
    subject_name: str
    severity: str
    message: str
    status: str
    opened_at: Timestamp
    seen_at: Timestamp
    acknowledged_by: str | None
    acknowledged_at: Timestamp | None
    comment: str
    resolved_by: str | None
    resolved_at: Timestamp | None
    action_result: str | None
    allowed_actions: list[str]


class AlertSummary(ApiModel):
    open: int
    critical: int
    acknowledged: int


_RULE = """
    select r.id, r.name, r.kind, r.workspace_id, r.automation_id, a.name as automation_name, r.minutes, r.threshold,
           r.severity, r.recipient_role_ids, r.enabled, r.action, u.email as owner, r.owner_user_id, r.last_checked_at,
           r.last_error, r.version,
           (select count(*) from alert x where x.rule_id = r.id and x.status <> 'RESOLVED') as open_alerts
      from alert_rule r join app_user u on u.id = r.owner_user_id left join automation a on a.id = r.automation_id
     where r.tenant_id = :t"""
_ALERT = """
    select x.id, x.rule_id, r.name as rule_name, r.kind, x.workspace_id, x.subject_type, x.subject_id, x.subject_name,
           x.severity, x.message, x.status, x.opened_at, x.seen_at, k.email as acknowledged_by, x.acknowledged_at,
           x.comment, d.email as resolved_by, x.resolved_at, x.action_result
      from alert x join alert_rule r on r.id = x.rule_id
      left join app_user k on k.id = x.acknowledged_by left join app_user d on d.id = x.resolved_by
     where x.tenant_id = :t"""
_SEEN = " and (:all or x.workspace_id = any(:ws))"


class AlertService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, members: MemberDirectory, roles: RoleDirectory,
                 directory: AutomationDirectory, runner: ExecutionRunner, checks: Checks, audit: AuditPublisher,
                 events: EventBus) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._members = members
        self._roles = roles
        self._directory = directory
        self._runner = runner
        self._checks = checks
        self._audit = audit
        self._events = events

    # Rules

    @staticmethod
    def kinds() -> list[KindView]:
        return [KindView(code=code, label=k.label, description=k.description, severity=k.severity, narrow=k.narrow,
                         lasting=k.lasting, minutes_label=k.minutes and k.minutes[0],
                         minutes=k.minutes and k.minutes[1], threshold_label=k.threshold and k.threshold[0],
                         threshold=k.threshold and k.threshold[1]) for code, k in KINDS.items()]

    def rules(self) -> list[RuleView]:
        scope = self._access.scope(Permission.MONITOR_READ)
        rows = self._db.all(_RULE + " order by lower(r.name)", t=TenantContext.require())
        return [_rule(r) for r in rows if scope.all_workspaces or r["workspace_id"] in scope.workspace_ids]

    def save(self, rule_id: UUID | None, r: RuleInput, version: int) -> RuleView:
        with self._db.tx():
            values, user, t = self._checked(r), self._current_user.get(), TenantContext.require()
            if rule_id:
                self._rule(rule_id, Permission.MONITOR_MANAGE)
            elif self._db.scalar("select count(*) from alert_rule where tenant_id = :t", t=t) >= MAX_RULES:
                raise conflict(f"There may be at most {MAX_RULES} rules.")
            try:
                if rule_id is None:
                    rule_id = self._db.scalar(
                        """
                        insert into alert_rule (tenant_id, workspace_id, automation_id, name, kind, threshold, minutes,
                                                severity, recipient_role_ids, enabled, action, owner_user_id,
                                                created_at,
                                                updated_at)
                        values (:t, :workspace_id, :automation_id, :name, :kind, :threshold, :minutes, :severity,
                                cast(:roles as uuid[]), :enabled, cast(:action as jsonb), :u, :now, :now)
                                returning id""",
                        t=t,
                        u=user.id,
                        now=self._now(),
                        **values,
                    )
                elif not self._db.execute(
                    """
                        update alert_rule set workspace_id = :workspace_id, automation_id = :automation_id,
                              name = :name,
                               kind = :kind, threshold = :threshold, minutes = :minutes, severity = :severity,
                               recipient_role_ids = cast(:roles as uuid[]), enabled = :enabled,
                               action = cast(:action as jsonb), owner_user_id = :u, last_error = null,
                               updated_at = :now,
                               version = version + 1
                         where id = :id and version = :v""",
                    u=user.id,
                    now=self._now(),
                    id=rule_id,
                    v=version,
                    **values,
                ):
                    raise stale_version("The rule")
            except UniqueViolation:
                raise conflict("There is already a rule with this name.") from None
            assert rule_id is not None
            if not r.enabled:
                self._resolve_all(rule_id, "The rule was switched off")
            self._audit.record(user.actor, "ALERT_RULE_SAVED", "alert_rule", rule_id, {
                "name": values["name"], "kind": r.kind, "enabled": r.enabled})
            return _rule(self._rule(rule_id, Permission.MONITOR_READ))

    def delete(self, rule_id: UUID) -> None:
        """Together with its alerts."""
        with self._db.tx():
            rule = self._rule(rule_id, Permission.MONITOR_MANAGE)
            self._db.execute("delete from alert_rule where id = :id", id=rule_id)
            self._audit.record(self._current_user.get().actor, "ALERT_RULE_DELETED", "alert_rule", rule_id,
                               {"name": rule["name"]})

    def recommend(self) -> list[RuleView]:
        """Adds the usual rules that are still missing, for tenant administrators as recipients."""
        with self._db.tx():
            self._access.require(Permission.MONITOR_MANAGE)
            known = {(r.kind, r.name) for r in self.rules()}
            for code in RECOMMENDED:
                kind = KINDS[code]
                if (code, kind.label) not in known and not any(k == code for k, _ in known):
                    self.save(None, RuleInput(name=kind.label, kind=code, severity=kind.severity,  # type: ignore[arg-type]
                                              recipient_role_ids=[TENANT_ADMINISTRATOR]), 0)
            return self.rules()

    def _checked(self, r: RuleInput) -> dict[str, Any]:
        kind = KINDS.get(r.kind)
        if kind is None:
            raise bad_request("Unknown kind of rule.")
        workspace_id = r.workspace_id
        if r.automation_id:
            automation = self._directory.automation(r.automation_id)
            if automation is None:
                raise bad_request("The automation does not exist.")
            workspace_id = automation.workspace_id
        if workspace_id and not kind.narrow:
            raise bad_request(f"'{kind.label}' concerns the whole tenant.")
        self._access.require(Permission.MONITOR_MANAGE, workspace_id)
        if not all(self._roles.role_exists(role) for role in r.recipient_role_ids):
            raise bad_request("There is no such role.")
        if r.action:
            self._check_action(r.action)
        return {"workspace_id": workspace_id, "automation_id": r.automation_id, "name": r.name.strip(), "kind": r.kind,
                "threshold": (kind.threshold[1] if r.threshold is None else r.threshold) if kind.threshold else None,
                "minutes": (r.minutes or kind.minutes[1]) if kind.minutes else None, "severity": r.severity,
                "roles": list(dict.fromkeys(r.recipient_role_ids)), "enabled": r.enabled,
                "action": r.action.model_dump_json(by_alias=True) if r.action else None}

    def _check_action(self, action: AlertAction) -> None:
        version = self._directory.version(action.automation_id, action.version_number)
        if version is None or version.status != "PUBLISHED":
            raise bad_request("The automation to start has no such published version.")
        self._access.require(Permission.EXECUTION_RUN, version.workspace_id)
        if action.environment_id and self._directory.environment(action.environment_id) is None:
            raise bad_request("The environment does not exist.")

    def _rule(self, rule_id: UUID, permission: Permission) -> Row:
        row = self._db.optional(_RULE + " and r.id = :id", t=TenantContext.require(), id=rule_id)
        if row is None or not self._access.has(Permission.MONITOR_READ, row["workspace_id"]):
            raise not_found("Rule")
        self._access.require(permission, row["workspace_id"])
        return row

    # Alerts

    def alerts(self, status: str | None, severity: str | None, page: int, size: int) -> Page[AlertView]:
        page, size = safe_paging(page, size)
        where, params = self._visible()
        if status == "CURRENT":
            where += " and x.status <> 'RESOLVED'"
        elif status:
            where, params = where + " and x.status = :s", {**params, "s": status}
        if severity:
            where, params = where + " and x.severity = :sev", {**params, "sev": severity}
        with self._db.tx(readonly=True):
            total = self._db.scalar("select count(*) from alert x where x.tenant_id = :t" + where, **params)
            rows = self._db.all(_ALERT + where + " order by x.opened_at desc, x.id desc limit :l offset :o", l=size,
                                o=page * size, **params)
            return Page(items=[self._view(r) for r in rows], page=page, size=size, total_items=total)

    def summary(self) -> AlertSummary:
        where, params = self._visible()
        return AlertSummary(**self._db.one("""
            select count(*) filter (where status = 'OPEN') as open,
                   count(*) filter (where status = 'OPEN' and severity = 'CRITICAL') as critical,
                   count(*) filter (where status = 'ACKNOWLEDGED') as acknowledged
              from alert x where x.tenant_id = :t and x.status <> 'RESOLVED'""" + where, **params))

    def handle(self, alert_id: UUID, comment: str, close: bool) -> AlertView:
        """Acknowledges an alert: somebody takes care. ``close``: only where the platform cannot see the end."""
        with self._db.tx():
            self._db.scalar("select id from alert where tenant_id = :t and id = :id for update",
                            t=TenantContext.require(), id=alert_id)
            alert = self._alert(alert_id)
            self._access.require(Permission.MONITOR_MANAGE, alert["workspace_id"])
            if alert["status"] == "RESOLVED":
                raise conflict("The alert is already closed.")
            if close and not KINDS[alert["kind"]].lasting:
                raise conflict("This alert closes by itself when the problem is gone.")
            if close and not comment.strip():
                raise bad_request("Say what you found.")
            user = self._current_user.get()
            self._db.execute(f"""
                update alert set comment = :c, {'''status = 'RESOLVED', resolved_by = :u, resolved_at = :now''' if close
                                                else '''status = 'ACKNOWLEDGED', acknowledged_by = :u,
                                                        acknowledged_at = :now'''} where id = :id""",
                             c=comment.strip(), u=user.id, now=self._now(), id=alert_id)
            self._audit.record(user.actor, "ALERT_CLOSED" if close else "ALERT_ACKNOWLEDGED", "alert", alert_id, {
                "rule": alert["rule_name"], "subject": alert["subject_name"], "comment": comment.strip()})
            return self._view(self._alert(alert_id))

    def _visible(self) -> tuple[str, dict[str, Any]]:
        scope = self._access.scope(Permission.MONITOR_READ)
        return _SEEN, {"t": TenantContext.require(), "all": scope.all_workspaces, "ws": list(scope.workspace_ids)}

    def _alert(self, alert_id: UUID) -> Row:
        where, params = self._visible()
        row = self._db.optional(_ALERT + where + " and x.id = :id", id=alert_id, **params)
        if row is None:
            raise not_found("Alert")
        return row

    def _view(self, row: Row) -> AlertView:
        actions = []
        if row["status"] != "RESOLVED" and self._access.has(Permission.MONITOR_MANAGE, row["workspace_id"]):
            actions = [*(["ACKNOWLEDGE"] if row["status"] == "OPEN" else []),
                       *(["CLOSE"] if KINDS[row["kind"]].lasting else [])]
        return AlertView(**row, allowed_actions=actions)

    # Engine side

    def watch(self) -> datetime:
        """Engine task MONITOR: applies every rule of the tenant. Returns when to look again."""
        now = self._now()
        for rule in self._db.all(_RULE + " and r.enabled order by r.id", t=TenantContext.require()):
            try:
                with self._db.tx():
                    self._apply(rule, KINDS[rule["kind"]], now)
                error = None
            except Exception as e:
                log.exception("The alert rule %s could not be checked", rule["id"])
                error = f"{type(e).__name__}: {e}"[:500]
            self._db.execute("update alert_rule set last_checked_at = :now, last_error = :e where id = :id", now=now,
                             e=error, id=rule["id"])
        return now + INTERVAL

    def _apply(self, rule: Row, kind: Kind, now: datetime) -> None:
        minutes = rule["minutes"] or (kind.minutes[1] if kind.minutes else 0)
        threshold = float(rule["threshold"] or 0)
        found = {(f.subject_type, f.subject_id): f for f in kind.find(self._checks, Scope(
            now, minutes, threshold, rule["workspace_id"], rule["automation_id"]))}
        known = {(r["subject_type"], r["subject_id"]): r for r in self._db.all("""
            select id, subject_type, subject_id, status from alert
             where tenant_id = :t and rule_id = :r and (status <> 'RESOLVED' or :lasting)""",
                                                                             t=TenantContext.require(), r=rule["id"],
                                                                             lasting=kind.lasting)}
        for key in list(found.keys() - known.keys())[:MAX_OPENED]:
            self._open(rule, found[key], now)
        for key, alert in known.items():
            if alert["status"] == "RESOLVED":
                continue
            if key in found:
                self._db.execute("update alert set seen_at = :now, message = :m where id = :id", now=now,
                                 m=found[key].message[:1000], id=alert["id"])
            elif not kind.lasting:
                self._db.execute("update alert set status = 'RESOLVED', resolved_at = :now where id = :id", now=now,
                                 id=alert["id"])

    def _open(self, rule: Row, f: Finding, now: datetime) -> None:
        t, workspace_id = TenantContext.require(), f.workspace_id or rule["workspace_id"]
        alert_id: UUID = self._db.scalar(
            """
            insert into alert (tenant_id, workspace_id, rule_id, subject_type, subject_id, subject_name, severity,
                  message,
                               status, opened_at, seen_at)
            values (:t, :ws, :r, :st, :si, :sn, :sev, :m, 'OPEN', :now, :now) returning id""",
            t=t,
            ws=workspace_id,
            r=rule["id"],
            st=f.subject_type,
            si=f.subject_id,
            sn=f.subject_name[:300],
            sev=rule["severity"],
            m=f.message[:1000],
            now=now,
        )
        people = dict.fromkeys(u for role in rule["recipient_role_ids"]
                               for u in self._members.role_holders(role, workspace_id))
        self._events.publish(Notice(t, list(people), "ALERT", rule["severity"], f"{rule['name']}: {f.subject_name}",
                                    f.message, "alert", str(alert_id)))
        if rule["action"]:
            self._db.execute("update alert set action_result = :r where id = :id", id=alert_id,
                             r=self._act(rule, f, alert_id, now)[:500])

    def _act(self, rule: Row, f: Finding, alert_id: UUID, now: datetime) -> str:
        """Starts the rule's automation. It runs with the authority of the rule's owner."""
        action = AlertAction(**rule["action"])
        if f.subject_type == "execution" and self._directory_id(f) == action.automation_id:
            return "Not started: the alert is about this automation itself."
        try:
            execution = self._runner.launch_for(
                rule["owner_user_id"],
                f"alert rule {rule['name']}",
                action.automation_id,
                action.version_number,
                action.environment_id,
                {
                    action.argument: {
                        "id": str(alert_id),
                        "rule": rule["name"],
                        "kind": rule["kind"],
                        "severity": rule["severity"],
                        "subject": f.subject_name,
                        "message": f.message,
                        "openedAt": iso_instant(now),
                    }
                },
                f"alert:{alert_id}",
            )
        except LookupError as e:
            return f"Not started: {e}"
        return json.dumps({"executionId": str(execution)})

    def _directory_id(self, f: Finding) -> UUID | None:
        found: UUID | None = self._db.scalar("select automation_id from execution where tenant_id = :t and id = :id",
                                             t=TenantContext.require(), id=UUID(f.subject_id))
        return found

    def _resolve_all(self, rule_id: UUID, why: str) -> None:
        self._db.execute("""
            update alert set status = 'RESOLVED', resolved_at = :now, comment = :c
             where tenant_id = :t and rule_id = :r and status <> 'RESOLVED'""", now=self._now(), c=why,
                         t=TenantContext.require(), r=rule_id)


def _rule(row: Row) -> RuleView:
    return RuleView(**{k: v for k, v in row.items() if k != "owner_user_id"}, kind_label=KINDS[row["kind"]].label)
