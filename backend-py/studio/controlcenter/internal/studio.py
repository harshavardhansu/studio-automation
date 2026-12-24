"""The Studio's server side: one working draft per automation, validation, in-memory debug runs,
publishing immutable versions, comparison and export.

The backend is the source of truth: every definition the Studio sends is read into the canonical
form, validated here and stored in that form.
"""

import re
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from pydantic import Field, TypeAdapter

from studio.configuration import ConfigurationLookup
from studio.controlcenter.internal.automations import AutomationService, AutomationView, VersionView
from studio.controlcenter.internal.support import trim
from studio.identity import AccessControl, CurrentUserProvider, Permission, RoleDirectory
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import ApiError, bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, Timestamp, iso_instant
from studio.workflow import (
    ACTIVITIES_JSON,
    SCHEMA_VERSION,
    Comparison,
    DataType,
    InvalidDefinition,
    Options,
    SubWorkflow,
    Trace,
    ValidationIssue,
    WorkflowDefinition,
    compare,
    content_hash,
    pretty,
    read_definition,
    run,
    storage_json,
    to_tree,
    validate,
)
from studio.workflow.catalog import MAX_PARALLEL_BRANCHES, MAX_SWITCH_CASES
from studio.workflow.definition import MAX_BYTES, MAX_NODES
from studio.workflow.interpreter import DEBUG_LIMITS

# Identifies the working draft wherever a version id is accepted.
DRAFT = "draft"
_ISSUES = TypeAdapter(list[ValidationIssue])


class DraftView(ApiModel):
    """``saved`` is false while no draft exists; the definition is then a starting point taken from
    ``based_on`` ("starter" or "v<n>"). ``latest_version_hash`` shows whether there are unpublished changes."""

    automation_id: UUID
    saved: bool
    based_on: str | None = None
    definition: dict[str, Any]
    definition_hash: str
    version: int | None = None
    updated_at: Timestamp | None = None
    updated_by_email: str | None = None
    latest_version: int | None
    latest_version_hash: str | None
    issues: list[ValidationIssue]


class VersionDetail(ApiModel):
    version: VersionView
    definition: dict[str, Any] | None
    issues: list[ValidationIssue]


class Catalog(ApiModel):
    schema_version: str
    activities: list[dict[str, Any]]
    data_types: list[str]
    limits: dict[str, int]


class DebugRunView(ApiModel):
    definition_hash: str
    trace: Trace


class ComparisonView(ApiModel):
    from_: Annotated[str, Field(alias="from")]
    from_label: str
    to: str
    to_label: str
    result: Comparison


