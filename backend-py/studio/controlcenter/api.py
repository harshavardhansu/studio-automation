"""The Control Center's public contracts."""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True)
class AutomationRef:
    """``status``: ACTIVE or ARCHIVED. A migrated automation may run in production only in the version
    somebody has accepted."""

    id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    status: str
    acceptance_required: bool = False
    accepted_version: int | None = None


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

    def environment_type(self, environment_id: UUID) -> str | None:
        """DEVELOPMENT, TEST, STAGING or PRODUCTION."""

    def latest_published_version(self, automation_id: UUID) -> int | None: ...

    def automation_names(self, automation_ids: Collection[UUID]) -> dict[UUID, str]: ...

    def environment_names(self, environment_ids: Collection[UUID]) -> dict[UUID, str]: ...


@dataclass(frozen=True)
class DraftRef:
    """The working draft of an automation. ``errors``: what prevents publishing it; ``open_points``: how many
    parts are still to be built."""

    definition_hash: str
    version: int
    errors: list[str]
    open_points: int


class AutomationAuthor(Protocol):
    """Creates automations and their drafts for other modules, with the current user's permissions."""

    def create(self, project_id: UUID, name: str, description: str) -> AutomationRef:
        """A migrated automation: it needs an accepted version before it may run in production."""

    def draft(self, automation_id: UUID) -> DraftRef | None: ...

    def save_draft(self, automation_id: UUID, definition: dict[str, Any], version: int | None) -> DraftRef:
        """``version``: the draft to replace; None when there is none yet."""

    def accept(self, automation_id: UUID, version_number: int | None) -> None:
        """Records which version may run in production; None withdraws the acceptance. The caller authorizes."""
