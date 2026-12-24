"""Credentials (ADR-0008) against a real Vault, prepared by the project's own setup script."""

import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from testcontainers.core.container import DockerContainer

from studio.app import Platform
from studio.secrets.internal.vault import VaultSecretStore
from studio.shared.context import TenantContext
from studio.shared.errors import ApiError
from studio.shared.hosts import host_allowed
from studio.shared.settings import VaultSettings
from tests.conftest import AUDITOR, VIEWER, Studio, bearer
from tests.test_workforce import new_worker
from tests.wf import Wf

SECRET_ID = str(uuid.uuid4())
SETUP = Path(__file__).resolve().parents[2] / "infra" / "vault"
VALUE = "s3cret-token-value"


@pytest.fixture(scope="module")
def vault() -> Iterator[VaultSettings]:
    container = (DockerContainer("hashicorp/vault:2.2.2", entrypoint=["/bin/sh", "/vault/config/start.sh"])
                 .with_env("STUDIO_VAULT_SECRET_ID", SECRET_ID).with_env("SKIP_SETCAP", "true")
                 .with_volume_mapping(str(SETUP), "/vault/config", "ro").with_exposed_ports(8200))
    with container:
        settings = VaultSettings(f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8200)}",
                                 secret_id=SECRET_ID)
        for _ in range(120):
            try:
                if httpx.post(f"{settings.address}/v1/auth/approle/login", timeout=2, json={
                        "role_id": settings.role_id, "secret_id": SECRET_ID}).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        else:
            pytest.fail(f"Vault did not start: {container.get_logs()}")
        yield settings


@pytest.fixture
def store(platform: Platform, vault: VaultSettings, monkeypatch: pytest.MonkeyPatch) -> Iterator[VaultSecretStore]:
    store = VaultSecretStore(vault)
    monkeypatch.setattr(platform.credentials, "_store", store)
    yield store
    store.close()


def body(**changes: Any) -> dict[str, Any]:
    return {"name": "erp", "type": "BEARER_TOKEN", "allowedHosts": ["api.example.com"], "values": {"token": VALUE},
            **changes}


def reveal(studio: Studio, credential_id: str) -> dict[str, str]:
    with TenantContext.run_as(uuid.UUID(studio.id)):
        return studio.platform.credentials.reveal(uuid.UUID(credential_id), "worker:test", {"taskId": "t"}).values


def test_values_live_only_in_vault(studio: Studio, store: VaultSecretStore) -> None:
    assert studio.get("/credential-store") == {"configured": True, "kind": "HashiCorp Vault"}
    created = studio.post("/credentials", body(description="ERP access"))
    path = f"/credentials/{created['id']}"
    assert (created["valueVersion"], created["lastUsedAt"]) == (1, None)
    assert reveal(studio, created["id"]) == {"token": VALUE}
    assert studio.get(path)["lastUsedAt"]

    # Rotating adds a value version; the earlier one is no longer used.
    rotated = studio.post(f"{path}/rotate", {"values": {"token": "new-value"}, "version": 0}, 200)
    assert (rotated["valueVersion"], rotated["version"]) == (2, 1)
    studio.post(f"{path}/rotate", {"values": {"token": "late"}, "version": 0}, 409)
    assert reveal(studio, created["id"]) == {"token": "new-value"}
    updated = studio.patch(path, {"allowedHosts": ["*.example.com"], "version": 1})
    assert updated["allowedHosts"] == ["*.example.com"]

    # No answer, table or audit record contains a value.
    everything = json.dumps([created, rotated, updated, studio.get("/credentials"), studio.get(path)])
    everything += str(studio.owner("select row_to_json(c)::text from credential c where tenant_id = %s", studio.id))
    everything += str(studio.owner("select row_to_json(a)::text from audit_event a where tenant_id = %s", studio.id))
    assert VALUE not in everything and "new-value" not in everything
    assert {"CREDENTIAL_CREATED", "CREDENTIAL_USED", "CREDENTIAL_ROTATED", "CREDENTIAL_UPDATED"} <= set(
        studio.audited())

    # Deleting removes the value from Vault too.
    secret_path = f"tenants/{studio.id}{path}"
    assert store.read(secret_path, 2) == {"token": "new-value"}
    studio.delete(path)
    studio.get(path, 404)
    with pytest.raises(ApiError, match="not found in the secret store"):
        store.read(secret_path, 2)


