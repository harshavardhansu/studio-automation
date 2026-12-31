"""Templates and packages of a tenant: whom to trust, what is available, installing, updating, creating."""

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Set
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import Field

from studio import __version__
from studio.controlcenter import AutomationAuthor, AutomationDirectory
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.packages.internal.contents import (
    REFERENCE,
    Need,
    effects,
    fitted,
    needs,
    ordered,
    secrets,
    unknown_parts,
)
from studio.secrets import SecretStore
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import ApiError, bad_request, conflict, not_found
from studio.shared.models import ApiModel, NotBlank, Timestamp
from studio.shared.packages import Package, PackageError, fingerprint, pack, public_key, satisfies, unpack, version_key
from studio.shared.words import many
from studio.workflow import SCHEMA_VERSION, read_definition, to_tree

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
MAX_PACKAGES = 200


class PackageSummary(ApiModel):
    """``fingerprint``: None for templates that are part of the platform."""

    package_id: str
    version: str
    versions: list[str]
    name: str
    summary: str
    publisher: str
    license: str
    fingerprint: str | None
    workflows: int
    installations: int


class WorkflowInfo(ApiModel):
    key: str
    name: str
    description: str
    calls: list[str]


class PackageDetail(ApiModel):
    """``problems``: why it cannot be installed here."""

    package: PackageSummary
    readme: str
    workflows: list[WorkflowInfo]
    needs: list[Need]
    effects: list[str]
    problems: list[str]


class PublisherView(ApiModel):
    id: UUID
    name: str
    fingerprint: str
    added_by: str
    added_at: Timestamp


class PublisherInput(ApiModel):
    name: Annotated[NotBlank, Field(max_length=100)]
    fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{4}(-[0-9a-f]{4}){7}$")]


class InstallRequest(ApiModel):
    """``names``: how the connections, credentials and settings of the package are called here, by kind:
    ``connections``, ``credentials``, ``settings``. ``publish``: publish every workflow without errors."""

    project_id: UUID
    prefix: Annotated[str, Field(max_length=60)] = ""
    names: dict[str, dict[str, str]] = Field(default_factory=dict)
    publish: bool = False


class UpdateRequest(ApiModel):
    """The version may be the installed one, to build calls of workflows that were published since.
    ``changed``: what happens to workflows that somebody changed after the installation."""

    version: str
    changed: Literal["refuse", "keep", "replace"] = "refuse"
    publish: bool = False


class InstalledItem(ApiModel):
    """``changed``: the draft was changed since the installation. ``errors``: what is still to do."""

    key: str
    automation_id: UUID
    automation_name: str
    published_version: int | None
    changed: bool
    errors: list[str]


class InstallationView(ApiModel):
    id: UUID
    package_id: str
    version: str
    newest: str
    name: str
    prefix: str
    project_id: UUID
    workspace_id: UUID
    installed_by: str
    installed_at: Timestamp
    updated_at: Timestamp
    items: list[InstalledItem]


class ExportRequest(ApiModel):
    """A package from an automation in its newest published version, with the workflows it calls."""

    automation_id: UUID
    package_id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,59}$")]
    version: Annotated[str, Field(pattern=r"^\d{1,6}\.\d{1,6}\.\d{1,6}$")]
    name: Annotated[NotBlank, Field(max_length=100)]
    summary: Annotated[NotBlank, Field(max_length=500)]
    publisher: Annotated[NotBlank, Field(max_length=100)]
    license: Annotated[NotBlank, Field(max_length=100)]
    readme: Annotated[str, Field(max_length=50_000)] = ""


@lru_cache(maxsize=1)
def built_in() -> dict[str, Package]:
    """Templates that come with the platform. They need no signature: whoever can change them can change
    the platform."""
    found = {}
    for folder in sorted(p for p in TEMPLATES.iterdir() if (p / "package.json").is_file()):
        manifest = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        files = {name: (folder / name).read_bytes() for name in manifest["files"]}
        found[manifest["id"]] = Package(manifest, files, None)
    return found


def definitions(package: Package) -> dict[str, dict[str, Any]]:
    """The workflows by key. PackageError if one cannot be read."""
    keys = [w["key"] for w in package.manifest["workflows"]]
    try:
        return {key: json.loads(package.files[f"workflows/{key}.json"]) for key in keys}
    except (ValueError, KeyError) as e:
        raise PackageError(f"A workflow of the package cannot be read: {e}") from None


