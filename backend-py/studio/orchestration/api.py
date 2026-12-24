"""The execution lifecycle and the events other modules react to."""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from studio.shared.models import ApiModel
from studio.workforce import WorkerPrincipal, WorkerState


class ExecutionStatus(StrEnum):
    """Every change of status must be allowed by ``can_move_to`` and is stored as a transition.

    UNKNOWN means a worker was lost while it was working, so the target system may have changed.
    COMPENSATING is part of the model but nothing enters it yet.
    """

    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    QUEUED = "QUEUED"
    DISPATCHED = "DISPATCHED"
    RUNNING = "RUNNING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    RETRYING = "RETRYING"
    COMPENSATING = "COMPENSATING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    UNKNOWN = "UNKNOWN"
    NEEDS_REVIEW = "NEEDS_REVIEW"

    @property
    def terminal(self) -> bool:
        return self in _TERMINAL

    @property
    def active(self) -> bool:
        """Can be paused, cancelled, time out or need review."""
        return not self.terminal and self not in (ExecutionStatus.CREATED, ExecutionStatus.VALIDATING)

    def can_move_to(self, following: "ExecutionStatus") -> bool:
        return following in _NEXT.get(self, "").split()


_TERMINAL = frozenset({ExecutionStatus.SUCCEEDED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED,
                       ExecutionStatus.TIMED_OUT, ExecutionStatus.UNKNOWN, ExecutionStatus.NEEDS_REVIEW})
_NEXT = {
    "CREATED": "VALIDATING CANCELLED",
    "VALIDATING": "QUEUED FAILED CANCELLED",
    "QUEUED": "DISPATCHED CANCELLED TIMED_OUT NEEDS_REVIEW",
    "DISPATCHED": "RUNNING RETRYING CANCELLED TIMED_OUT NEEDS_REVIEW UNKNOWN",
    "RUNNING": "WAITING_FOR_APPROVAL RETRYING COMPENSATING SUCCEEDED FAILED CANCELLED TIMED_OUT NEEDS_REVIEW UNKNOWN",
    # A parallel branch may lose its worker while another waits for a person or a retry.
    "WAITING_FOR_APPROVAL": "RUNNING RETRYING SUCCEEDED FAILED CANCELLED TIMED_OUT NEEDS_REVIEW UNKNOWN",
    "RETRYING": "RUNNING WAITING_FOR_APPROVAL SUCCEEDED FAILED CANCELLED TIMED_OUT NEEDS_REVIEW UNKNOWN",
    "COMPENSATING": "FAILED CANCELLED NEEDS_REVIEW UNKNOWN",
    "UNKNOWN": "NEEDS_REVIEW",
}


@dataclass(frozen=True)
class ExecutionStory:
    """What happened in an execution, for explaining it. Variables are given by name only: their values
    can be personal data."""

    workspace_id: UUID
    ended: bool
    automation_name: str
    version_number: int
    status: str
    error: dict[str, Any] | None
    steps: list[dict[str, Any]]
    log: list[dict[str, Any]]


class ExecutionReader(Protocol):
    def story(self, execution_id: UUID) -> ExecutionStory:
        """404 when the current member may not see the execution."""


@dataclass(frozen=True)
class ExecutionResult:
    """``outputs`` and ``error`` are set once it has ended; ``seconds`` it took to run."""

    execution_id: UUID
    status: ExecutionStatus
    outputs: dict[str, Any] | None
    error: dict[str, Any] | None
    seconds: float | None


class ExecutionRunner(Protocol):
    def launch(self, automation_id: UUID, version_number: int, environment_id: UUID, inputs: dict[str, Any]) -> UUID:
        """Starts an execution as the current member, who needs the permission to run the automation."""

    def launch_for(self, member_id: UUID, by: str, automation_id: UUID, version_number: int,
                   environment_id: UUID | None, inputs: dict[str, Any], key: str) -> UUID:
        """Starts an execution with the authority of a member who is not here, for example the owner of an alert
        rule. ``by`` names what started it. The same ``key`` starts it once."""

    def outcome(self, execution_id: UUID) -> ExecutionResult:
        """For callers that have authorized the member themselves."""


class ExecutionArchive(Protocol):
    def files(self, execution_id: UUID) -> Iterator[tuple[str, bytes]]:
        """Everything recorded about an execution: names and contents of files. 404 when the current member may
        not see it."""


class QuestionAssignment(ApiModel):
    """A question to a language model for the worker that sent a heartbeat."""

    id: UUID
    payload: dict[str, Any]


class QuestionSource(Protocol):
    def assign(self, worker: WorkerPrincipal, state: WorkerState) -> list[QuestionAssignment]:
        """Hands waiting questions to a worker that can ask a model."""


@dataclass(frozen=True)
class ExecutionFinished:
    """An execution ended. Published inside the transaction that recorded it. ``notify_user_id`` is
    the member it ran as: who started it or owns its trigger."""

    tenant_id: UUID
    execution_id: UUID
    automation_id: UUID
    automation_name: str
    version_number: int
    status: ExecutionStatus
    error_message: str | None
    notify_user_id: UUID | None


@dataclass(frozen=True)
class ApprovalRequested:
    """Somebody has to decide: an approval, or the review of a document. Published inside the transaction
    that registered it."""

    tenant_id: UUID
    approval_id: UUID
    execution_id: UUID
    automation_name: str
    title: str
    approver_user_ids: list[UUID]
    is_review: bool = False
