"""Creates executions for every trigger type."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from studio.configuration import ConfigurationLookup
from studio.connections import ConnectionDirectory
from studio.controlcenter import AutomationDirectory, AutomationRef, WorkflowVersion
from studio.documents import DocumentDirectory
from studio.identity import MemberDirectory, Permission, RoleDirectory
from studio.orchestration.api import ExecutionStatus
from studio.orchestration.internal.environment import EngineEnvironment
from studio.orchestration.internal.lifecycle import (
    EXECUTION_COLUMNS,
    Execution,
    ExecutionLifecycle,
    error_info,
    jsonb,
    to_execution,
)
from studio.orchestration.internal.tasks import EngineTasks
from studio.secrets import CredentialDirectory
from studio.shared import telemetry
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import bad_request
from studio.workflow import (
    ACTIVITIES,
    DataType,
    Node,
    WorkflowDefinition,
    check_inputs,
    content_hash,
    normalize,
    read_definition,
    validate,
)

TriggerType = Literal["MANUAL", "RERUN", "SCHEDULE", "QUEUE", "AUTOMATION_COMPLETED", "ALERT"]


@dataclass(frozen=True)
class Request:
    """``run_as_user_id`` is the member whose authority the execution runs with. ``trigger_key`` is
    unique per tenant: a second request with the same key returns the first execution."""

    automation_id: UUID
    version_number: int
    trigger_type: TriggerType
    run_as_user_id: UUID
    actor: Actor
    environment_id: UUID | None = None
    inputs: Mapping[str, Any] = field(default_factory=dict)
    priority: int = 50
    created_by: UUID | None = None
    trigger_id: UUID | None = None
    trigger_key: str | None = None
    work_item_id: UUID | None = None
    rerun_of: UUID | None = None
    chain_depth: int = 0


def plain_json(value: Any, what: str) -> Any:
    """A JSON value from a request, as the platform stores it."""
    try:
        return normalize(value)
    except ValueError as e:
        raise bad_request(f"{what} cannot be stored: {e}.") from None


class ExecutionFactory:
    """Takes new executions through CREATED and VALIDATING to QUEUED, or to FAILED with the reasons.

    Callers authorize the request first. This class checks that the execution may run: the published
    definition is intact, valid and executable, the inputs are acceptable, and the member it runs as
    may run it.
    """

    def __init__(self, db: Database, lifecycle: ExecutionLifecycle, tasks: EngineTasks, directory: AutomationDirectory,
                 configuration: ConfigurationLookup, roles: RoleDirectory, members: MemberDirectory,
                 credentials: CredentialDirectory, connections: ConnectionDirectory, documents: DocumentDirectory,
                 audit: AuditPublisher, most_open: int) -> None:
        self._db = db
        self._lifecycle = lifecycle
        self._tasks = tasks
        self._directory = directory
        self._configuration = configuration
        self._roles = roles
        self._members = members
        self._credentials = credentials
        self._connections = connections
        self._documents = documents
        self._audit = audit
        self._most_open = most_open

    def environment(self, snapshot: dict[str, Any], execution: Execution | None = None) -> EngineEnvironment:
        return EngineEnvironment(snapshot, self._directory, self._configuration, self._roles, self._credentials,
                                 self._connections, self._documents,
                                 (execution.workspace_id, execution.id) if execution else None)

    def create(self, r: Request) -> tuple[Execution, bool]:
        """The execution, and whether it is new (False: its trigger key was used before)."""
        assert self._db.in_transaction()
        automation = self._directory.automation(r.automation_id)
        version = self._directory.version(r.automation_id, r.version_number)
        if automation is None or version is None:
            raise LookupError(f"Automation {r.automation_id} has no version {r.version_number} with a workflow")
        tenant_id = TenantContext.require()
        created = self._db.optional(f"""
            insert into execution (tenant_id, workspace_id, automation_id, automation_version_id, version_number,
                                   definition_hash, environment_id, status, trigger_type, trigger_id, trigger_key,
                                   work_item_id, rerun_of, chain_depth, priority, inputs, run_as_user_id, created_by,
                                   created_at, updated_at, trace_parent)
            values (:t, :ws, :a, :v, :n, :h, :env, 'CREATED', :tt, :tid, :tkey, :wi, :rerun, :depth, :p,
                    cast(:in as jsonb), :run_as, :by, :now, :now, :trace)
            on conflict (tenant_id, trigger_key) do nothing
            returning {EXECUTION_COLUMNS}""", t=tenant_id, ws=automation.workspace_id, a=automation.id, v=version.id,
                                       n=version.version_number, h=version.definition_hash, env=r.environment_id,
                                       tt=r.trigger_type, tid=r.trigger_id, tkey=r.trigger_key, wi=r.work_item_id,
                                       rerun=r.rerun_of, depth=r.chain_depth, p=min(max(r.priority, 0), 100),
                                       run_as=r.run_as_user_id, by=r.created_by, now=self._lifecycle.now(),
                                       trace=telemetry.trace_parent(),
                                       **{"in": jsonb(plain_json(r.inputs, "The inputs"))})
        if created is None:
            existing = self._db.scalar("select id from execution where tenant_id = :t and trigger_key = :k",
                                       t=tenant_id, k=r.trigger_key)
            return self._lifecycle.get(existing), False
        e = to_execution(created)
        self._lifecycle.note(e, f"Created ({r.trigger_type.lower().replace('_', ' ')})", r.actor)
        self._audit.record(r.actor, "EXECUTION_CREATED", "execution", e.id, {
            "automationId": str(automation.id), "versionNumber": version.version_number, "triggerType": r.trigger_type,
            **({"triggerId": str(r.trigger_id)} if r.trigger_id else {}),
            **({"workItemId": str(r.work_item_id)} if r.work_item_id else {})})
        e = self._lifecycle.transition(e, ExecutionStatus.VALIDATING, "Checking the version, inputs and permissions")
        environment = self.environment({})
        problems = self._problems(e, automation, version, environment)
        self._db.execute("update execution set snapshot = cast(:s as jsonb) where id = :id",
                         s=jsonb(environment.snapshot), id=e.id)
        if problems:
            return self._lifecycle.finish(
                e, ExecutionStatus.FAILED, f"Validation failed: {problems[0]}",
                error={**error_info("ValidationFailed", problems[0]), "problems": problems}), True
        e = self._lifecycle.transition(e, ExecutionStatus.QUEUED, "Ready to run")
        self._tasks.request_by("ADVANCE", e.tenant_id, e.id, self._lifecycle.now(), e.priority)
        return e, True

    def _problems(self, e: Execution, automation: AutomationRef, version: WorkflowVersion,
                  environment: EngineEnvironment) -> list[str]:
        problems = []
        if automation.status != "ACTIVE":
            problems.append("The automation is archived.")
        if version.status != "PUBLISHED":
            problems.append(f"Version {version.version_number} is retired and cannot be run.")
        if e.environment_id:
            place = self._directory.environment(e.environment_id)
            if place is None or place.status != "ACTIVE":
                problems.append("The environment does not exist." if place is None else "The environment is archived.")
        runner = e.run_as_user_id
        if blocked := self.blocked(automation, version.version_number, e.environment_id, runner):
            problems.append(blocked)
        problems += self._not_accepted(automation, version.version_number, e.environment_id)
        if runner is None or not self._members.has(runner, Permission.EXECUTION_RUN, automation.workspace_id):
            problems.append("The member this execution runs as is not allowed to run this automation (execution:run).")
        definition = read_definition(version.definition)
        if content_hash(definition) != version.definition_hash:
            return [*problems, f"The stored definition of version {version.version_number} does not match its hash; it "
                               "may have been altered."]
        if errors := validate(definition, environment).errors:
            return problems + [f"Validation: {issue.message}" for issue in errors[:5]]
        problems += self._not_executable(definition, environment, e.environment_id, self._not_accepted_call)
        roles = definition.permissions.runner_role_ids
        if roles and runner and not any(self._members.holds_role(runner, r, automation.workspace_id) for r in roles):
            problems.append("The workflow may only be run by members of its runner roles.")
        if not problems and (failure := check_inputs(definition, e.inputs, environment, e.environment_id)):
            problems.append(failure.message)
        return problems

    def refused_inputs(self, version: WorkflowVersion, inputs: dict[str, Any], environment_id: UUID | None,
                       later: str | None, takes_a_result: bool = False) -> str | None:
        """Why a version would refuse these inputs. ``later``: the argument whose value exists only when the run
        starts: an item of a queue, or the result of another automation. What else is missing, such as a setting, can
        still be added before the first run."""
        definition = read_definition(version.definition)
        for a in definition.inputs:
            if takes_a_result and a.name == later and a.type not in (DataType.OBJECT, DataType.ANY):
                return f"'{a.name}' cannot take a result: it is {a.type.describe()}."
        failure = check_inputs(definition, inputs, self.environment({}), environment_id, later)
        return failure.message if failure and failure.code == "InvalidInput" else None

    def full(self) -> str | None:
        """Why the tenant cannot start more executions now: a trigger or a program that starts too many must not
        slow down everybody (ADR-0020)."""
        opened = self._db.scalar("""
            select count(*) from (select 1 from execution where tenant_id = :t and ended_at is null limit :most) x""",
                                 t=TenantContext.require(), most=self._most_open)
        return f"{self._most_open} executions are open already. New ones can start when some of them have ended." \
            if opened >= self._most_open else None

    def stopped(self, environment_id: UUID | None) -> str | None:
        """Why nothing new may start now, whatever it is. What runs already comes to its end."""
        if self._members.tenant_suspended():
            return "This tenant is suspended."
        place = self._directory.environment(environment_id) if environment_id else None
        return f"New executions are stopped in '{place.name}': {place.stopped_reason}" if place and place.stopped \
            else None

    def blocked(self, automation: AutomationRef, version_number: int, environment_id: UUID | None,
                runner: UUID | None) -> str | None:
        """Why the rules for environments (ADR-0017) do not let this version run now. The workflows it calls
        have fixed versions, so its release covers them."""
        if stopped := self.stopped(environment_id):
            return stopped
        place = self._directory.environment(environment_id) if environment_id else None
        if place is None:
            return "Every execution needs an environment here. Choose one." if environment_id is None \
                and self._directory.environment_required() else None
        if place.runner_role_ids and not (runner and any(
                self._members.holds_role(runner, role, automation.workspace_id) for role in place.runner_role_ids)):
            return f"Only members with certain roles may run automations in '{place.name}'."
        if place.release_required:
            live = self._directory.released_version(automation.id, place.id)
            if live != version_number:
                return (f"Version {version_number} of '{automation.name}' is not released for '{place.name}'. "
                        + (f"Released: version {live}." if live else "Ask for its release first."))
        return None

    def _not_accepted(self, automation: AutomationRef, version_number: int, environment_id: UUID | None) -> list[str]:
        """Migrated automations run in production only after somebody has accepted the version."""
        if not automation.acceptance_required or automation.accepted_version == version_number:
            return []
        place = self._directory.environment(environment_id) if environment_id else None
        if place and place.type != "PRODUCTION":
            return []
        return [f"'{automation.name}' was migrated, and version {version_number} has not been accepted. Until then it "
                "runs only in an environment that is not for production."]

    def _not_accepted_call(self, automation_id: UUID, version_number: int, environment_id: UUID | None) -> list[str]:
        automation = self._directory.automation(automation_id)
        return self._not_accepted(automation, version_number, environment_id) if automation else []

    @staticmethod
    def _not_executable(root: WorkflowDefinition, environment: EngineEnvironment, environment_id: UUID | None,
                        not_accepted: Callable[[UUID, int, UUID | None], list[str]]) -> list[str]:
        """Activities without a runtime and credentials that do not exist, in the workflow and every
        sub-workflow it calls."""
        problems, pending, seen = [], [root], set()
        while pending:
            definition = pending.pop()
            for call in definition.calls:
                if call not in seen:
                    seen.add(call)
                    problems += not_accepted(*call, environment_id)
                    if sub := environment.sub_workflow(*call):
                        pending.append(sub.definition)
            for node in definition.nodes:
                activity = ACTIVITIES[node.type or ""]
                if not activity.executable:
                    problems.append(f"'{node.display_name}' ({activity.label}) cannot run yet: {activity.runtime_note}")
                name = node.text("credential").strip()
                if name and environment.credential(name, environment_id) is None:
                    problems.append(f"'{node.display_name}': there is no credential '{name}' for this environment.")
                if node.type == "connectorOperation":
                    problems += ExecutionFactory._connection_problem(node, environment, environment_id)
                if node.type == "aiAgent":
                    found = environment.connection(name := node.text("connection"), environment_id)
                    if found is None or found["connector"] != "ai":
                        problems.append(f"'{node.display_name}': there is no enabled connection '{name}' to an AI "
                                        "model for this environment.")
                kind = node.text("documentType").strip()
                if node.type == "processDocument" and not environment.document_kinds(kind or None):
                    problems.append(f"'{node.display_name}': there is no document type" + (f" '{kind}'." if kind else
                                    "."))
        return problems

    @staticmethod
    def _connection_problem(node: Node, environment: EngineEnvironment, environment_id: UUID | None) -> list[str]:
        name = node.text("connection")
        connection = environment.connection(name, environment_id)
        if connection is None:
            return [f"'{node.display_name}': there is no enabled connection '{name}' for this environment."]
        if (connection["connector"], connection["version"]) != (
                node.text("connector"), node.integer("connectorVersion")):
            return [f"'{node.display_name}': the connection '{name}' is for {connection['connector']} version "
                    f"{connection['version']}, not {node.text('connector')} version "
                    f"{node.integer('connectorVersion')}."]
        return []
