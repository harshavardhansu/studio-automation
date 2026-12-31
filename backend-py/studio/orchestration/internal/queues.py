"""Work queues (ADR-0006). Each queue runs one published automation version per work item, passing the
item's payload as one input argument, with at most ``max_concurrency`` items in progress.

Failed items are retried with exponential backoff until ``max_attempts``, then dead-lettered. Business
errors (codes starting with ``Business``) and validation failures are not retried. Every change of an
item is recorded in ``work_item_event``.
"""

from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from pydantic import Field

from studio.controlcenter import AutomationDirectory, AutomationRef
from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.orchestration.api import ExecutionStatus
from studio.orchestration.internal.factory import ExecutionFactory, Request, plain_json
from studio.orchestration.internal.lifecycle import ENGINE, ExecutionEnding, ExecutionLifecycle, error_info, jsonb
from studio.orchestration.internal.tasks import EngineTasks
from studio.shared.audit import Actor, AuditPublisher
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.errors import ApiError, bad_request, conflict, not_found, stale_version
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, NotBlank, Page, Timestamp, iso_instant, safe_paging

ARGUMENT = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"
ITEM_STATUSES = ("NEW", "IN_PROGRESS", "RETRY_PENDING", "SUCCEEDED", "FAILED", "DEAD_LETTER", "CANCELLED")
MAX_RETRY_SECONDS = 7 * 86_400
BLOCKED_PAUSE = timedelta(minutes=5)
FULL_PAUSE = timedelta(seconds=15)


class QueueRequest(ApiModel):
    name: Annotated[NotBlank, Field(max_length=100)]
    description: Annotated[str, Field(max_length=2000)] | None = None
    automation_id: UUID
    version_number: Annotated[int, Field(ge=1)]
    environment_id: UUID | None = None
    item_argument: Annotated[str, Field(pattern=ARGUMENT)]
    max_concurrency: Annotated[int, Field(ge=1, le=100)]
    max_attempts: Annotated[int, Field(ge=1, le=20)]
    retry_initial_seconds: Annotated[int, Field(ge=0, le=86_400)]
    retry_backoff: Annotated[float, Field(ge=1, le=10)]

    def columns(self) -> dict[str, Any]:
        return {**self.model_dump(), "name": self.name.strip(), "description": self.description or ""}


class QueueView(ApiModel):
    id: UUID
    workspace_id: UUID
    name: str
    description: str
    automation_id: UUID
    automation_name: str
    version_number: int
    environment_id: UUID | None
    item_argument: str
    max_concurrency: int
    max_attempts: int
    retry_initial_seconds: int
    retry_backoff: float
    status: str
    owner_user_id: UUID
    created_at: Timestamp
    updated_at: Timestamp
    version: int
    counts: dict[str, int]
    blocked: str | None  # why no item is started now


class ItemRequest(ApiModel):
    reference: Annotated[str, Field(max_length=200)] | None = None
    payload: dict[str, Any] | list[Any] | bool | int | float | str
    priority: Annotated[int, Field(ge=0, le=100)] | None = None


class ItemView(ApiModel):
    id: UUID
    queue_id: UUID
    reference: str | None
    payload: Any
    priority: int
    status: str
    attempts: int
    next_attempt_at: Timestamp | None
    execution_id: UUID | None
    result: Any
    last_error: Any
    created_at: Timestamp
    updated_at: Timestamp
    version: int


class ItemEventView(ApiModel):
    event: str
    from_status: str | None
    to_status: str
    execution_id: UUID | None
    detail: str
    actor: str
    occurred_at: Timestamp


class ItemDetail(ApiModel):
    item: ItemView
    events: list[ItemEventView]


_QUEUE = """
    select id, tenant_id, workspace_id, name, description, automation_id, version_number, environment_id, item_argument,
           max_concurrency, max_attempts, retry_initial_seconds, retry_backoff, status, owner_user_id, created_at,
           updated_at, version
      from work_queue where tenant_id = :t"""
_ITEM = f"select {', '.join(ItemView.model_fields)} from work_item where tenant_id = :t"
_DUPLICATE = "A queue with this name already exists in the workspace."


