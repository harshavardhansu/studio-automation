"""Automation inventory and version registry, and the tenant dashboard."""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from studio.controlcenter.internal.support import changes, status_action, trim
from studio.controlcenter.internal.workspaces import WorkspaceService
from studio.identity import AccessControl, CurrentUserProvider, Permission, WorkspaceScope
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, Page, Timestamp, safe_paging


class AutomationView(ApiModel):
    id: UUID
    workspace_id: UUID
    workspace_name: str
    project_id: UUID
    project_name: str
    name: str
    description: str
    business_process: str
    criticality: str
    owner_user_id: UUID | None
    owner_email: str | None
    tags: list[str]
    status: str
    latest_version: int | None
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class VersionView(ApiModel):
    id: UUID
    automation_id: UUID
    version_number: int
    status: str
    change_notes: str
    schema_version: str | None
    definition_hash: str | None
    created_by: UUID
    created_by_email: str
    created_at: Timestamp
    updated_at: Timestamp


@dataclass(frozen=True)
class AutomationInput:
    name: str
    criticality: str
    description: str | None = None
    business_process: str | None = None
    owner_user_id: UUID | None = None
    tags: list[str | None] = field(default_factory=list)

    def columns(self) -> dict[str, Any]:
        return {"name": self.name.strip(), "description": trim(self.description),
                "business_process": trim(self.business_process), "criticality": self.criticality,
                "owner_user_id": self.owner_user_id, "tags": _normalize_tags(self.tags)}


def _normalize_tags(tags: list[str | None]) -> list[str]:
    normalized = list(dict.fromkeys(t for t in (trim(tag).lower() for tag in tags) if t))
    if any(len(t) > 50 for t in normalized):
        raise bad_request("Tags may be at most 50 characters long.")
    if len(normalized) > 20:
        raise bad_request("An automation may have at most 20 tags.")
    return normalized


_AUTOMATION = """
    select a.id, a.workspace_id, w.name as workspace_name, a.project_id, p.name as project_name, a.name,
           a.description, a.business_process, a.criticality, a.owner_user_id, u.email as owner_email, a.tags,
           a.status, a.created_at, a.updated_at, a.version,
           (select max(v.version_number) from automation_version v where v.automation_id = a.id) as latest_version
      from automation a
      join workspace w on w.id = a.workspace_id
      join project p on p.id = a.project_id
      left join app_user u on u.id = a.owner_user_id
     where a.tenant_id = :t"""

_VERSION = """
    select v.id, v.automation_id, v.version_number, v.status, v.change_notes, v.schema_version, v.definition_hash,
           v.created_by, u.email as created_by_email, v.created_at, v.updated_at
      from automation_version v join app_user u on u.id = v.created_by
     where v.tenant_id = :t"""

_DUPLICATE = "An automation with this name already exists in the project."


