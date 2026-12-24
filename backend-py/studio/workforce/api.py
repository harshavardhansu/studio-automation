"""The workforce module's public contracts."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Protocol
from uuid import UUID

from pydantic import Field

from studio.shared.models import ApiModel


@dataclass(frozen=True)
class WorkerPrincipal:
    """The worker that sent the current request, authenticated by its credentials (ADR-0007)."""

    id: UUID
    tenant_id: UUID
    name: str
    pool: str

    @property
    def label(self) -> str:
        """Label used for audit records and history."""
        return f"worker:{self.name}"


class MachineReport(ApiModel):
    """How the worker's machine is doing."""

    cpu_percent: Annotated[float, Field(ge=0, le=100)] | None = None
    memory_percent: Annotated[float, Field(ge=0, le=100)] | None = None
    disk_free_mb: Annotated[int, Field(ge=0)] | None = None


class AgentReport(ApiModel):
    """What a worker reports about itself at registration and with every heartbeat."""

    capabilities: list[str | None] | None = None
    agent_version: str | None = None
    os: str | None = None
    host_name: str | None = None
    session_type: str | None = None
    slots: int | None = None
    machine: MachineReport | None = None


class WorkerState(ApiModel):
    """A worker as the engine sees it. ``available``: active, online, not in maintenance or quarantine."""

    id: UUID
    name: str
    pool: str
    capabilities: list[str]
    interactive_session: bool
    slots: int
    available: bool


class WorkerRegistry(Protocol):
    """Worker state for the orchestration engine. All methods run in the worker's tenant context."""

    def current(self) -> WorkerPrincipal:
        """The worker that sent the current request; 401 outside an authenticated worker request."""

    def heartbeat(self, worker: WorkerPrincipal, report: AgentReport | None, busy: int) -> WorkerState:
        """Records a heartbeat, the worker's report and how many slots are ``busy``; returns its state afterwards."""

    def state(self, worker_id: UUID) -> WorkerState | None: ...

    def lock(self, worker_id: UUID) -> None:
        """Serializes decisions about the worker's free slots until the transaction ends."""

    def task_finished(self, worker_id: UUID, task_id: UUID, infrastructure_failure: bool, message: str) -> None:
        """Records the outcome of a task. Consecutive infrastructure failures quarantine the worker
        automatically; any other outcome resets the count."""

    def event(self, worker_id: UUID, event: str, message: str, details: Mapping[str, Any], actor_label: str) -> None:
        """Appends to the worker's history."""
