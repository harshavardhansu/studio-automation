"""Checks a workflow definition completely.

Covers structure, names, every expression (type-checked against the variables in scope), activity
settings, sub-workflow contracts and references to tenant data. A definition without ERROR issues
can be published and interpreted.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from studio.connectors import CONNECTORS
from studio.workflow import agents, catalog
from studio.workflow.catalog import ActivitySpec, FieldSpec
from studio.workflow.definition import Argument, Node, Variable, WorkflowDefinition
from studio.workflow.expressions import ExpressionError, compile_expression, text_hint
from studio.workflow.graph import Region, ValidationIssue, WorkflowGraph
from studio.workflow.values import DataType, java_text

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PORT = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
_CONFIG_KEY = re.compile(r"[a-z][a-z0-9._-]{0,127}")
_HEADER = re.compile(r"[A-Za-z0-9-]{1,100}")
_REFUSED_HEADERS = frozenset(["authorization", "cookie", "proxy-authorization", "host", "content-length",
                              "transfer-encoding", "connection"])
_DESKTOP_SELECTOR = re.compile(r"(?:id|name|type)=[^;=]+(?:;\s*(?:id|name|type)=[^;=]+)*")
# A computed part of a browser selector, such as tr:nth-child({{row}}).
SELECTOR_PART = re.compile(r"\{\{(.+?)\}\}")
_FILE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9 ._-]{0,99}")
_APPLICATION = re.compile(r"[a-z][a-z0-9-]{0,30}")
_DOCUMENT_TYPE = re.compile(r"[a-z][a-z0-9-]{0,39}")
RESERVED = frozenset([
    "true", "false", "null", "in", "as", "break", "const", "continue", "else", "for", "function", "if", "import",
    "let", "loop", "package", "namespace", "return", "var", "void", "while", "params", "value", "int", "uint",
    "double", "bool", "string", "bytes", "list", "map", "type", "dyn"])
MAX_SECONDS = 31_536_000
# About the run itself: its number and when it was created (UTC, such as 2026-01-31T08:00:00Z).
RUN_VALUES = ("id", "startedAt")

Scope = dict[str, DataType]


@dataclass(frozen=True)
class SubWorkflow:
    automation_id: UUID
    automation_name: str
    version_number: int
    definition: WorkflowDefinition


class WorkflowEnvironment(Protocol):
    """What validation and runs need to know about the tenant. Keeps this module free of database access."""

    def sub_workflow(self, automation_id: UUID, version_number: int) -> SubWorkflow | None:
        """A published version of another automation, if it exists and the caller may read it."""

    def configuration_key_exists(self, key: str) -> bool: ...

    def configuration_value(self, key: str, environment_id: UUID | None) -> tuple[Any] | None:
        """The value for an environment, falling back to the default; None when there is no value."""

    def role_exists(self, role_id: UUID) -> bool: ...

    def connection(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        """What a worker task needs to use a connection: ``{id, name, connector, version, config, pool,
        operationsPerMinute, credential}``. Never a secret."""

    def credential(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        """What a worker task needs to refer to a credential: ``{id, name, type, headerName,
        allowedHosts}``. Never its value."""

    def document(self, key: str, reference: Any) -> dict[str, Any]:
        """The document an activity works on: ``{id, name, mediaType, sha256}``. ``key`` names the step,
        which gets the same document in every replay. ValueError when there is none."""

    def document_kinds(self, key: str | None) -> list[dict[str, Any]]:
        """One document type, or all: ``{key, name, version, definition}``."""


class EmptyEnvironment:
    """An environment with nothing in it, for offline validation."""

    def sub_workflow(self, automation_id: UUID, version_number: int) -> SubWorkflow | None:
        return None

    def configuration_key_exists(self, key: str) -> bool:
        return False

    def configuration_value(self, key: str, environment_id: UUID | None) -> tuple[Any] | None:
        return None

    def role_exists(self, role_id: UUID) -> bool:
        return False

    def credential(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        return None

    def connection(self, name: str, environment_id: UUID | None) -> dict[str, Any] | None:
        return None

    def document(self, key: str, reference: Any) -> dict[str, Any]:
        raise ValueError("There are no documents here")

    def document_kinds(self, key: str | None) -> list[dict[str, Any]]:
        return []


@dataclass(frozen=True)
class Validation:
    """The issues found, plus the analysed graph (reused by the interpreter)."""

    issues: list[ValidationIssue]
    graph: WorkflowGraph

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.is_error]

    @property
    def valid(self) -> bool:
        return not self.errors


def validate(definition: WorkflowDefinition, environment: WorkflowEnvironment) -> Validation:
    graph = WorkflowGraph(definition)
    run = _Validator(definition, graph, environment)
    run.check_declarations()
    for node in graph.nodes.values():
        if graph.region_of(node.key):
            run.check_node(node)
    run.check_parallel_writes()
    return Validation([*graph.issues, *run.issues], graph)


def expected_statuses(text: str) -> list[str]:
    """Status codes and classes, for example ``200, 2xx``; empty when the text is not understood."""
    parts = [p.lower() for p in re.split(r"[,\s]+", text.strip()) if p]
    return parts if len(parts) <= 20 and all(re.fullmatch(r"[1-5](?:xx|[0-9]{2})", p) for p in parts) else []


def item_type(for_each: Node) -> DataType:
    name = for_each.text("itemType")
    return DataType(name) if name in DataType.__members__ else DataType.ANY


def input_scope(definition: WorkflowDefinition) -> Scope:
    """What initial values of variables may use: IN arguments, parameters, and run.* (unless something of
    the workflow is called 'run')."""
    names = {a.name for a in definition.arguments} | {v.name for v in definition.variables}
    return {**({} if "run" in names else {f"run.{name}": DataType.STRING for name in RUN_VALUES}),
            **{a.name or "": a.type for a in definition.inputs},
            **{f"params.{p.name}": p.type for p in definition.parameters}}


def scope_at(definition: WorkflowDefinition, graph: WorkflowGraph, node_id: str) -> Scope:
    """Variables visible at a node: arguments, variables, params.*, enclosing loop items and caught errors."""
    scope = input_scope(definition) | {v.name or "": v.type for v in definition.variables}
    region = graph.region_of(node_id)
    for r in reversed(region.enclosing if region else []):
        container = graph.nodes[r.container]
        if container.type == catalog.FOR_EACH and r.port == "body" and container.text("itemVariable").strip():
            scope[container.text("itemVariable")] = item_type(container)
        if container.type == catalog.TRY_CATCH and r.port == "catch" and container.text("errorVariable").strip():
            scope[container.text("errorVariable")] = DataType.OBJECT
    return scope


def parse_uuid(text: Any) -> UUID | None:
    try:
        return UUID(text) if isinstance(text, str) and len(text) == 36 else None
    except ValueError:
        return None


def _blank(value: Any) -> bool:
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


class _Validator:
    def __init__(self, definition: WorkflowDefinition, graph: WorkflowGraph, environment: WorkflowEnvironment) -> None:
        self.definition = definition
        self.graph = graph
        self.environment = environment
        self.issues: list[ValidationIssue] = []
        self.variables: dict[str, Variable] = {}
        self.out_arguments: dict[str, Argument] = {}
        self.credentials: set[str] = set()
        self.writes: dict[str, set[str]] = {}

    def error(self, code: str, message: str, node_id: str | None = None, field: str | None = None) -> None:
        self.issues.append(ValidationIssue("ERROR", code, message, node_id, field))

    def expression(self, source: str, scope: Mapping[str, DataType], expected: DataType | None, where: str,
                   node_id: str | None, field: str) -> None:
        try:
            found = compile_expression(source, scope).result_type
        except ExpressionError as e:
            hint = text_hint(source) if expected in (None, DataType.STRING, DataType.ANY) else ""
            self.error("invalid-expression", f"{where}: {e}{hint}", node_id, field)
            return
        if expected and not expected.accepts_static(found):
            self.error("type-mismatch", f"{where} must produce {expected.describe()} but produces {found.kind}.",
                       node_id, field)

    # Declarations

    def check_declarations(self) -> None:
        d = self.definition
        if len(d.description) > 4000:
            self.error("description-too-long", "The description may be at most 4000 characters.", field="description")
        names: set[str] = set()
        for a in d.arguments:
            if self.check_name(a.name, "argument", names, "arguments") and a.direction == "OUT":
                self.out_arguments[a.name or ""] = a
            self.check_argument(a)
        for v in d.variables:
            if self.check_name(v.name, "variable", names, "variables"):
                self.variables[v.name or ""] = v
        scope = input_scope(d)
        for v in d.variables:
            if v.initial_value.strip():
                self.expression(v.initial_value, scope, v.type, f"Initial value of variable '{v.name}'", None,
                                "variables")
        parameters: set[str] = set()
        for p in d.parameters:
            self.check_name(p.name, "parameter", parameters, "parameters")
            if p.config_key is None or not _CONFIG_KEY.fullmatch(p.config_key):
                self.error("invalid-config-key", f"Parameter '{p.name}' needs a configuration key (lowercase letters, "
                           "digits, '.', '_' or '-').", field="parameters")
            elif not self.environment.configuration_key_exists(p.config_key):
                self.issues.append(ValidationIssue(
                    "WARNING", "unknown-config-key", f"Parameter '{p.name}' refers to configuration key "
                    f"'{p.config_key}', which is not defined in this tenant's configuration yet.", None, "parameters"))
        for c in d.credentials:
            self.check_name(c.name, "credential", self.credentials, "credentials")
        timeout = d.settings.timeout_seconds
        if timeout is not None and not 1 <= timeout <= MAX_SECONDS:
            self.error("invalid-timeout", "The workflow timeout must be between 1 second and 365 days.",
                       field="settings")
        for role_id in d.permissions.runner_role_ids:
            if not self.environment.role_exists(role_id):
                self.error("unknown-role",
                           f"Permissions refer to a role that does not exist in this tenant ({role_id}).",
                           field="permissions")

    def check_argument(self, a: Argument) -> None:
        if a.direction == "IN" and a.default_value is not None:
            try:
                a.type.coerce(a.default_value)
            except ValueError as e:
                self.error("invalid-default", f"Default of argument '{a.name}': {e}.", field="arguments")
        if a.direction == "OUT" and (a.default_value is not None or a.constraint.strip()):
            self.error("out-argument-input-settings", f"OUT argument '{a.name}' cannot have a default value or "
                       "constraint; the End activity sets it.", field="arguments")
        if a.constraint.strip():
            self.expression(a.constraint, {"value": a.type}, DataType.BOOLEAN, f"Constraint of argument '{a.name}'",
                            None, "arguments")

    def check_name(self, name: str | None, what: str, seen: set[str], section: str) -> bool:
        if name is None or not IDENTIFIER.fullmatch(name):
            self.error("invalid-name", f"The {what} name '{java_text(name)}' must start with a letter or '_' and "
                       "contain only letters, digits or '_' (max 64).", field=section)
        elif name in RESERVED:
            self.error("reserved-name", f"'{name}' is a reserved word and cannot be used as a {what} name.",
                       field=section)
        elif name in seen:
            self.error("duplicate-name", f"The name '{name}' is declared more than once.", field=section)
        else:
            seen.add(name)
            return True
        return False

    # Activities

    def check_node(self, node: Node) -> None:
        spec = catalog.ACTIVITIES.get(node.type or "")
        if not spec:
            return
        for key in node.config:
            if key not in spec.fields:
                self.error("unknown-field", f"'{node.display_name}' has an unknown setting '{key}'.", node.id, key)
        if len(node.label) > 100:
            self.error("label-too-long", "Labels may be at most 100 characters.", node.id)
        self.check_error_policy(node, spec)
        scope = scope_at(self.definition, self.graph, node.key)
        for field in spec.fields.values():
            self.check_field(node, field, scope)
        match node.type:
            case catalog.END:
                self.check_end(node, scope)
            case catalog.SWITCH:
                self.check_switch(node, scope)
            case catalog.FOR_EACH:
                self.check_scoped_name(node, "itemVariable", scope)
            case catalog.TRY_CATCH:
                self.check_scoped_name(node, "errorVariable", scope)
            case catalog.INVOKE_WORKFLOW:
                self.check_invoke(node, scope)
            case catalog.HTTP_REQUEST:
                self.check_http(node)
            case catalog.DESKTOP_ACTIONS:
                self.check_desktop(node)
            case catalog.BROWSER_ACTIONS:
                self.check_browser(node)
            case catalog.OPEN_POINT:
                self.error("open-point", f"'{node.display_name}' is still to be done.", node.id, "note")
            case catalog.EXIT_LOOP | catalog.NEXT_ITEM:
                self.check_loop_exit(node)
            case catalog.CONNECTOR:
                self.check_connector(node, scope)
            case catalog.PROCESS_DOCUMENT:
                if (node.text("review") or "whenNeeded") != "never" and not node.text("reviewerRoleId").strip():
                    self.error("required", f"'{node.display_name}': Reviewer role is required, unless nobody reviews.",
                               node.id, "reviewerRoleId")
            case catalog.AI_AGENT:
                self.check_agent(node)
        region = self.graph.region_of(node.key)
        if node.type == catalog.END and region and any(
                self.graph.nodes[r.container].type == catalog.PARALLEL for r in region.enclosing):
            self.error("end-in-parallel", "End cannot be used inside a parallel branch; let the branch finish and end "
                       "after Parallel.", node.id)

    def check_field(self, node: Node, field: FieldSpec, scope: Scope) -> None:
        value = node.config.get(field.name)

        def error(code: str, message: str) -> None:
            self.error(code, message, node.id, field.name)

        if _blank(value):
            if field.required and field.default_value is None:
                error("required", f"'{node.display_name}': {field.label} is required.")
            return
        where = f"'{node.display_name}' {field.label}"
        match field.kind:
            case "EXPRESSION":
                if isinstance(value, str):
                    expected = DataType(field.expected_type) if field.expected_type else None
                    self.expression(value, scope, expected, where, node.id, field.name)
                else:
                    error("invalid-setting", f"{where} must be an expression (text).")
            case "TEXT" | "MULTILINE_TEXT":
                if not isinstance(value, str):
                    error("invalid-setting", f"{where} must be text.")
                elif len(value) > 4000:
                    error("too-long", f"{where} may be at most 4000 characters.")
            case "IDENTIFIER":
                if not isinstance(value, str) or not IDENTIFIER.fullmatch(value) or value in RESERVED:
                    error("invalid-name", f"{where} must be a valid name (letters, digits, '_'; not a reserved word).")
            case "VARIABLE_REF":
                self.check_variable_ref(node, field, value)
            case "INTEGER":
                low, high = {"maxIterations": (1, 100_000), "branches": (2, catalog.MAX_PARALLEL_BRANCHES),
                             "requestTimeoutSeconds": (1, 300), "maxTurns": (1, agents.MAX_TURNS),
                             "operationTimeoutSeconds": (1, 300)}.get(
                    field.name, (1, 2**31 - 1))
                number = node.integer(field.name)
                if number is None or not low <= number <= high:
                    error("out-of-range", f"{where} must be a whole number from {low} to {high}.")
            case "SELECT" | "DATA_TYPE":
                if value not in (field.options or []):
                    error("invalid-option" if field.kind == "SELECT" else "invalid-type",
                          f"{where} must be one of {java_text(field.options)}.")
            case "ASSIGNMENTS":
                self.check_assignments(node, field, value, scope)
            case "HEADERS":
                self.check_headers(node, field, value, scope)
            case "BROWSER_STEPS":
                self.check_steps(node, field, value, scope, catalog.BROWSER_STEPS)
            case "DESKTOP_STEPS":
                self.check_steps(node, field, value, scope, catalog.DESKTOP_STEPS)
            case "AI_CONNECTION_REF":
                if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
                    error("invalid-name", f"{where} must be the name of a connection.")
            case "DOCUMENT_TYPE_REF":
                if not isinstance(value, str) or not _DOCUMENT_TYPE.fullmatch(value):
                    error("invalid-reference", f"{where} must be the key of a document type.")
            case "AUTOMATION_REF":
                if not parse_uuid(value):
                    error("invalid-reference", f"{where} must reference an automation.")
            case "ROLE_REF":
                role_id = parse_uuid(value)
                if not role_id or not self.environment.role_exists(role_id):
                    error("unknown-role", f"{where} must be a role of this tenant.")
            case "CREDENTIAL_REF":
                if not isinstance(value, str) or value not in self.credentials:
                    error("unknown-credential", f"{where}: '{java_text(value)}' is not a credential declared on this "
                          "workflow.")
            # CASES and the mapping kinds are checked with the whole activity.

    def check_variable_ref(self, node: Node, field: FieldSpec, value: Any) -> None:
        where = f"'{node.display_name}' {field.label}"
        if not isinstance(value, str) or value not in self.variables:
            self.error("unknown-variable", f"{where}: '{java_text(value)}' is not a declared variable.", node.id,
                       field.name)
            return
        self.writes.setdefault(node.key, set()).add(value)
        required = {catalog.HTTP_REQUEST: DataType.OBJECT, catalog.BROWSER_ACTIONS: DataType.OBJECT,
                    catalog.DESKTOP_ACTIONS: DataType.OBJECT, catalog.CONNECTOR: DataType.OBJECT,
                    catalog.PROCESS_DOCUMENT: DataType.OBJECT, catalog.AI_AGENT: DataType.OBJECT,
                    catalog.HUMAN_APPROVAL: DataType.STRING}.get(node.type or "")
        if required and self.variables[value].type not in (required, DataType.ANY):
            self.error("variable-type", f"{where}: variable '{value}' must be {required} or ANY.", node.id, field.name)

    def check_assignments(self, node: Node, field: FieldSpec, value: Any, scope: Scope) -> None:
        if not isinstance(value, list):
            self.error("invalid-setting", f"'{node.display_name}' {field.label} must be a list of assignments.",
                       node.id, field.name)
            return
        for i, entry in enumerate(node.entries(field.name), 1):
            name, source = entry.get("variable"), entry.get("value")
            if not isinstance(name, str) or name not in self.variables:
                hint = (" Arguments, parameters, loop items and caught errors are read-only."
                        if isinstance(name, str) and name in scope else "")
                self.error("unknown-variable", f"'{node.display_name}' assignment {i}: '{java_text(name)}' is not a "
                           f"declared variable.{hint}", node.id, field.name)
                continue
            self.writes.setdefault(node.key, set()).add(name)
            if not isinstance(source, str) or not source.strip():
                self.error("required", f"'{node.display_name}' assignment {i} needs a value expression.", node.id,
                           field.name)
                continue
            self.expression(source, scope, self.variables[name].type,
                            f"'{node.display_name}' assignment to '{name}'", node.id, field.name)

    def check_steps(self, node: Node, field: FieldSpec, value: Any, scope: Scope,
                    actions: dict[str, catalog.StepSpec]) -> None:
        def error(code: str, message: str) -> None:
            self.error(code, message, node.id, field.name)

        where = f"'{node.display_name}'"
        if not isinstance(value, list):
            error("invalid-setting", f"{where} {field.label} must be a list of steps.")
            return
        if len(value) > catalog.MAX_STEPS:
            error("too-many-steps", f"{where} may have at most {catalog.MAX_STEPS} steps.")
        names: set[str] = set()
        for i, item in enumerate(value, 1):
            step = f"{where} step {i}"
            if not isinstance(item, dict):
                error("invalid-step", f"{step} is not a step.")
                continue
            action = item.get("action")
            needs = actions.get(action) if isinstance(action, str) else None
            if not needs:
                error("invalid-step", f"{step}: action must be one of {java_text(list(actions))}.")
                continue
            selector, source, name = item.get("selector"), item.get("value"), item.get("name")
            if needs.selector:
                if not isinstance(selector, str) or not selector.strip():
                    error("required", f"{step} ({action}) needs a selector.")
                elif len(selector) > 1000:
                    error("too-long", f"{step}: the selector may be at most 1000 characters.")
                elif field.kind == "DESKTOP_STEPS" and not _DESKTOP_SELECTOR.fullmatch(selector.strip()):
                    error("invalid-selector", f"{step}: selectors look like id=txtName or name=Save;type=Button.")
                elif field.kind == "BROWSER_STEPS":
                    for part in SELECTOR_PART.findall(selector):
                        self.expression(part, scope, None, f"{step} selector", node.id, field.name)
            if needs.value:
                if isinstance(source, str) and source.strip():
                    self.expression(source, scope, DataType.STRING, f"{step} value", node.id, field.name)
                else:
                    error("required", f"{step} ({action}) needs a value.")
            match needs.name:
                case "required" | "optional":
                    if not isinstance(name, str) or not IDENTIFIER.fullmatch(name):
                        if needs.name == "required" or name not in (None, ""):
                            error("invalid-name", f"{step}: the name must be a valid name (letters, digits, '_').")
                    elif needs.name == "required":
                        if name in names:
                            error("duplicate-name", f"{step}: '{name}' is extracted twice.")
                        names.add(name)
                case "file":
                    if not isinstance(name, str) or not _FILE_NAME.fullmatch(name):
                        error("invalid-name", f"{step}: the name must be a file name such as invoices.csv.")
                case "secret":
                    if name not in catalog.SECRET_FIELDS:
                        error("invalid-name",
                              f"{step}: the name must be one of {java_text(list(catalog.SECRET_FIELDS))}.")
                    if not node.text("credential").strip():
                        error("required", f"{step} ({action}) needs a credential on the activity.")

    def check_http(self, node: Node) -> None:
        if not _blank(node.config.get("body")) and (node.text("method").strip() or "GET") == "GET":
            self.error("invalid-setting", f"'{node.display_name}': a GET request cannot have a body.", node.id, "body")
        if (status := node.text("expectedStatus")).strip() and not expected_statuses(status):
            self.error("invalid-setting", f"'{node.display_name}' Expected status must be codes or classes such as "
                       "200, 404 or 2xx.", node.id, "expectedStatus")

    def check_connector(self, node: Node, scope: Scope) -> None:
        where = f"'{node.display_name}'"
        connector = CONNECTORS.get(node.text("connector"))
        if connector is None:
            if node.text("connector").strip():
                self.error("unknown-connector", f"{where}: there is no connector '{node.text('connector')}'.", node.id,
                           "connector")
            return
        version = node.integer("connectorVersion")
        if version is not None and version != connector.major:
            self.error("connector-version", f"{where}: version {version} of {connector.name} is not available; this "
                       f"platform has version {connector.major}.", node.id, "connectorVersion")
            return
        if (name := node.text("connection")).strip() and not IDENTIFIER.fullmatch(name):
            self.error("invalid-name", f"{where} Connection must be the name of a connection.", node.id, "connection")
        operation = connector.operations.get(node.text("operation"))
        if operation is None or operation.internal:
            if node.text("operation").strip():
                self.error("unknown-operation", f"{where}: {connector.name} has no operation "
                           f"'{node.text('operation')}'.", node.id, "operation")
            return
        inputs = node.mapping("inputs")
        for name, source in inputs.items():
            parameter = operation.inputs.get(name)
            if parameter is None:
                self.error("unknown-input", f"{where}: {operation.label} has no input '{name}'.", node.id, "inputs")
            elif parameter.literal:
                if len(source) > 20_000:
                    self.error("too-long", f"{where}: {parameter.label} may be at most 20000 characters.", node.id,
                               "inputs")
            elif source.strip():
                self.expression(source, scope, DataType(parameter.type), f"{where} {parameter.label}", node.id,
                                "inputs")
        for name, parameter in operation.inputs.items():
            if parameter.required and not inputs.get(name, "").strip():
                self.error("missing-input", f"{where}: {parameter.label} is required.", node.id, "inputs")

    def check_agent(self, node: Node) -> None:
        where = f"'{node.display_name}'"
        answers, tools = node.entries("answer"), node.entries("tools")
        def different(names: list[str], most: int) -> bool:
            return len(set(names)) == len(names) <= most and all(IDENTIFIER.fullmatch(n) for n in names)

        if not different([str(e.get("name") or "") for e in answers], agents.MAX_ANSWERS) or not all(
                e.get("type") in agents.ANSWER_TYPES for e in answers):
            self.error("invalid-answer", f"{where} Answer: give up to {agents.MAX_ANSWERS} values, each with a "
                       f"different name and one of the types {', '.join(agents.ANSWER_TYPES)}.", node.id, "answer")
        names = [str(e.get("name") or "") for e in tools]
        if not different(names, agents.MAX_TOOLS):
            self.error("invalid-tool", f"{where} Tools: give up to {agents.MAX_TOOLS} tools with different names of "
                       "letters, digits and '_'.", node.id, "tools")
        for tool, name in zip(tools, names, strict=True):
            target, version = parse_uuid(tool.get("automationId")), tool.get("version")
            sub = self.environment.sub_workflow(target, version) if target and isinstance(version, int) else None
            if sub is None:
                self.error("unknown-subworkflow", f"{where}: the workflow of the tool '{name}' is not published, is "
                           "retired, or is not visible to you.", node.id, "tools")
                continue
            if not str(tool.get("description") or "").strip():
                self.error("invalid-tool", f"{where}: say what the tool '{name}' does; the model chooses by it.",
                           node.id, "tools")
            if argument := agents.unusable_argument(sub.definition):
                self.error("invalid-tool", f"{where}: the tool '{name}' needs '{argument}', a list or object. A model "
                           "can fill in simple values only; give the argument a default.", node.id, "tools")
            if not tool.get("approval") and (changing := agents.change(sub.definition, self.environment)):
                self.error("needs-approval", f"{where}: the tool '{name}' may change something ('{changing}'), so a "
                           "person has to approve it.", node.id, "tools")
        if any(t.get("approval") for t in tools) and not node.text("approverRoleId").strip():
            self.error("required", f"{where}: Approver role is required for tools that need approval.", node.id,
                       "approverRoleId")

    def check_browser(self, node: Node) -> None:
        where, steps = f"'{node.display_name}'", node.entries("steps")
        begins, kept = node.text("startUrl").strip() != "", node.text("session").strip() != ""
        if not begins and not kept:
            self.error("required", f"{where}: Start URL is required, unless the browser was kept open under a name.",
                       node.id, "startUrl")
        if not steps and not begins:
            self.error("required", f"{where}: Steps is required.", node.id, "steps")
        if any(s.get("action") == "close" for s in steps[:-1]):
            self.error("invalid-step", f"{where}: 'close' must be the last step.", node.id, "steps")

    def check_loop_exit(self, node: Node) -> None:
        region = self.graph.region_of(node.key)
        for r in region.enclosing if region else []:
            container = self.graph.nodes[r.container].type
            if container in (catalog.FOR_EACH, catalog.WHILE):
                return
            if container == catalog.PARALLEL:
                break
        self.error("outside-loop", f"'{node.display_name}' must stand inside a For each or While"
                   " (a parallel branch cannot leave a loop around it).", node.id)

    def check_desktop(self, node: Node) -> None:
        if (name := node.text("application")).strip() and not _APPLICATION.fullmatch(name):
            self.error("invalid-name", f"'{node.display_name}' Application must be 1-31 lowercase letters, digits or "
                       "'-', starting with a letter.", node.id, "application")

    def check_headers(self, node: Node, field: FieldSpec, value: Any, scope: Scope) -> None:
        def error(code: str, message: str) -> None:
            self.error(code, f"'{node.display_name}'{message}", node.id, field.name)

        if not isinstance(value, list):
            error("invalid-setting", f" {field.label} must be a list of headers.")
            return
        for header in node.entries(field.name):
            name, source = header.get("name"), header.get("value")
            if not isinstance(name, str) or not _HEADER.fullmatch(name):
                error("invalid-header", ": header names may contain letters, digits and '-'.")
            elif name.lower() in _REFUSED_HEADERS:
                error("header-secret", f": '{name}' cannot be set here. Use a credential for authentication; the "
                      "others are set by the request itself.")
            elif isinstance(source, str):
                self.expression(source, scope, DataType.STRING, f"Header '{name}'", node.id, field.name)
            else:
                error("required", f": header '{name}' needs a value.")

    def check_end(self, node: Node, scope: Scope) -> None:
        outputs = node.mapping("outputs")
        for name in outputs:
            if name not in self.out_arguments:
                self.error("unknown-output", f"'{node.display_name}' sets '{name}', which is not an OUT argument.",
                           node.id, "outputs")
        for name, out in self.out_arguments.items():
            source = outputs.get(name, "")
            if source.strip():
                self.expression(source, scope, out.type, f"Output '{name}'", node.id, "outputs")
            elif out.required:
                self.error("missing-output", f"'{node.display_name}' must set the required OUT argument '{name}'.",
                           node.id, "outputs")

    def check_switch(self, node: Node, scope: Scope) -> None:
        def error(code: str, message: str) -> None:
            self.error(code, message, node.id, "cases")

        value, cases, where = node.text("value"), node.entries("cases"), f"'{node.display_name}'"
        if len(cases) > catalog.MAX_SWITCH_CASES:
            error("too-many-cases", f"A Switch may have at most {catalog.MAX_SWITCH_CASES} cases.")
        seen: set[str] = set()
        for i, case in enumerate(cases, 1):
            port, match = case.get("port"), case.get("match")
            if not isinstance(port, str) or not _PORT.fullmatch(port) or port == "default":
                error("invalid-case", f"{where} case {i} needs an output name (letters, digits, '-' or '_'; not "
                      "'default').")
                continue
            if port in seen:
                error("duplicate-case", f"{where} has two cases named '{port}'.")
            seen.add(port)
            if not isinstance(match, str) or not match.strip():
                error("required", f"{where} case '{port}' needs a match expression.")
            elif value.strip():
                # Compiled as "value == match" so incomparable types are caught at design time.
                self.expression(f"({value}) == ({match})", scope, DataType.BOOLEAN, f"{where} case '{port}'", node.id,
                                "cases")

    def check_scoped_name(self, node: Node, field: str, scope: Scope) -> None:
        name = node.text(field)
        if name.strip() and (name in scope or name in self.out_arguments):
            self.error("shadowed-name", f"'{node.display_name}': the name '{name}' is already used by an argument, "
                       "variable or enclosing activity.", node.id, field)

    def check_invoke(self, node: Node, scope: Scope) -> None:
        target, version = parse_uuid(node.text("automationId")), node.integer("version")
        if target is None or version is None or not 1 <= version < 2**31:
            return  # reported by the field checks
        where = f"'{node.display_name}'"
        sub = self.environment.sub_workflow(target, version)
        if sub is None:
            self.error("unknown-subworkflow",
                       f"{where}: version {version} of the selected automation is not published, "
                       "is retired, or is not visible to you.", node.id, "version")
            return
        accepted = {a.name or "": a for a in sub.definition.inputs}
        returned = {a.name or "": a for a in sub.definition.outputs}
        inputs = node.mapping("inputs")
        for name, source in inputs.items():
            argument = accepted.get(name)
            if argument is None:
                self.error("unknown-input", f"{where}: '{sub.automation_name}' v{version} has no IN argument '{name}'.",
                           node.id, "inputs")
            elif not source.strip():
                self.error("required", f"{where}: input '{name}' needs an expression.", node.id, "inputs")
            else:
                self.expression(source, scope, argument.type, f"Input '{name}'", node.id, "inputs")
        for name, argument in accepted.items():
            if argument.required and argument.default_value is None and name not in inputs:
                self.error("missing-input", f"{where} must supply the required input '{name}'.", node.id, "inputs")
        for name, out_name in node.mapping("outputs").items():
            variable, out = self.variables.get(name), returned.get(out_name)
            if variable is None:
                self.error("unknown-variable", f"{where}: '{name}' is not a declared variable.", node.id, "outputs")
            elif out is None:
                self.error("unknown-output", f"{where}: the sub-workflow has no OUT argument '{out_name}'.", node.id,
                           "outputs")
            else:
                self.writes.setdefault(node.key, set()).add(name)
                if not _compatible(variable.type, out.type):
                    self.error("type-mismatch", f"{where}: OUT argument '{out.name}' is {out.type} but variable "
                               f"'{name}' is {variable.type}.", node.id, "outputs")

    def check_error_policy(self, node: Node, spec: ActivitySpec) -> None:
        policy = node.error_policy
        if not policy:
            return
        if policy.timeout_seconds is not None:
            if not spec.supports_timeout:
                self.error("timeout-not-supported", f"{spec.label} does not support a timeout.", node.id, "errorPolicy")
            elif not 1 <= policy.timeout_seconds <= MAX_SECONDS:
                self.error("invalid-timeout", "Timeout must be between 1 second and 365 days.", node.id, "errorPolicy")
        if retry := policy.retry:
            if not spec.supports_retry:
                self.error("retry-not-supported", f"{spec.label} does not support retries.", node.id, "errorPolicy")
            elif not (1 <= retry.max_attempts <= 10 and 0 <= retry.initial_interval_seconds <= 3600
                      and 1 <= retry.backoff_coefficient <= 10):
                self.error("invalid-retry", "Retry needs 1–10 attempts, an interval of 0–3600 seconds and a backoff "  # noqa: RUF001
                           "coefficient of 1–10.", node.id, "errorPolicy")  # noqa: RUF001

    def check_parallel_writes(self) -> None:
        """A variable may be set in only one branch of a Parallel, so results do not depend on timing."""
        for node in self.graph.nodes.values():
            if node.type != catalog.PARALLEL:
                continue
            writers: dict[str, str] = {}
            reported: set[str] = set()
            for port in catalog.ports(node):
                branch = self.graph.region_for(node.key, port.name)
                if branch is None:
                    continue
                for variable in sorted(self._written_in(branch)):
                    if writers.setdefault(variable, port.name) != port.name and variable not in reported:
                        reported.add(variable)
                        self.error("parallel-write-conflict",
                                   f"Variable '{variable}' is set in more than one branch of "
                                   f"'{node.display_name}'. Set it in one branch only, or after the branches finish.",
                                   node.id)

    def _written_in(self, branch: Region) -> set[str]:
        written: set[str] = set()
        for node_id, variables in self.writes.items():
            region = self.graph.region_of(node_id)
            if region and region.within(branch):
                written |= variables
        return written


def _compatible(to: DataType, found: DataType) -> bool:
    return to is found or DataType.ANY in (to, found) or (to is DataType.NUMBER and found is DataType.INTEGER)
