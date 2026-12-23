"""Credentials (ADR-0008). The database holds metadata; values go to the secret store and are never
returned to users."""

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.errors import ForeignKeyViolation
from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import AccessControl, CurrentUser, CurrentUserProvider, Permission
from studio.secrets.api import CredentialBinding, CredentialMaterial
from studio.secrets.internal.vault import SecretStore
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.hosts import host_allowed, request_host
from studio.shared.models import ApiModel, Timestamp

FIELDS = {"BEARER_TOKEN": ("token",), "API_KEY": ("key",), "BASIC": ("username", "password"),
          "OAUTH2_SECRET": ("clientId", "clientSecret"),
          "OAUTH2_CERTIFICATE": ("clientId", "privateKey", "certificate"),
          "SSH_KEY": ("username", "privateKey")}
_PEM = {"privateKey": "PRIVATE KEY", "certificate": "CERTIFICATE"}
MAX_VALUE_LENGTH = 8192
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_HEADER = re.compile(r"[A-Za-z0-9-]{1,100}")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"\*(?:\.{_LABEL}){{2,}}|{_LABEL}(?:\.{_LABEL})*|\[?[0-9a-f]*:[0-9a-f:.]+\]?")
_RESERVED_HEADERS = {"authorization", "cookie", "proxy-authorization", "host", "content-length", "content-type",
                     "transfer-encoding", "connection"}


class CredentialInput(ApiModel):
    """``values`` is write-only: it is sent to the secret store and never stored or returned here."""

    name: str
    description: str | None = None
    type: str
    header_name: str | None = None
    token_url: str | None = None
    scope: str | None = None
    environment_id: UUID | None = None
    allowed_hosts: list[str]
    values: dict[str, str] = Field(repr=False)


class CredentialUpdate(ApiModel):
    description: str | None = None
    allowed_hosts: list[str]
    version: int


class RotateRequest(ApiModel):
    values: dict[str, str] = Field(repr=False)
    version: int


class CredentialView(ApiModel):
    id: UUID
    name: str
    description: str
    type: str
    header_name: str | None
    token_url: str | None
    scope: str | None
    environment_id: UUID | None
    environment_name: str | None
    allowed_hosts: list[str]
    value_version: int
    created_at: Timestamp
    updated_at: Timestamp
    rotated_at: Timestamp
    last_used_at: Timestamp | None
    version: int


class StoreStatus(ApiModel):
    configured: bool
    kind: str


_SELECT = """
    select id, name, description, type, header_name, token_url, scope, environment_id, allowed_hosts, secret_path,
           secret_version as value_version, created_at, updated_at, rotated_at, last_used_at, version
      from credential where tenant_id = :t"""