class AutomationService:
    """Versions are created by publishing a workflow draft. Versions registered in Phase 1 have no
    definition and stay DRAFT or RETIRED."""

    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 workspaces: WorkspaceService) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._workspaces = workspaces

    def search(self, workspace_id: UUID | None, project_id: UUID | None, query: str | None, status: str | None,
               page: int, size: int) -> Page[AutomationView]:
        scope = self._access.scope(Permission.AUTOMATION_READ)
        page, size = safe_paging(page, size)
        if scope.is_empty or (workspace_id is not None and not scope.includes(workspace_id)):
            return Page(items=[], page=page, size=size, total_items=0)
        where = ""
        params: dict[str, Any] = {"t": TenantContext.require()}
        if not scope.all_workspaces:
            where += " and a.workspace_id = any(:scope)"
            params["scope"] = list(scope.workspace_ids)
        for column, value in {"workspace_id": workspace_id, "project_id": project_id, "status": status}.items():
            if value is not None:
                where += f" and a.{column} = :{column}"
                params[column] = value
        if trim(query):
            where += """ and (lower(a.name) like :q or lower(a.description) like :q or lower(a.business_process) like :q
                              or exists (select 1 from unnest(a.tags) tag where lower(tag) like :q))"""
            params["q"] = f"%{trim(query).lower()}%"
        with self._db.tx(readonly=True):
            total = self._db.scalar("select count(*) from automation a where a.tenant_id = :t" + where, **params)
            rows = self._db.all(_AUTOMATION + where + " order by a.updated_at desc limit :limit offset :offset",
                                limit=size, offset=page * size, **params)
        return Page(items=[AutomationView(**r) for r in rows], page=page, size=size, total_items=total)

    def get(self, automation_id: UUID) -> AutomationView:
        with self._db.tx(readonly=True):
            automation = self.find(automation_id)
            self._access.require(Permission.AUTOMATION_READ, automation.workspace_id)
            return automation

    def create(self, project_id: UUID, request: AutomationInput) -> AutomationView:
        with self._db.tx():
            project = self._workspaces.find_project(project_id)
            self._access.require(Permission.AUTOMATION_MANAGE, project.workspace_id)
            if project.status != "ACTIVE":
                raise conflict("Automations cannot be added to an archived project.")
            actor = self._current_user.get()
            columns = request.columns()
            try:
                automation_id = self._db.scalar("""
                    insert into automation (tenant_id, workspace_id, project_id, name, description, business_process,
                                            criticality, owner_user_id, tags, created_by)
                    values (:t, :w, :p, :name, :description, :business_process, :criticality, :owner_user_id, :tags,
                            :by)
                    returning id""", t=TenantContext.require(), w=project.workspace_id, p=project_id, by=actor.id,
                                                **columns)
            except UniqueViolation:
                raise conflict(_DUPLICATE) from None
            self._audit.record(actor.actor, "AUTOMATION_CREATED", "automation", automation_id,
                               {"name": columns["name"], "projectId": str(project_id),
                                "criticality": request.criticality})
            return self.find(automation_id)

    def update(self, automation_id: UUID, request: AutomationInput, status: str, version: int) -> AutomationView:
        with self._db.tx():
            before = self.find(automation_id)
            self._access.require(Permission.AUTOMATION_MANAGE, before.workspace_id)
            if before.status == "ARCHIVED" and status == "ACTIVE" and \
                    self._workspaces.find_project(before.project_id).status == "ARCHIVED":
                raise conflict("The project is archived. Restore that first.")
            columns = request.columns()
            try:
                updated = self._db.execute("""
                    update automation
                       set name = :name, description = :description, business_process = :business_process,
                           criticality = :criticality, owner_user_id = :owner_user_id, tags = :tags, status = :status,
                           updated_at = now(), version = version + 1
                     where id = :id and version = :v""", id=automation_id, v=version, status=status, **columns)
            except UniqueViolation:
                raise conflict(_DUPLICATE) from None
            if not updated:
                raise stale_version("Automation")
            self._audit.record(self._current_user.get().actor, status_action("AUTOMATION", before.status, status),
                               "automation", automation_id, changes(before, status=status, **columns))
            return self.find(automation_id)

    def versions(self, automation_id: UUID) -> list[VersionView]:
        with self._db.tx(readonly=True):
            self.get(automation_id)
            rows = self._db.all(_VERSION + " and v.automation_id = :a order by v.version_number desc",
                                t=TenantContext.require(), a=automation_id)
            return [VersionView(**r) for r in rows]

    def retire_version(self, automation_id: UUID, version_id: UUID) -> VersionView:
        with self._db.tx():
            automation = self.find(automation_id)
            self._access.require(Permission.AUTOMATION_MANAGE, automation.workspace_id)
            version = self.find_version(version_id)
            if version.automation_id != automation_id:
                raise not_found("Automation version")
            if version.status == "RETIRED":
                raise conflict("This version is already retired.")
            if self._db.scalar("""
                    select exists (select 1 from release where tenant_id = :t and automation_id = :a
                                      and version_number = :n and status in ('REQUESTED', 'ACTIVE'))""",
                               t=TenantContext.require(), a=automation_id, n=version.version_number):
                raise conflict("This version is released, or its release was asked for. Withdraw that first.")
            self._db.execute("update automation_version set status = 'RETIRED', updated_at = now() where id = :id",
                             id=version_id)
            self._audit.record(self._current_user.get().actor, "AUTOMATION_VERSION_RETIRED", "automation",
                               automation_id, {"versionId": str(version_id), "versionNumber": version.version_number})
            return self.find_version(version_id)

    def find(self, automation_id: UUID) -> AutomationView:
        """Does not check permissions; callers authorize."""
        row = self._db.optional(_AUTOMATION + " and a.id = :id", t=TenantContext.require(), id=automation_id)
        if row is None:
            raise not_found("Automation")
        return AutomationView(**row)

    def find_version(self, version_id: UUID) -> VersionView:
        """Does not check permissions; callers authorize."""
        row = self._db.optional(_VERSION + " and v.id = :id", t=TenantContext.require(), id=version_id)
        if row is None:
            raise not_found("Automation version")
        return VersionView(**row)


