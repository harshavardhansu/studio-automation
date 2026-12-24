"""REST endpoints for insights."""

import csv
import io
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from studio.insights.internal.assumptions import (
    AssumptionService,
    BusinessCase,
    BusinessCaseView,
    Rates,
    RatesView,
)
from studio.insights.internal.figures import FigureService, Insights, Question
from studio.shared.models import ApiModel


def tenant_routes(router: APIRouter, figures: FigureService, assumptions: AssumptionService) -> None:
    def question(from_: Annotated[date, Query(alias="from")], to: date, timeZone: str = "UTC",
                 workspaceId: UUID | None = None, environmentId: UUID | None = None,
                 automationId: UUID | None = None) -> Question:
        """``from`` and ``to``: the first and last day of the period, both included."""
        return Question(from_, to, timeZone, workspaceId, environmentId, automationId)

    Chosen = Annotated[Question, Depends(question)]

    @router.get("/insights")
    def get_insights(chosen: Chosen) -> Insights:
        return figures.answer(chosen)

    @router.get("/insights/export")
    def export_insights(chosen: Chosen, what: Literal["automations", "days", "failures", "queues",
                                                      "workers"] = "automations") -> Response:
        """One table of the page as a CSV file."""
        found: list[Any] = getattr(figures.answer(chosen), what) or []
        return Response(_csv(found), media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{what}-{chosen.first_day}-{chosen.last_day}.csv"'})

    @router.get("/insights/rates")
    def get_rates() -> RatesView | None:
        return assumptions.rates()

    @router.put("/insights/rates")
    def set_rates(request: Rates) -> RatesView:
        return assumptions.set_rates(request)

    @router.get("/insights/business-cases")
    def business_cases() -> list[BusinessCaseView]:
        return assumptions.cases()

    @router.put("/automations/{automation_id}/business-case")
    def set_business_case(automation_id: UUID, request: BusinessCase) -> BusinessCaseView:
        return assumptions.set_case(automation_id, request)

    @router.delete("/automations/{automation_id}/business-case", status_code=204)
    def delete_business_case(automation_id: UUID) -> None:
        assumptions.delete_case(automation_id)


def _csv(rows: list[ApiModel]) -> str:
    """Nested values get a column each. Text that a spreadsheet would take for a formula gets an apostrophe."""
    plain = [_flat(r.model_dump(mode="json", by_alias=True)) for r in rows]
    columns = list(dict.fromkeys(name for row in plain for name in row))
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(columns)
    for row in plain:
        cells = [row.get(c) for c in columns]
        writer.writerow([f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else
                         "" if v is None else v for v in cells])
    return "\ufeff" + buffer.getvalue()


def _flat(value: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for name, v in value.items():
        flat |= _flat(v, f"{prefix}{name}.") if isinstance(v, dict) else {prefix + name: v}
    return flat
