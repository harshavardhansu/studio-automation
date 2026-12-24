"""Domain events between modules, delivered synchronously inside the publisher's transaction."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from studio.shared.db import Database


@dataclass(frozen=True)
class Notice:
    """Something members should be told, in the application."""

    tenant_id: UUID
    user_ids: list[UUID]
    category: str
    severity: str
    title: str
    body: str
    resource_type: str
    resource_id: str


class EventBus:
    def __init__(self) -> None:
        self._listeners: dict[type, list[Callable[[Any], None]]] = defaultdict(list)

    def subscribe[E](self, event_type: type[E], listener: Callable[[E], None]) -> None:
        self._listeners[event_type].append(listener)

    def publish(self, event: object) -> None:
        """A change and what its listeners write commit or fail together, so a transaction is required."""
        if not Database.in_transaction():
            raise RuntimeError(f"{type(event).__name__} must be published inside a transaction")
        for listener in self._listeners[type(event)]:
            listener(event)