def test_a_failed_create_leaves_nothing_in_vault(studio: Studio, store: VaultSecretStore,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    written: list[str] = []
    write = store.write

    def recording(path: str, values: dict[str, str]) -> int:
        written.append(path)
        return write(path, values)

    def failing(*_: Any, **__: Any) -> None:
        raise RuntimeError("audit is down")

    monkeypatch.setattr(store, "write", recording)
    monkeypatch.setattr(studio.platform.credentials._audit, "record", failing)
    studio.post("/credentials", body(), 500)
    monkeypatch.undo()
    assert len(written) == 1
    with pytest.raises(ApiError, match="not found in the secret store"):
        store.read(written[0], 1)


def test_environment_credentials_take_precedence(studio: Studio, store: VaultSecretStore) -> None:
    production = studio.post("/environments", {"name": "Production", "type": "PRODUCTION"})["id"]
    everywhere = studio.post("/credentials", body())["id"]
    bound = studio.post("/credentials", body(environmentId=production))
    assert bound["environmentName"] == "Production"
    studio.post("/credentials", body(), 409)
    studio.post("/credentials", body(environmentId=production), 409)
    with TenantContext.run_as(uuid.UUID(studio.id)):
        resolve = studio.platform.credentials.resolve
        assert [str(c.id) for c in (resolve("erp", uuid.UUID(production)), resolve("erp", None),
                                    resolve("erp", uuid.uuid4())) if c] == [bound["id"], everywhere, everywhere]
        assert resolve("other", None) is None


@pytest.mark.parametrize("changes", [
    {"name": "1st"}, {"name": "a-b"}, {"type": "PASSWORD"}, {"allowedHosts": []}, {"allowedHosts": ["https://a.com"]},
    {"allowedHosts": ["a.com:443"]}, {"allowedHosts": ["*"]}, {"allowedHosts": ["*.com"]}, {"allowedHosts": ["a..b"]},
    {"allowedHosts": [f"h{n}.com" for n in range(21)]}, {"values": {}}, {"values": {"token": " "}},
    {"values": {"token": "a\r\nX-Evil: 1"}}, {"values": {"token": "a", "extra": "b"}},
    {"values": {"token": "a" * 8193}},
    {"type": "BASIC", "values": {"username": "a:b", "password": "c"}},
    {"type": "API_KEY", "headerName": "Authorization", "values": {"key": "k"}},
    {"environmentId": str(uuid.uuid4())}, {"description": "x" * 2001}])
def test_invalid_credentials_are_refused(studio: Studio, store: VaultSecretStore, changes: dict[str, Any]) -> None:
    studio.post("/credentials", body(**changes), 400)
    assert studio.get("/credentials") == []


def test_ssh_keys(studio: Studio, store: VaultSecretStore) -> None:
    for kind in ("OPENSSH ", "RSA ", "EC ", ""):
        values = {"username": "robot", "privateKey": f"-----BEGIN {kind}PRIVATE KEY-----\nAA==\n-----END-----\n"}
        created = studio.post("/credentials", body(name=f"k_{kind.strip()}", type="SSH_KEY", values=values))
        assert reveal(studio, created["id"]) == values
    for bad in ("PuTTY-User-Key-File-3: ssh-ed25519", "-----BEGIN PUBLIC KEY-----\nAA=="):
        studio.post("/credentials", body(type="SSH_KEY", values={"username": "robot", "privateKey": bad}), 400)


OAUTH2 = {"type": "OAUTH2_SECRET", "tokenUrl": "https://login.example.com/t/token", "scope": "api/.default",
          "allowedHosts": ["login.example.com", "api.example.com"],
          "values": {"clientId": "app", "clientSecret": VALUE}}
PEM = {"clientId": "app", "certificate": "-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----\n",
       "privateKey": "-----BEGIN PRIVATE KEY-----\nAA==\n-----END PRIVATE KEY-----\n"}


def test_oauth2_credentials(studio: Studio, store: VaultSecretStore) -> None:
    created = studio.post("/credentials", body(**OAUTH2))
    assert (created["tokenUrl"], created["scope"]) == (OAUTH2["tokenUrl"], OAUTH2["scope"])
    assert "app" not in str(created["description"]) and VALUE not in json.dumps(created)
    with TenantContext.run_as(uuid.UUID(studio.id)):
        given = studio.platform.credentials.reveal(uuid.UUID(created["id"]), "worker:test", {}).for_worker()
    assert given == {"type": "OAUTH2_SECRET", "headerName": None, "allowedHosts": OAUTH2["allowedHosts"],
                     "tokenUrl": OAUTH2["tokenUrl"], "scope": OAUTH2["scope"], "values": OAUTH2["values"]}
    # The secret is sent to the token address, so its host has to stay allowed.
    studio.patch(f"/credentials/{created['id']}", {"allowedHosts": ["api.example.com"], "version": 0}, 400)
    certificate = studio.post("/credentials", body(**{**OAUTH2, "name": "c", "type": "OAUTH2_CERTIFICATE",
                                                      "values": PEM}))
    assert reveal(studio, certificate["id"]) == PEM


@pytest.mark.parametrize("changes", [
    {"tokenUrl": None}, {"tokenUrl": "http://login.example.com/token"}, {"tokenUrl": "https://a:b@login.example.com/"},
    {"allowedHosts": ["api.example.com"]}, {"scope": "a\nb"}, {"values": {"clientId": "app"}},
    {"type": "OAUTH2_CERTIFICATE"}, {"type": "OAUTH2_CERTIFICATE", "values": {**PEM, "privateKey": "secret"}},
    {"type": "BEARER_TOKEN", "values": {"token": "x"}}])
def test_invalid_oauth2_credentials_are_refused(studio: Studio, store: VaultSecretStore, changes: dict[str, Any]
                                                ) -> None:
    studio.post("/credentials", body(**{**OAUTH2, **changes}), 400)


def test_permissions_and_tenant_isolation(studio: Studio, store: VaultSecretStore) -> None:
    created = studio.post("/credentials", body(type="API_KEY", values={"key": "k"}))
    assert created["headerName"] == "X-Api-Key"
    auditor, viewer = studio.with_role(AUDITOR), studio.with_role(VIEWER)
    assert len(studio.get("/credentials", user=auditor)) == 1
    studio.post("/credentials", body(name="x"), 403, auditor)
    studio.get("/credentials", 403, viewer)
    other = Studio(studio.api, studio.platform, studio.clock, studio.owner_url)
    other.get(f"/credentials/{created['id']}", 404)
    with pytest.raises(ApiError, match="Credential was not found"):
        reveal(other, created["id"])


def test_without_a_working_vault_nothing_is_stored(studio: Studio, vault: VaultSettings,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    for settings, kind in [
            (VaultSettings(), "secret-store-not-configured"),
            (VaultSettings("http://127.0.0.1:9", secret_id="x", timeout=1), "secret-store-unavailable"),
            (VaultSettings(vault.address, secret_id="wrong"), "secret-store-unavailable")]:
        monkeypatch.setattr(studio.platform.credentials, "_store", VaultSecretStore(settings))
        assert studio.post("/credentials", body(), 503)["type"].endswith(f":{kind}")
        assert studio.get("/credentials") == []
    assert SECRET_ID not in repr(vault)


def test_a_closed_vault_is_named(vault: VaultSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    """After a restart Vault answers 503 to everything until somebody opens it."""
    store = VaultSecretStore(vault)
    path = f"tenants/{uuid.uuid4()}/credentials/{uuid.uuid4()}"
    store.write(path, {"password": "x"})
    closed = httpx.Client(base_url="http://vault.test", transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    monkeypatch.setattr(store, "_http", closed)
    for signed_in in (True, False):
        if not signed_in:
            monkeypatch.setattr(store, "_token", "")
        with pytest.raises(ApiError, match="closed or not ready"):
            store.read(path, 1)
    assert store.state() == "SEALED"


def test_a_refused_token_is_replaced_and_the_platform_policy_is_narrow(vault: VaultSettings) -> None:
    store = VaultSecretStore(vault)
    path = f"tenants/{uuid.uuid4()}/credentials/{uuid.uuid4()}"
    store._token, store._token_expires = "revoked", time.monotonic() + 9999
    assert store.write(path, {"token": "a"}) == 1
    with pytest.raises(ValueError, match="Not a credential path"):
        store.read("../sys/policy", 1)
    headers = {"X-Vault-Token": store._token}
    for forbidden in ("sys/policies/acl", "studio/data/other", "auth/approle/role/studio-platform/secret-id"):
        assert httpx.get(f"{vault.address}/v1/{forbidden}", headers=headers).status_code == 403


def api_workflow(url: str = "'https://api.example.com/invoices'") -> dict[str, Any]:
    return (Wf().var("r", "OBJECT", "{}").out("n", "INTEGER").credential("erp").node("start", "start")
            .node("call", "httpRequest", method="POST", url=url, credential="erp", responseVariable="r")
            .node("end", "end", outputs={"n": "int(r.body.n)"}).link("start>call", "call>end").as_map())


def test_a_worker_gets_the_value_only_while_it_runs_a_task_that_needs_it(studio: Studio, store: VaultSecretStore
                                                                         ) -> None:
    credential = studio.post("/credentials", body())["id"]
    w, other = new_worker(studio, capabilities=["http"]), new_worker(studio, "Other", capabilities=["http"])
    e = studio.start(studio.published("Invoices", api_workflow()))["id"]
    studio.run()
    task = w.claim()
    assert task["payload"]["credential"] == {"id": credential, "name": "erp", "type": "BEARER_TOKEN",
                                             "headerName": None, "allowedHosts": ["api.example.com"]}
    path = f"/tasks/{task['taskId']}/credential"
    w.post(path, expected=409)
    w.post(f"/tasks/{task['taskId']}/start")
    other.post(path, expected=404)
    assert studio.api.client.post(f"/api/v1/worker{path}", headers=bearer(studio.admin)).status_code == 401
    answer = studio.api.client.post(f"/api/v1/worker{path}", headers=w.headers)
    assert (answer.json()["values"], answer.headers["cache-control"]) == ({"token": VALUE}, "no-store")
    assert w.result(task["taskId"], outputs={"status": 200, "body": {"n": 3, "text": "x" * 200_000}})["accepted"]
    w.post(path, expected=409)
    studio.run()
    assert studio.execution(e)["outputs"] == {"n": 3}
    used = studio.owner("select details::text from audit_event where tenant_id = %s and action = 'CREDENTIAL_USED'",
                        studio.id)
    assert len(used) == 1 and e in used[0] and task["taskId"] in used[0]
    rows = studio.owner("select row_to_json(t)::text from worker_task t where tenant_id = %s", studio.id)
    rows += studio.owner("select snapshot::text from execution where tenant_id = %s", studio.id)
    assert VALUE not in str(rows)


def test_an_unclear_api_outcome_ends_the_execution_as_unknown(studio: Studio, store: VaultSecretStore) -> None:
    studio.post("/credentials", body())
    w = new_worker(studio, capabilities=["http"])
    e = studio.start(studio.published("Invoices", api_workflow()))["id"]
    studio.run()
    w.result(w.begin(), "UNKNOWN", code="OutcomeUnknown")
    studio.run()
    ended = studio.execution(e)
    assert (ended["status"], ended["error"]["code"]) == ("UNKNOWN", "OutcomeUnknown")
    assert "TASK_UNKNOWN" in [x["event"] for x in studio.get(f"/workers/{w.id}/events")]


def test_missing_credentials_and_foreign_hosts_stop_before_a_worker_is_asked(studio: Studio, store: VaultSecretStore
                                                                             ) -> None:
    automation = studio.published("Invoices", api_workflow())
    missing = studio.start(automation)
    assert missing["status"] == "FAILED" and "there is no credential 'erp'" in missing["error"]["message"]
    studio.post("/credentials", body())
    e = studio.start(studio.published("Elsewhere", api_workflow("'https://evil.example.org/'")))["id"]
    studio.run()
    assert studio.execution(e)["error"]["code"] == "HostNotAllowed"
    assert studio.get(f"/executions/{e}/worker-tasks") == []


def test_allowed_hosts() -> None:
    allowed = ["api.example.com", "*.shop.example", "[::1]"]
    for host in ("api.example.com", "API.example.com", "eu.shop.example", "a.b.shop.example", "::1", "[::1]"):
        assert host_allowed(allowed, host), host
    for host in ("example.com", "evil-api.example.com", "api.example.com.evil.org", "shop.example", ".shop.example",
                 "evilshop.example", "", None):
        assert not host_allowed(allowed, host), host
