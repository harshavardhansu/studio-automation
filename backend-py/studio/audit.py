"""Audit history: an append-only, hash-chained log per tenant and one for the platform."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from studio.identity import AccessControl, Permission
from studio.shared.audit import AuditRecord
from studio.shared.context import TenantContext
from studio.shared.db import Database, Row
from studio.shared.events import EventBus
from studio.shared.models import ApiModel, Page, Timestamp, iso_instant, safe_paging

GENESIS = "0" * 64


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
        key = _chain_key(record.tenant_id)
        # One writer per chain at a time, so sequence numbers and hash links are never forked.
        self._db.execute("select pg_advisory_xact_lock(hashtextextended(:key, 0))", key=f"audit:{key}")
        tail = self._db.optional(
            "select chain_seq, hash from audit_event where chain_key = :key order by chain_seq desc limit 1", key=key)
        event: Row = {
            "id": self._db.scalar("select uuidv7()"),
            "tenant_id": record.tenant_id,
            "chain_key": key,
            "chain_seq": tail["chain_seq"] + 1 if tail else 1,
            "occurred_at": datetime.now(UTC),
            "actor_user_id": record.actor.user_id,
            "actor_label": record.actor.label,
            "action": record.action,
            "resource_type": record.resource_type,
            "resource_id": record.resource_id,
            "outcome": record.outcome,
            "details": json.dumps(record.details, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            "client_ip": record.client_ip,
            "prev_hash": tail["hash"] if tail else GENESIS,
        }
        event["hash"] = event_hash(event)
        columns = ", ".join(event)
        values = ", ".join(f":{name}" for name in event)
        self._db.execute(f"insert into audit_event ({columns}) values ({values})", **event)

    def verify_current_chain(self) -> Verification:
        """Re-computes the current scope's whole chain and reports the first inconsistency, if any."""
        events = self._db.all("select * from audit_event where chain_key = :key order by chain_seq",
                              key=_chain_key(TenantContext.current()))
        previous = GENESIS
        for expected_seq, event in enumerate(events, start=1):
            seq = event["chain_seq"]
            if seq != expected_seq:
                problem = f"Sequence gap: expected {expected_seq}"
            elif event["prev_hash"] != previous:
                problem = "Previous-hash link is broken"
            elif event_hash(event) != event["hash"]:
                problem = "Event content does not match its hash"
            else:
                previous = event["hash"]
                continue
            return Verification(valid=False, events_checked=len(events), first_invalid_seq=seq, problem=problem)
        return Verification(valid=True, events_checked=len(events))

    def search(self, page: int, size: int, *, from_: datetime | None = None, to: datetime | None = None,
               **equals: Any) -> Page[AuditEventView]:
        page, size = safe_paging(page, size)
        params = {name: value for name, value in equals.items() if value is not None}
        where = "chain_key = :key" + "".join(f" and {name} = :{name}" for name in params)
        if from_ is not None:
            where += " and occurred_at >= :from_time"
            params["from_time"] = from_
        if to is not None:
            where += " and occurred_at < :to_time"
            params["to_time"] = to
        params["key"] = _chain_key(TenantContext.current())
        with self._db.tx(readonly=True):
            total = self._db.scalar(f"select count(*) from audit_event where {where}", **params)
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


def tenant_routes(router: APIRouter, log: AuditLog, access: AccessControl) -> None:
    @router.get("/audit-events")
    def tenant_events(action: str | None = None, resourceType: str | None = None, resourceId: str | None = None,
                      actorUserId: UUID | None = None,
                      outcome: Literal["SUCCESS", "DENIED", "FAILURE"] | None = None,
                      from_: Annotated[AwareDatetime | None, Query(alias="from")] = None,
                      to: AwareDatetime | None = None, page: int = 0, size: int = 50) -> Page[AuditEventView]:
        access.require(Permission.AUDIT_READ)
        return log.search(page, size, from_=from_, to=to, action=_clean(action), resource_type=_clean(resourceType),
                          resource_id=_clean(resourceId), actor_user_id=actorUserId, outcome=outcome)

    @router.get("/audit-events/verification")
    def verify_tenant() -> Verification:
        access.require(Permission.AUDIT_READ)
        return log.verify_current_chain()
