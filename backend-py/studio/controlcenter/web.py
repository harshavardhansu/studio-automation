"""REST endpoints of the Control Center."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field

from studio.controlcenter.internal.automations import (
    AutomationInput,
    AutomationService,
    AutomationView,
    Dashboard,
    DashboardService,
    VersionView,
)
from studio.controlcenter.internal.studio import (
    DRAFT,
    Catalog,
    ComparisonView,
    DebugRunView,
    DraftView,
    StudioService,
    VersionDetail,
)
from studio.controlcenter.internal.workspaces import (
    EnvironmentService,
    EnvironmentView,
    ProjectView,
    WorkspaceService,
    WorkspaceView,
)
from studio.shared.models import ApiModel, NotBlank, Page
from studio.workflow import ValidationIssue

Name = Annotated[NotBlank, Field(max_length=100)]
Description = Annotated[str, Field(max_length=2000)] | None
Lifecycle = Literal["ACTIVE", "ARCHIVED"]


class CreateNamedRequest(ApiModel):
    name: Name
    description: Description = None


class UpdateNamedRequest(CreateNamedRequest):
    status: Lifecycle
    version: int


class CreateEnvironmentRequest(CreateNamedRequest):
    type: Literal["DEVELOPMENT", "TEST", "STAGING", "PRODUCTION"]


class AutomationRequest(ApiModel):
    name: Annotated[NotBlank, Field(max_length=150)]
    description: Annotated[str, Field(max_length=4000)] | None = None
    business_process: Annotated[str, Field(max_length=200)] | None = None
    criticality: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    owner_user_id: UUID | None = None
    tags: Annotated[list[str | None], Field(max_length=20)] | None = None

    def to_input(self) -> AutomationInput:
        return AutomationInput(self.name, self.criticality, self.description, self.business_process,
                               self.owner_user_id, self.tags or [])


class UpdateAutomationRequest(AutomationRequest):
    status: Lifecycle
    version: int


class ValidateRequest(ApiModel):
    definition: dict[str, Any]


class SaveDraftRequest(ValidateRequest):
    version: int | None = None


class PublishRequest(ApiModel):
    change_notes: Annotated[str, Field(max_length=4000)] | None = None
    draft_version: int


class DebugRequest(ApiModel):
    """Runs ``definition`` if given, otherwise ``source`` ("draft" or a version id)."""

    definition: dict[str, Any] | None = None
    source: str | None = None
    inputs: dict[str, Any] | None = None
    environment_id: UUID | None = None
    breakpoints: Annotated[list[str], Field(max_length=200)] | None = None
    skip_breakpoint_hits: Annotated[int, Field(ge=0, le=100_000)] | None = None


def tenant_routes(router: APIRouter, dashboard: DashboardService, workspaces: WorkspaceService,
                  environments: EnvironmentService, automations: AutomationService) -> None:
    @router.get("/dashboard")
    def get_dashboard() -> Dashboard:
        return dashboard.get()

    @router.get("/workspaces")
    def list_workspaces() -> list[WorkspaceView]:
        return workspaces.workspaces()

    @router.post("/workspaces", status_code=201)
    def create_workspace(request: CreateNamedRequest) -> WorkspaceView:
        return workspaces.create(request.name, request.description)

    @router.get("/workspaces/{workspace_id}")
    def get_workspace(workspace_id: UUID) -> WorkspaceView:
        return workspaces.get(workspace_id)

    @router.patch("/workspaces/{workspace_id}")
    def update_workspace(workspace_id: UUID, request: UpdateNamedRequest) -> WorkspaceView:
        return workspaces.update(workspace_id, request.name, request.description, request.status, request.version)

    @router.get("/workspaces/{workspace_id}/projects")
    def list_projects(workspace_id: UUID) -> list[ProjectView]:
        return workspaces.projects(workspace_id)

    @router.post("/workspaces/{workspace_id}/projects", status_code=201)
    def create_project(workspace_id: UUID, request: CreateNamedRequest) -> ProjectView:
        return workspaces.create_project(workspace_id, request.name, request.description)

    @router.get("/projects/{project_id}")
    def get_project(project_id: UUID) -> ProjectView:
        return workspaces.get_project(project_id)

    @router.patch("/projects/{project_id}")
    def update_project(project_id: UUID, request: UpdateNamedRequest) -> ProjectView:
        return workspaces.update_project(project_id, request.name, request.description, request.status,
                                         request.version)

    @router.get("/environments")
    def list_environments() -> list[EnvironmentView]:
        return environments.list()

    @router.post("/environments", status_code=201)
    def create_environment(request: CreateEnvironmentRequest) -> EnvironmentView:
        return environments.create(request.name, request.type, request.description)

    @router.patch("/environments/{environment_id}")
    def update_environment(environment_id: UUID, request: UpdateNamedRequest) -> EnvironmentView:
        return environments.update(environment_id, request.name, request.description, request.status, request.version)

    @router.get("/automations")
    def search_automations(workspaceId: UUID | None = None, projectId: UUID | None = None, q: str | None = None,
                           status: Lifecycle | None = None, page: int = 0, size: int = 25) -> Page[AutomationView]:
        return automations.search(workspaceId, projectId, q, status, page, size)

    @router.post("/projects/{project_id}/automations", status_code=201)
    def create_automation(project_id: UUID, request: AutomationRequest) -> AutomationView:
        return automations.create(project_id, request.to_input())

    @router.get("/automations/{automation_id}")
    def get_automation(automation_id: UUID) -> AutomationView:
        return automations.get(automation_id)

    @router.patch("/automations/{automation_id}")
    def update_automation(automation_id: UUID, request: UpdateAutomationRequest) -> AutomationView:
        return automations.update(automation_id, request.to_input(), request.status, request.version)

    @router.get("/automations/{automation_id}/versions")
    def list_versions(automation_id: UUID) -> list[VersionView]:
        return automations.versions(automation_id)

    @router.post("/automations/{automation_id}/versions/{version_id}/retire")
    def retire_version(automation_id: UUID, version_id: UUID) -> VersionView:
        return automations.retire_version(automation_id, version_id)


def studio_routes(router: APIRouter, studio: StudioService) -> None:
    @router.get("/studio/catalog")
    def get_catalog() -> Catalog:
        return studio.catalog()

    @router.get("/automations/{automation_id}/workflow")
    def get_draft(automation_id: UUID) -> DraftView:
        return studio.draft(automation_id)

    @router.put("/automations/{automation_id}/workflow")
    def save_draft(automation_id: UUID, request: SaveDraftRequest) -> DraftView:
        return studio.save_draft(automation_id, request.definition, request.version)

    @router.post("/automations/{automation_id}/workflow/validate")
    def validate_workflow(automation_id: UUID, request: ValidateRequest) -> list[ValidationIssue]:
        return studio.validate(automation_id, request.definition)

    @router.post("/automations/{automation_id}/workflow/debug-runs")
    def debug_run(automation_id: UUID, request: DebugRequest) -> DebugRunView:
        return studio.debug_run(automation_id, request.definition, request.source or DRAFT, request.inputs or {},
                                request.environment_id, frozenset(request.breakpoints or ()),
                                request.skip_breakpoint_hits or 0)

    @router.get("/automations/{automation_id}/workflow/compare")
    def compare_versions(automation_id: UUID, from_: Annotated[str, Query(alias="from")], to: str) -> ComparisonView:
        return studio.compare(automation_id, from_, to)

    @router.get("/automations/{automation_id}/workflow/export")
    def export_workflow(automation_id: UUID, source: str = DRAFT) -> Response:
        """The canonical definition as a JSON file, for Git or import."""
        name, text = studio.export(automation_id, source)
        return Response(text, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @router.post("/automations/{automation_id}/versions", status_code=201)
    def publish_version(automation_id: UUID, request: PublishRequest) -> VersionView:
        return studio.publish(automation_id, request.change_notes, request.draft_version)

    @router.get("/automations/{automation_id}/versions/{version_id}")
    def get_version(automation_id: UUID, version_id: UUID) -> VersionDetail:
        return studio.version(automation_id, version_id)
