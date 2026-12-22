"""``Idempotency-Key`` support for requests that create resources.

The first request with a key creates the resource, a repeat with the same body returns it, and a repeat
with a different body is rejected. Concurrent requests with one key wait for each other.
"""

import hashlib
from typing import Any
from uuid import UUID

from studio.orchestration.internal.lifecycle import jsonb
from studio.shared.context import TenantContext
from studio.shared.db import Database
from studio.shared.errors import ApiError, bad_request


class Idempotency:
    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def hash(request: dict[str, Any]) -> str:
        """Object keys are sorted, so their order in the request does not matter."""
        return hashlib.sha256((jsonb(request) or "").encode("utf-8", "surrogatepass")).hexdigest()

    def lookup(self, scope: str, key: str, request_hash: str) -> UUID | None:
        """Locks the key for this transaction and returns what an earlier identical request created."""
        assert self._db.in_transaction()
        if not key.strip() or len(key) > 200:
            raise bad_request("Idempotency-Key must be 1 to 200 characters.")
        tenant_id = TenantContext.require()
        self._db.scalar("select pg_advisory_xact_lock(hashtextextended(:k, 0))", k=f"{tenant_id}|{scope}|{key}")
        row = self._db.optional("""
            select request_hash, resource_id from idempotency_key where tenant_id = :t and scope = :s and key = :k""",
                                t=tenant_id, s=scope, k=key)
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise ApiError(422, "idempotency-key-reused", "Idempotency key reused",
                           "This Idempotency-Key was already used for a different request.")
        resource_id: UUID = row["resource_id"]
        return resource_id

    def remember(self, scope: str, key: str, request_hash: str, resource_id: UUID) -> None:
        self._db.execute("""
            insert into idempotency_key (tenant_id, scope, key, request_hash, resource_id)
            values (:t, :s, :k, :h, :r)""", t=TenantContext.require(), s=scope, k=key, h=request_hash, r=resource_id)