class AutomationSummary(ApiModel):
    total: int
    active: int
    archived: int
    by_criticality: dict[str, int]
    published_versions: int


class Executions(ApiModel):
    """Execution figures come from the orchestration module: GET /executions/summary."""

    available: bool = True
    note: str = "Execution figures are served by /executions/summary."


class Dashboard(ApiModel):
    workspaces: int | None
    projects: int | None
    automations: AutomationSummary | None
    environments: int | None
    members: int | None
    executions: Executions


class DashboardService:
    """Every figure is counted from persisted records the user is allowed to see; sections the user
    may not see are null rather than shown as zero."""

    def __init__(self, db: Database, access: AccessControl) -> None:
        self._db = db
        self._access = access

    def get(self) -> Dashboard:
        with self._db.tx(readonly=True):
            return Dashboard(
                workspaces=self._active("workspace", "id", self._access.scope(Permission.WORKSPACE_READ)),
                projects=self._active("project", "workspace_id", self._access.scope(Permission.PROJECT_READ)),
                automations=self._automations(self._access.scope(Permission.AUTOMATION_READ)),
                environments=self._active("environment", "id", self._tenant_wide(Permission.ENVIRONMENT_READ)),
                members=self._active("tenant_membership", "tenant_id", self._tenant_wide(Permission.USER_READ)),
                executions=Executions())

    def _tenant_wide(self, permission: Permission) -> WorkspaceScope:
        return WorkspaceScope(self._access.has(permission), frozenset())

    def _active(self, table: str, workspace_column: str, scope: WorkspaceScope) -> int | None:
        if scope.is_empty:
            return None
        count: int = self._db.scalar(f"""
            select count(*) from {table}
             where tenant_id = :t and status = 'ACTIVE' and (:all or {workspace_column} = any(:ids))""",
                                     t=TenantContext.require(), all=scope.all_workspaces,
                                     ids=list(scope.workspace_ids))
        return count

    def _automations(self, scope: WorkspaceScope) -> AutomationSummary | None:
        if scope.is_empty:
            return None
        params = {"t": TenantContext.require(), "all": scope.all_workspaces, "ids": list(scope.workspace_ids)}
        visible = " and (:all or a.workspace_id = any(:ids))"
        rows = self._db.all("select a.status, a.criticality, count(*) as count from automation a where a.tenant_id = :t"
                            + visible + " group by a.status, a.criticality", **params)
        by_status = {s: sum(r["count"] for r in rows if r["status"] == s) for s in ("ACTIVE", "ARCHIVED")}
        by_criticality = {level: sum(r["count"] for r in rows
                                     if r["status"] == "ACTIVE" and r["criticality"] == level)
                          for level in ("CRITICAL", "HIGH", "MEDIUM", "LOW")}
        published = self._db.scalar("""
            select count(*) from automation_version v join automation a on a.id = v.automation_id
             where v.tenant_id = :t and v.status = 'PUBLISHED'""" + visible, **params)
        return AutomationSummary(total=sum(by_status.values()), active=by_status["ACTIVE"],
                                 archived=by_status["ARCHIVED"], by_criticality=by_criticality,
                                 published_versions=published)
