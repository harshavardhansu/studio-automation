from collections.abc import Collection
from uuid import UUID

from studio.controlcenter.api import AutomationRef, EnvironmentRef, WorkflowVersion
from studio.shared.context import TenantContext
from studio.shared.db import Database

_VERSION = """
    select v.id, v.automation_id, a.name as automation_name, a.workspace_id, v.version_number, v.status,
           v.definition_hash, v.definition
      from automation_version v join automation a on a.id = v.automation_id
     where v.tenant_id = :t and v.definition is not null"""


class AutomationDirectoryService:
    """Implements ``AutomationDirectory``."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def automation(self, automation_id: UUID) -> AutomationRef | None:
        row = self._db.optional("""
            select id, workspace_id, project_id, name, status, acceptance_required, accepted_version
              from automation where tenant_id = :t and id = :id""",
                                t=TenantContext.require(), id=automation_id)
        return AutomationRef(**row) if row else None

    def version(self, automation_id: UUID, version_number: int) -> WorkflowVersion | None:
        row = self._db.optional(_VERSION + " and v.automation_id = :a and v.version_number = :n",
                                t=TenantContext.require(), a=automation_id, n=version_number)
        return WorkflowVersion(**row) if row else None

    def version_by_id(self, version_id: UUID) -> WorkflowVersion | None:
        row = self._db.optional(_VERSION + " and v.id = :id", t=TenantContext.require(), id=version_id)
        return WorkflowVersion(**row) if row else None

    def environment(self, environment_id: UUID) -> EnvironmentRef | None:
        row = self._db.optional("""
            select id, name, type, status, release_required, approvals_required, runner_role_ids, stopped,
                   stopped_reason
              from environment where tenant_id = :t and id = :id""", t=TenantContext.require(), id=environment_id)
        return EnvironmentRef(**row) if row else None

    def environment_required(self) -> bool:
        return bool(self._db.scalar("select environment_required from execution_policy where tenant_id = :t",
                                    t=TenantContext.require()))

    def released_version(self, automation_id: UUID, environment_id: UUID) -> int | None:
        number: int | None = self._db.scalar("""
            select version_number from release
             where tenant_id = :t and automation_id = :a and environment_id = :e and status = 'ACTIVE'""",
                                             t=TenantContext.require(), a=automation_id, e=environment_id)
        return number

    def latest_published_version(self, automation_id: UUID) -> int | None:
        number: int | None = self._db.scalar("""
            select max(version_number) from automation_version
             where tenant_id = :t and automation_id = :a and status = 'PUBLISHED' and definition is not null""",
                                             t=TenantContext.require(), a=automation_id)
        return number

    def automation_names(self, automation_ids: Collection[UUID]) -> dict[UUID, str]:
        return self._names("automation", automation_ids)

    def environment_names(self, environment_ids: Collection[UUID]) -> dict[UUID, str]:
        return self._names("environment", environment_ids)

    def _names(self, table: str, ids: Collection[UUID]) -> dict[UUID, str]:
        if not ids:
            return {}
        rows = self._db.all(f"select id, name from {table} where tenant_id = :t and id = any(:ids)",
                            t=TenantContext.require(), ids=list(set(ids)))
        return {r["id"]: r["name"] for r in rows}