class StudioService:
    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 automations: AutomationService, configuration: ConfigurationLookup, roles: RoleDirectory) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._automations = automations
        self._configuration = configuration
        self._roles = roles

    def catalog(self) -> Catalog:
        return Catalog(schema_version=SCHEMA_VERSION, activities=ACTIVITIES_JSON, data_types=list(DataType), limits={
            "maxNodes": MAX_NODES, "maxBytes": MAX_BYTES, "maxParallelBranches": MAX_PARALLEL_BRANCHES,
            "maxSwitchCases": MAX_SWITCH_CASES, "debugMaxSteps": DEBUG_LIMITS.max_steps,
            "debugMaxMillis": DEBUG_LIMITS.max_seconds * 1000})

    # Draft

    def draft(self, automation_id: UUID) -> DraftView:
        with self._db.tx(readonly=True):
            self._automations.get(automation_id)
            return self._draft_view(automation_id)

    def _draft_view(self, automation_id: UUID) -> DraftView:
        latest = self._latest(automation_id)
        versions: dict[str, Any] = {"latest_version": latest and latest["number"],
                                    "latest_version_hash": latest and latest["hash"]}
        saved = self._db.optional("""
            select d.definition, d.definition_hash, d.version, d.updated_at, u.email as updated_by_email
              from workflow_draft d join app_user u on u.id = d.updated_by
             where d.tenant_id = :t and d.automation_id = :a""", t=TenantContext.require(), a=automation_id)
        if saved:
            definition = read_definition(saved.pop("definition"))
            return DraftView(automation_id=automation_id, saved=True, definition=to_tree(definition),
                             issues=self._issues(definition), **versions, **saved)
        if latest and latest["status"] != "RETIRED":
            definition, based_on = read_definition(latest["definition"]), f"v{latest['number']}"
        else:
            definition, based_on = WorkflowDefinition.starter(), "starter"
        return DraftView(automation_id=automation_id, saved=False, based_on=based_on, definition=to_tree(definition),
                         definition_hash=content_hash(definition), issues=self._issues(definition), **versions)

    def save_draft(self, automation_id: UUID, body: dict[str, Any], version: int | None) -> DraftView:
        """Saves the working draft; ``version`` is the one being replaced, None to create it.

        Drafts may be invalid (work in progress) but must be well-formed.
        """
        with self._db.tx():
            automation = self._manage(automation_id)
            if automation.status != "ACTIVE":
                raise conflict("The workflow of an archived automation cannot be changed.")
            definition = self._parse(body)
            user = self._current_user.get()
            values = {"a": automation_id, "s": definition.schema_version, "d": storage_json(definition),
                      "h": content_hash(definition), "u": user.id}
            if version is None:
                try:
                    self._db.execute("""
                        insert into workflow_draft (automation_id, tenant_id, schema_version, definition,
                                                    definition_hash, updated_by)
                        values (:a, :t, :s, cast(:d as jsonb), :h, :u)""", t=TenantContext.require(), **values)
                except UniqueViolation:
                    raise stale_version("The workflow draft") from None
            elif not self._db.execute("""
                    update workflow_draft
                       set schema_version = :s, definition = cast(:d as jsonb), definition_hash = :h, updated_by = :u,
                           updated_at = now(), version = version + 1
                     where automation_id = :a and version = :v""", v=version, **values):
                raise stale_version("The workflow draft")
            view = self._draft_view(automation_id)
            self._audit.record(user.actor, "WORKFLOW_DRAFT_SAVED", "automation", automation_id, {
                "definitionHash": values["h"], "nodes": len(definition.nodes),
                "errors": sum(i.is_error for i in view.issues)})
            return view

    def validate(self, automation_id: UUID, body: dict[str, Any]) -> list[ValidationIssue]:
        with self._db.tx(readonly=True):
            self._automations.get(automation_id)
            return self._issues(self._parse(body))

    # Debug runs

    def debug_run(self, automation_id: UUID, body: dict[str, Any] | None, source: str, inputs: dict[str, Any],
                  environment_id: UUID | None, breakpoints: frozenset[str], skip_breakpoint_hits: int) -> DebugRunView:
        """Runs a definition in memory and returns the step trace. Only the audit event is persisted."""
        with self._db.tx():
            self._manage(automation_id)
            definition = self._load(automation_id, source)[0] if body is None else self._parse(body)
            if definition.parameters:
                # Parameters read configuration values, which need their own permission.
                self._access.require(Permission.CONFIG_READ)
            if environment_id and not self._db.scalar(
                    "select exists (select 1 from environment where tenant_id = :t and id = :id)",
                    t=TenantContext.require(), id=environment_id):
                raise not_found("Environment")
            environment = _TenantEnvironment(self._db, self._access, self._configuration, self._roles)
            if errors := [e for e in validate(definition, environment).errors if e.code != "open-point"]:
                raise _invalid("Fix the validation errors before running the workflow.", errors)
            trace = run(definition, inputs, environment, Options(
                environment_id, breakpoints, skip_breakpoint_hits,
                about={"id": "debug-run", "startedAt": iso_instant(datetime.now(UTC))}))
            definition_hash = content_hash(definition)
            self._audit.record(self._current_user.get().actor, "WORKFLOW_DEBUG_RUN", "automation", automation_id, {
                "definitionHash": definition_hash, "status": trace.status, "steps": len(trace.steps),
                **({"environmentId": str(environment_id)} if environment_id else {}),
                **({"errorCode": trace.error.code} if trace.error else {})})
            return DebugRunView(definition_hash=definition_hash, trace=trace)

    # Versions

    def publish(self, automation_id: UUID, change_notes: str | None, draft_version: int) -> VersionView:
        """Publishes the saved draft as the next immutable version."""
        with self._db.tx():
            if self._manage(automation_id).status != "ACTIVE":
                raise conflict("Versions cannot be published for an archived automation.")
            # Publishing (and version numbering) happens one at a time per automation.
            self._db.one("select id from automation where id = :a for update", a=automation_id)
            draft = self._db.optional("""
                select definition, version from workflow_draft
                 where tenant_id = :t and automation_id = :a for update""", t=TenantContext.require(), a=automation_id)
            if draft is None:
                raise conflict("Save the workflow before publishing it.")
            if draft["version"] != draft_version:
                raise stale_version("The workflow draft")
            definition = read_definition(draft["definition"])
            if errors := [i for i in self._issues(definition) if i.is_error]:
                raise _invalid("The workflow has validation errors and cannot be published.", errors)
            definition_hash, latest = content_hash(definition), self._latest(automation_id)
            if latest and latest["hash"] == definition_hash:
                raise conflict(f"Nothing to publish: the draft is identical to version {latest['number']}.")
            number = self._db.scalar("""
                select coalesce(max(version_number), 0) + 1 from automation_version where automation_id = :a""",
                                     a=automation_id)
            user = self._current_user.get()
            version_id = self._db.scalar("""
                insert into automation_version (tenant_id, automation_id, version_number, status, change_notes,
                                                schema_version, definition, definition_hash, created_by)
                values (:t, :a, :n, 'PUBLISHED', :notes, :s, cast(:d as jsonb), :h, :by) returning id""",
                                         t=TenantContext.require(), a=automation_id, n=number,
                                         notes=trim(change_notes), s=definition.schema_version,
                                         d=storage_json(definition), h=definition_hash, by=user.id)
            self._audit.record(user.actor, "AUTOMATION_VERSION_PUBLISHED", "automation", automation_id, {
                "versionId": str(version_id), "versionNumber": number, "definitionHash": definition_hash})
            return self._automations.find_version(version_id)

    def version(self, automation_id: UUID, version_id: UUID) -> VersionDetail:
        with self._db.tx(readonly=True):
            self._automations.get(automation_id)
            version, definition = self._version(automation_id, version_id)
            return VersionDetail(version=version, definition=to_tree(definition) if definition else None,
                                 issues=self._issues(definition) if definition else [])

    def compare(self, automation_id: UUID, from_: str, to: str) -> ComparisonView:
        with self._db.tx(readonly=True):
            self._automations.get(automation_id)
            old, old_label = self._load(automation_id, from_)
            new, new_label = self._load(automation_id, to)
        return ComparisonView(from_=from_, from_label=old_label, to=to, to_label=new_label, result=compare(old, new))

    def export(self, automation_id: UUID, source: str) -> tuple[str, str]:
        """File name and canonical JSON."""
        with self._db.tx(readonly=True):
            automation = self._automations.get(automation_id)
            definition, label = self._load(automation_id, source)
        slug = re.sub(r"[^a-z0-9]+", "-", automation.name.lower()).strip("-") or "workflow"
        return f"{slug}-{label}.workflow.json", pretty(definition)

    # Helpers

    def _manage(self, automation_id: UUID) -> AutomationView:
        automation = self._automations.get(automation_id)
        self._access.require(Permission.AUTOMATION_MANAGE, automation.workspace_id)
        return automation

    def _issues(self, definition: WorkflowDefinition) -> list[ValidationIssue]:
        return validate(definition, _TenantEnvironment(self._db, self._access, self._configuration, self._roles)).issues

    @staticmethod
    def _parse(body: dict[str, Any]) -> WorkflowDefinition:
        try:
            return read_definition(body)
        except InvalidDefinition as e:
            raise ApiError(400, "invalid-definition", "Invalid workflow definition", str(e)) from None

    def _load(self, automation_id: UUID, source: str) -> tuple[WorkflowDefinition, str]:
        """The draft (saved, or its unsaved starting point) or a version, with its label."""
        if source == DRAFT:
            return read_definition(self._draft_view(automation_id).definition), DRAFT
        try:
            version_id = UUID(source)
        except ValueError:
            raise bad_request("Expected 'draft' or a version id.") from None
        version, definition = self._version(automation_id, version_id)
        if definition is None:
            raise conflict(f"Version {version.version_number} was registered before workflow definitions existed and "
                           "has no workflow.")
        return definition, f"v{version.version_number}"

    def _version(self, automation_id: UUID, version_id: UUID) -> tuple[VersionView, WorkflowDefinition | None]:
        version = self._automations.find_version(version_id)
        if version.automation_id != automation_id:
            raise not_found("Automation version")
        stored = self._db.scalar("select definition from automation_version where id = :id", id=version_id)
        return version, read_definition(stored) if stored else None

    def _latest(self, automation_id: UUID) -> dict[str, Any] | None:
        """The newest version that has a definition."""
        return self._db.optional("""
            select version_number as number, status, definition_hash as hash, definition from automation_version
             where tenant_id = :t and automation_id = :a and definition is not null
             order by version_number desc limit 1""", t=TenantContext.require(), a=automation_id)


