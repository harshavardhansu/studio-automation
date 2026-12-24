"""Audit history: an append-only, hash-chained log per tenant and one for the platform."""

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime

from studio.identity import AccessControl, CurrentUserProvider, Permission
from studio.shared.audit import AuditPublisher, AuditRecord
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, Page, Timestamp, iso_instant, safe_paging

GENESIS = "0" * 64
PART = 1000  # entries verified at a time in the background
# Actions that change who may do what, or how the platform is guarded. Denials count too.
SECURITY = ("^(ACCESS|MEMBER|ROLE|GROUP|CREDENTIAL|RELEASE|RETENTION|PACKAGE|TENANT|PLATFORM_ADMIN|AUDIT|SIGN_IN)_"
            "|^EXECUTION_(POLICY|HOLD)|^ENVIRONMENT_(RULES|STOPPED|RESUMED)|^USER_IDENTITY"
            "|^WORKER_(REGISTERED|REGISTRATION|REVOKED|QUARANTINED|RELEASED)")
_EXPORTED = ("chain_seq", "occurred_at", "actor_label", "action", "resource_type", "resource_id", "outcome", "details",
             "client_ip", "id", "actor_user_id", "prev_hash", "hash")


def event_hash(event: Row) -> str:
    """SHA-256 over all fields. Each is length-prefixed, so two different events can never produce
    the same input. Lengths count UTF-16 units, as in the chains written by the Java backend."""
    fields = [
        str(event["id"]), event["chain_key"], str(event["chain_seq"]), iso_instant(event["occurred_at"]),
        str(event["actor_user_id"] or ""), event["actor_label"], event["action"], event["resource_type"],
        event["resource_id"] or "", event["outcome"], event["details"], event["client_ip"] or "", event["prev_hash"],
    ]
    text = "".join(f"{len(f.encode('utf-16-le')) // 2}:{f}|" for f in fields)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class AuditEventView(ApiModel):
    id: UUID
    sequence: int
    occurred_at: Timestamp
    actor_user_id: UUID | None
    actor_label: str
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    details: dict[str, Any]
    client_ip: str | None
    hash: str


class Verification(ApiModel):
    valid: bool
    events_checked: int
    first_invalid_seq: int | None = None
    problem: str | None = None


def _chain_key(tenant_id: UUID | None) -> str:
    return "platform" if tenant_id is None else str(tenant_id)


