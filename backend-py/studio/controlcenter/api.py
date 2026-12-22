"""The Control Center's public contracts."""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True)
class AutomationRef:
    """``status``: ACTIVE or ARCHIVED."""

    id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    status: str


@dataclass(frozen=True)
class WorkflowVersion:
    """``status``: PUBLISHED or RETIRED."""

    id: UUID
    automation_id: UUID
    automation_name: str
    workspace_id: UUID
    version_number: int
    status: str
    definition_hash: str
    definition: Any


class AutomationDirectory(Protocol):
    """Read access to automations and their published versions for other modules. Lookups are
    limited to the current tenant and do not check the current user's permissions; callers
    authorize first."""

    def automation(self, automation_id: UUID) -> AutomationRef | None: ...

    def version(self, automation_id: UUID, version_number: int) -> WorkflowVersion | None:
        """A version with a workflow definition, in any status."""

    def version_by_id(self, version_id: UUID) -> WorkflowVersion | None: ...

    def environment_status(self, environment_id: UUID) -> str | None: ...

    def latest_published_version(self, automation_id: UUID) -> int | None: ...

    def automation_names(self, automation_ids: Collection[UUID]) -> dict[UUID, str]: ...

    def environment_names(self, environment_ids: Collection[UUID]) -> dict[UUID, str]: ...