def _invalid(detail: str, errors: list[ValidationIssue]) -> ApiError:
    return ApiError(422, "workflow-invalid", "Workflow is not valid", detail,
                    issues=_ISSUES.dump_python(errors, mode="json", by_alias=True))


class _TenantEnvironment:
    """Tenant data for validation and debug runs, seen with the current user's permissions."""

    def __init__(self, db: Database, access: AccessControl, configuration: ConfigurationLookup,
                 roles: RoleDirectory) -> None:
        self._db = db
        self._access = access
        self._found: dict[tuple[UUID, int], SubWorkflow | None] = {}
        self.configuration_key_exists = configuration.exists
        self.configuration_value = configuration.value
        self.role_exists = roles.role_exists

    def credential(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        return None  # debug runs stop before any activity that uses one

    def connection(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        return None  # as above

    def document(self, key: str, reference: Any) -> dict[str, Any]:
        raise ValueError("Debug runs have no documents")

    def document_kinds(self, key: str | None) -> list[dict[str, Any]]:
        return []

    def sub_workflow(self, automation_id: UUID, version_number: int) -> SubWorkflow | None:
        key = (automation_id, version_number)
        if key not in self._found:
            row = self._db.optional("""
                select a.workspace_id, a.name, v.definition
                  from automation_version v join automation a on a.id = v.automation_id
                 where v.tenant_id = :t and v.automation_id = :a and v.version_number = :n and v.status = 'PUBLISHED'
                   and v.definition is not null""", t=TenantContext.require(), a=automation_id, n=version_number)
            visible = row and self._access.has(Permission.AUTOMATION_READ, row["workspace_id"])
            self._found[key] = SubWorkflow(automation_id, row["name"], version_number,
                                           read_definition(row["definition"])) if row and visible else None
        return self._found[key]