class AuditLog:
    def __init__(self, db: Database, events: EventBus) -> None:
        self._db = db
        events.subscribe(AuditRecord, self._append)

    def _append(self, record: AuditRecord) -> None:
        if record.tenant_id != TenantContext.current():
            raise RuntimeError("Audit record tenant does not match the active tenant context")
        # Details may be changed by the caller later on, so they are written down now.
        details = json.dumps(record.details, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self._db.collect(self._write, (record, details, datetime.now(UTC)))

    def _write(self, records: list[tuple[AuditRecord, str, datetime]]) -> None:
        """At the end of the transaction, because everybody else who writes to this chain has to wait from here on."""
        chains: dict[str, list[tuple[AuditRecord, str, datetime]]] = {}
        for record in records:
            chains.setdefault(_chain_key(record[0].tenant_id), []).append(record)
        for key in sorted(chains):  # always in the same order, so that two transactions cannot wait for each other
            if len(chains) > 1:  # a new tenant: one entry for the platform, others for the tenant
                self._db.execute("select set_config('app.tenant_id', :t, true)",
                                 t=str(chains[key][0][0].tenant_id or ""))
            self._link(key, chains[key])

    def _link(self, key: str, records: list[tuple[AuditRecord, str, datetime]]) -> None:
        # One writer per chain at a time, so sequence numbers and hash links are never forked.
        self._db.execute("select pg_advisory_xact_lock(hashtextextended(:key, 0))", key=f"audit:{key}")
        tail = self._db.one("""
            select array(select uuidv7() from generate_series(1, :n)) as ids, t.chain_seq, t.hash
              from (values (1)) one left join lateral (
                   select chain_seq, hash from audit_event where chain_key = :key order by chain_seq desc limit 1) t
                on true""", key=key, n=len(records))
        previous, events = tail["hash"] or GENESIS, list[Row]()
        for n, (record, details, at) in enumerate(records):
            event: Row = {
                "id": tail["ids"][n], "tenant_id": record.tenant_id, "chain_key": key,
                "chain_seq": (tail["chain_seq"] or 0) + 1 + n, "occurred_at": at,
                "actor_user_id": record.actor.user_id, "actor_label": record.actor.label, "action": record.action,
                "resource_type": record.resource_type, "resource_id": record.resource_id, "outcome": record.outcome,
                "details": details, "client_ip": record.client_ip, "prev_hash": previous,
            }
            previous = event["hash"] = event_hash(event)
            events.append(event)
        columns, values = ", ".join(events[0]), ", ".join(f":{name}" for name in events[0])
        self._db.execute_many(f"insert into audit_event ({columns}) values ({values})", events)

    def verify_current_chain(self) -> Verification:
        """Re-computes the current scope's whole chain and reports the first inconsistency, if any."""
        previous, checked = GENESIS, 0
        for event in self.export():  # in parts: it may be long
            seq = event["chain_seq"]
            if seq != checked + 1:
                problem = f"Sequence gap: expected {checked + 1}"
            elif event["prev_hash"] != previous:
                problem = "Previous-hash link is broken"
            elif event_hash(event) != event["hash"]:
                problem = "Event content does not match its hash"
            else:
                previous, checked = event["hash"], seq
                continue
            return Verification(valid=False, events_checked=checked, first_invalid_seq=seq, problem=problem)
        return Verification(valid=True, events_checked=checked)

    def check_part(self) -> str | None:
        """Verifies the next part of the current tenant's chain, over and over, and that its end is still the one
        seen last: shortening or rewriting the history shows, not only a changed entry. Returns the problem."""
        key = _chain_key(TenantContext.current())
        with self._db.tx():
            mark = self._db.optional("select * from audit_checkpoint where tenant_id = :t for update",
                                     t=TenantContext.require()) or {"checked_seq": 0, "checked_hash": GENESIS,
                                                                    "head_seq": 0, "head_hash": GENESIS}
            for seq, expected in ((mark["head_seq"], mark["head_hash"]), (mark["checked_seq"], mark["checked_hash"])):
                if seq and self._db.scalar("select hash from audit_event where chain_key = :k and chain_seq = :s",
                                           k=key, s=seq) != expected:
                    return f"Entry {seq} is missing or was replaced."
            previous, last = mark["checked_hash"], mark["checked_seq"]
            events = self._db.all("""select * from audit_event where chain_key = :k and chain_seq > :s
                                     order by chain_seq limit :n""", k=key, s=last, n=PART)
            for event in events:
                if (
                    event["chain_seq"] != last + 1
                    or event["prev_hash"] != previous
                    or event_hash(event) != event["hash"]
                ):
                    return f"Entry {event['chain_seq']} does not match its checksum or the entry before it."
                previous, last = event["hash"], event["chain_seq"]
            head = self._db.optional(
                "select chain_seq, hash from audit_event where chain_key = :k order by chain_seq desc limit 1", k=key
            ) or {"chain_seq": 0, "hash": GENESIS}
            if len(events) < PART:
                previous, last = GENESIS, 0  # at the end: begin again
            self._db.execute(
                """
                insert into audit_checkpoint (tenant_id, checked_seq, checked_hash, head_seq, head_hash)
                values (:t, :s, :h, :hs, :hh)
                on conflict (tenant_id) do update set checked_seq = excluded.checked_seq,
                    checked_hash = excluded.checked_hash, head_seq = excluded.head_seq,
                    head_hash = excluded.head_hash""",
                t=TenantContext.require(),
                s=last,
                h=previous,
                hs=head["chain_seq"],
                hh=head["hash"],
            )
        return None

    def export(self, **filters: Any) -> Iterator[Row]:
        """All matching events, oldest first, read in parts."""
        where, params = self._where(**filters)
        last = 0
        while rows := self._db.all(f"""select * from audit_event where {where} and chain_seq > :last
                                       order by chain_seq limit 2000""", **params, last=last):
            yield from rows
            last = rows[-1]["chain_seq"]

    @staticmethod
    def _where(*, from_: datetime | None = None, to: datetime | None = None, text: str | None = None,
               security: bool = False, **equals: Any) -> tuple[str, dict[str, Any]]:
        params = {name: value for name, value in equals.items() if value is not None}
        where = "chain_key = :key" + "".join(f" and {name} = :{name}" for name in params)
        if from_ is not None:
            where += " and occurred_at >= :from_time"
            params["from_time"] = from_
        if to is not None:
            where += " and occurred_at < :to_time"
            params["to_time"] = to
        if text:
            where += (" and concat_ws(' ', actor_label, action, resource_type, resource_id, details, client_ip)"
                      " ilike :like")
            params["like"] = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        if security:
            where += " and (outcome <> 'SUCCESS' or action ~ :security)"
            params["security"] = SECURITY
        return where, {**params, "key": _chain_key(TenantContext.current())}

    def search(self, page: int, size: int, **filters: Any) -> Page[AuditEventView]:
        page, size = safe_paging(page, size)
        where, params = self._where(**filters)
        with self._db.tx(readonly=True):
            # Entries are numbered without gaps, so without a filter nothing has to be counted.
            total = self._db.scalar(f"select {'count(*)' if ' and ' in where else 'coalesce(max(chain_seq), 0)'} "
                                    f"from audit_event where {where}", **params)
            rows = self._db.all(
                f"select * from audit_event where {where} order by chain_seq desc limit :limit offset :offset",
                limit=size, offset=page * size, **params)
        items = [AuditEventView(**{**r, "sequence": r["chain_seq"], "details": json.loads(r["details"])})
                 for r in rows]
        return Page(items=items, page=page, size=size, total_items=total)


def _clean(value: str | None) -> str | None:
    return (value or "").strip() or None


def platform_routes(router: APIRouter, log: AuditLog, access: AccessControl) -> None:
    @router.get("/platform/audit-events")
    def platform_events(action: str | None = None, page: int = 0, size: int = 50) -> Page[AuditEventView]:
        access.require_platform_admin()
        return log.search(page, size, action=_clean(action))

    @router.get("/platform/audit-events/verification")
    def verify_platform() -> Verification:
        access.require_platform_admin()
        return log.verify_current_chain()


def _csv(rows: Iterator[Row]) -> Iterator[str]:
    """Text that a spreadsheet would take for a formula gets an apostrophe."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(_EXPORTED)
    for row in rows:
        values = [iso_instant(row["occurred_at"]) if c == "occurred_at" else str(row[c] if row[c] is not None else "")
                  for c in _EXPORTED]
        writer.writerow([f"'{v}" if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v for v in values])
        if buffer.tell() > 64_000:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue()


def _json_lines(rows: Iterator[Row]) -> Iterator[str]:
    """Every field that a hash covers, so the chain can be checked without the platform."""
    for row in rows:
        yield json.dumps({**{c: row[c] for c in ("chain_key", *_EXPORTED)},
                          "occurred_at": iso_instant(row["occurred_at"])}, default=str, ensure_ascii=False) + "\n"


def tenant_routes(router: APIRouter, log: AuditLog, access: AccessControl, current_user: CurrentUserProvider,
                  audit: AuditPublisher) -> None:
    def filters(action: str | None = None, resourceType: str | None = None, resourceId: str | None = None,
                actorUserId: UUID | None = None, outcome: Literal["SUCCESS", "DENIED", "FAILURE"] | None = None,
                from_: Annotated[AwareDatetime | None, Query(alias="from")] = None, to: AwareDatetime | None = None,
                q: Annotated[str | None, Query(max_length=200)] = None, security: bool = False) -> dict[str, Any]:
        """``q``: text in the actor, action, resource or details. ``security``: only security-relevant events."""
        return {"from_": from_, "to": to, "text": _clean(q), "security": security, "action": _clean(action),
                "resource_type": _clean(resourceType), "resource_id": _clean(resourceId),
                "actor_user_id": actorUserId, "outcome": outcome}

    Filters = Annotated[dict[str, Any], Depends(filters)]

    @router.get("/audit-events")
    def tenant_events(chosen: Filters, page: int = 0, size: int = 50) -> Page[AuditEventView]:
        access.require(Permission.AUDIT_READ)
        return log.search(page, size, **chosen)

    @router.get("/audit-events/export")
    def export_events(chosen: Filters, format: Literal["csv", "jsonl"] = "csv") -> StreamingResponse:
        access.require(Permission.AUDIT_READ)
        audit.record_independently(TenantContext.require(), current_user.get().actor, "AUDIT_EXPORTED", "audit", None,
                                   "SUCCESS", {"format": format, **{k.rstrip("_"): str(v) for k, v in chosen.items()
                                                                    if v}})
        rows = log.export(**chosen)
        return StreamingResponse(_csv(rows) if format == "csv" else _json_lines(rows),
                                 media_type="text/csv" if format == "csv" else "application/x-ndjson",
                                 headers={"Content-Disposition": f'attachment; filename="audit.{format}"'})

    @router.get("/audit-events/verification")
    def verify_tenant() -> Verification:
        access.require(Permission.AUDIT_READ)
        return log.verify_current_chain()
