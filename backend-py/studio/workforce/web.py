"""Worker management for tenant members, and registration for the worker program."""

from uuid import UUID

from fastapi import APIRouter

from studio.shared.models import ApiModel
from studio.workforce.api import AgentReport
from studio.workforce.internal.workers import (
    CreatedWorker,
    Registration,
    WorkerEventView,
    WorkerInput,
    WorkerService,
    WorkerView,
)


class UpdateWorkerRequest(ApiModel):
    worker: WorkerInput
    version: int


class MaintenanceRequest(ApiModel):
    enabled: bool


class QuarantineRequest(ApiModel):
    reason: str | None = None


class RegisterRequest(ApiModel):
    registration_key: str | None = None
    agent: AgentReport | None = None


def registration_routes(router: APIRouter, workers: WorkerService) -> None:
    @router.post("/register")
    def register_worker(request: RegisterRequest) -> Registration:
        return workers.register(request.registration_key, request.agent)


def tenant_routes(router: APIRouter, workers: WorkerService) -> None:
    @router.get("/workers")
    def list_workers() -> list[WorkerView]:
        return workers.workers()

    @router.post("/workers", status_code=201)
    def create_worker(request: WorkerInput) -> CreatedWorker:
        return workers.create(request)

    @router.get("/workers/{worker_id}")
    def get_worker(worker_id: UUID) -> WorkerView:
        return workers.get(worker_id)

    @router.patch("/workers/{worker_id}")
    def update_worker(worker_id: UUID, request: UpdateWorkerRequest) -> WorkerView:
        return workers.update(worker_id, request.worker, request.version)

    @router.get("/workers/{worker_id}/events")
    def worker_events(worker_id: UUID, limit: int = 100) -> list[WorkerEventView]:
        return workers.events(worker_id, limit)

    @router.post("/workers/{worker_id}/registration-key")
    def issue_registration_key(worker_id: UUID) -> CreatedWorker:
        return workers.issue_registration_key(worker_id)

    @router.post("/workers/{worker_id}/maintenance")
    def set_worker_maintenance(worker_id: UUID, request: MaintenanceRequest) -> WorkerView:
        return workers.set_maintenance(worker_id, request.enabled)

    @router.post("/workers/{worker_id}/quarantine")
    def quarantine_worker(worker_id: UUID, request: QuarantineRequest | None = None) -> WorkerView:
        return workers.quarantine(worker_id, request.reason if request else None)

    @router.post("/workers/{worker_id}/release")
    def release_worker(worker_id: UUID) -> WorkerView:
        return workers.release(worker_id)

    @router.post("/workers/{worker_id}/revoke")
    def revoke_worker(worker_id: UUID) -> WorkerView:
        return workers.revoke(worker_id)
