"""REST endpoints for the migration from Automation Anywhere."""

from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from studio.migration.internal.a360 import MAX_UPLOAD
from studio.migration.internal.equivalence import (
    CaseInput,
    CaseUpdate,
    CaseView,
    EquivalenceService,
    RunView,
)
from studio.migration.internal.projects import (
    BatchInput,
    BotDetail,
    EventView,
    FeatureView,
    ImportResult,
    MigrationService,
    ProjectDetail,
    ProjectInput,
    ProjectUpdate,
    ProjectView,
)
from studio.migration.internal.registry import REGISTRY, Entry
from studio.migration.internal.report import write_report
from studio.shared.errors import bad_request
from studio.shared.models import ApiModel


class NewProject(ProjectInput):
    """``target_project_id``: the project the migrated automations will belong to."""

    target_project_id: UUID


class ConversionRequest(ApiModel):
    replace_changes: bool = False


class ExclusionRequest(ApiModel):
    excluded: bool
    reason: str = ""


class BatchAssignment(ApiModel):
    batch_id: UUID | None


class BatchUpdate(BatchInput):
    version: int


class AcceptanceRequest(ApiModel):
    version_number: int
    comment: str = ""


class CutoverRequest(ApiModel):
    original_stopped: bool
    comment: str = ""


class RollbackRequest(ApiModel):
    reason: str


class RunRequest(ApiModel):
    environment_id: UUID
    case_ids: list[UUID] | None = None


class AgreementRequest(ApiModel):
    case_ids: list[UUID]
    agreed: bool


class Added(ApiModel):
    added: int


