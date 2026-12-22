"""Configuration: non-secret entries, tenant-wide or overridden per environment.

A key has a JSON value. Keys that look like secrets are rejected; those belong in the secret store.
"""

import json
import re
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter
from psycopg.errors import UniqueViolation
from pydantic import Field

from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, NotBlank, Timestamp

MAX_VALUE_BYTES = 16 * 1024
_KEY = re.compile(r"[a-z][a-z0-9_.-]{0,127}")
_SECRET_LIKE = re.compile(
    r"(password|passwd|secret|token|api[_.-]?key|credential|private[_.-]?key|connection[_.-]?string)")


class ConfigurationEntry(ApiModel):
    id: UUID
    key: str
    environment_id: UUID | None
    value: Any
    description: str
    updated_at: Timestamp
    updated_by_email: str
    version: int


class PutRequest(ApiModel):
    """Creates an entry when ``version`` is absent, otherwise updates that exact version."""

    key: Annotated[NotBlank, Field(max_length=128)]
    environment_id: UUID | None = None
    value: Any = Field()
    description: Annotated[str, Field(max_length=1000)] | None = None
    version: int | None = None


_SELECT = """
    select c.id, c.key, c.environment_id, c.value, c.description, c.updated_at, u.email as updated_by_email, c.version
      from configuration_entry c join app_user u on u.id = c.updated_by
     where c.tenant_id = :t"""


class ConfigurationLookup:
    """Read access to the current tenant's entries for other modules."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def exists(self, key: str) -> bool:
        return bool(self._db.scalar(
            "select exists (select 1 from configuration_entry where tenant_id = :t and key = :k)",
            t=TenantContext.require(), k=key))

    def value(self, key: str, environment_id: UUID | None) -> tuple[Any] | None:
        """The value for the environment if set there, otherwise the tenant default; None if there
        is neither. Wrapped in a tuple because a value may itself be null."""
        row = self._db.optional("""
            select value from configuration_entry
             where tenant_id = :t and key = :k and (environment_id = cast(:e as uuid) or environment_id is null)
             order by environment_id nulls last limit 1""", t=TenantContext.require(), k=key, e=environment_id)
        return None if row is None else (row["value"],)


class ConfigurationService:
    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider,
                 audit: AuditPublisher) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit

    def list(self) -> list[ConfigurationEntry]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.CONFIG_READ)
            rows = self._db.all(_SELECT + " order by c.key, c.environment_id nulls first", t=TenantContext.require())
            return [ConfigurationEntry(**r) for r in rows]

    def put(self, request: PutRequest) -> ConfigurationEntry:
        with self._db.tx():
            self._access.require(Permission.CONFIG_MANAGE)
            key = request.key.strip()
            if not _KEY.fullmatch(key):
                raise bad_request("Keys must start with a letter and contain only lowercase letters, digits, "
                                  "'.', '_' or '-'.")
            if _SECRET_LIKE.search(key):
                raise bad_request("Configuration must not hold secrets. Store credentials in the secret store "
                                  "and reference them instead.")
            try:
                value = json.dumps(request.value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            except ValueError:
                raise bad_request("The value is not valid JSON.") from None
            if len(value.encode("utf-8")) > MAX_VALUE_BYTES:
                raise bad_request("Configuration values may be at most 16 KB.")
            actor = self._current_user.get()
            params = {"t": TenantContext.require(), "env": request.environment_id, "key": key, "value": value,
                      "d": (request.description or "").strip(), "by": actor.id}
            if request.version is None:
                try:
                    entry_id = self._db.scalar("""
                        insert into configuration_entry (tenant_id, environment_id, key, value, description, updated_by)
                        values (:t, :env, :key, cast(:value as jsonb), :d, :by) returning id""", **params)
                except UniqueViolation:
                    raise conflict("This key is already defined for the selected scope. "
                                   "Edit the existing entry.") from None
                action = "CONFIGURATION_CREATED"
            else:
                entry_id = self._db.scalar("""
                    update configuration_entry set value = cast(:value as jsonb), description = :d, updated_by = :by,
                           updated_at = now(), version = version + 1
                     where tenant_id = :t and key = :key and environment_id is not distinct from cast(:env as uuid)
                       and version = :v
                    returning id""", v=request.version, **params)
                if entry_id is None:
                    raise stale_version("Configuration entry")
                action = "CONFIGURATION_UPDATED"
            self._audit.record(actor.actor, action, "configuration", entry_id,
                               _scope_details(key, request.environment_id))
            return self._find(entry_id)

    def delete(self, entry_id: UUID) -> None:
        with self._db.tx():
            self._access.require(Permission.CONFIG_MANAGE)
            entry = self._find(entry_id)
            self._db.execute("delete from configuration_entry where id = :id", id=entry_id)
            self._audit.record(self._current_user.get().actor, "CONFIGURATION_DELETED", "configuration", entry_id,
                               _scope_details(entry.key, entry.environment_id))

    def _find(self, entry_id: UUID) -> ConfigurationEntry:
        row = self._db.optional(_SELECT + " and c.id = :id", t=TenantContext.require(), id=entry_id)
        if row is None:
            raise not_found("Configuration entry")
        return ConfigurationEntry(**row)


def _scope_details(key: str, environment_id: UUID | None) -> dict[str, str]:
    return {"key": key} if environment_id is None else {"key": key, "environmentId": str(environment_id)}


def tenant_routes(router: APIRouter, service: ConfigurationService) -> None:
    @router.get("/configuration")
    def list_entries() -> list[ConfigurationEntry]:
        return service.list()

    @router.put("/configuration")
    def put_entry(request: PutRequest) -> ConfigurationEntry:
        return service.put(request)

    @router.delete("/configuration/{entry_id}", status_code=204)
    def delete_entry(entry_id: UUID) -> None:
        service.delete(entry_id)
