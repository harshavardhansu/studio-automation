"""Tenant data for an execution, remembered in the execution's snapshot (ADR-0006). The first lookup
of a configuration value, role, credential reference or sub-workflow is stored; every later replay sees the same answer
even if the tenant's data changes while the execution runs.

Snapshot entries are ``{"v": value}`` when present and ``{}`` when absent.
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from studio.configuration import ConfigurationLookup
from studio.connections import ConnectionDirectory
from studio.controlcenter import AutomationDirectory
from studio.documents import DocumentDirectory
from studio.identity import RoleDirectory
from studio.secrets import CredentialDirectory
from studio.workflow import SubWorkflow, read_definition


class EngineEnvironment:
    """Implements ``WorkflowEnvironment``."""

    def __init__(self, snapshot: dict[str, Any], directory: AutomationDirectory, configuration: ConfigurationLookup,
                 roles: RoleDirectory, credentials: CredentialDirectory, connections: ConnectionDirectory,
                 documents: DocumentDirectory, execution: tuple[UUID, UUID] | None = None) -> None:
        """``execution``: its workspace and id. None while it is only validated."""
        self.snapshot = dict(snapshot)
        self.changed = False
        self._directory = directory
        self._configuration = configuration
        self._roles = roles
        self._credentials = credentials
        self._connections = connections
        self._documents = documents
        self._execution = execution
        self._parsed: dict[str, SubWorkflow | None] = {}

    def sub_workflow(self, automation_id: UUID, version_number: int) -> SubWorkflow | None:
        def published() -> tuple[str] | None:
            version = self._directory.version(automation_id, version_number)
            return (str(version.id),) if version and version.status == "PUBLISHED" else None

        found = self._remember(f"sub:{automation_id}@{version_number}", published)
        if found is None:
            return None
        version_id: str = found[0]
        if version_id not in self._parsed:
            version = self._directory.version_by_id(UUID(version_id))
            self._parsed[version_id] = None if version is None else SubWorkflow(
                automation_id, version.automation_name, version_number, read_definition(version.definition))
        return self._parsed[version_id]

    def configuration_key_exists(self, key: str) -> bool:
        return self._remember(f"configKey:{key}", lambda: (self._configuration.exists(key),)) == (True,)

    def configuration_value(self, key: str, environment_id: UUID | None) -> tuple[Any] | None:
        return self._remember(f"config:{key}@{environment_id or 'null'}",
                              lambda: self._configuration.value(key, environment_id))

    def role_exists(self, role_id: UUID) -> bool:
        return self._remember(f"role:{role_id}", lambda: (self._roles.role_exists(role_id),)) == (True,)

    def credential(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        def reference() -> tuple[dict[str, Any]] | None:
            found = self._credentials.resolve(name, environment_id)
            return None if found is None else ({"id": str(found.id), "name": found.name, "type": found.type,
                               "headerName": found.header_name, "allowedHosts": found.allowed_hosts},)

        found = self._remember(f"credential:{name}@{environment_id or 'null'}", reference)
        return found[0] if found else None

    def connection(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        def reference() -> tuple[dict[str, Any]] | None:
            found = self._connections.resolve(name, environment_id)
            return None if found is None else (found,)

        found = self._remember(f"connection:{name}@{environment_id or 'null'}", reference)
        return found[0] if found else None

    def document(self, key: str, reference: Any) -> dict[str, Any]:
        def registered() -> tuple[dict[str, Any]]:
            assert self._execution
            return (self._documents.register(reference, *self._execution),)

        found = self._remember(f"document:{key}", registered)
        assert found
        document: dict[str, Any] = found[0]
        return document

    def document_kinds(self, key: str | None) -> list[dict[str, Any]]:
        found = self._remember(f"documentTypes:{key or '*'}", lambda: (self._documents.kinds(key),))
        assert found
        kinds: list[dict[str, Any]] = found[0]
        return kinds

    def _remember(self, key: str, lookup: Callable[[], tuple[Any] | None]) -> tuple[Any] | None:
        if key not in self.snapshot:
            found = lookup()
            self.snapshot[key] = {} if found is None else {"v": found[0]}
            self.changed = True
        entry = self.snapshot[key]
        return (entry["v"],) if "v" in entry else None
