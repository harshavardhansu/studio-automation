"""Migration projects: exports, their bots, conversion, batches, acceptance, cutover and history."""

import hashlib
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg.errors import UniqueViolation

from studio.connections import ConnectionDirectory
from studio.controlcenter import AutomationAuthor, AutomationDirectory
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.migration.internal import rules  # noqa: F401  (registers the rules)
from studio.migration.internal.a360 import Bot, UnreadableExport, read_export
from studio.migration.internal.converter import ActionReport, Child, Conversion, Converter, Need
from studio.migration.internal.inventory import Inventory, Risk, assess_risk, take_inventory
from studio.migration.internal.registry import Compatibility, assess
from studio.secrets import CredentialDirectory
from studio.shared.audit import AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import bad_request, conflict, not_found, stale_version
from studio.shared.models import ApiModel, Timestamp
from studio.shared.words import many
from studio.workflow import DataType, json_safe, read_definition, to_json, to_tree

BotStatus = Literal["IMPORTED", "CONVERTED", "ACCEPTED", "LIVE", "ROLLED_BACK", "EXCLUDED"]


class ProjectInput(ApiModel):
    name: str
    description: str = ""
    time_zone: str = "UTC"


class ProjectUpdate(ProjectInput):
    mappings: dict[str, str]
    status: Literal["ACTIVE", "CLOSED"]
    version: int


class Counts(ApiModel):
    """Lines of the bots by what became of them."""

    converted: int = 0
    check: int = 0
    open: int = 0
    left_out: int = 0


class TestState(ApiModel):
    """``agreed``: cases that count for acceptance; ``passed``: those of them that passed with the newest version."""

    cases: int = 0
    agreed: int = 0
    passed: int = 0


class BotView(ApiModel):
    """``version_number``: the newest published version of the migrated automation. ``open_points``: what is still to
    be built in its draft."""

    id: UUID
    project_id: UUID
    batch_id: UUID | None
    path: str
    name: str
    status: BotStatus
    automation_id: UUID | None
    version_number: int | None
    accepted_version: int | None
    lines: Counts
    risk: Risk
    tests: TestState
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class NeedView(Need):
    exists: bool


class BotDetail(ApiModel):
    bot: BotView
    sha256: str
    inventory: Inventory
    report: list[ActionReport]
    needs: list[NeedView]
    inputs: dict[str, str]
    outputs: dict[str, str]
    open_points: int | None
    draft_errors: list[str]
    changed_since_conversion: bool
    acceptance_problems: list[str]


class BatchInput(ApiModel):
    name: str
    planned_for: date | None = None
    cutover_plan: str = ""
    rollback_plan: str = ""


class BatchView(BatchInput):
    id: UUID
    bots: int
    live: int
    version: int


class ProjectView(ApiModel):
    id: UUID
    workspace_id: UUID
    target_project_id: UUID
    name: str
    description: str
    time_zone: str
    mappings: dict[str, str]
    status: str
    created_by: str
    created_at: Timestamp
    updated_at: Timestamp
    version: int
    bots: int
    by_status: dict[str, int]


class SourceView(ApiModel):
    id: UUID
    file_name: str
    size_bytes: int
    sha256: str
    other_files: list[dict[str, str]]
    problems: list[str]
    created_by: str
    created_at: Timestamp


class ProjectDetail(ApiModel):
    project: ProjectView
    bots: list[BotView]
    batches: list[BatchView]
    sources: list[SourceView]
    needs: list[NeedView]


class ImportResult(ApiModel):
    added: int
    changed: int
    unchanged: int
    other_files: list[dict[str, str]]
    problems: list[str]


class FeatureView(ApiModel):
    """A feature the bots of a project use, and what became of its uses."""

    feature: str
    title: str
    compatibility: Compatibility
    target: str
    reason: str
    bots: int
    lines: Counts


class EventView(ApiModel):
    bot_id: UUID | None
    event: str
    message: str
    actor: str
    created_at: Timestamp