class QueueService:
    def __init__(self, db: Database, access: AccessControl, current_user: CurrentUserProvider, audit: AuditPublisher,
                 directory: AutomationDirectory, factory: ExecutionFactory, lifecycle: ExecutionLifecycle,
                 tasks: EngineTasks, events: EventBus) -> None:
        self._db = db
        self._access = access
        self._current_user = current_user
        self._audit = audit
        self._directory = directory
        self._factory = factory
        self._lifecycle = lifecycle
        self._tasks = tasks
        events.subscribe(ExecutionEnding, self._execution_ending)

    # Queues

    def queues(self) -> list[QueueView]:
        scope = self._access.scope(Permission.QUEUE_READ)
        with self._db.tx(readonly=True):
            rows = self._db.all(_QUEUE + " and status <> 'ARCHIVED' order by lower(name)", t=TenantContext.require())
            return self._views([r for r in rows if scope.includes(r["workspace_id"])])

    def get(self, queue_id: UUID) -> QueueView:
        with self._db.tx(readonly=True):
            return self._views([self._readable(queue_id)])[0]

    def create(self, r: QueueRequest) -> QueueView:
        with self._db.tx():
            user = self._current_user.get()
            automation = self._target(r)
            columns = r.columns()
            try:
                queue_id: UUID = self._db.scalar("""
                    insert into work_queue (tenant_id, workspace_id, name, description, automation_id, version_number,
                                            environment_id, item_argument, max_concurrency, max_attempts,
                                            retry_initial_seconds, retry_backoff, owner_user_id, created_by)
                    values (:t, :ws, :name, :description, :automation_id, :version_number, :environment_id,
                            :item_argument, :max_concurrency, :max_attempts, :retry_initial_seconds, :retry_backoff,
                            :u, :u)
                    returning id""", t=TenantContext.require(), ws=automation.workspace_id, u=user.id, **columns)
            except UniqueViolation:
                raise conflict(_DUPLICATE) from None
            self._audit.record(user.actor, "QUEUE_CREATED", "work_queue", queue_id, {
                "name": columns["name"], "automationId": str(automation.id), "versionNumber": r.version_number})
            return self.get(queue_id)

    def update(self, queue_id: UUID, r: QueueRequest, status: str, version: int) -> QueueView:
        with self._db.tx():
            user = self._current_user.get()
            queue = self._readable(queue_id)
            self._access.require(Permission.QUEUE_MANAGE, queue["workspace_id"])
            same = all(queue[c] == getattr(r, c) for c in ("automation_id", "version_number", "environment_id",
                                                           "item_argument"))
            automation = self._directory.automation(r.automation_id) if same and status != "ACTIVE" else self._target(r)
            assert automation
            if automation.workspace_id != queue["workspace_id"]:
                raise bad_request("A queue's automation must stay in the queue's workspace.")
            self._access.require(Permission.EXECUTION_RUN, automation.workspace_id)
            columns = r.columns()
            try:
                updated = self._db.execute("""
                    update work_queue
                       set name = :name, description = :description, automation_id = :automation_id,
                           version_number = :version_number, environment_id = :environment_id,
                           item_argument = :item_argument, max_concurrency = :max_concurrency,
                           max_attempts = :max_attempts, retry_initial_seconds = :retry_initial_seconds,
                           retry_backoff = :retry_backoff, status = :s, owner_user_id = :u, updated_at = now(),
                           version = version + 1
                     where tenant_id = :t and id = :id and version = :v""",
                                           t=TenantContext.require(), id=queue_id, v=version, s=status, u=user.id,
                                           **columns)
            except UniqueViolation:
                raise conflict(_DUPLICATE) from None
            if not updated:
                raise stale_version("The queue")
            if status == "ACTIVE":
                self._request_dispatch(queue_id, self._lifecycle.now())
            self._audit.record(user.actor, "QUEUE_UPDATED", "work_queue", queue_id, {
                "name": columns["name"], "status": status, "versionNumber": r.version_number,
                "maxConcurrency": r.max_concurrency})
            return self.get(queue_id)

    def _target(self, r: QueueRequest) -> AutomationRef:
        """Permissions come first: the reason of a refusal names the inputs of the automation."""
        automation = published_target(self._directory, r.automation_id, r.version_number, r.environment_id)
        self._access.require(Permission.QUEUE_MANAGE, automation.workspace_id)
        self._access.require(Permission.EXECUTION_RUN, automation.workspace_id)
        version = self._directory.version(r.automation_id, r.version_number)
        assert version
        if refused := self._factory.refused_inputs(version, {}, r.environment_id, r.item_argument):
            raise bad_request(refused)
        return automation

    # Items

    def add_item(self, queue_id: UUID, r: ItemRequest) -> ItemView:
        with self._db.tx():
            user = self._current_user.get()
            queue = self._readable(queue_id)
            self._access.require(Permission.QUEUE_MANAGE, queue["workspace_id"])
            if queue["status"] == "ARCHIVED":
                raise conflict("The queue is archived.")
            now, reference = self._lifecycle.now(), (r.reference or "").strip() or None
            item_id = self._db.scalar("""
                insert into work_item (tenant_id, queue_id, reference, payload, priority, created_at, created_by,
                                       updated_at)
                values (:t, :q, :ref, cast(:p as jsonb), :prio, :now, :u, :now)
                on conflict (queue_id, reference) where reference is not null do nothing
                returning id""", t=TenantContext.require(), q=queue_id, ref=reference, now=now, u=user.id,
                                      p=jsonb(plain_json(r.payload, "The payload")),
                                      prio=50 if r.priority is None else r.priority)
            if item_id is None:
                raise ApiError(409, "conflict", "Conflict",
                               f"An item with reference '{reference}' is already in this queue.",
                               duplicateReference=reference)
            self._event(item_id, "ADDED", None, "NEW", f"Reference {reference}" if reference else "", user.actor, now)
            self._request_dispatch(queue_id, now)
            return self._item(item_id)

    def items(self, queue_id: UUID, statuses: list[str], page: int, size: int) -> Page[ItemView]:
        page, size = safe_paging(page, size)
        where = " and queue_id = :q" + (" and status = any(:statuses)" if statuses else "")
        params: dict[str, Any] = {"t": TenantContext.require(), "q": queue_id,
                                  **({"statuses": statuses} if statuses else {})}
        with self._db.tx(readonly=True):
            self._readable(queue_id)
            total = self._db.scalar("select count(*) from work_item where tenant_id = :t" + where, **params)
            rows = self._db.all(_ITEM + where + " order by created_at desc, id desc limit :limit offset :offset",
                                limit=size, offset=page * size, **params)
            return Page(items=[ItemView(**r) for r in rows], page=page, size=size, total_items=total)

    def item_detail(self, item_id: UUID) -> ItemDetail:
        with self._db.tx(readonly=True):
            item = self._item(item_id)
            self._readable(item.queue_id)
            events = self._db.all("""
                select event, from_status, to_status, execution_id, detail, actor_label as actor, occurred_at
                  from work_item_event where tenant_id = :t and work_item_id = :i order by occurred_at, id""",
                                  t=TenantContext.require(), i=item_id)
            return ItemDetail(item=item, events=[ItemEventView(**r) for r in events])

    def requeue(self, item_id: UUID) -> ItemView:
        """Puts a failed, dead-lettered or cancelled item back with a fresh attempt budget."""
        with self._db.tx():
            user = self._current_user.get()
            item = self._item(item_id, lock=True)
            queue = self._readable(item.queue_id)
            self._access.require(Permission.QUEUE_MANAGE, queue["workspace_id"])
            if item.status not in ("FAILED", "DEAD_LETTER", "CANCELLED"):
                raise conflict("Only failed, dead-lettered or cancelled items can be requeued.")
            if queue["status"] == "ARCHIVED":
                raise conflict("The queue is archived, so nothing would work on the item.")
            now = self._lifecycle.now()
            self._db.execute("""
                update work_item set status = 'NEW', attempts = 0, next_attempt_at = null, execution_id = null,
                       updated_at = :now, version = version + 1 where id = :id""", now=now, id=item_id)
            self._event(item_id, "REQUEUED", item.status, "NEW", f"Requeued by {user.email}", user.actor, now)
            self._request_dispatch(item.queue_id, now)
            self._audit.record(user.actor, "WORK_ITEM_REQUEUED", "work_item", item_id, {"queueId": str(item.queue_id)})
            return self._item(item_id)

    def cancel_item(self, item_id: UUID) -> ItemView:
        """Cancels a waiting item, or an item in progress together with its execution."""
        with self._db.tx():
            user = self._current_user.get()
            peek = self._item(item_id)
            queue = self._readable(peek.queue_id)
            self._access.require(Permission.QUEUE_MANAGE, queue["workspace_id"])
            # Execution before item: the order in which an ending execution locks them.
            e = self._lifecycle.lock(peek.execution_id) if peek.execution_id else None
            item = self._item(item_id, lock=True)
            if item.status in ("NEW", "RETRY_PENDING"):
                now = self._lifecycle.now()
                self._db.execute("""
                    update work_item set status = 'CANCELLED', next_attempt_at = null, updated_at = :now,
                           version = version + 1 where id = :id""", now=now, id=item_id)
                self._event(item_id, "CANCELLED", item.status, "CANCELLED", f"Cancelled by {user.email}", user.actor,
                            now)
            elif item.status == "IN_PROGRESS" and e and e.id == item.execution_id:
                self._access.require(Permission.EXECUTION_MANAGE, queue["workspace_id"])
                why = f"Work item cancelled by {user.email}"
                # _execution_ending records the item as CANCELLED.
                self._lifecycle.finish(e, ExecutionStatus.CANCELLED, why, user.actor,
                                       error=error_info("Cancelled", why))
            elif item.status == "IN_PROGRESS":
                raise conflict("The item was started just now. Try again.")
            else:
                raise conflict(f"The item has already ended ({item.status}).")
            self._audit.record(user.actor, "WORK_ITEM_CANCELLED", "work_item", item_id,
                               {"queueId": str(item.queue_id)})
            return self._item(item_id)

    # Engine side

    def dispatch(self, queue_id: UUID) -> None:
        """Starts executions for ready items while the queue has free capacity."""
        with self._db.tx():
            t = TenantContext.require()
            queue = self._db.optional(_QUEUE + " and id = :id for update", t=t, id=queue_id)
            # This run consumes the request; requests made from now on wait for our commit and create a new one.
            self._tasks.cancel("DISPATCH_QUEUE", queue_id)
            if queue is None or queue["status"] != "ACTIVE":
                return
            now = self._lifecycle.now()
            if self._blocked(queue):
                # Items wait. A change of the rules wakes the queue; looking again also covers changed roles.
                self._request_dispatch(queue_id, now + BLOCKED_PAUSE)
                return
            if self._factory.full():
                self._request_dispatch(queue_id, now + FULL_PAUSE)
                return
            busy = self._db.scalar("""
                select count(*) from work_item where tenant_id = :t and queue_id = :q and status = 'IN_PROGRESS'""",
                                   t=t, q=queue_id)
            ready = self._db.all(_ITEM + """
                 and queue_id = :q and (status = 'NEW' or (status = 'RETRY_PENDING' and next_attempt_at <= :now))
                 order by priority desc, created_at, id limit :n for update skip locked""",
                                 t=t, q=queue_id, now=now, n=max(0, queue["max_concurrency"] - busy))
            for row in ready:
                self._start(queue, ItemView(**row), now)
            retry_at = self._db.scalar("""
                select min(next_attempt_at) from work_item
                 where tenant_id = :t and queue_id = :q and status = 'RETRY_PENDING'""", t=t, q=queue_id)
            if retry_at and retry_at > now:
                self._request_dispatch(queue_id, retry_at)

    def _start(self, queue: Row, item: ItemView, now: datetime) -> None:
        attempt = item.attempts + 1
        self._db.execute("""
            update work_item set status = 'IN_PROGRESS', attempts = :a, next_attempt_at = null, updated_at = :now,
                   version = version + 1 where id = :id""", a=attempt, now=now, id=item.id)
        self._event(item.id, "STARTED", item.status, "IN_PROGRESS", f"Attempt {attempt}", ENGINE, now)
        # The item's version makes the key unique for every start; attempts begin again after a requeue.
        e, _ = self._factory.create(Request(
            queue["automation_id"], queue["version_number"], "QUEUE", queue["owner_user_id"], ENGINE,
            environment_id=queue["environment_id"], inputs={queue["item_argument"]: item.payload},
            priority=item.priority, trigger_key=f"queue-item:{item.id}:{item.version}", work_item_id=item.id))
        # If validation already ended the execution, _execution_ending has recorded the outcome.
        self._db.execute("update work_item set execution_id = :e where id = :id", e=e.id, id=item.id)

    def _execution_ending(self, event: ExecutionEnding) -> None:
        """Records the outcome of an item's execution, in the transaction that ends the execution."""
        e = event.execution
        if e.work_item_id is None:
            return
        item = self._item(e.work_item_id, lock=True)
        if item.status != "IN_PROGRESS":
            return
        queue = self._db.one(_QUEUE + " and id = :id", t=e.tenant_id, id=item.queue_id)
        now = self._lifecycle.now()
        code = str((e.error or {}).get("code", ""))
        retry_at = None
        if e.status == ExecutionStatus.SUCCEEDED:
            to, detail = "SUCCEEDED", "Execution succeeded"
        elif e.status == ExecutionStatus.CANCELLED:
            to, detail = "CANCELLED", "Execution cancelled"
        elif e.status in (ExecutionStatus.NEEDS_REVIEW, ExecutionStatus.UNKNOWN):
            to, detail = "DEAD_LETTER", f"Execution ended {e.status}; needs a person"
        elif code.startswith("Business") or code == "ValidationFailed":
            to, detail = "FAILED", f"{code} is not retried"
        elif item.attempts < queue["max_attempts"]:
            delay = queue["retry_initial_seconds"] * float(queue["retry_backoff"]) ** (item.attempts - 1)
            retry_at = now + timedelta(seconds=int(min(delay, MAX_RETRY_SECONDS)))
            to = "RETRY_PENDING"
            detail = (f"Attempt {item.attempts} of {queue['max_attempts']} failed ({code}); "
                      f"retry at {iso_instant(retry_at)}")
        else:
            to, detail = "DEAD_LETTER", f"All {queue['max_attempts']} attempts failed ({code})"
        succeeded = e.status == ExecutionStatus.SUCCEEDED
        error = None if succeeded else error_info(code or e.status, event.error_message or e.status)
        self._db.execute("""
            update work_item set status = :s, next_attempt_at = :retry, result = cast(:r as jsonb),
                   last_error = coalesce(cast(:err as jsonb), last_error), updated_at = :now, version = version + 1
             where id = :id""", s=to, retry=retry_at, r=jsonb(e.outputs) if succeeded else None, err=jsonb(error),
                         now=now, id=item.id)
        self._event(item.id, "OUTCOME", "IN_PROGRESS", to, detail, ENGINE, now, e.id)
        # A slot is free. Dispatching also schedules itself for the next retry.
        self._request_dispatch(item.queue_id, now)

    # Helpers

    def _blocked(self, queue: Row) -> str | None:
        automation = self._directory.automation(queue["automation_id"])
        return self._factory.blocked(automation, queue["version_number"], queue["environment_id"],
                                     queue["owner_user_id"]) if automation else None

    def _request_dispatch(self, queue_id: UUID, due: datetime) -> None:
        self._tasks.request_by("DISPATCH_QUEUE", TenantContext.require(), queue_id, due, 60)

    def _readable(self, queue_id: UUID) -> Row:
        queue = self._db.optional(_QUEUE + " and id = :id", t=TenantContext.require(), id=queue_id)
        if queue is None or not self._access.has(Permission.QUEUE_READ, queue["workspace_id"]):
            raise not_found("Queue")
        return queue

    def _item(self, item_id: UUID, lock: bool = False) -> ItemView:
        row = self._db.optional(_ITEM + " and id = :id" + (" for update" if lock else ""),
                                t=TenantContext.require(), id=item_id)
        if row is None:
            raise not_found("Work item")
        return ItemView(**row)

    def _event(self, item_id: UUID, event: str, before: str | None, after: str, detail: str, actor: Actor, at: datetime,
               execution_id: UUID | None = None) -> None:
        self._db.execute("""
            insert into work_item_event (tenant_id, work_item_id, event, from_status, to_status, execution_id, detail,
                                         actor_user_id, actor_label, occurred_at)
            values (:t, :i, :ev, :before, :after, :e, :d, :uid, :label, :at)""",
                         t=TenantContext.require(), i=item_id, ev=event, before=before, after=after, e=execution_id,
                         d=detail, uid=actor.user_id, label=actor.label, at=at)

    def _views(self, rows: list[Row]) -> list[QueueView]:
        names = self._directory.automation_names({r["automation_id"] for r in rows})
        counts: dict[UUID, dict[str, int]] = {r["id"]: dict.fromkeys(ITEM_STATUSES, 0) for r in rows}
        for c in self._db.all("""
                select queue_id, status, count(*) as n from work_item
                 where tenant_id = :t and queue_id = any(:ids) group by queue_id, status""",
                              t=TenantContext.require(), ids=list(counts)):
            counts[c["queue_id"]][c["status"]] = c["n"]
        full = self._factory.full()
        return [QueueView(**{k: v for k, v in r.items() if k != "tenant_id"}, counts=counts[r["id"]],
                          automation_name=names.get(r["automation_id"], "Automation"), blocked=self._blocked(r) or full)
                for r in rows]


def published_target(directory: AutomationDirectory, automation_id: UUID, version_number: int,
                     environment_id: UUID | None) -> AutomationRef:
    """The automation a queue or trigger runs; refuses versions that cannot run."""
    automation = directory.automation(automation_id)
    if automation is None:
        raise bad_request("The automation does not exist.")
    version = directory.version(automation_id, version_number)
    if version is None:
        raise bad_request(f"Version {version_number} does not exist.")
    if version.status != "PUBLISHED":
        raise bad_request(f"Version {version_number} is not published.")
    if environment_id is not None and directory.environment(environment_id) is None:
        raise bad_request("The environment does not exist.")
    return automation
