"""Connections for other modules (ADR-0011). All methods work in the current tenant."""

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from studio.shared.models import ApiModel
from studio.workforce import WorkerPrincipal, WorkerState


@dataclass(frozen=True)
class ConnectionFailed:
    """A connection that worked stopped working."""

    tenant_id: UUID
    connection_id: UUID
    name: str
    message: str
    notify_user_id: UUID | None


class CheckAssignment(ApiModel):
    """A connection test for the worker that sent a heartbeat."""

    id: UUID
    payload: dict[str, Any]


class ConnectionDirectory(Protocol):
    def resolve(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        """What a worker task needs to use the enabled connection with this name, preferring one for
        the environment: ``{id, name, connector, version, config, pool, operationsPerMinute,
        credential}``. Contains no secret."""

    def enabled(self, connection_id: UUID) -> bool: ...

    def assign_checks(self, worker: WorkerPrincipal, state: WorkerState) -> list[CheckAssignment]:
        """Hands waiting and due connection tests to a worker that can run them."""
