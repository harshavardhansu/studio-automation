"""REST endpoints for alerts, service levels, retention, evidence packages and the state of the platform."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import Field
from starlette.background import BackgroundTask

from studio.operations.internal.alerts import (
    AlertService,
    AlertSummary,
    AlertView,
    KindView,
    RuleInput,
    RuleView,
)
from studio.operations.internal.levels import LevelInput, LevelView, ServiceLevels
from studio.operations.internal.package import EvidencePackages
from studio.operations.internal.retention import RetentionRules, RetentionService, RetentionView
from studio.operations.internal.status import StatusService, SystemStatus
from studio.shared.models import ApiModel, NotBlank, Page


class RuleUpdate(ApiModel):
    rule: RuleInput
    version: int


class LevelUpdate(ApiModel):
    level: LevelInput
    version: int


class CommentRequest(ApiModel):
    comment: Annotated[str, Field(max_length=1000)] = ""


class HoldRequest(ApiModel):
    reason: Annotated[NotBlank, Field(max_length=500)]


def tenant_routes(router: APIRouter, alerts: AlertService, levels: ServiceLevels, retention: RetentionService,
                  packages: EvidencePackages) -> None:
    @router.get("/alert-kinds")
    def alert_kinds() -> list[KindView]:
        return alerts.kinds()

    @router.get("/alert-rules")
    def alert_rules() -> list[RuleView]:
        return alerts.rules()

    @router.post("/alert-rules", status_code=201)
    def create_alert_rule(request: RuleInput) -> RuleView:
        return alerts.save(None, request, 0)

    @router.post("/alert-rules/recommended")
    def add_recommended_rules() -> list[RuleView]:
        """Adds the usual rules that are still missing."""
        return alerts.recommend()

    @router.put("/alert-rules/{rule_id}")
    def update_alert_rule(rule_id: UUID, request: RuleUpdate) -> RuleView:
        return alerts.save(rule_id, request.rule, request.version)

    @router.delete("/alert-rules/{rule_id}", status_code=204)
    def delete_alert_rule(rule_id: UUID) -> None:
        alerts.delete(rule_id)

    @router.get("/alerts")
    def list_alerts(status: Literal["CURRENT", "OPEN", "ACKNOWLEDGED", "RESOLVED"] | None = None,
                    severity: Literal["INFO", "WARNING", "CRITICAL"] | None = None, page: int = 0,
                    size: int = 25) -> Page[AlertView]:
        return alerts.alerts(status, severity, page, size)

    @router.get("/alerts/summary")
    def alert_summary() -> AlertSummary:
        return alerts.summary()

    @router.post("/alerts/{alert_id}/acknowledgement")
    def acknowledge_alert(alert_id: UUID, request: CommentRequest) -> AlertView:
        return alerts.handle(alert_id, request.comment, False)

    @router.post("/alerts/{alert_id}/closure")
    def close_alert(alert_id: UUID, request: CommentRequest) -> AlertView:
        return alerts.handle(alert_id, request.comment, True)

    @router.get("/service-levels")
    def service_levels() -> list[LevelView]:
        return levels.levels()

    @router.post("/service-levels", status_code=201)
    def create_service_level(request: LevelInput) -> LevelView:
        return levels.save(None, request, 0)

    @router.put("/service-levels/{level_id}")
    def update_service_level(level_id: UUID, request: LevelUpdate) -> LevelView:
        return levels.save(level_id, request.level, request.version)

    @router.delete("/service-levels/{level_id}", status_code=204)
    def delete_service_level(level_id: UUID) -> None:
        levels.delete(level_id)

    @router.get("/retention")
    def get_retention() -> RetentionView:
        return retention.get()

    @router.put("/retention")
    def set_retention(request: RetentionRules) -> RetentionView:
        return retention.set(request)

    @router.put("/executions/{execution_id}/hold", status_code=204)
    def hold_execution(execution_id: UUID, request: HoldRequest) -> None:
        retention.hold(execution_id, request.reason)

    @router.delete("/executions/{execution_id}/hold", status_code=204)
    def end_hold(execution_id: UUID) -> None:
        retention.hold(execution_id, None)

    @router.get("/executions/{execution_id}/evidence-package")
    def evidence_package(execution_id: UUID) -> StreamingResponse:
        """A zip file with everything recorded about the execution and a checksum for each part."""
        package = packages.create(execution_id)
        return StreamingResponse(iter(lambda: package.read(256 * 1024), b""), media_type="application/zip", headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="execution-{execution_id}.zip"'},
                                 background=BackgroundTask(package.close))


def platform_routes(router: APIRouter, status: StatusService) -> None:
    @router.get("/platform/status")
    def system_status() -> SystemStatus:
        return status.get()
