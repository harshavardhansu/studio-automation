"""Workspaces and the projects inside them."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from studio.controlcenter.internal.support import changes, status_action, trim
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import conflict, not_found, stale_version
from studio.shared.models import ApiModel, Timestamp
from studio.shared.words import many


class WorkspaceView(ApiModel):
    id: UUID
    name: str
    description: str
    status: str
    project_count: int
    automation_count: int
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class ProjectView(ApiModel):
    id: UUID
    workspace_id: UUID
    name: str
    description: str
    status: str
    automation_count: int
    created_at: Timestamp
    updated_at: Timestamp
    version: int


_WORKSPACE = """
    select w.id, w.name, w.description, w.status, w.created_at, w.updated_at, w.version,
           (select count(*) from project p where p.workspace_id = w.id) as project_count,
           (select count(*) from automation a where a.workspace_id = w.id) as automation_count
      from workspace w where w.tenant_id = :t"""

_PROJECT = """
    select p.id, p.workspace_id, p.name, p.description, p.status, p.created_at, p.updated_at, p.version,
           (select count(*) from automation a where a.project_id = p.id) as automation_count
      from project p where p.tenant_id = :t"""

class NamedRecords:
    """What workspaces, projects and environments have in common."""

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider,
                 audit: AuditPublisher) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit

    def _update(self, resource: str, before: Any, name: str,
                description: str | None, status: str, version: int, duplicate: str) -> None:
        name, description = name.strip(), trim(description)
        try:
            updated = self._db.execute(f"""
                update {resource} set name = :n, description = :d, status = :s, updated_at = now(),
                       version = version + 1
                 where id = :id and version = :v""", n=name, d=description, s=status, id=before.id, v=version)
        except UniqueViolation:
            raise conflict(duplicate) from None
        if not updated:
            raise stale_version(resource.capitalize())
        self._audit.record(self._current_user.get().actor, status_action(resource.upper(), before.status, status),
                           resource, before.id, changes(before, name=name, description=description, status=status))


class WorkspaceService(NamedRecords):
    _DUPLICATE_WORKSPACE = "A workspace with this name already exists."
    _DUPLICATE_PROJECT = "A project with this name already exists in the workspace."

    def workspaces(self) -> list[WorkspaceView]:
        scope = self._access.scope(Permission.WORKSPACE_READ)
        if scope.is_empty:
            return []
        rows = self._db.all(_WORKSPACE + " and (:all or w.id = any(:ids)) order by w.name",
                            t=TenantContext.require(), all=scope.all_workspaces, ids=list(scope.workspace_ids))
        return [WorkspaceView(**r) for r in rows]

    def get(self, workspace_id: UUID) -> WorkspaceView:
        with self._db.tx(readonly=True):
            workspace = self._find(workspace_id)
            self._access.require(Permission.WORKSPACE_READ, workspace_id)
            return workspace

    def create(self, name: str, description: str | None) -> WorkspaceView:
        with self._db.tx():
            self._access.require(Permission.WORKSPACE_MANAGE)
            actor = self._current_user.get()
            name = name.strip()
            try:
                workspace_id = self._db.scalar("""
                    insert into workspace (tenant_id, name, description, created_by) values (:t, :n, :d, :by)
                    returning id""", t=TenantContext.require(), n=name, d=trim(description), by=actor.id)
            except UniqueViolation:
                raise conflict(self._DUPLICATE_WORKSPACE) from None
            self._audit.record(actor.actor, "WORKSPACE_CREATED", "workspace", workspace_id, {"name": name})
            return self._find(workspace_id)

    def update(self, workspace_id: UUID, name: str, description: str | None, status: str,
               version: int) -> WorkspaceView:
        with self._db.tx():
            before = self._find(workspace_id)
            self._access.require(Permission.WORKSPACE_MANAGE, workspace_id)
            if status == "ARCHIVED":
                self._require_inactive("project", "workspace", workspace_id)
            self._update("workspace", before, name, description, status, version, self._DUPLICATE_WORKSPACE)
            return self._find(workspace_id)

    def projects(self, workspace_id: UUID) -> list[ProjectView]:
        with self._db.tx(readonly=True):
            self._find(workspace_id)
            self._access.require(Permission.PROJECT_READ, workspace_id)
            rows = self._db.all(_PROJECT + " and p.workspace_id = :w order by p.name",
                                t=TenantContext.require(), w=workspace_id)
            return [ProjectView(**r) for r in rows]

    def create_project(self, workspace_id: UUID, name: str, description: str | None) -> ProjectView:
        with self._db.tx():
            workspace = self._find(workspace_id)
            self._access.require(Permission.PROJECT_MANAGE, workspace_id)
            if workspace.status != "ACTIVE":
                raise conflict("Projects cannot be added to an archived workspace.")
            actor = self._current_user.get()
            name = name.strip()
            try:
                project_id = self._db.scalar("""
                    insert into project (tenant_id, workspace_id, name, description, created_by)
                    values (:t, :w, :n, :d, :by) returning id""",
                                             t=TenantContext.require(), w=workspace_id, n=name, d=trim(description),
                                             by=actor.id)
            except UniqueViolation:
                raise conflict(self._DUPLICATE_PROJECT) from None
            self._audit.record(actor.actor, "PROJECT_CREATED", "project", project_id,
                               {"name": name, "workspaceId": str(workspace_id)})
            return self.find_project(project_id)

    def update_project(self, project_id: UUID, name: str, description: str | None, status: str,
                       version: int) -> ProjectView:
        with self._db.tx():
            before = self.find_project(project_id)
            self._access.require(Permission.PROJECT_MANAGE, before.workspace_id)
            if status == "ARCHIVED":
                self._require_inactive("automation", "project", project_id)
            elif before.status == "ARCHIVED" and self._find(before.workspace_id).status == "ARCHIVED":
                raise conflict("The workspace is archived. Restore that first.")
            self._update("project", before, name, description, status, version, self._DUPLICATE_PROJECT)
            return self.find_project(project_id)

    def get_project(self, project_id: UUID) -> ProjectView:
        with self._db.tx(readonly=True):
            project = self.find_project(project_id)
            self._access.require(Permission.PROJECT_READ, project.workspace_id)
            return project

    def find_project(self, project_id: UUID) -> ProjectView:
        """Does not check permissions; callers authorize."""
        row = self._db.optional(_PROJECT + " and p.id = :id", t=TenantContext.require(), id=project_id)
        if row is None:
            raise not_found("Project")
        return ProjectView(**row)

    def _require_inactive(self, table: str, place: str, place_id: UUID) -> None:
        """What is active goes on running, for example by its schedule. That must not happen in an archived place."""
        active = self._db.scalar(f"""
            select count(*) from {table} where tenant_id = :t and {place}_id = :id and status = 'ACTIVE'""",
                                 t=TenantContext.require(), id=place_id)
        if active:
            raise conflict(f"The {place} still has {many(active, f'active {table}')}. "
                           f"Archive {'that' if active == 1 else 'them'} first.")

    def _find(self, workspace_id: UUID) -> WorkspaceView:
        row = self._db.optional(_WORKSPACE + " and w.id = :id", t=TenantContext.require(), id=workspace_id)
        if row is None:
            raise not_found("Workspace")
        return WorkspaceView(**row)
