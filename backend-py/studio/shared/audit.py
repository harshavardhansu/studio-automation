"""Publishing auditable facts. The audit module stores them in the publisher's transaction."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from studio.shared.context import TenantContext, client_ip
from studio.shared.db import Database
from studio.shared.events import EventBus

Outcome = Literal["SUCCESS", "DENIED", "FAILURE"]


@dataclass(frozen=True)
class Actor:
    """Who performed an audited action."""

    user_id: UUID | None
    label: str


SYSTEM = Actor(None, "system")


@dataclass(frozen=True)
class AuditRecord:
    """``tenant_id`` is None for platform events; ``details`` holds small, non-secret values."""

    tenant_id: UUID | None
    actor: Actor
    action: str
    resource_type: str
    resource_id: str | None
    outcome: Outcome = "SUCCESS"
    details: Mapping[str, Any] = field(default_factory=dict)
    client_ip: str | None = None


class AuditPublisher:
    """``record`` joins the caller's transaction, so the entry exists only if the change commits.
    ``record_independently`` commits on its own, for events that must survive a rolled-back
    request, such as access denials."""

    def __init__(self, db: Database, events: EventBus) -> None:
        self._db = db
        self._events = events

    def record(self, actor: Actor, action: str, resource_type: str, resource_id: object,
               details: Mapping[str, Any] | None = None) -> None:
        self._publish(TenantContext.current(), actor, action, resource_type, resource_id, "SUCCESS", details)

    def record_platform(self, actor: Actor, action: str, resource_type: str, resource_id: object,
                        details: Mapping[str, Any] | None = None) -> None:
        self._publish(None, actor, action, resource_type, resource_id, "SUCCESS", details)

    def record_independently(self, tenant_id: UUID | None, actor: Actor, action: str, resource_type: str,
                             resource_id: object, outcome: Outcome, details: Mapping[str, Any] | None = None) -> None:
        with TenantContext.run_as(tenant_id), self._db.tx(new=True):
            self._publish(tenant_id, actor, action, resource_type, resource_id, outcome, details)

    def _publish(self, tenant_id: UUID | None, actor: Actor, action: str, resource_type: str, resource_id: object,
                 outcome: Outcome, details: Mapping[str, Any] | None) -> None:
        self._events.publish(AuditRecord(tenant_id, actor, action, resource_type,
                                         None if resource_id is None else str(resource_id), outcome,
                                         dict(details or {}), client_ip()))