_PROJECT = """
    select p.*, (select count(*) from migration_bot b where b.project_id = p.id) as bots,
           coalesce((select jsonb_object_agg(s.status, s.n) from (
               select status, count(*) as n from migration_bot b where b.project_id = p.id group by status) s), '{}')
           as by_status
      from migration_project p where p.tenant_id = :t"""
_BOT = """
    select b.id, b.project_id, b.batch_id, b.path, b.name, b.status, b.automation_id, b.accepted_version, b.report,
           b.inventory, b.needs, b.created_at, b.updated_at, b.version,
           (select max(v.version_number) from automation_version v
             where v.automation_id = b.automation_id and v.status = 'PUBLISHED') as version_number
      from migration_bot b where b.tenant_id = :t"""


def encoded(value: Any) -> str:
    return to_json(json_safe(value), plain_numbers=True)


class MigrationService:
    def __init__(
        self,
        db: Database,
        clock: Callable[[], datetime],
        access: AccessControl,
        current_user: CurrentUserProvider,
        audit: AuditPublisher,
        author: AutomationAuthor,
        directory: AutomationDirectory,
        connections: ConnectionDirectory,
        credentials: CredentialDirectory,
    ) -> None:
        self._db = db
        self._clock = clock
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._author = author
        self._directory = directory
        self._connections = connections
        self._credentials = credentials

    # Projects

    def projects(self) -> list[ProjectView]:
        scope = self._access.scope(Permission.MIGRATION_READ)
        with self._db.tx(readonly=True):
            rows = self._db.all(_PROJECT + " and (:all or p.workspace_id = any(:ids)) order by p.status, p.name",
                                t=TenantContext.require(), all=scope.all_workspaces, ids=list(scope.workspace_ids))
        return [ProjectView(**r) for r in rows]

    def create(self, target_project_id: UUID, r: ProjectInput) -> ProjectView:
        """``target_project_id``: the project the migrated automations will belong to."""
        with self._db.tx():
            workspace_id = self._db.scalar("""
                select workspace_id from project where tenant_id = :t and id = :id and status = 'ACTIVE'""",
                                           t=TenantContext.require(), id=target_project_id)
            if workspace_id is None:
                raise not_found("Project")
            self._access.require(Permission.MIGRATION_MANAGE, workspace_id)
            now, user = self._clock(), self._current_user.get()
            try:
                project_id = self._db.scalar("""
                    insert into migration_project (tenant_id, workspace_id, target_project_id, name, description,
                                                   time_zone, created_by, created_at, updated_at)
                    values (:t, :w, :p, :name, :description, :zone, :by, :now, :now) returning id""",
                                             t=TenantContext.require(), w=workspace_id, p=target_project_id,
                                             now=now, by=user.email, **_project_columns(r))
            except UniqueViolation:
                raise conflict("There is already a migration project with this name in the workspace.") from None
            self.record(project_id, None, "PROJECT_CREATED", f"Project '{r.name.strip()}' created")
            return self._view(project_id)

    def update(self, project_id: UUID, r: ProjectUpdate) -> ProjectView:
        with self._db.tx():
            self.project(project_id, Permission.MIGRATION_MANAGE)
            if any(len(k) > 500 or len(v) > 100 for k, v in r.mappings.items()) or len(r.mappings) > 1000:
                raise bad_request("The mappings are too large.")
            mappings = {k: v.strip() for k, v in r.mappings.items() if v.strip()}
            if not self._db.execute("""
                    update migration_project set name = :name, description = :description, time_zone = :zone,
                           mappings = cast(:m as jsonb), status = :s, updated_at = :now, version = version + 1
                     where id = :id and version = :v""", id=project_id, v=r.version, m=encoded(mappings), s=r.status,
                                    now=self._clock(), **_project_columns(r)):
                raise stale_version("The migration project")
            self.record(project_id, None, "PROJECT_CHANGED", "Settings of the project changed")
            return self._view(project_id)

    def detail(self, project_id: UUID) -> ProjectDetail:
        with self._db.tx(readonly=True):
            self.project(project_id, Permission.MIGRATION_READ)
            t = TenantContext.require()
            rows = self._db.all(_BOT + " and b.project_id = :p order by b.path", t=t, p=project_id)
            paths, tests = {r["path"] for r in rows}, self._tests(project_id)
            needs = {n["key"]: Need(**n) for r in rows if r["status"] != "EXCLUDED" for n in r["needs"]}
            return ProjectDetail(
                project=self._view(project_id), bots=[_bot_view(r, paths, tests) for r in rows],
                batches=self._batches(project_id), needs=[self._need(n, paths) for n in needs.values()],
                sources=[SourceView(**r) for r in self._db.all("""
                    select id, file_name, size_bytes, sha256, other_files, problems, created_by, created_at
                      from migration_source where tenant_id = :t and project_id = :p order by created_at desc""",
                                                               t=t, p=project_id)])

    def project(self, project_id: UUID, permission: Permission) -> Row:
        row = self._db.optional("select * from migration_project where tenant_id = :t and id = :id",
                                t=TenantContext.require(), id=project_id)
        if row is None:
            raise not_found("Migration project")
        self._access.require(permission, row["workspace_id"])
        return row

    def _view(self, project_id: UUID) -> ProjectView:
        return ProjectView(**self._db.one(_PROJECT + " and p.id = :id", t=TenantContext.require(), id=project_id))

    def record(self, project_id: UUID, bot_id: UUID | None, event: str, message: str) -> None:
        """Adds to the project's history and to the audit log."""
        actor = self._current_user.get().actor
        self._db.execute("""
            insert into migration_event (tenant_id, project_id, bot_id, event, message, actor, created_at)
            values (:t, :p, :b, :e, :m, :a, :now)""", t=TenantContext.require(), p=project_id, b=bot_id, e=event,
                         m=message[:4000], a=actor.label, now=self._clock())
        self._audit.record(actor, f"MIGRATION_{event}", "migration_bot" if bot_id else "migration_project",
                           bot_id or project_id, {"message": message[:500]})

    def history(self, project_id: UUID, bot_id: UUID | None) -> list[EventView]:
        with self._db.tx(readonly=True):
            self.project(project_id, Permission.MIGRATION_READ)
            return [EventView(**r) for r in self._db.all("""
                select bot_id, event, message, actor, created_at from migration_event
                 where tenant_id = :t and project_id = :p and (cast(:b as uuid) is null or bot_id = :b)
                 order by created_at desc, id desc limit 500""", t=TenantContext.require(), p=project_id, b=bot_id)]

    # Exports

    def import_export(self, project_id: UUID, name: str, content: bytes) -> ImportResult:
        with self._db.tx(readonly=True):
            project = self.project(project_id, Permission.MIGRATION_MANAGE)
        if project["status"] != "ACTIVE":
            raise conflict("The migration project is closed.")
        try:
            export = read_export(name, content)
            analysed = [(bot, self._analysis(bot, project)) for bot in export.bots]
        except UnreadableExport as e:
            raise bad_request(str(e)) from None
        result = ImportResult(added=0, changed=0, unchanged=0, other_files=export.other_files, problems=export.problems)
        with self._db.tx():
            now, t = self._clock(), TenantContext.require()
            source_id = self._db.scalar(
                """
                insert into migration_source (tenant_id, project_id, file_name, size_bytes, sha256, packages,
                                              other_files, problems, created_by, created_at)
                values (:t, :p, :name, :size, :hash, cast(:packages as jsonb), cast(:others as jsonb),
                        cast(:problems as jsonb), :by, :now) returning id""",
                t=t,
                p=project_id,
                name=name[:300],
                size=len(content),
                hash=hashlib.sha256(content).hexdigest(),
                packages=encoded(export.packages),
                others=encoded(export.other_files),
                problems=encoded(export.problems),
                by=self._current_user.get().email,
                now=now,
            )
            known = {r["path"]: r for r in self._db.all("""
                select id, path, sha256 from migration_bot where tenant_id = :t and project_id = :p for update""",
                                                        t=t, p=project_id)}
            for bot, analysis in analysed:
                before = known.get(bot.path)
                values = {"source": source_id, "name": bot.name, "hash": bot.sha256, "content": encoded(bot.content),
                          "declared": encoded(bot.declared), "secrets": encoded(bot.secrets), "now": now, **analysis}
                if before is None:
                    bot_id = self._db.scalar(
                        """
                        insert into migration_bot (tenant_id, project_id, source_id, path, name, sha256, content,
                                                   declared, secrets, inventory, report, needs, interface, created_at,
                                                   updated_at)
                        values (:t, :p, :source, :path, :name, :hash, cast(:content as jsonb), cast(:declared as jsonb),
                                cast(:secrets as jsonb), cast(:inventory as jsonb), cast(:report as jsonb),
                                cast(:needs as jsonb), cast(:interface as jsonb), :now, :now) returning id""",
                        t=t,
                        p=project_id,
                        path=bot.path,
                        **values,
                    )
                    self.record(project_id, bot_id, "BOT_IMPORTED", f"'{bot.path}' imported from {name}")
                    result.added += 1
                elif before["sha256"] == bot.sha256:
                    result.unchanged += 1
                else:
                    self._db.execute("""
                        update migration_bot set source_id = :source, name = :name, sha256 = :hash,
                               content = cast(:content as jsonb), declared = cast(:declared as jsonb),
                               secrets = cast(:secrets as jsonb), inventory = cast(:inventory as jsonb),
                               report = cast(:report as jsonb), needs = cast(:needs as jsonb),
                               interface = cast(:interface as jsonb), updated_at = :now, version = version + 1
                         where id = :id""", id=before["id"], **values)
                    self.record(project_id, before["id"], "BOT_CHANGED",
                                f"A different '{bot.path}' was imported from {name}. Convert and test it again")
                    result.changed += 1
        return result

    def _analysis(self, bot: Bot, project: Row) -> dict[str, str]:
        """What is known before the conversion: other bots count as missing."""
        conversion = Converter(bot, {}, project["mappings"], project["time_zone"]).convert()
        return {"inventory": encoded(take_inventory(bot).model_dump(mode="json", by_alias=True)), **_stored(conversion)}

    # Bots

    def bot(self, bot_id: UUID, permission: Permission, lock: bool = False) -> tuple[Row, Row]:
        """The bot and its project."""
        row = self._db.optional("select * from migration_bot where tenant_id = :t and id = :id" + (
            " for update" if lock else ""), t=TenantContext.require(), id=bot_id)
        if row is None:
            raise not_found("Bot")
        return row, self.project(row["project_id"], permission)

    def bot_detail(self, bot_id: UUID) -> BotDetail:
        with self._db.tx(readonly=True):
            row, _ = self.bot(bot_id, Permission.MIGRATION_READ)
            t = TenantContext.require()
            paths = set(self._db.scalars("""
                select path from migration_bot where tenant_id = :t and project_id = :p""", t=t, p=row["project_id"]))
            view = _bot_view(
                self._db.one(_BOT + " and b.id = :id", t=t, id=bot_id), paths, self._tests(row["project_id"])
            )
            draft = self._author.draft(row["automation_id"]) if row["automation_id"] else None
            return BotDetail(
                bot=view,
                sha256=row["sha256"],
                inventory=Inventory(**row["inventory"]),
                report=[ActionReport(**r) for r in row["report"]],
                needs=[self._need(Need(**n), paths) for n in row["needs"]],
                inputs={k: v[1] for k, v in row["interface"]["inputs"].items()},
                outputs={k: v[1] for k, v in row["interface"]["outputs"].items()},
                open_points=draft.open_points if draft else None,
                draft_errors=draft.errors[:20] if draft else [],
                changed_since_conversion=bool(draft and draft.definition_hash != row["converted_hash"]),
                acceptance_problems=self.acceptance_problems(row, view.version_number),
            )

    def _need(self, need: Need, paths: set[str]) -> NeedView:
        exists = need.key.removeprefix("bot:") in paths if need.kind == "BOT" else any(
            c["name"] == need.name for c in self._connections.available()) if need.kind == "CONNECTION" else (
            self._credentials.resolve(need.name, None) is not None)
        return NeedView(**need.model_dump(), exists=exists)

    def exclude(self, bot_id: UUID, excluded: bool, reason: str) -> None:
        """Bots that are not migrated, for example because nobody needs them any more."""
        with self._db.tx():
            row, _ = self.bot(bot_id, Permission.MIGRATION_MANAGE, lock=True)
            if excluded and row["status"] in ("ACCEPTED", "LIVE"):
                raise conflict("The bot was accepted already. Roll it back first.")
            if excluded == (row["status"] == "EXCLUDED"):
                return
            if excluded and not reason.strip():
                raise bad_request("Say why the bot is not migrated.")
            status = "EXCLUDED" if excluded else "CONVERTED" if row["automation_id"] else "IMPORTED"
            self._status(row, status, "BOT_EXCLUDED" if excluded else "BOT_INCLUDED",
                         f"Not migrated: {reason.strip()}" if excluded else "To be migrated after all")

    def _status(self, row: Row, status: str, event: str, message: str, accepted: int | None = None) -> None:
        self._db.execute("""
            update migration_bot set status = :s, accepted_version = :a, updated_at = :now, version = version + 1
             where id = :id""", s=status, a=accepted, now=self._clock(), id=row["id"])
        self.record(row["project_id"], row["id"], event, message)

    # Conversion

    def convert(self, bot_id: UUID, replace_changes: bool) -> None:
        """Writes the converted workflow into the automation's draft; creates the automation the first time."""
        with self._db.tx():
            row, project = self.bot(bot_id, Permission.MIGRATION_MANAGE, lock=True)
            if row["status"] == "EXCLUDED" or project["status"] != "ACTIVE":
                raise conflict("The bot is not to be migrated, or the project is closed.")
            content = Bot(row["path"], row["content"], row["sha256"], row["declared"], row["secrets"])
            conversion = Converter(content, self._children(row), project["mappings"], project["time_zone"]).convert()
            definition = to_tree(read_definition(conversion.definition))
            automation_id, draft = row["automation_id"], None
            if automation_id is None:
                automation_id = self._new_automation(project["target_project_id"], row)
            else:
                draft = self._author.draft(automation_id)
                if draft and draft.definition_hash != row["converted_hash"] and not replace_changes:
                    raise conflict("Somebody has changed the workflow since the conversion. Converting again would "
                                   "discard these changes.")
            saved = self._author.save_draft(automation_id, definition, draft.version if draft else None)
            self._db.execute("""
                update migration_bot set automation_id = :a, converted_hash = :h, report = cast(:report as jsonb),
                       needs = cast(:needs as jsonb), interface = cast(:interface as jsonb), updated_at = :now,
                       status = case when status = 'IMPORTED' then 'CONVERTED' else status end, version = version + 1
                 where id = :id""", a=automation_id, h=saved.definition_hash, now=self._clock(), id=bot_id,
                             **_stored(conversion))
            self.record(row["project_id"], bot_id, "BOT_CONVERTED",
                        f"Converted with {many(saved.open_points, 'open point')} into the automation's draft")

    def _new_automation(self, target_project_id: UUID, row: Row) -> UUID:
        folder = row["path"].rsplit("/", 2)[-2] if row["path"].count("/") else ""
        names = [row["name"], f"{row['name']} ({folder})", f"{row['name']} ({row['sha256'][:8]})"]
        taken = set(self._db.scalars("select lower(name) from automation where project_id = :p", p=target_project_id))
        name = next(n for n in (n[:150] for n in names) if n.lower() not in taken)
        return self._author.create(target_project_id, name, f"Migrated from Automation Anywhere: {row['path']}",
                                   "migrated").id

    def _children(self, row: Row) -> dict[str, Child]:
        return {r["path"]: Child(str(r["automation_id"]), r["published"], _interface(r["interface"]["inputs"]),
                                 _interface(r["interface"]["outputs"])) for r in self._db.all("""
            select b.path, b.automation_id, b.interface,
                   (select max(v.version_number) from automation_version v
                     where v.automation_id = b.automation_id and v.status = 'PUBLISHED') as published
              from migration_bot b
             where b.tenant_id = :t and b.project_id = :p and b.id <> :id and b.automation_id is not null""",
                                                                                              t=TenantContext.require(),
                                                                                              p=row["project_id"],
                                                                                              id=row["id"])}

    # Acceptance and cutover

    def acceptance_problems(self, row: Row, version_number: int | None) -> list[str]:
        """Why the newest published version cannot be accepted."""
        if row["automation_id"] is None:
            return ["The bot has not been converted."]
        if version_number is None:
            return ["The migrated automation has no published version."]
        problems = [
            f"The test '{r['name']}' "
            + (
                "has not run with version " + str(version_number)
                if r["passed"] is None
                else f"failed with version {version_number}"
            )
            + "."
            for r in self._db.all(
                """
                select c.name, (select r.passed from migration_run r
                                 where r.case_id = c.id and r.version_number = :v and r.passed is not null
                                   and r.agreed and r.expected = c.expected
                                 order by r.created_at desc limit 1) as passed
                  from migration_case c
                 where c.tenant_id = :t and c.bot_id = :b and c.active and c.agreed_at is not null
                 order by c.name""",
                t=TenantContext.require(),
                b=row["id"],
                v=version_number,
            )
            if not r["passed"]
        ]
        agreed = self._db.scalar(
            """
            select count(*) from migration_case
             where tenant_id = :t and bot_id = :b and active and agreed_at is not null""",
            t=TenantContext.require(),
            b=row["id"],
        )
        if not agreed:
            problems.append("No test has an expected result somebody responsible has agreed to.")
        called = [n["key"].removeprefix("bot:") for n in row["needs"] if n["kind"] == "BOT"]
        waiting = self._db.scalars("""
            select path from migration_bot where tenant_id = :t and project_id = :p and path = any(:called)
               and accepted_version is null""", t=TenantContext.require(), p=row["project_id"], called=called)
        return problems + [f"The called bot '{path}' has not been accepted." for path in waiting]

    def accept(self, bot_id: UUID, version_number: int, comment: str) -> None:
        with self._db.tx():
            row, _ = self.bot(bot_id, Permission.MIGRATION_ACCEPT, lock=True)
            newest = self._directory.latest_published_version(row["automation_id"]) if row["automation_id"] else None
            if row["status"] == "EXCLUDED":
                raise conflict("The bot is not to be migrated.")
            if newest is not None and newest != version_number:
                raise conflict(f"Only the newest version can be accepted; that is version {newest}.")
            if problems := self.acceptance_problems(row, newest):
                raise conflict("The bot cannot be accepted yet. " + " ".join(problems))
            self._author.accept(row["automation_id"], version_number)
            self._status(
                row,
                "LIVE" if row["status"] == "LIVE" else "ACCEPTED",
                "BOT_ACCEPTED",
                f"Version {version_number} accepted for production"
                + (f": {comment.strip()}" if comment.strip() else ""),
                version_number,
            )

    def cut_over(self, bot_id: UUID, original_stopped: bool, comment: str) -> None:
        """From now on, the migrated automation does the work."""
        with self._db.tx():
            row, _ = self.bot(bot_id, Permission.MIGRATION_ACCEPT, lock=True)
            if row["status"] != "ACCEPTED":
                raise conflict("Only an accepted bot can take over.")
            if not original_stopped:
                raise bad_request("Confirm that the original bot no longer runs, so that nothing is done twice.")
            self._status(row, "LIVE", "BOT_LIVE", "Took over from the original, which no longer runs"
                         + (f": {comment.strip()}" if comment.strip() else ""), row["accepted_version"])

    def roll_back(self, bot_id: UUID, reason: str) -> None:
        """Back to the original: the migrated automation may no longer run in production."""
        with self._db.tx():
            row, _ = self.bot(bot_id, Permission.MIGRATION_ACCEPT, lock=True)
            if row["status"] not in ("ACCEPTED", "LIVE"):
                raise conflict("Only an accepted bot or one that has taken over can be rolled back.")
            if not reason.strip():
                raise bad_request("Say why the bot is rolled back.")
            self._author.accept(row["automation_id"], None)
            self._status(row, "ROLLED_BACK", "BOT_ROLLED_BACK", f"Rolled back: {reason.strip()}")

    # Batches

    def _batches(self, project_id: UUID) -> list[BatchView]:
        return [BatchView(**r) for r in self._db.all("""
            select b.id, b.name, b.planned_for, b.cutover_plan, b.rollback_plan, b.version,
                   count(x.id) as bots, count(x.id) filter (where x.status = 'LIVE') as live
              from migration_batch b left join migration_bot x on x.batch_id = b.id
             where b.tenant_id = :t and b.project_id = :p group by b.id order by b.planned_for nulls last, b.name""",
                                                     t=TenantContext.require(), p=project_id)]

    def save_batch(self, project_id: UUID, batch_id: UUID | None, r: BatchInput, version: int | None) -> UUID:
        with self._db.tx():
            self.project(project_id, Permission.MIGRATION_MANAGE)
            if not 1 <= len(r.name.strip()) <= 150 or max(len(r.cutover_plan), len(r.rollback_plan)) > 20_000:
                raise bad_request("A batch needs a name of at most 150 characters; plans may have 20000.")
            values = {"name": r.name.strip(), "day": r.planned_for, "cutover": r.cutover_plan, "back": r.rollback_plan,
                      "now": self._clock(), "t": TenantContext.require(), "p": project_id}
            if batch_id is None:
                batch_id = self._db.scalar("""
                    insert into migration_batch (tenant_id, project_id, name, planned_for, cutover_plan, rollback_plan,
                                                 created_at, updated_at)
                    values (:t, :p, :name, :day, :cutover, :back, :now, :now) returning id""", **values)
            elif not self._db.execute("""
                    update migration_batch set name = :name, planned_for = :day, cutover_plan = :cutover,
                           rollback_plan = :back, updated_at = :now, version = version + 1
                     where tenant_id = :t and project_id = :p and id = :id and version = :v""", id=batch_id, v=version,
                                      **values):
                raise stale_version("The batch")
            self.record(project_id, None, "BATCH_PLANNED", f"Batch '{r.name.strip()}' planned"
                        + (f" for {r.planned_for}" if r.planned_for else ""))
            assert batch_id
            return batch_id

    def delete_batch(self, project_id: UUID, batch_id: UUID) -> None:
        with self._db.tx():
            self.project(project_id, Permission.MIGRATION_MANAGE)
            self._db.execute("update migration_bot set batch_id = null where tenant_id = :t and batch_id = :b",
                             t=TenantContext.require(), b=batch_id)
            if not self._db.execute("""
                    delete from migration_batch where tenant_id = :t and project_id = :p and id = :b""",
                                    t=TenantContext.require(), p=project_id, b=batch_id):
                raise not_found("Batch")
            self.record(project_id, None, "BATCH_DELETED", "A batch was deleted; its bots remain")

    def assign_batch(self, bot_id: UUID, batch_id: UUID | None) -> None:
        with self._db.tx():
            row, _ = self.bot(bot_id, Permission.MIGRATION_MANAGE, lock=True)
            if batch_id and not self._db.scalar("""
                    select 1 from migration_batch where tenant_id = :t and project_id = :p and id = :b""",
                                                t=TenantContext.require(), p=row["project_id"], b=batch_id):
                raise not_found("Batch")
            self._db.execute("update migration_bot set batch_id = :b, updated_at = :now where id = :id", b=batch_id,
                             now=self._clock(), id=bot_id)

    # Overviews

    def features(self, project_id: UUID) -> list[FeatureView]:
        with self._db.tx(readonly=True):
            self.project(project_id, Permission.MIGRATION_READ)
            rows = self._db.all("""
                select id, report from migration_bot
                 where tenant_id = :t and project_id = :p and status <> 'EXCLUDED'""", t=TenantContext.require(),
                                p=project_id)
        found: dict[str, FeatureView] = {}
        bots: dict[str, set[UUID]] = {}
        for row in rows:
            for line in row["report"]:
                entry = assess(line["feature"])
                view = found.setdefault(line["feature"], FeatureView(**entry.model_dump(), title=line["title"], bots=0,
                                                                     lines=Counts()))
                _count(view.lines, line["result"])
                bots.setdefault(line["feature"], set()).add(row["id"])
        for feature, view in found.items():
            view.bots = len(bots[feature])
        return sorted(found.values(), key=lambda v: (-v.lines.open, -v.lines.check, v.feature))

    def _tests(self, project_id: UUID) -> dict[UUID, TestState]:
        return {r.pop("bot_id"): TestState(**r) for r in self._db.all("""
            select c.bot_id, count(*) filter (where c.active) as cases,
                   count(*) filter (where c.active and c.agreed_at is not null) as agreed,
                   count(*) filter (where c.active and c.agreed_at is not null and (
                       select r.passed from migration_run r
                        where r.case_id = c.id and r.passed is not null and r.agreed and r.expected = c.expected
                          and r.version_number = (select max(v.version_number) from automation_version v
                                                   where v.automation_id = b.automation_id and v.status = 'PUBLISHED')
                        order by r.created_at desc limit 1)) as passed
              from migration_case c join migration_bot b on b.id = c.bot_id
             where c.tenant_id = :t and b.project_id = :p group by c.bot_id""", t=TenantContext.require(),
                                                                       p=project_id)}


