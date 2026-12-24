"""Credentials for other modules (ADR-0008). All methods work in the current tenant."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True)
class CredentialBinding:
    """What an execution needs to refer to a credential. Contains no secret."""

    id: UUID
    name: str
    type: str
    header_name: str | None
    allowed_hosts: list[str]
    environment_id: UUID | None
    # OAuth2 only: where the worker exchanges the credential for an access token.
    token_url: str | None
    scope: str | None


@dataclass(frozen=True)
class CredentialMaterial(CredentialBinding):
    """A credential with its value, for one use by a worker. Never stored, logged or cached."""

    values: dict[str, str] = field(repr=False)

    def for_worker(self) -> dict[str, Any]:
        """The JSON a worker receives for one task or connection test."""
        return {"type": self.type, "headerName": self.header_name, "allowedHosts": self.allowed_hosts,
                "tokenUrl": self.token_url, "scope": self.scope, "values": self.values}


class CredentialDirectory(Protocol):
    def resolve(self, name: str, environment_id: UUID | None) -> CredentialBinding | None:
        """The credential with this name for an environment: one bound to the environment first,
        then the tenant-wide one."""

    def binding(self, credential_id: UUID) -> CredentialBinding | None: ...

    def reveal(self, credential_id: UUID, actor_label: str, context: Mapping[str, Any]) -> CredentialMaterial:
        """The credential's current value, read from the secret store. The use is audited with the
        given actor label and context (for example the execution and worker task)."""


class SecretStore(Protocol):
    """Where credential values live. Paths are ``tenants/<tenantId>/credentials/<credentialId>``."""

    @property
    def configured(self) -> bool:
        """False when no secret store is configured: nothing can be written or read."""

    def write(self, path: str, values: dict[str, str]) -> int:
        """Stores a new version of the values; returns its version number."""

    def read(self, path: str, version: int) -> dict[str, str]: ...

    def delete(self, path: str) -> None:
        """Deletes every version and the metadata."""
