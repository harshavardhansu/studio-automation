"""Documents for the orchestration engine. All methods work in the current tenant."""

from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID


@dataclass(frozen=True)
class MachineReading:
    """What a worker, and perhaps a language model, found in a document.

    ``kind``: ``{key, version, definition}`` as it was when the execution first looked it up. ``read``:
    the worker's findings. ``ai``: the findings of the model, None if it was not asked. ``notes``:
    problems on the way. ``review``: ``whenNeeded``, ``always`` or ``never``.
    """

    document_id: UUID
    execution_id: UUID
    worker_task_id: UUID | None
    kind: dict[str, Any]
    read: dict[str, Any]
    ai: dict[str, Any] | None
    notes: list[str]
    reference: dict[str, Any]
    review: str


@dataclass(frozen=True)
class Decision:
    """What a person decided. ``fields`` and ``tables`` hold all values as the person left them."""

    outcome: Literal["ACCEPTED", "REJECTED"]
    fields: dict[str, Any]
    tables: dict[str, list[dict[str, Any]]]
    comment: str
    decided_by: str


class DocumentDirectory(Protocol):
    def register(self, reference: Any, workspace_id: UUID, execution_id: UUID) -> dict[str, Any]:
        """``{id, name, mediaType, sha256}`` of an uploaded document (by its id) or of a file that a
        connector returned (``{name, contentBase64}``), which is stored. ValueError explains what is wrong."""

    def kinds(self, key: str | None) -> list[dict[str, Any]]:
        """``{key, name, version, definition}`` of one kind of document, or of all."""

    def content(self, document_id: UUID) -> bytes: ...

    def record(self, reading: MachineReading) -> dict[str, Any] | None:
        """Stores and checks a reading. Returns the result, or None when a person has to look at it:
        ``{status: ACCEPTED|UNRELIABLE, reviewed, reading, fields, tables, problems, confidence}``."""

    def decide(self, document_id: UUID, execution_id: UUID, decision: Decision) -> dict[str, Any]:
        """Stores a person's decision with every correction, and returns the result like ``record``.
        Accepting values that still have problems needs a comment."""

    def detail(self, document_id: UUID) -> Any:
        """The document with its readings, for a reviewer. Does not check permissions."""
