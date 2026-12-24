"""The Control Center's public contracts."""

from collections.abc import Collection
from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class EnvironmentRef:
    """An environment with its rules (ADR-0017). ``type``: DEVELOPMENT, TEST, STAGING or PRODUCTION."""

    id: UUID
    name: str
    type: str
    status: str
    release_required: bool
    approvals_required: int
    runner_role_ids: list[UUID]
    stopped: bool
    stopped_reason: str


class AutomationDirectory(Protocol):
    """Read access to automations and their published versions for other modules. Lookups are
    limited to the current tenant and do not check the current user's permissions; callers
    authorize first."""

    def automation(self, automation_id: UUID) -> AutomationRef | None: ...

    def version(self, automation_id: UUID, version_number: int) -> WorkflowVersion | None:
        """A version with a workflow definition, in any status."""

    def version_by_id(self, version_id: UUID) -> WorkflowVersion | None: ...

    def environment(self, environment_id: UUID) -> EnvironmentRef | None: ...

    def environment_required(self) -> bool:
        """Whether every execution needs an environment."""

    def released_version(self, automation_id: UUID, environment_id: UUID) -> int | None:
        """The version that may run in an environment that needs releases."""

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

    def create(self, project_id: UUID, name: str, description: str, origin: str) -> AutomationRef:
        """``origin`` becomes a tag. ``migrated``: it needs an accepted version before it may run in production."""

    def draft(self, automation_id: UUID) -> DraftRef | None: ...

    def save_draft(self, automation_id: UUID, definition: dict[str, Any], version: int | None) -> DraftRef:
        """``version``: the draft to replace; None when there is none yet."""

    def publish(self, automation_id: UUID, draft_version: int, notes: str) -> int:
        """Publishes the draft; returns the number of the version. If nothing changed, that of the newest one."""

    def accept(self, automation_id: UUID, version_number: int | None) -> None:
        """Records which version may run in production; None withdraws the acceptance. The caller authorizes."""


@dataclass(frozen=True)
class LiveVersionChanged:
    """Another version of an automation is now released for an environment; None: no version. ``follow``: the
    triggers and queues that change to it, None for all of them. Listeners note in ``moved`` what they changed."""

    automation_id: UUID
    environment_id: UUID
    version_number: int | None
    follow: set[UUID] | None
    moved: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class EnvironmentOpened:
    """The rules of an environment changed, so work that waited because of them may go on."""

    environment_id: UUID


@dataclass(frozen=True)
class VersionsInUse:
    """Asks which versions run regularly in an environment. Listeners fill in ``versions``, the newest of each
    automation."""

    environment_id: UUID
    versions: dict[UUID, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ReleaseRequested:
    tenant_id: UUID
    release_id: UUID
    title: str
    requested_by: str
    approver_user_ids: list[UUID]


@dataclass(frozen=True)
class ReleaseDecided:
    tenant_id: UUID
    release_id: UUID
    title: str
    approved: bool
    decided_by: str
    comment: str
    requester_user_id: UUID
