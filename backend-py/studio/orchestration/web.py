"""REST endpoints for executions, approvals, work queues and triggers."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response
from pydantic import Field

from studio.orchestration.internal.approvals import (
    ApprovalService,
    ApprovalView,
    DecisionRequest,
    ReviewRequest,
    ReviewView,
)
from studio.orchestration.internal.executions import (
    ExecutionDetail,
    ExecutionService,
    ExecutionSummary,
    ExecutionView,
    LogView,
    StartRequest,
    StepView,
)
from studio.orchestration.internal.queues import (
    ItemDetail,
    ItemRequest,
    ItemView,
    QueueRequest,
    QueueService,
    QueueView,
)
from studio.orchestration.internal.triggers import TriggerEventView, TriggerRequest, TriggerService, TriggerView
from studio.shared.models import ApiModel, NotBlank, Page


class CancelRequest(ApiModel):
    reason: Annotated[str, Field(max_length=500)] | None = None


class UpdateQueueRequest(ApiModel):
    queue: QueueRequest
    status: Literal["ACTIVE", "PAUSED", "ARCHIVED"]
    version: int


class UpdateTriggerRequest(ApiModel):
    trigger: TriggerRequest
    version: int


class CronPreviewRequest(ApiModel):
    cron: Annotated[NotBlank, Field(max_length=200)]
    time_zone: Annotated[str, Field(max_length=64)] | None = None


Statuses = Annotated[list[str] | None, Query()]


def _statuses(values: list[str] | None) -> list[str]:
    """Accepts ``status=A&status=B`` and ``status=A,B``."""
    return [status for value in values or [] for status in value.split(",") if status]


def tenant_routes(router: APIRouter, executions: ExecutionService, approvals: ApprovalService, queues: QueueService,
                  triggers: TriggerService) -> None:
    @router.post("/executions", status_code=201)
    def start_execution(request: StartRequest, response: Response,
                        idempotency_key: Annotated[str | None, Header()] = None) -> ExecutionView:
        """200 instead of 201 when an earlier request with the same Idempotency-Key started it."""
        execution, created = executions.start(request, idempotency_key)
        response.status_code = 201 if created else 200
        return execution

    @router.get("/executions")
    def search_executions(automationId: UUID | None = None, status: Statuses = None, workspaceId: UUID | None = None,
                          page: int = 0, size: int = 50) -> Page[ExecutionView]:
        return executions.search(automationId, _statuses(status), workspaceId, page, size)

    @router.get("/executions/summary")
    def execution_summary() -> ExecutionSummary:
        return executions.summary()

    @router.get("/executions/{execution_id}")
    def get_execution(execution_id: UUID) -> ExecutionDetail:
        return executions.get(execution_id)

    @router.get("/executions/{execution_id}/steps")
    def execution_steps(execution_id: UUID) -> list[StepView]:
        return executions.steps(execution_id)

    @router.get("/executions/{execution_id}/logs")
    def execution_logs(execution_id: UUID) -> list[LogView]:
        return executions.logs(execution_id)

    @router.get("/executions/{execution_id}/approvals")
    def execution_approvals(execution_id: UUID) -> list[ApprovalView]:
        executions.get(execution_id)
        return approvals.for_execution(execution_id)

    @router.post("/executions/{execution_id}/cancel")
    def cancel_execution(execution_id: UUID, request: CancelRequest | None = None) -> ExecutionView:
        return executions.cancel(execution_id, request.reason if request else None)

    @router.post("/executions/{execution_id}/pause")
    def pause_execution(execution_id: UUID) -> ExecutionView:
        return executions.pause(execution_id)

    @router.post("/executions/{execution_id}/resume")
    def resume_execution(execution_id: UUID) -> ExecutionView:
        return executions.resume(execution_id)

    @router.post("/executions/{execution_id}/rerun", status_code=201)
    def rerun_execution(execution_id: UUID) -> ExecutionView:
        return executions.rerun(execution_id)

    @router.get("/approvals")
    def approval_inbox() -> list[ApprovalView]:
        return approvals.inbox()

    @router.post("/approvals/{approval_id}/decision")
    def decide_approval(approval_id: UUID, request: DecisionRequest) -> ApprovalView:
        return approvals.decide(approval_id, request)

    @router.get("/reviews/{review_id}")
    def get_review(review_id: UUID) -> ReviewView:
        return approvals.review(review_id)

    @router.get("/reviews/{review_id}/pages/{page_id}")
    def review_page(review_id: UUID, page_id: UUID) -> Response:
        return Response(approvals.page(review_id, page_id), media_type="image/png", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @router.post("/reviews/{review_id}/decision")
    def decide_review(review_id: UUID, request: ReviewRequest) -> ApprovalView:
        return approvals.decide_review(review_id, request)

    @router.get("/queues")
    def list_queues() -> list[QueueView]:
        return queues.queues()

    @router.post("/queues", status_code=201)
    def create_queue(request: QueueRequest) -> QueueView:
        return queues.create(request)

    @router.get("/queues/{queue_id}")
    def get_queue(queue_id: UUID) -> QueueView:
        return queues.get(queue_id)

    @router.patch("/queues/{queue_id}")
    def update_queue(queue_id: UUID, request: UpdateQueueRequest) -> QueueView:
        return queues.update(queue_id, request.queue, request.status, request.version)

    @router.get("/queues/{queue_id}/items")
    def list_items(queue_id: UUID, status: Statuses = None, page: int = 0, size: int = 50) -> Page[ItemView]:
        return queues.items(queue_id, _statuses(status), page, size)

    @router.post("/queues/{queue_id}/items", status_code=201)
    def add_item(queue_id: UUID, request: ItemRequest) -> ItemView:
        return queues.add_item(queue_id, request)

    @router.get("/work-items/{item_id}")
    def get_item(item_id: UUID) -> ItemDetail:
        return queues.item_detail(item_id)

    @router.post("/work-items/{item_id}/requeue")
    def requeue_item(item_id: UUID) -> ItemView:
        return queues.requeue(item_id)

    @router.post("/work-items/{item_id}/cancel")
    def cancel_item(item_id: UUID) -> ItemView:
        return queues.cancel_item(item_id)

    @router.get("/triggers")
    def list_triggers(automationId: UUID | None = None) -> list[TriggerView]:
        return triggers.triggers(automationId)

    @router.post("/triggers", status_code=201)
    def create_trigger(request: TriggerRequest) -> TriggerView:
        return triggers.create(request)

    @router.post("/triggers/cron-preview")
    def preview_cron(request: CronPreviewRequest) -> list[datetime]:
        return triggers.preview(request.cron, request.time_zone)

    @router.get("/triggers/{trigger_id}")
    def get_trigger(trigger_id: UUID) -> TriggerView:
        return triggers.get(trigger_id)

    @router.put("/triggers/{trigger_id}")
    def update_trigger(trigger_id: UUID, request: UpdateTriggerRequest) -> TriggerView:
        return triggers.update(trigger_id, request.trigger, request.version)

    @router.post("/triggers/{trigger_id}/enable")
    def enable_trigger(trigger_id: UUID) -> TriggerView:
        return triggers.set_enabled(trigger_id, True)

    @router.post("/triggers/{trigger_id}/disable")
    def disable_trigger(trigger_id: UUID) -> TriggerView:
        return triggers.set_enabled(trigger_id, False)

    @router.get("/triggers/{trigger_id}/events")
    def trigger_events(trigger_id: UUID) -> list[TriggerEventView]:
        return triggers.events(trigger_id)
