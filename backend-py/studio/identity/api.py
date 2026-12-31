"""The identity module's public contracts."""

from dataclasses import dataclass
from enum import Enum
from typing import Protocol
from uuid import UUID

from studio.shared.audit import Actor


class Permission(Enum):
    """Permission catalog; must match the ``permission`` table (seeded by migration).

    Workspace-scoped permissions can be granted for the whole tenant or one workspace.
    Tenant-scoped permissions are effective only when granted tenant-wide.
    """

    WORKSPACE_READ = ("workspace:read", True)
    WORKSPACE_MANAGE = ("workspace:manage", True)
    PROJECT_READ = ("project:read", True)
    PROJECT_MANAGE = ("project:manage", True)
    AUTOMATION_READ = ("automation:read", True)
    AUTOMATION_MANAGE = ("automation:manage", True)
    ENVIRONMENT_READ = ("environment:read", False)
    ENVIRONMENT_MANAGE = ("environment:manage", False)
    USER_READ = ("user:read", False)
    USER_MANAGE = ("user:manage", False)
    ROLE_READ = ("role:read", False)
    ROLE_MANAGE = ("role:manage", False)
    AUDIT_READ = ("audit:read", False)
    CONFIG_READ = ("config:read", False)
    CONFIG_MANAGE = ("config:manage", False)
    EXECUTION_READ = ("execution:read", True)
    EXECUTION_RUN = ("execution:run", True)
    EXECUTION_MANAGE = ("execution:manage", True)
    QUEUE_READ = ("queue:read", True)
    QUEUE_MANAGE = ("queue:manage", True)
    TRIGGER_MANAGE = ("trigger:manage", True)
    WORKER_READ = ("worker:read", False)
    WORKER_MANAGE = ("worker:manage", False)
    CREDENTIAL_READ = ("credential:read", False)
    CREDENTIAL_MANAGE = ("credential:manage", False)
    CONNECTION_READ = ("connection:read", False)
    CONNECTION_MANAGE = ("connection:manage", False)
    ASSISTANT_USE = ("assistant:use", True)
    DOCUMENT_READ = ("document:read", True)
    DOCUMENT_MANAGE = ("document:manage", True)
    DOCUMENT_DESIGN = ("document:design", False)
    MIGRATION_READ = ("migration:read", True)
    MIGRATION_MANAGE = ("migration:manage", True)
    MIGRATION_ACCEPT = ("migration:accept", True)
    RELEASE_REQUEST = ("release:request", True)
    RELEASE_APPROVE = ("release:approve", True)
    MONITOR_READ = ("monitor:read", True)
    MONITOR_MANAGE = ("monitor:manage", True)
    INSIGHT_READ = ("insight:read", True)
    INSIGHT_MANAGE = ("insight:manage", True)
    GOVERNANCE_READ = ("governance:read", False)
    GOVERNANCE_MANAGE = ("governance:manage", False)
    PACKAGE_READ = ("package:read", False)
    PACKAGE_MANAGE = ("package:manage", False)
    PACKAGE_PUBLISH = ("package:publish", False)

    def __init__(self, code: str, workspace_scoped: bool) -> None:
        self.code = code
        self.workspace_scoped = workspace_scoped

    @staticmethod
    def from_code(code: str) -> "Permission":
        for permission in Permission:
            if permission.code == code:
                return permission
        raise ValueError(f"Unknown permission: {code}")


@dataclass(frozen=True)
class CurrentUser:
    """The authenticated, provisioned platform user making the current request."""

    id: UUID
    email: str
    display_name: str
    platform_admin: bool

    @property
    def actor(self) -> Actor:
        return Actor(self.id, self.email)


@dataclass(frozen=True)
class WorkspaceScope:
    """The workspaces in which the current user holds a permission: all, or a specific set."""

    all_workspaces: bool
    workspace_ids: frozenset[UUID]

    def includes(self, workspace_id: UUID) -> bool:
        return self.all_workspaces or workspace_id in self.workspace_ids

    @property
    def is_empty(self) -> bool:
        return not self.all_workspaces and not self.workspace_ids


class CurrentUserProvider(Protocol):
    def get(self) -> CurrentUser:
        """The user behind the current request's token; 403 if not provisioned or disabled."""


class AccessControl(Protocol):
    """Authorization decisions for the current user in the current tenant.

    ``require`` records an ACCESS_DENIED audit event and raises a 403 when the permission is missing.
    """

    def require(self, permission: Permission, workspace_id: UUID | None = None) -> None:
        """Requires the permission tenant-wide or, if given, for the workspace."""

    def has(self, permission: Permission, workspace_id: UUID | None = None) -> bool: ...

    def scope(self, permission: Permission) -> WorkspaceScope: ...

    def require_platform_admin(self) -> None: ...


@dataclass(frozen=True)
class RoleGrant:
    """A role a member holds; ``workspace_id`` is None when it applies tenant-wide."""

    role_id: UUID
    workspace_id: UUID | None


class MemberDirectory(Protocol):
    """Authorization facts about any member of the current tenant, for work done on someone's
    behalf without a request from them: scheduled runs and approvals."""

    def tenant_suspended(self) -> bool:
        """Members of a suspended tenant have no access, so they cannot stop anything either."""

    def active_member_email(self, user_id: UUID) -> str | None: ...

    def has(self, user_id: UUID, permission: Permission, workspace_id: UUID | None) -> bool: ...

    def holds_role(self, user_id: UUID, role_id: UUID, workspace_id: UUID | None) -> bool: ...

    def role_holders(self, role_id: UUID, workspace_id: UUID | None) -> list[UUID]: ...

    def holders(self, permission: Permission, workspace_id: UUID | None) -> list[UUID]:
        """Active members with a permission."""

    def role_grants(self, user_id: UUID) -> list[RoleGrant]: ...


class RoleDirectory(Protocol):
    def role_exists(self, role_id: UUID) -> bool:
        """Whether the role is visible to the current tenant (its own or a system role)."""

    def role_names(self) -> dict[str, UUID]:
        """The roles the current tenant can use, by name."""


@dataclass(frozen=True)
class TenantCreated:
    tenant_id: UUID


@dataclass(frozen=True)
class MemberAdded:
    """A user was given access to a tenant."""

    tenant_id: UUID
    tenant_name: str
    user_id: UUID
    added_by: str


@dataclass(frozen=True)
class RoleAssigned:
    """A role was assigned. ``affected_user_ids``: the user, or every member of the group."""

    tenant_id: UUID
    assignment_id: UUID
    role_name: str
    workspace_id: UUID | None
    affected_user_ids: list[UUID]
    assigned_by: str
