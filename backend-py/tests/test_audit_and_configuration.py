"""Tamper-evident audit history, sign-in recording and configuration management."""

import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from studio.audit import event_hash
from tests.conftest import AUDITOR, PLATFORM_ADMIN, VIEWER, Api, Tenant, unique


def test_audit_chain_verifies_and_detects_tampering(tenant: Tenant, postgres: str) -> None:
    tenant.post("/workspaces", {"name": "Audited"})
    tenant.post("/environments", {"name": "Test", "type": "TEST"})
    verification = tenant.get("/audit-events/verification")
    assert verification["valid"] is True
    assert verification["eventsChecked"] >= 5

    with psycopg.connect(postgres, autocommit=True) as owner:
        tamper = "update audit_event set actor_label = 'someone-else' where chain_key = %s and chain_seq = 2"
        # Even the owner cannot update audit rows while the append-only trigger is in place.
        with pytest.raises(psycopg.Error, match="append-only"):
            owner.execute(tamper, [tenant.id])
        # Simulate an attacker with full database control who bypasses the trigger.
        owner.execute("alter table audit_event disable trigger audit_event_no_update_delete")
        owner.execute(tamper, [tenant.id])
        owner.execute("alter table audit_event enable trigger audit_event_no_update_delete")

    tampered = tenant.get("/audit-events/verification")
    assert tampered["valid"] is False
    assert tampered["firstInvalidSeq"] == 2


def test_audit_hash_is_unambiguous_across_fields() -> None:
    event = {"id": uuid.UUID(int=1), "chain_key": "platform", "chain_seq": 1, "occurred_at": datetime.now(UTC),
             "actor_user_id": None, "actor_label": "ab", "action": "c", "resource_type": "t", "resource_id": None,
             "outcome": "SUCCESS", "details": "{}", "client_ip": None, "prev_hash": "0" * 64}
    assert event_hash(event) != event_hash({**event, "actor_label": "a", "action": "bc"})


def test_audit_read_requires_permission(tenant: Tenant) -> None:
    viewer, viewer_id = tenant.member("viewer")
    tenant.assign(VIEWER, userId=viewer_id)
    tenant.get("/audit-events", 403, user=viewer)
    tenant.assign(AUDITOR, userId=viewer_id)
    tenant.get("/audit-events", user=viewer)


def test_audit_search_filters_by_time(tenant: Tenant) -> None:
    assert tenant.get("/audit-events?to=2020-01-01T00:00:00Z")["totalItems"] == 0
    assert tenant.get("/audit-events?from=2020-01-01T00:00:00Z")["totalItems"] >= 3
    assert "from" in tenant.get("/audit-events?from=yesterday", 400)["detail"]


def test_sign_ins_and_rejected_sign_ins_are_recorded_in_platform_audit(api: Api, tenant: Tenant) -> None:
    api.get("/api/v1/me", tenant.admin)
    stranger = unique("stranger")
    api.get("/api/v1/me", stranger, 403)

    def labels(action: str) -> list[str]:
        events = api.get(f"/api/v1/platform/audit-events?action={action}&size=200", PLATFORM_ADMIN)
        return [e["actorLabel"] for e in events["items"]]

    assert tenant.admin in labels("USER_SIGNED_IN")
    assert stranger in labels("SIGN_IN_REJECTED")
    assert api.get("/api/v1/platform/audit-events/verification", PLATFORM_ADMIN)["valid"] is True


def test_configuration_supports_defaults_and_environment_overrides_but_no_secrets(tenant: Tenant) -> None:
    env = tenant.post("/environments", {"name": "Prod", "type": "PRODUCTION"})["id"]
    size = {"key": "invoice.batch-size"}
    tenant.put("/configuration", {**size, "value": 50})
    override = tenant.put("/configuration", {**size, "environmentId": env, "value": 200})
    tenant.put("/configuration", {**size, "value": 10}, 409)
    tenant.put("/configuration", {**size, "environmentId": env, "value": 300, "version": 0})
    tenant.put("/configuration", {**size, "environmentId": env, "value": 400, "version": 0}, 409)
    tenant.put("/configuration", {"key": "sap.api-key", "value": "abc"}, 400)
    tenant.put("/configuration", {"key": "mail.settings", "value": {"host": "smtp.example.test", "ports": [25, 587]}})

    entries = tenant.get("/configuration")
    assert [e["key"] for e in entries] == ["invoice.batch-size", "invoice.batch-size", "mail.settings"]
    assert entries[1]["value"] == 300
    assert entries[2]["value"]["ports"][1] == 587
    tenant.delete(f"/configuration/{override['id']}")
    assert len(tenant.get("/configuration")) == 2