async def _export(request: Request) -> bytes:
    """The raw body, refused as soon as it is too large."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_UPLOAD:
            raise bad_request("The file is larger than 100 MB. Export the bots without their packages, or in parts.")
    return bytes(content)


def tenant_routes(router: APIRouter, migrations: MigrationService, equivalence: EquivalenceService) -> None:
    @router.get("/migration-compatibility")
    def compatibility() -> list[Entry]:
        """What is known about every feature of Automation Anywhere."""
        return list(REGISTRY.values())

    @router.get("/migration-projects")
    def list_projects() -> list[ProjectView]:
        return migrations.projects()

    @router.post("/migration-projects", status_code=201)
    def create_project(request: NewProject) -> ProjectView:
        return migrations.create(request.target_project_id, request)

    @router.get("/migration-projects/{project_id}")
    def get_project(project_id: UUID) -> ProjectDetail:
        return migrations.detail(project_id)

    @router.patch("/migration-projects/{project_id}")
    def update_project(project_id: UUID, request: ProjectUpdate) -> ProjectView:
        return migrations.update(project_id, request)

    @router.post("/migration-projects/{project_id}/exports", status_code=201)
    def import_export(project_id: UUID, name: str, content: Annotated[bytes, Depends(_export)]) -> ImportResult:
        """The body is an export of Automation 360 (zip) or the content of one bot (JSON)."""
        return migrations.import_export(project_id, name, content)

    @router.get("/migration-projects/{project_id}/features")
    def project_features(project_id: UUID) -> list[FeatureView]:
        return migrations.features(project_id)

    @router.get("/migration-projects/{project_id}/history")
    def project_history(project_id: UUID, botId: UUID | None = None) -> list[EventView]:
        return migrations.history(project_id, botId)

    @router.get("/migration-projects/{project_id}/report")
    def project_report(project_id: UUID) -> Response:
        detail = migrations.detail(project_id)
        text = write_report(detail, migrations.features(project_id),
                            [migrations.bot_detail(b.id) for b in detail.bots if b.status != "EXCLUDED"])
        name = quote(f"migration-{detail.project.name}.md", safe="")
        return Response(text, media_type="text/markdown; charset=utf-8", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"attachment; filename*=UTF-8''{name}"})

    @router.post("/migration-projects/{project_id}/batches", status_code=201)
    def create_batch(project_id: UUID, request: BatchInput) -> dict[str, UUID]:
        return {"id": migrations.save_batch(project_id, None, request, None)}

    @router.patch("/migration-projects/{project_id}/batches/{batch_id}", status_code=204)
    def update_batch(project_id: UUID, batch_id: UUID, request: BatchUpdate) -> None:
        migrations.save_batch(project_id, batch_id, request, request.version)

    @router.delete("/migration-projects/{project_id}/batches/{batch_id}", status_code=204)
    def delete_batch(project_id: UUID, batch_id: UUID) -> None:
        migrations.delete_batch(project_id, batch_id)

    @router.get("/migration-bots/{bot_id}")
    def get_bot(bot_id: UUID) -> BotDetail:
        return migrations.bot_detail(bot_id)

    @router.post("/migration-bots/{bot_id}/conversion")
    def convert(bot_id: UUID, request: ConversionRequest) -> BotDetail:
        migrations.convert(bot_id, request.replace_changes)
        return migrations.bot_detail(bot_id)

    @router.put("/migration-bots/{bot_id}/batch", status_code=204)
    def assign_batch(bot_id: UUID, request: BatchAssignment) -> None:
        migrations.assign_batch(bot_id, request.batch_id)

    @router.put("/migration-bots/{bot_id}/exclusion", status_code=204)
    def exclude(bot_id: UUID, request: ExclusionRequest) -> None:
        migrations.exclude(bot_id, request.excluded, request.reason)

    @router.post("/migration-bots/{bot_id}/acceptance")
    def accept(bot_id: UUID, request: AcceptanceRequest) -> BotDetail:
        migrations.accept(bot_id, request.version_number, request.comment)
        return migrations.bot_detail(bot_id)

    @router.post("/migration-bots/{bot_id}/cutover")
    def cut_over(bot_id: UUID, request: CutoverRequest) -> BotDetail:
        migrations.cut_over(bot_id, request.original_stopped, request.comment)
        return migrations.bot_detail(bot_id)

    @router.post("/migration-bots/{bot_id}/rollback")
    def roll_back(bot_id: UUID, request: RollbackRequest) -> BotDetail:
        migrations.roll_back(bot_id, request.reason)
        return migrations.bot_detail(bot_id)

    @router.get("/migration-bots/{bot_id}/tests")
    def list_cases(bot_id: UUID) -> list[CaseView]:
        return equivalence.cases(bot_id)

    @router.post("/migration-bots/{bot_id}/tests", status_code=201)
    def add_case(bot_id: UUID, request: CaseInput) -> Added:
        return Added(added=equivalence.add(bot_id, [request]))

    @router.post("/migration-bots/{bot_id}/tests/generated", status_code=201)
    def generate_cases(bot_id: UUID) -> Added:
        """Inputs worth trying. What the bot does with them has to be found out with the bot."""
        return Added(added=equivalence.generate(bot_id))

    @router.post("/migration-bots/{bot_id}/tests/recorded", status_code=201)
    def import_runs(bot_id: UUID, content: Annotated[bytes, Depends(_export)]) -> Added:
        """The body is a CSV file with runs of the original."""
        try:
            return Added(added=equivalence.import_runs(bot_id, content.decode("utf-8-sig")))
        except UnicodeDecodeError:
            raise bad_request("Save the file as CSV in UTF-8.") from None

    @router.patch("/migration-tests/{case_id}", status_code=204)
    def update_case(case_id: UUID, request: CaseUpdate) -> None:
        equivalence.update(case_id, request)

    @router.delete("/migration-tests/{case_id}", status_code=204)
    def delete_case(case_id: UUID) -> None:
        equivalence.delete(case_id)

    @router.put("/migration-tests/agreement", status_code=204)
    def agree(request: AgreementRequest) -> None:
        equivalence.agree(request.case_ids, request.agreed)

    @router.get("/migration-bots/{bot_id}/test-runs")
    def list_runs(bot_id: UUID) -> list[RunView]:
        return equivalence.runs(bot_id)

    @router.post("/migration-bots/{bot_id}/test-runs", status_code=201)
    def run_cases(bot_id: UUID, request: RunRequest) -> dict[str, int]:
        return {"started": equivalence.run(bot_id, request.environment_id, request.case_ids)}
