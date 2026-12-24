"""Connections for other modules (ADR-0011). All methods work in the current tenant."""

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from pydantic import Field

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


class ModelUsage(ApiModel):
    """One answer of a language model. ``requested``: the model that was asked for; ``model``: the one
    that says it answered."""

    model: str = Field(max_length=200)
    requested: str = Field(max_length=1000)
    input_tokens: int = Field(ge=0, le=10**12)
    output_tokens: int = Field(ge=0, le=10**12)


@dataclass(frozen=True)
class UsageSource:
    """Where models were used. ``id``: the worker task or assistant request; the same report arriving
    twice counts once. ``config``: the connection's settings at that time, which hold the prices."""

    id: UUID
    purpose: str
    connection_id: UUID
    connection_name: str
    config: dict[str, Any]
    execution_id: UUID | None = None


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

    def by_id(self, connection_id: UUID) -> dict[str, Any] | None:
        """Like ``resolve``, for an enabled connection that is already known."""

    def available(self) -> list[dict[str, Any]]:
        """``{id, name, connector}`` of every enabled connection."""

    def report(self, connection_id: UUID, error_code: str | None) -> None:
        """The outcome of a task. If the system cannot be reached several times in a row, the connection rests:
        tasks wait instead of failing one after the other (ADR-0020)."""

    def rests(self) -> dict[UUID, bool]:
        """Connections that get no tasks now (True), or one at a time until one gets through (False)."""

    def assign_checks(self, worker: WorkerPrincipal, state: WorkerState) -> list[CheckAssignment]:
        """Hands waiting and due connection tests to a worker that can run them."""

    def record_usage(self, source: UsageSource, usage: list[ModelUsage], first: int = 1) -> None:
        """``first``: the position of the first answer, when a source reports several times."""

    def budget_problem(self, connection_id: UUID) -> str | None:
        """Why the connection may not be used any more this month, or None."""