class CredentialService:
    """Implements ``CredentialDirectory``."""

    def __init__(self, db: Database, store: SecretStore, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, audit: AuditPublisher, directory: AutomationDirectory) -> None:
        self._db = db
        self._store = store
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._directory = directory

    # Management

    def status(self) -> StoreStatus:
        self._access.require(Permission.CREDENTIAL_READ)
        return StoreStatus(configured=self._store.configured, kind="HashiCorp Vault")

    def credentials(self) -> list[CredentialView]:
        self._access.require(Permission.CREDENTIAL_READ)
        return self._views(self._db.all(_SELECT + " order by name, created_at", t=TenantContext.require()))

    def get(self, credential_id: UUID) -> CredentialView:
        self._access.require(Permission.CREDENTIAL_READ)
        return self._views([self._row(credential_id)])[0]

    def create(self, r: CredentialInput) -> CredentialView:
        with self._db.tx():
            user, tenant_id = self._manager(), TenantContext.require()
            name, kind = r.name.strip(), r.type.strip().upper()
            if not _NAME.fullmatch(name):
                raise bad_request("The name must start with a letter or '_' and contain only letters, digits and '_' "
                                  "(at most 64).")
            if kind not in FIELDS:
                raise bad_request(f"The type must be one of {', '.join(FIELDS)}.")
            header = None
            if kind == "API_KEY":
                header = (r.header_name or "").strip() or "X-Api-Key"
                if not _HEADER.fullmatch(header) or header.lower() in _RESERVED_HEADERS:
                    raise bad_request(f"'{header}' cannot carry an API key. Use a header such as X-Api-Key.")
            if r.environment_id and self._directory.environment_status(r.environment_id) is None:
                raise bad_request("The environment does not exist.")
            hosts, description = _hosts(r.allowed_hosts), _description(r.description)
            values = _values(kind, r.values)
            token_url, scope = _token_settings(kind, r)
            _check_token_host(token_url, hosts)
            if self._db.scalar("""
                    select exists (select 1 from credential where tenant_id = :t and name = :n
                                      and environment_id is not distinct from cast(:e as uuid))""",
                               t=tenant_id, n=name, e=r.environment_id):
                where = "this environment" if r.environment_id else "all environments"
                raise conflict(f"A credential named '{name}' already exists for {where}.")
            credential_id: UUID = self._db.scalar("select uuidv7()")
            path, now = f"tenants/{tenant_id}/credentials/{credential_id}", self._now()
            # If anything below fails, the value must not stay behind in the store.
            self._db.after_rollback(lambda: self._store.delete(path))
            self._db.execute("""
                insert into credential (id, tenant_id, name, description, type, header_name, token_url, scope,
                                        environment_id,
                                        allowed_hosts, secret_path, secret_version, created_by, created_at,
                                        updated_at, rotated_at)
                values (:id, :t, :n, :d, :type, :h, :token_url, :scope, :e, cast(:hosts as text[]), :p, :sv, :u,
                        :now, :now, :now)""",
                             id=credential_id, t=tenant_id, n=name, d=description, type=kind, h=header,
                             token_url=token_url, scope=scope,
                             e=r.environment_id, hosts=hosts, p=path, sv=self._store.write(path, values), u=user.id,
                             now=now)
            self._audit.record(user.actor, "CREDENTIAL_CREATED", "credential", credential_id, {
                "name": name, "type": kind, "allowedHosts": hosts,
                **({"environmentId": str(r.environment_id)} if r.environment_id else {})})
            return self.get(credential_id)

    def update(self, credential_id: UUID, r: CredentialUpdate) -> CredentialView:
        with self._db.tx():
            user, before = self._manager(), self._row(credential_id)
            hosts = _hosts(r.allowed_hosts)
            _check_token_host(before["token_url"], hosts)
            if not self._db.execute("""
                    update credential set description = :d, allowed_hosts = cast(:hosts as text[]), updated_at = :now,
                           version = version + 1
                     where tenant_id = :t and id = :id and version = :v""", d=_description(r.description), hosts=hosts,
                                    now=self._now(), t=TenantContext.require(), id=credential_id, v=r.version):
                raise stale_version("The credential")
            self._audit.record(user.actor, "CREDENTIAL_UPDATED", "credential", credential_id, {
                "name": before["name"], "allowedHosts": {"before": before["allowed_hosts"], "after": hosts}})
            return self.get(credential_id)

    def rotate(self, credential_id: UUID, r: RotateRequest) -> CredentialView:
        """Stores a new value. Running tasks that already read the old one are unaffected."""
        with self._db.tx():
            user, row = self._manager(), self._row(credential_id, lock=True)
            if row["version"] != r.version:
                raise stale_version("The credential")
            value_version = self._store.write(row["secret_path"], _values(row["type"], r.values))
            self._db.execute("""
                update credential set secret_version = :sv, rotated_at = :now, updated_at = :now, version = version + 1
                 where tenant_id = :t and id = :id""", sv=value_version, now=self._now(), t=TenantContext.require(),
                             id=credential_id)
            self._audit.record(user.actor, "CREDENTIAL_ROTATED", "credential", credential_id,
                               {"name": row["name"], "valueVersion": value_version})
            return self.get(credential_id)

    def delete(self, credential_id: UUID) -> None:
        with self._db.tx():
            user, row = self._manager(), self._row(credential_id, lock=True)
            try:
                self._db.execute("delete from credential where tenant_id = :t and id = :id",
                                 t=TenantContext.require(), id=credential_id)
            except ForeignKeyViolation:
                raise conflict("The credential is used by a connection. Change or delete the connection first.") \
                    from None
            self._audit.record(user.actor, "CREDENTIAL_DELETED", "credential", credential_id, {"name": row["name"]})
            self._db.after_commit(lambda: self._store.delete(row["secret_path"]))

    # CredentialDirectory

    def resolve(self, name: str, environment_id: UUID | None) -> CredentialBinding | None:
        row = self._db.optional(_SELECT + """
             and name = :n and (environment_id is null or environment_id = cast(:e as uuid))
             order by environment_id nulls last limit 1""", t=TenantContext.require(), n=name, e=environment_id)
        return CredentialBinding(**_binding(row)) if row else None

    def binding(self, credential_id: UUID) -> CredentialBinding | None:
        row = self._db.optional(_SELECT + " and id = :id", t=TenantContext.require(), id=credential_id)
        return CredentialBinding(**_binding(row)) if row else None

    def reveal(self, credential_id: UUID, actor_label: str, context: Mapping[str, Any]) -> CredentialMaterial:
        with self._db.tx():
            row = self._row(credential_id)
            values = self._store.read(row["secret_path"], row["value_version"])
            self._db.execute("update credential set last_used_at = :now where tenant_id = :t and id = :id",
                             now=self._now(), t=TenantContext.require(), id=credential_id)
            self._audit.record(Actor(None, actor_label), "CREDENTIAL_USED", "credential", credential_id, {
                **context, "name": row["name"], "valueVersion": row["value_version"]})
            return CredentialMaterial(**_binding(row), values=values)

    # Helpers

    def _manager(self) -> CurrentUser:
        self._access.require(Permission.CREDENTIAL_MANAGE)
        return self._current_user.get()

    def _row(self, credential_id: UUID, lock: bool = False) -> Row:
        row = self._db.optional(_SELECT + " and id = :id" + (" for update" if lock else ""),
                                t=TenantContext.require(), id=credential_id)
        if row is None:
            raise not_found("Credential")
        return row

    def _views(self, rows: list[Row]) -> list[CredentialView]:
        names = self._directory.environment_names({r["environment_id"] for r in rows if r["environment_id"]})
        return [CredentialView(**{k: v for k, v in r.items() if k != "secret_path"},
                               environment_name=names.get(r["environment_id"])) for r in rows]


