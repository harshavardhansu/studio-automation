"""Does the migrated workflow do what the bot did? Test cases with expected results, their executions, and the
comparison (ADR-0016). Expected results come from people or from recorded runs of the bot, never from the
platform, and count for acceptance only once somebody responsible has agreed."""

import csv
import io
import math
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from studio.controlcenter import AutomationDirectory
from studio.identity import CurrentUserProvider, Permission
from studio.migration.internal.a360 import Action, actions
from studio.migration.internal.converter import literal_or_expression, plain
from studio.migration.internal.projects import MigrationService, encoded
from studio.orchestration import ExecutionFinished, ExecutionResult, ExecutionRunner, ExecutionStatus
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, Timestamp
from studio.shared.words import many
from studio.workflow import DataType, normalize

MAX_CASES = 1000
Origin = Literal["ORIGINAL_RUN", "SPECIFICATION", "GENERATED"]


class Expected(ApiModel):
    """What the bot does. ``outputs`` have to be equal; of those in ``contains``, only this part of the text is
    fixed, for example when it includes the time. ``error``: text its error message contains. ``max_seconds``:
    longer is a difference."""

    status: Literal["SUCCEEDED", "FAILED"]
    outputs: Annotated[dict[str, Any], Field(default_factory=dict)]
    contains: Annotated[dict[str, str], Field(default_factory=dict)]
    error: str = ""
    max_seconds: float | None = None


class CaseInput(ApiModel):
    """Inputs and outputs have the names they have in the bot."""

    name: str
    origin: Origin = "SPECIFICATION"
    inputs: Annotated[dict[str, Any], Field(default_factory=dict)]
    expected: Expected | None = None
    active: bool = True


class CaseUpdate(CaseInput):
    version: int


class Difference(ApiModel):
    what: str
    expected: Any
    actual: Any


class RunView(ApiModel):
    id: UUID
    case_id: UUID
    version_number: int
    execution_id: UUID
    agreed: bool
    expected: Expected | None
    outcome: dict[str, Any] | None
    differences: list[Difference] | None
    passed: bool | None
    created_by: str
    created_at: Timestamp
    finished_at: Timestamp | None


class CaseView(CaseInput):
    id: UUID
    agreed_by: str | None
    agreed_at: Timestamp | None
    created_by: str
    updated_at: Timestamp
    version: int
    last_run: RunView | None


def compare(expected: Expected, result: ExecutionResult) -> list[Difference]:
    """Where an execution differs from what was expected."""
    found = []
    status = "SUCCEEDED" if result.status == ExecutionStatus.SUCCEEDED else "FAILED" if result.status in (
        ExecutionStatus.FAILED, ExecutionStatus.TIMED_OUT) else result.status.value
    message = str((result.error or {}).get("message") or "")
    if status != expected.status:
        found.append(
            Difference(what="result", expected=expected.status, actual=status + (f": {message}" if message else ""))
        )
    elif expected.error and expected.error.lower() not in message.lower():
        found.append(Difference(what="error message", expected=expected.error, actual=message))
    outputs = result.outputs or {}
    if status == "SUCCEEDED":
        found += [Difference(what=f"output {name}", expected=value, actual=outputs.get(name))
                  for name, value in expected.outputs.items() if not same(value, outputs.get(name))]
    if status == "SUCCEEDED":
        found += [
            Difference(what=f"output {name}", expected=f"… {part} …", actual=outputs.get(name))
            for name, part in expected.contains.items()
            if part not in str(outputs.get(name))
        ]
    if expected.max_seconds is not None and result.seconds is not None and result.seconds > expected.max_seconds:
        found.append(
            Difference(what="duration in seconds", expected=expected.max_seconds, actual=round(result.seconds, 1))
        )
    return found


def same(a: Any, b: Any) -> bool:
    """Equal, apart from the way numbers and line ends are written."""
    numbers = [x for x in (a, b) if isinstance(x, int | float) and not isinstance(x, bool)]
    if len(numbers) == 2:
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    if isinstance(a, str) and isinstance(b, str):
        return a.replace("\r\n", "\n") == b.replace("\r\n", "\n")
    return type(a) is type(b) and bool(a == b)


