from typing import Any
from uuid import UUID

from studio.controlcenter.api import AutomationDirectory, AutomationRef, DraftRef
from studio.controlcenter.internal.automations import AutomationInput, AutomationService
from studio.controlcenter.internal.studio import DraftView, StudioService
from studio.shared.context import TenantContext
from studio.shared.db import Database


class AuthorService:
    """Implements ``AutomationAuthor``."""

    def __init__(self, db: Database, automations: AutomationService, studio: StudioService,
                 directory: AutomationDirectory) -> None:
        self._db = db
        self._automations = automations
        self._studio = studio
        self._directory = directory

    def create(self, project_id: UUID, name: str, description: str) -> AutomationRef:
        with self._db.tx():
            created = self._automations.create(
                project_id, AutomationInput(name, "MEDIUM", description, tags=["migrated"])
            )
            self._db.execute("update automation set acceptance_required = true where tenant_id = :t and id = :id",
                             t=TenantContext.require(), id=created.id)
            found = self._directory.automation(created.id)
            assert found
            return found

    def draft(self, automation_id: UUID) -> DraftRef | None:
        view = self._studio.draft(automation_id)
        return _reference(view) if view.saved else None

    def save_draft(self, automation_id: UUID, definition: dict[str, Any], version: int | None) -> DraftRef:
        return _reference(self._studio.save_draft(automation_id, definition, version))

    def accept(self, automation_id: UUID, version_number: int | None) -> None:
        self._db.execute(
            """
            update automation set acceptance_required = true, accepted_version = :v
             where tenant_id = :t and id = :id""",
            v=version_number,
            t=TenantContext.require(),
            id=automation_id,
        )


def _reference(view: DraftView) -> DraftRef:
    assert view.version is not None
    errors = [i for i in view.issues if i.is_error]
    return DraftRef(view.definition_hash, view.version, [i.message for i in errors if i.code != "open-point"],
                    sum(i.code == "open-point" for i in errors))