def _binding(row: Row) -> dict[str, Any]:
    return {k: row[k] for k in ("id", "name", "type", "header_name", "allowed_hosts", "environment_id",
                                "token_url", "scope")}


def _token_settings(kind: str, r: CredentialInput) -> tuple[str | None, str | None]:
    url, scope = (r.token_url or "").strip(), (r.scope or "").strip()
    if not kind.startswith("OAUTH2"):
        if url or scope:
            raise bad_request("Only OAuth2 credentials have a token address and scope.")
        return None, None
    try:
        request_host(url)
    except ValueError as e:
        raise bad_request(f"Token address: {e}.") from None
    if len(url) > 1000 or len(scope) > 1000 or not scope.isprintable():
        raise bad_request("The token address and scope may be at most 1000 characters, on one line.")
    return url, scope


def _check_token_host(token_url: str | None, hosts: list[str]) -> None:
    if token_url and not host_allowed(hosts, host := request_host(token_url)):
        raise bad_request(f"The allowed hosts must include {host}, where the credential is exchanged for a token.")


def _hosts(raw: list[str]) -> list[str]:
    hosts = list(dict.fromkeys(h.strip().lower() for h in raw))
    for host in hosts:
        if len(host) > 253 or not _HOST.fullmatch(host):
            raise bad_request(f"'{host}' is not a host name. Use names such as api.example.com or *.example.com, "
                              "without scheme, port or path.")
    if not hosts:
        raise bad_request("List at least one host the credential may be sent to.")
    if len(hosts) > 20:
        raise bad_request("A credential may list at most 20 hosts.")
    return hosts


def _description(raw: str | None) -> str:
    description = (raw or "").strip()
    if len(description) > 2000:
        raise bad_request("The description may be at most 2000 characters.")
    return description


def _values(kind: str, given: dict[str, str]) -> dict[str, str]:
    """Checks the values without ever repeating one in a message."""
    fields = FIELDS[kind]
    if set(given) - set(fields):
        raise bad_request(f"A {kind} credential takes only: {', '.join(fields)}.")
    for name in fields:
        value = given.get(name, "")
        if not value.strip():
            raise bad_request(f"A {kind} credential needs a value for '{name}'.")
        if marker := _PEM.get(name):
            begins = re.search(rf"-----BEGIN (?:[A-Z]+ )?{marker}-----", value)
            if len(value) > 2 * MAX_VALUE_LENGTH or not begins or "\0" in value:
                raise bad_request(f"'{name}' must be text that starts with -----BEGIN … {marker}-----, without a "
                                  "password.")
        elif len(value) > MAX_VALUE_LENGTH or any(c in value for c in "\r\n\0"):
            raise bad_request(f"'{name}' must be a single line of at most {MAX_VALUE_LENGTH} characters.")
    if ":" in given.get("username", ""):
        raise bad_request("A Basic authentication user name cannot contain ':'.")
    return {name: given[name] for name in fields}