def generated(content: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Inputs worth trying: the defaults, empty and border values, and both sides of every condition that compares an
    input with a fixed value. What the bot does with them has to be found out with the bot."""
    inputs = {str(v["name"]): v for v in content.get("variables") or [] if v.get("input") and v.get("name")
              and v.get("type") in ("STRING", "NUMBER", "BOOLEAN")}
    cases: list[tuple[str, dict[str, Any]]] = [("Default values", {})]
    for name, v in inputs.items():
        default = plain(v.get("defaultValue") or {"type": v["type"]})
        borders: dict[str, list[Any]] = {"STRING": [""], "NUMBER": [0.0, -1.0], "BOOLEAN": [True, False]}
        tried = borders[v["type"]]
        cases += [(f"{name} = {_shown(value)}", {name: value}) for value in tried if value != default]
    for variable, kind, value in _compared(actions(content), set(inputs)):
        if kind == "NUMBER":
            try:
                limit = float(value)
            except ValueError:
                continue
            cases += [(f"{variable} = {_shown(n)}", {variable: n}) for n in (limit - 1, limit, limit + 1)]
        elif kind == "STRING":
            cases += [(f"{variable} = {_shown(value)}", {variable: value})]
    unique: dict[str, tuple[str, dict[str, Any]]] = {}
    for name, given in cases:
        unique.setdefault(encoded(given), (name, given))
    return list(unique.values())[:50]


def _shown(value: Any) -> str:
    return "empty" if value == "" else str(value).lower() if isinstance(value, bool) else f"{value:g}" if isinstance(
        value, float) else str(value)[:60]


def _compared(found: list[Action], inputs: set[str]) -> list[tuple[str, str, str]]:
    result = []
    for top in found:
        for action in top.every():
            attribute = action.attribute("condition")
            parts = {a.get("name"): a.get("value") or {} for a in attribute.get("attributes") or []}
            variable = literal_or_expression(parts.get("variable", {})).strip("$")
            value = parts.get("value", {})
            if variable in inputs and value.get("expression") is None and value.get("type") in ("STRING", "NUMBER"):
                result.append((variable, str(value["type"]), literal_or_expression(value)))
    return result


class EquivalenceService:
    def __init__(self, db: Database, clock: Callable[[], datetime], current_user: CurrentUserProvider,
                 migrations: MigrationService, directory: AutomationDirectory, runner: ExecutionRunner,
                 events: EventBus) -> None:
        self._db = db
        self._clock = clock
        self._current_user = current_user
        self._migrations = migrations
        self._directory = directory
        self._runner = runner
        events.subscribe(ExecutionFinished, lambda e: self._finished(e.execution_id))

    # Cases

    def cases(self, bot_id: UUID) -> list[CaseView]:
        with self._db.tx(readonly=True):
            self._migrations.bot(bot_id, Permission.MIGRATION_READ)
            runs = {r["case_id"]: RunView(**r) for r in self._db.all("""
                select distinct on (case_id) id, case_id, version_number, execution_id, agreed, expected, outcome,
                       differences, passed, created_by, created_at, finished_at
                  from migration_run where tenant_id = :t and bot_id = :b order by case_id, created_at desc""",
                                                                     t=TenantContext.require(), b=bot_id)}
            return [CaseView(**r, last_run=runs.get(r["id"])) for r in self._db.all("""
                select id, name, origin, inputs, expected, active, agreed_by, agreed_at, created_by, updated_at, version
                  from migration_case where tenant_id = :t and bot_id = :b order by created_at, id""",
                                                                                   t=TenantContext.require(), b=bot_id)]

    def add(self, bot_id: UUID, cases: list[CaseInput]) -> int:
        """Adds cases that are not there yet; the same name and inputs are the same case."""
        with self._db.tx():
            row, _ = self._migrations.bot(bot_id, Permission.MIGRATION_MANAGE, lock=True)
            return self._add(row, cases)

    def _add(self, row: Row, cases: list[CaseInput]) -> int:
        t, now, by = TenantContext.require(), self._clock(), self._current_user.get().email
        known = {encoded(r["inputs"]) for r in self._db.all(
            "select inputs from migration_case where tenant_id = :t and bot_id = :b", t=t, b=row["id"])}
        added = 0
        for case in cases:
            values = self._checked(row, case)
            if values["inputs"] in known:
                continue
            known.add(values["inputs"])
            added += 1
            if len(known) > MAX_CASES:
                raise bad_request(f"A bot may have at most {MAX_CASES} tests.")
            self._db.execute("""
                insert into migration_case (tenant_id, bot_id, name, origin, inputs, expected, active, created_by,
                                            created_at, updated_at)
                values (:t, :b, :name, :origin, cast(:inputs as jsonb), cast(:expected as jsonb), :active, :by, :now,
                        :now)""", t=t, b=row["id"], by=by, now=now, **values)
        if added:
            self._migrations.record(row["project_id"], row["id"], "TESTS_ADDED", f"{many(added, 'test')} added")
        return added

    def generate(self, bot_id: UUID) -> int:
        with self._db.tx():
            row, _ = self._migrations.bot(bot_id, Permission.MIGRATION_MANAGE, lock=True)
            return self._add(row, [CaseInput(name=name, origin="GENERATED", inputs=given)
                                   for name, given in generated(row["content"])])

    def import_runs(self, bot_id: UUID, content: str) -> int:
        """Recorded runs of the original as CSV: ``name``, ``in.<input>``, ``out.<output>``, and optionally ``status``,
        ``error`` and ``seconds``. Every line becomes a case."""
        with self._db.tx():
            row, _ = self._migrations.bot(bot_id, Permission.MIGRATION_MANAGE, lock=True)
            types = {**{f"in.{k}": v[1] for k, v in row["interface"]["inputs"].items()},
                     **{f"out.{k}": v[1] for k, v in row["interface"]["outputs"].items()}}
            first = content.lstrip("\ufeff").partition("\n")[0]
            reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff"), newline=""),
                                    delimiter=max(",;\t", key=first.count))
            unknown = [c for c in reader.fieldnames or [] if c not in types and c not in (
                "name", "status", "error", "seconds")]
            if not reader.fieldnames or unknown:
                raise bad_request(
                    "The first line must name the columns: name, status, error, seconds, "
                    + ", ".join(types)
                    + (f". Unknown: {', '.join(map(str, unknown[:5]))}" if unknown else ".")
                )
            cases = []
            try:
                for number, line in enumerate(reader, 1):
                    if number > MAX_CASES:
                        raise bad_request(f"A file may have at most {MAX_CASES} runs.")
                    cases.append(_recorded(line, types, number))
            except csv.Error as e:
                raise bad_request(f"The file is not valid CSV: {e}.") from None
            return self._add(row, cases)

    def update(self, case_id: UUID, r: CaseUpdate) -> None:
        """A different expected result has to be agreed on again."""
        with self._db.tx():
            case, row = self._case(case_id, Permission.MIGRATION_MANAGE)
            values = self._checked(row, r)
            if not self._db.execute("""
                    update migration_case
                       set name = :name, origin = :origin, active = :active, updated_at = :now, version = version + 1,
                           agreed_by = case when inputs = cast(:inputs as jsonb)
                               and expected is not distinct from cast(:expected as jsonb) then agreed_by end,
                           agreed_at = case when inputs = cast(:inputs as jsonb)
                               and expected is not distinct from cast(:expected as jsonb) then agreed_at end,
                           inputs = cast(:inputs as jsonb), expected = cast(:expected as jsonb)
                     where id = :id and version = :v""", id=case["id"], v=r.version, now=self._clock(), **values):
                raise stale_version("The test")
            self._migrations.record(row["project_id"], row["id"], "TEST_CHANGED", f"Test '{r.name.strip()}' changed")

    def delete(self, case_id: UUID) -> None:
        with self._db.tx():
            case, row = self._case(case_id, Permission.MIGRATION_MANAGE)
            if self._db.scalar("select 1 from migration_run where case_id = :c limit 1", c=case_id):
                raise conflict("The test has run already, and its results are kept. Switch it off instead.")
            self._db.execute("delete from migration_case where id = :id", id=case_id)
            self._migrations.record(row["project_id"], row["id"], "TEST_DELETED", f"Test '{case['name']}' deleted")

    def agree(self, case_ids: list[UUID], agreed: bool) -> None:
        """Somebody responsible confirms that this is what the bot does, or takes it back."""
        with self._db.tx():
            user = self._current_user.get()
            for case_id in case_ids:
                case, row = self._case(case_id, Permission.MIGRATION_ACCEPT)
                if agreed and case["expected"] is None:
                    raise conflict(f"The test '{case['name']}' has no expected result yet.")
                self._db.execute("""
                    update migration_case set agreed_by = :by, agreed_at = :at, version = version + 1 where id = :id""",
                                 by=user.email if agreed else None, at=self._clock() if agreed else None, id=case_id)
                self._migrations.record(row["project_id"], row["id"], "TEST_AGREED" if agreed else "TEST_DISPUTED",
                                        f"Expected result of '{case['name']}' " + ("agreed" if agreed else
                                                                                   "no longer agreed"))

    def _case(self, case_id: UUID, permission: Permission) -> tuple[Row, Row]:
        case = self._db.optional("select * from migration_case where tenant_id = :t and id = :id for update",
                                 t=TenantContext.require(), id=case_id)
        if case is None:
            raise not_found("Test")
        return case, self._migrations.bot(case["bot_id"], permission)[0]

    @staticmethod
    def _checked(row: Row, case: CaseInput) -> dict[str, Any]:
        interface = row["interface"]
        given, outputs = case.inputs, {**case.expected.outputs, **case.expected.contains} if case.expected else {}
        for what, names, known in (("input", given, interface["inputs"]), ("output", outputs, interface["outputs"])):
            for name, value in names.items():
                if name not in known:
                    raise bad_request(f"The bot has no {what} '{name}'.")
                try:
                    DataType(known[name][1]).coerce(normalize(value))
                except ValueError as e:
                    raise bad_request(f"The {what} '{name}' of '{case.name}': {e}.") from None
        if not 1 <= len(case.name.strip()) <= 200:
            raise bad_request("A test needs a name of at most 200 characters.")
        if case.expected and case.expected.status == "FAILED" and outputs:
            raise bad_request("A run that fails has no outputs.")
        return {"name": case.name.strip(), "origin": case.origin, "active": case.active, "inputs": encoded(given),
                "expected": encoded(case.expected.model_dump(mode="json", by_alias=True)) if case.expected else None}

    # Runs

    def run(self, bot_id: UUID, environment_id: UUID, case_ids: list[UUID] | None) -> int:
        """Starts the newest published version once for every case, outside production."""
        with self._db.tx():
            row, _ = self._migrations.bot(bot_id, Permission.MIGRATION_MANAGE)
            version = self._directory.latest_published_version(row["automation_id"]) if row["automation_id"] else None
            if version is None:
                raise conflict("Convert the bot and publish its automation first.")
            place = self._directory.environment(environment_id)
            if place is None:
                raise not_found("Environment")
            if place.type == "PRODUCTION":
                raise conflict("Migration tests do not run in production.")
            t, by = TenantContext.require(), self._current_user.get().email
            cases = self._db.all("""
                select id, inputs, expected, agreed_at from migration_case
                 where tenant_id = :t and bot_id = :b and active and (cast(:ids as uuid[]) is null or id = any(:ids))
                 order by created_at, id""", t=t, b=bot_id, ids=case_ids)
            if not cases:
                raise conflict("There are no tests to run.")
        for case in cases:
            # One transaction each, so many cases do not hold locks for long.
            with self._db.tx():
                names = row["interface"]["inputs"]
                execution_id = self._runner.launch(row["automation_id"], version, environment_id,
                                                   {names[k][0]: v for k, v in case["inputs"].items()})
                self._db.execute(
                    """
                    insert into migration_run (tenant_id, bot_id, case_id, version_number, execution_id, agreed,
                                               expected, created_by, created_at)
                    values (:t, :b, :c, :v, :e, :agreed, cast(:expected as jsonb), :by, :now)""",
                    t=t,
                    b=bot_id,
                    c=case["id"],
                    v=version,
                    e=execution_id,
                    agreed=case["agreed_at"] is not None,
                    expected=encoded(case["expected"]) if case["expected"] else None,
                    by=by,
                    now=self._clock(),
                )
                self._finished(execution_id)  # it may have been refused at once
        with self._db.tx():
            self._migrations.record(row["project_id"], bot_id, "TESTS_STARTED",
                                    f"{many(len(cases), 'test')} started with version {version}")
        return len(cases)

    def _finished(self, execution_id: UUID) -> None:
        run = self._db.optional("""
            select r.id, r.expected, b.interface from migration_run r join migration_bot b on b.id = r.bot_id
             where r.tenant_id = :t and r.execution_id = :e and r.passed is null for update of r""",
                                t=TenantContext.require(), e=execution_id)
        if run is None:
            return
        result = self._runner.outcome(execution_id)
        if not result.status.terminal:
            return
        there = {name: k for k, (name, _) in run["interface"]["outputs"].items()}
        outputs = {there.get(k, k): v for k, v in (result.outputs or {}).items()}
        result = ExecutionResult(result.execution_id, result.status, outputs, result.error, result.seconds)
        differences = compare(Expected(**run["expected"]), result) if run["expected"] else [
            Difference(what="expected result", expected=None, actual="none was given, so there is nothing to compare")]
        self._db.execute("""
            update migration_run set outcome = cast(:o as jsonb), differences = cast(:d as jsonb), passed = :p,
                   finished_at = :now where id = :id""", o=encoded({
                       "status": result.status.value, "outputs": outputs, "seconds": result.seconds,
                       "error": (result.error or {}).get("message")}),
                         d=encoded([d.model_dump(mode="json", by_alias=True) for d in differences]),
                         p=not differences, now=self._clock(), id=run["id"])

    def runs(self, bot_id: UUID) -> list[RunView]:
        with self._db.tx(readonly=True):
            self._migrations.bot(bot_id, Permission.MIGRATION_READ)
            return [RunView(**r) for r in self._db.all("""
                select id, case_id, version_number, execution_id, agreed, expected, outcome, differences, passed,
                       created_by, created_at, finished_at
                  from migration_run where tenant_id = :t and bot_id = :b order by created_at desc, id limit 500""",
                                                       t=TenantContext.require(), b=bot_id)]


def _recorded(line: dict[str, Any], types: dict[str, str], number: int) -> CaseInput:
    if None in line or any(v is None for v in line.values()):
        raise bad_request(f"Line {number} does not have as many values as there are columns.")

    def read(column: str) -> Any:
        text, type_ = str(line[column]), types[column]
        try:
            if type_ == "NUMBER":
                return float(text)
            if type_ == "BOOLEAN":
                return {"true": True, "false": False}[text.strip().lower()]
        except (ValueError, KeyError):
            wanted = "a number" if type_ == "NUMBER" else "true or false"
            raise bad_request(f"Line {number}, {column}: '{text[:60]}' is not {wanted}.") from None
        if type_ != "STRING":
            raise bad_request(f"The column {column} is a {type_.lower()}; enter such tests one by one.")
        return text

    failed = str(line.get("status") or "").strip().upper() in ("FAILED", "ERROR") or (
        not line.get("status") and bool(line.get("error")))
    seconds = str(line.get("seconds") or "").strip()
    if seconds and not seconds.replace(".", "", 1).isdigit():
        raise bad_request(f"Line {number}: '{seconds[:20]}' is not a number of seconds.")
    return CaseInput(
        name=str(line.get("name") or f"Recorded run {number}"), origin="ORIGINAL_RUN",
        inputs={c.removeprefix("in."): read(c) for c in types if c in line and c.startswith("in.")},
        expected=Expected(
            contains={},status="FAILED" if failed else "SUCCEEDED", error=str(line.get("error") or ""),
                          outputs={} if failed else {c.removeprefix("out."): read(c) for c in types
                                                     if c in line and c.startswith("out.")}))
