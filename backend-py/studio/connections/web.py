"""REST endpoints for connectors and connections. ``worker_routes`` is for the worker program."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response

from studio.connections.internal.connections import (
    CheckResult,
    CheckView,
    ConnectionInput,
    ConnectionService,
    ConnectionUpdate,
    ConnectionView,
    UsageRow,
)
from studio.connectors import MANIFESTS
from studio.workforce import WorkerRegistry


def tenant_routes(router: APIRouter, connections: ConnectionService) -> None:
    @router.get("/connectors")
    def list_connectors() -> list[dict[str, Any]]:
        """The manifests. They describe the product, not the tenant, so every member may read them."""
        return MANIFESTS

    @router.get("/connections")
    def list_connections() -> list[ConnectionView]:
        return connections.connections()

    @router.post("/connections", status_code=201)
    def create_connection(request: ConnectionInput) -> ConnectionView:
        return connections.create(request)

    @router.get("/connections/{connection_id}")
    def get_connection(connection_id: UUID) -> ConnectionView:
        return connections.get(connection_id)

    @router.patch("/connections/{connection_id}")
    def update_connection(connection_id: UUID, request: ConnectionUpdate) -> ConnectionView:
        return connections.update(connection_id, request.connection, request.version)

    @router.delete("/connections/{connection_id}", status_code=204)
    def delete_connection(connection_id: UUID) -> None:
        connections.delete(connection_id)

    @router.post("/connections/{connection_id}/test")
    def test_connection(connection_id: UUID) -> ConnectionView:
        return connections.request_check(connection_id)

    @router.get("/model-usage")
    def model_usage(months: int = 1) -> list[UsageRow]:
        """What language models were used for. ``months``: 1 is the current one."""
        return connections.usage(months)

    @router.get("/connections/{connection_id}/checks")
    def list_checks(connection_id: UUID) -> list[CheckView]:
        return connections.checks(connection_id)


def worker_routes(router: APIRouter, connections: ConnectionService, workers: WorkerRegistry) -> None:
    @router.post("/connection-checks/{check_id}/credential")
    def check_credential(check_id: UUID, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return connections.check_credential(workers.current(), check_id).for_worker()

    @router.post("/connection-checks/{check_id}/result", status_code=204)
    def check_result(check_id: UUID, request: CheckResult) -> None:
        connections.finish_check(workers.current(), check_id, request)
