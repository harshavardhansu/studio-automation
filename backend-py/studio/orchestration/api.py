"""The execution lifecycle and the events other modules react to."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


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
    """A Human approval waits for a decision. Published inside the transaction that registered it."""

    tenant_id: UUID
    approval_id: UUID
    execution_id: UUID
    automation_name: str
    title: str
    approver_user_ids: list[UUID]