class PackageService:
    def __init__(self, db: Database, clock: Callable[[], datetime], access: AccessControl,
                 current_user: CurrentUserProvider, author: AutomationAuthor, directory: AutomationDirectory,
                 store: SecretStore, audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._access = access
        self._current_user = current_user
        self._author = author
        self._directory = directory
        self._store = store
        self._audit = audit

    # Publishers

    def publishers(self) -> list[PublisherView]:
        self._access.require(Permission.PACKAGE_READ)
        return [PublisherView(**r) for r in self._db.all("""
            select p.id, p.name, p.fingerprint, u.email as added_by, p.added_at from trusted_publisher p
              join app_user u on u.id = p.added_by where p.tenant_id = :t order by lower(p.name)""",
                                                         t=TenantContext.require())]

    def trust(self, r: PublisherInput) -> list[PublisherView]:
        with self._db.tx():
            self._access.require(Permission.PACKAGE_MANAGE)
            user, t = self._current_user.get(), TenantContext.require()
            if self._db.execute("""
                    insert into trusted_publisher (tenant_id, name, fingerprint, added_by, added_at)
                    values (:t, :n, :f, :u, :now) on conflict do nothing""", t=t, n=r.name.strip(), f=r.fingerprint,
                                u=user.id, now=self._now()):
                self._audit.record(user.actor, "PACKAGE_PUBLISHER_TRUSTED", "publisher", r.fingerprint,
                                   {"name": r.name.strip()})
            return self.publishers()

    def distrust(self, publisher_id: UUID) -> None:
        """Its packages stay, but cannot be installed or used for an update any more."""
        with self._db.tx():
            self._access.require(Permission.PACKAGE_MANAGE)
            row = self._db.optional("select name, fingerprint from trusted_publisher where tenant_id = :t and id = :id",
                                    t=TenantContext.require(), id=publisher_id)
            if row is None:
                raise not_found("Publisher")
            self._db.execute("delete from trusted_publisher where id = :id", id=publisher_id)
            self._audit.record(self._current_user.get().actor, "PACKAGE_PUBLISHER_REMOVED", "publisher",
                               row["fingerprint"], {"name": row["name"]})

    def _trusted(self, mark: str | None) -> bool:
        if mark is None:
            return True
        t = TenantContext.require()
        own = self._db.scalar("select public_key from signing_key where tenant_id = :t", t=t)
        return (own is not None and fingerprint(own) == mark) or bool(self._db.scalar(
            "select exists (select 1 from trusted_publisher where tenant_id = :t and fingerprint = :f)", t=t, f=mark))

    # Packages

    def packages(self) -> list[PackageSummary]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.PACKAGE_READ)
            t = TenantContext.require()
            used = {r["package_id"]: r["n"] for r in self._db.all("""
                select package_id, count(*) as n from package_installation where tenant_id = :t group by 1""", t=t)}
            versions: dict[str, list[tuple[dict[str, Any], str | None]]] = {
                p.id: [(p.manifest, None)] for p in built_in().values()}
            for r in self._db.all("select manifest, fingerprint from package where tenant_id = :t", t=t):
                versions.setdefault(r["manifest"]["id"], []).append((r["manifest"], r["fingerprint"]))
            found = []
            for known in versions.values():
                known.sort(key=lambda m: version_key(m[0]["version"]), reverse=True)
                found.append(_summary(*known[0], [m["version"] for m, _ in known], used.get(known[0][0]["id"], 0)))
            return sorted(found, key=lambda p: (p.fingerprint is not None, p.name.lower()))

    def detail(self, package_id: str, version: str) -> PackageDetail:
        with self._db.tx(readonly=True):
            package = self._load(package_id, version)
            summary = next(p for p in self.packages() if p.package_id == package_id)
            workflows = definitions(package)
            readme = package.files.get("README.md", b"").decode("utf-8", "replace")
            return PackageDetail(
                package=summary.model_copy(update={"version": package.version}), readme=readme,
                workflows=[WorkflowInfo(key=w["key"], name=w["name"], description=w.get("description", ""),
                                        calls=w.get("calls", [])) for w in package.manifest["workflows"]],
                needs=needs(workflows), effects=effects(workflows), problems=self._problems(package, workflows))

    def upload(self, content: bytes) -> PackageDetail:
        with self._db.tx():
            self._access.require(Permission.PACKAGE_MANAGE)
            package = _unpacked(content)
            if package.kind != "WORKFLOWS":
                raise bad_request("This package holds a connector. The operator of the platform installs it (see the "
                                  "guide for extensions).")
            mark = str(package.fingerprint)
            if not self._trusted(mark):
                raise ApiError(409, "publisher-not-trusted", "Publisher not trusted",
                               f"Nobody trusts '{package.manifest['publisher']}' with the key {mark} here yet.",
                               publisher=package.manifest["publisher"], fingerprint=mark)
            workflows = _checked(package)
            user, t = self._current_user.get(), TenantContext.require()
            if self._db.scalar("select count(*) from package where tenant_id = :t", t=t) >= MAX_PACKAGES:
                raise conflict(f"There may be at most {MAX_PACKAGES} packages. Delete old ones.")
            _reserved(package.id)
            others = self._db.scalars("""
                select distinct fingerprint from package where tenant_id = :t and package_id = :p""", t=t, p=package.id)
            if others and others != [mark]:
                raise conflict(
                    f"The versions of {package.id} that are here were signed with another key ({others[0]}). "
                    "Delete them first if the publisher really has a new key."
                )
            digest = hashlib.sha256(content).hexdigest()
            if not self._db.execute("""
                    insert into package (tenant_id, package_id, version, manifest, fingerprint, sha256, content,
                                         uploaded_by, uploaded_at)
                    values (:t, :p, :v, cast(:m as jsonb), :f, :h, :c, :u, :now) on conflict do nothing""", t=t,
                                                                p=package.id, v=package.version,
                                                                m=json.dumps(package.manifest), f=mark, h=digest,
                                                                c=content, u=user.id, now=self._now()):
                raise conflict(f"{package.id} {package.version} is already here. A version never changes.")
            self._audit.record(user.actor, "PACKAGE_UPLOADED", "package", f"{package.id} {package.version}", {
                "publisher": package.manifest["publisher"], "fingerprint": mark, "sha256": digest,
                "workflows": len(workflows)})
            return self.detail(package.id, package.version)

    def delete(self, package_id: str, version: str) -> None:
        """What was installed from it stays."""
        with self._db.tx():
            self._access.require(Permission.PACKAGE_MANAGE)
            if not self._db.execute("""
                    delete from package where tenant_id = :t and package_id = :p and version = :v""",
                                    t=TenantContext.require(), p=package_id, v=version):
                raise not_found("Package")
            self._audit.record(self._current_user.get().actor, "PACKAGE_DELETED", "package", f"{package_id} {version}")

    def _load(self, package_id: str, version: str) -> Package:
        self._access.require(Permission.PACKAGE_READ)
        template = built_in().get(package_id)
        if template and template.version == version:
            return template
        content = self._db.scalar("""
            select content from package where tenant_id = :t and package_id = :p and version = :v""",
                                  t=TenantContext.require(), p=package_id, v=version)
        if content is None:
            raise not_found("Package")
        return _unpacked(bytes(content))

    def _problems(self, package: Package, workflows: Mapping[str, Any]) -> list[str]:
        requires, found = package.manifest.get("requires", {}), []
        if not self._trusted(package.fingerprint):
            found.append("Its publisher is not trusted any more.")
        if not satisfies(__version__, str(requires.get("platform", ""))):
            found.append(f"It needs a platform with version {requires['platform']}; this is {__version__}.")
        if requires.get("workflowSchema", SCHEMA_VERSION) != SCHEMA_VERSION:
            found.append(f"It needs workflows of the format {requires['workflowSchema']}.")
        if missing := unknown_parts(workflows):
            found.append(f"The platform does not have {', '.join(missing)}.")
        return found

    # Installing

    def installations(self) -> list[InstallationView]:
        with self._db.tx(readonly=True):
            self._access.require(Permission.PACKAGE_READ)
            newest = {p.package_id: p for p in self.packages()}
            rows = self._db.all(_INSTALLATION + " order by i.installed_at desc", t=TenantContext.require())
            return [self._installation(r, newest) for r in rows]

    def install(self, package_id: str, version: str, r: InstallRequest) -> InstallationView:
        """Creates an automation for every workflow, those that are called first."""
        with self._db.tx():
            self._access.require(Permission.PACKAGE_MANAGE)
            package = self._load(package_id, version)
            workflows = self._installable(package)
            user, now, t = self._current_user.get(), self._now(), TenantContext.require()
            names = {kind: {k: v.strip() for k, v in r.names.get(kind, {}).items() if v.strip()}
                     for kind in ("connections", "credentials", "settings")}
            workspace_id = self._db.scalar("select workspace_id from project where tenant_id = :t and id = :p", t=t,
                                           p=r.project_id)
            if workspace_id is None:
                raise bad_request("The project does not exist.")
            installation_id: UUID = self._db.scalar("""
                insert into package_installation (tenant_id, workspace_id, project_id, package_id, version, prefix,
                      names,
                                                  installed_by, installed_at, updated_at)
                values (:t, :ws, :p, :id, :v, :prefix, cast(:names as jsonb), :u, :now, :now) returning id""", t=t,
                                                    ws=workspace_id, p=r.project_id, id=package_id, v=version,
                                                    prefix=r.prefix.strip(), names=json.dumps(names), u=user.id,
                                                    now=now)
            self._place(installation_id, package, workflows, r.project_id, r.prefix.strip(), names, r.publish, set())
            self._audit.record(user.actor, "PACKAGE_INSTALLED", "package_installation", installation_id, {
                "package": package_id, "version": version, "projectId": str(r.project_id)})
            return self._one(installation_id)

    def update(self, installation_id: UUID, r: UpdateRequest) -> InstallationView:
        """Puts the workflows of another version into the drafts. Published versions stay as they are."""
        with self._db.tx():
            self._access.require(Permission.PACKAGE_MANAGE)
            before = self._one(installation_id)
            package = self._load(before.package_id, r.version)
            workflows = self._installable(package)
            changed = {i.key: i.automation_name for i in before.items if i.changed and i.key in workflows}
            if changed and r.changed == "refuse":
                raise ApiError(409, "workflows-changed", "Workflows were changed",
                               f"Somebody changed {', '.join(changed.values())} since the installation. Decide whether "
                               "these stay as they are or are replaced.", changed=list(changed.values()))
            row = self._db.one("select names from package_installation where id = :id", id=installation_id)
            self._db.execute("update package_installation set version = :v, updated_at = :now where id = :id",
                             v=r.version, now=self._now(), id=installation_id)
            self._place(installation_id, package, workflows, before.project_id, before.prefix, row["names"], r.publish,
                        set(changed) if r.changed == "keep" else set())
            self._audit.record(self._current_user.get().actor, "PACKAGE_UPDATED", "package_installation",
                               installation_id, {"package": before.package_id, "from": before.version, "to": r.version,
                                                 "changed": list(changed.values()), "decision": r.changed})
            return self._one(installation_id)

    def _installable(self, package: Package) -> dict[str, dict[str, Any]]:
        workflows = _checked(package)
        if problems := self._problems(package, workflows):
            raise conflict(" ".join(problems))
        return workflows

    def _place(self, installation_id: UUID, package: Package, workflows: dict[str, dict[str, Any]], project_id: UUID,
               prefix: str, names: Mapping[str, Mapping[str, str]], publish: bool, keep: Set[str]) -> None:
        t = TenantContext.require()
        known = {r["key"]: r["automation_id"] for r in self._db.all("""
            select key, automation_id from package_item where tenant_id = :t and installation_id = :i""", t=t,
                                                                    i=installation_id)}
        info = {w["key"]: w for w in package.manifest["workflows"]}
        called = {call for w in info.values() for call in w.get("calls", [])}
        published = {key: (id_, number) for key, id_ in known.items()
                     if (number := self._directory.latest_published_version(id_))}
        for key in ordered(workflows):
            if key in keep:
                continue
            automation_id = known.get(key)
            if automation_id is None:
                name = f"{prefix} {info[key]['name']}".strip()
                automation_id = self._author.create(project_id, name, info[key].get("description", ""), "package").id
            draft = self._author.draft(automation_id)
            saved = self._author.save_draft(automation_id, fitted(workflows[key], names, published.get),
                                            draft.version if draft else None)
            if (publish or key in called) and not saved.errors and not saved.open_points:
                number = self._author.publish(automation_id, saved.version, f"{package.id} {package.version}")
                published[key] = automation_id, number
            self._db.execute("""
                insert into package_item (tenant_id, installation_id, key, automation_id, installed_hash)
                values (:t, :i, :k, :a, :h)
                on conflict (installation_id, key) do update set installed_hash = excluded.installed_hash""", t=t,
                             i=installation_id, k=key, a=automation_id, h=saved.definition_hash)

    def _one(self, installation_id: UUID) -> InstallationView:
        row = self._db.optional(_INSTALLATION + " and i.id = :id", t=TenantContext.require(), id=installation_id)
        if row is None:
            raise not_found("Installation")
        return self._installation(row, {p.package_id: p for p in self.packages()})

    def _installation(self, row: Row, newest: Mapping[str, PackageSummary]) -> InstallationView:
        items = []
        for i in self._db.all("""
                select i.key, i.automation_id, i.installed_hash, a.name, a.workspace_id
                  from package_item i join automation a on a.id = i.automation_id
                 where i.tenant_id = :t and i.installation_id = :id order by i.key""", t=TenantContext.require(),
                              id=row["id"]):
            visible = self._access.has(Permission.AUTOMATION_READ, i["workspace_id"])
            draft = self._author.draft(i["automation_id"]) if visible else None
            errors = [] if draft is None else list(draft.errors)
            if draft and draft.open_points:
                errors.append(f"{many(draft.open_points, 'part is', 'parts are')} still to be built")
            items.append(InstalledItem(
                key=i["key"], automation_id=i["automation_id"], automation_name=i["name"], errors=errors,
                published_version=self._directory.latest_published_version(i["automation_id"]),
                changed=draft is not None and draft.definition_hash != i["installed_hash"]))
        known = newest.get(row["package_id"])
        return InstallationView(**row, items=items, newest=known.versions[0] if known else row["version"],
                                name=known.name if known else row["package_id"])

    # Creating packages

    def create(self, r: ExportRequest) -> tuple[str, bytes]:
        """File name and content of a package, signed with the tenant's key."""
        with self._db.tx():
            self._access.require(Permission.PACKAGE_PUBLISH)
            _reserved(r.package_id)
            workflows, info = self._collect(r.automation_id)
            for key, definition in workflows.items():
                if places := secrets(definition):
                    raise conflict(f"'{info[key]['name']}' seems to hold a password or key in plain text at "
                                   f"{places[0]}. Move it to a credential first.")
            wanted = {n.detail: 0 for n in needs(workflows) if n.kind == "CONNECTION"}
            for definition in workflows.values():
                for node in definition["nodes"]:
                    if node["type"] == "connectorOperation":
                        wanted[node["config"]["connector"]] = node["config"]["connectorVersion"]
            manifest = {
                "id": r.package_id, "version": r.version, "kind": "WORKFLOWS", "name": r.name.strip(),
                "summary": r.summary.strip(), "publisher": r.publisher.strip(), "license": r.license.strip(),
                "requires": {"platform": f">={__version__}", "workflowSchema": SCHEMA_VERSION, "connectors": wanted},
                "workflows": list(info.values())}
            files = {f"workflows/{key}.json": json.dumps(d, ensure_ascii=False, indent=2).encode()
                     for key, d in workflows.items()}
            if r.readme.strip():
                files["README.md"] = r.readme.encode()
            key_id, private = self._signing_key()
            content = pack(manifest, files, private)
            self._audit.record(self._current_user.get().actor, "PACKAGE_CREATED", "package",
            f"{r.package_id} {r.version}",
                               {"automationId": str(r.automation_id), "sha256": hashlib.sha256(content).hexdigest(),
                                "signingKey": str(key_id)})
        return f"{r.package_id.replace('/', '-')}-{r.version}.studiopkg", content

    def _collect(self, automation_id: UUID) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        number = self._directory.latest_published_version(automation_id)
        if number is None:
            raise conflict("Publish the automation first.")
        keys: dict[tuple[UUID, int], str] = {}
        pending, found = [(automation_id, number)], []
        while pending:
            call = pending.pop()
            if call in keys:
                continue
            version = self._directory.version(*call)
            if version is None:
                raise conflict("A workflow that is called no longer exists.")
            self._access.require(Permission.AUTOMATION_READ, version.workspace_id)
            slug = re.sub(r"[^a-z0-9]+", "-", version.automation_name.lower()).strip("-")[:50] or "workflow"
            keys[call] = slug if slug not in keys.values() else f"{slug}-{len(keys)}"
            definition = read_definition(version.definition)
            found.append((keys[call], version, definition))
            pending += definition.calls
        workflows, info = {}, {}
        for key, version, definition in found:
            tree = to_tree(definition)
            tree["permissions"] = {}  # roles of this tenant mean nothing elsewhere
            for node in tree["nodes"]:
                config = node["config"]
                for role in ("assigneeRoleId", "reviewerRoleId"):
                    config.pop(role, None)
                for call in [config] if node["type"] == "invokeWorkflow" else config.get("tools") or [] \
                        if node["type"] == "aiAgent" else []:
                    call["automationId"] = REFERENCE + keys[UUID(str(call["automationId"])), int(call["version"])]
                    call["version"] = 0
            workflows[key] = tree
            info[key] = {"key": key, "name": version.automation_name, "description": definition.description or "",
                         "calls": sorted({keys[c] for c in definition.calls})}
        return workflows, info

    def _signing_key(self) -> tuple[UUID, Ed25519PrivateKey]:
        """The tenant's key; made on first use. The private part is only in the secret store."""
        t = TenantContext.require()
        self._db.scalar("select pg_advisory_xact_lock(hashtextextended(:k, 0))", k=f"signing-key:{t}")
        row = self._db.optional("select id, public_key from signing_key where tenant_id = :t", t=t)
        if row:
            seed = self._store.read(_place_of(t, row["id"]), 1)["seed"]
            return row["id"], Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed))
        key, key_id = Ed25519PrivateKey.generate(), uuid4()
        self._store.write(_place_of(t, key_id), {"seed": key.private_bytes_raw().hex()})
        self._db.execute("""
            insert into signing_key (tenant_id, id, public_key, created_by, created_at) values (:t, :id, :p, :u,
                  :now)""",
                         t=t, id=key_id, p=public_key(key), u=self._current_user.get().id, now=self._now())
        return key_id, key

    def own_fingerprint(self) -> str | None:
        """What others have to trust to install packages of this tenant."""
        self._access.require(Permission.PACKAGE_READ)
        own = self._db.scalar("select public_key from signing_key where tenant_id = :t", t=TenantContext.require())
        return fingerprint(own) if own else None