def _project_columns(r: ProjectInput) -> dict[str, str]:
    name = r.name.strip()
    if not 1 <= len(name) <= 150 or len(r.description) > 4000:
        raise bad_request("A project needs a name of at most 150 characters; the description may have 4000.")
    try:
        ZoneInfo(r.time_zone)
    except (ValueError, LookupError, OSError):
        raise bad_request(f"'{r.time_zone[:60]}' is not a time zone such as Europe/Berlin.") from None
    return {"name": name, "description": r.description, "zone": r.time_zone}


def _stored(conversion: Conversion) -> dict[str, str]:
    def interface(names: dict[str, tuple[str, DataType]]) -> dict[str, list[str]]:
        return {k: [name, type_.value] for k, (name, type_) in names.items()}

    return {"report": encoded([r.model_dump(mode="json", by_alias=True) for r in conversion.report]),
            "needs": encoded([n.model_dump(mode="json", by_alias=True) for n in conversion.needs]),
            "interface": encoded({"inputs": interface(conversion.inputs), "outputs": interface(conversion.outputs)})}


def _interface(stored: dict[str, list[str]]) -> dict[str, tuple[str, DataType]]:
    return {k: (name, DataType(type_)) for k, (name, type_) in stored.items()}


def _count(counts: Counts, result: str) -> None:
    field = {"CONVERTED": "converted", "CHECK": "check", "OPEN": "open", "LEFT_OUT": "left_out"}[result]
    setattr(counts, field, getattr(counts, field) + 1)


def _bot_view(row: Row, paths: set[str], tests: dict[UUID, TestState]) -> BotView:
    counts, report = Counts(), [ActionReport(**r) for r in row["report"]]
    for line in report:
        _count(counts, line.result)
    inventory = Inventory(**row["inventory"])
    unknown = [b for b in inventory.called_bots if b not in paths]
    return BotView(**{k: v for k, v in row.items() if k not in ("report", "inventory", "needs")}, lines=counts,
                   risk=assess_risk(inventory, report, unknown), tests=tests.get(row["id"], TestState()))
