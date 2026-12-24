"""What people enter: cost rates, and what an automation saves according to them. Every number needs a source."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import forbidden, not_found, stale_version
from studio.shared.models import ApiModel, NotBlank, Timestamp

Money = Annotated[float, Field(ge=0, le=1_000_000_000)]
Source = Annotated[NotBlank, Field(max_length=1000)]


class Rates(ApiModel):
    """``worker_hour``: what an hour of a worker's slot costs; ``platform_month``: everything else per month.
    Prices of AI models are in the connections and have to be in the same currency."""

    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    worker_hour: Money | None = None
    platform_month: Money | None = None
    source: Source
    version: int = 0


class RatesView(Rates):
    updated_by: str
    updated_at: Timestamp


class BusinessCase(ApiModel):
    """What one success of an automation replaces, according to the person who entered it."""

    unit: Literal["EXECUTION", "WORK_ITEM"] = "EXECUTION"
    minutes_per_unit: Annotated[float, Field(ge=0, le=100_000)]
    person_hour: Money
    build_cost: Money = 0
    month_cost: Money = 0
    source: Source
    version: int = 0


class BusinessCaseView(BusinessCase):
    automation_id: UUID
    workspace_id: UUID
    updated_by: str
    updated_at: Timestamp


class AssumptionService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, directory: AutomationDirectory, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._directory = directory
        self._audit = audit

    def rates(self) -> RatesView | None:
        if self._access.scope(Permission.INSIGHT_READ).is_empty:
            raise forbidden("You do not have the 'insight:read' permission.")
        row = self._db.optional("""
            select r.currency, r.worker_hour, r.platform_month, r.source, r.version, u.email as updated_by, r.updated_at
              from cost_rates r join app_user u on u.id = r.updated_by where r.tenant_id = :t""",
                                t=TenantContext.require())
        return RatesView(**row) if row else None

    def set_rates(self, r: Rates) -> RatesView:
        with self._db.tx():
            self._access.require(Permission.INSIGHT_MANAGE)
            user, t = self._current_user.get(), TenantContext.require()
            known = self.rates()
            if (known.version if known else 0) != r.version or not self._db.execute("""
                    insert into cost_rates (tenant_id, currency, worker_hour, platform_month, source, updated_by,
                          updated_at)
                    values (:t, :currency, :worker_hour, :platform_month, :source, :u, :now)
                    on conflict (tenant_id) do update
                       set currency = excluded.currency, worker_hour = excluded.worker_hour,
                           platform_month = excluded.platform_month, source = excluded.source,
                           updated_by = excluded.updated_by, updated_at = excluded.updated_at,
                           version = cost_rates.version + 1
                     where cost_rates.version = :version""", t=t, u=user.id, now=self._now(), **r.model_dump()):
                raise stale_version("The rates")
            self._audit.record(user.actor, "COST_RATES_CHANGED", "tenant", t, r.model_dump(by_alias=True,
                                                                                          exclude={"version"}))
            saved = self.rates()
            assert saved is not None
            return saved

    def cases(self) -> list[BusinessCaseView]:
        scope = self._access.scope(Permission.INSIGHT_READ)
        rows = self._db.all("""
            select c.automation_id, c.workspace_id, c.unit, c.minutes_per_unit, c.person_hour, c.build_cost,
                  c.month_cost,
                   c.source, c.version, u.email as updated_by, c.updated_at
              from business_case c join app_user u on u.id = c.updated_by where c.tenant_id = :t""",
                            t=TenantContext.require())
        return [BusinessCaseView(**r) for r in rows if scope.includes(r["workspace_id"])]

    def set_case(self, automation_id: UUID, r: BusinessCase) -> BusinessCaseView:
        with self._db.tx():
            automation = self._directory.automation(automation_id)
            if automation is None:
                raise not_found("Automation")
            self._access.require(Permission.INSIGHT_MANAGE, automation.workspace_id)
            user, t = self._current_user.get(), TenantContext.require()
            known = next((c for c in self.cases() if c.automation_id == automation_id), None)
            if (known.version if known else 0) != r.version or not self._db.execute("""
                    insert into business_case (automation_id, tenant_id, workspace_id, unit, minutes_per_unit,
                          person_hour,
                                               build_cost, month_cost, source, updated_by, updated_at)
                    values (:a, :t, :ws, :unit, :minutes_per_unit, :person_hour, :build_cost, :month_cost, :source, :u,
                            :now)
                    on conflict (automation_id) do update
                       set unit = excluded.unit, minutes_per_unit = excluded.minutes_per_unit,
                           person_hour = excluded.person_hour, build_cost = excluded.build_cost,
                           month_cost = excluded.month_cost, source = excluded.source, updated_by = excluded.updated_by,
                           updated_at = excluded.updated_at, version = business_case.version + 1
                     where business_case.version = :version""", a=automation_id, t=t, ws=automation.workspace_id,
                                                                              u=user.id, now=self._now(),
                                                                              **r.model_dump()):
                raise stale_version("The assumption")
            self._audit.record(user.actor, "BUSINESS_CASE_CHANGED", "automation", automation_id,
                               r.model_dump(by_alias=True, exclude={"version"}))
            return next(c for c in self.cases() if c.automation_id == automation_id)

    def delete_case(self, automation_id: UUID) -> None:
        with self._db.tx():
            automation = self._directory.automation(automation_id)
            if automation is None:
                raise not_found("Automation")
            self._access.require(Permission.INSIGHT_MANAGE, automation.workspace_id)
            if self._db.execute("delete from business_case where tenant_id = :t and automation_id = :a",
                                t=TenantContext.require(), a=automation_id):
                self._audit.record(self._current_user.get().actor, "BUSINESS_CASE_DELETED", "automation", automation_id)