_INSTALLATION = """
    select i.id, i.package_id, i.version, i.prefix, i.project_id, i.workspace_id, u.email as installed_by,
          i.installed_at,
           i.updated_at
      from package_installation i join app_user u on u.id = i.installed_by where i.tenant_id = :t"""


def _place_of(tenant_id: UUID, key_id: UUID) -> str:
    return f"tenants/{tenant_id}/credentials/{key_id}"


def _reserved(package_id: str) -> None:
    if package_id.startswith("studio/"):
        raise bad_request("Ids that start with 'studio/' belong to the templates of the platform.")


def _unpacked(content: bytes) -> Package:
    try:
        return unpack(content)
    except PackageError as e:
        raise bad_request(str(e)) from None


def _checked(package: Package) -> dict[str, dict[str, Any]]:
    try:
        workflows = definitions(package)
        ordered(workflows)
    except (PackageError, KeyError, TypeError, AttributeError, ValueError) as e:
        raise bad_request(f"The workflows of the package are not usable: {e}") from None
    return workflows


def _summary(m: Mapping[str, Any], mark: str | None, versions: list[str], installations: int) -> PackageSummary:
    return PackageSummary(package_id=m["id"], version=m["version"], versions=versions, name=m["name"],
                          summary=m["summary"], publisher=m["publisher"], license=m["license"], fingerprint=mark,
                          workflows=len(m.get("workflows", [])), installations=installations)
