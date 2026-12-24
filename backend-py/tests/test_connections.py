"""Connections and connector operations (ADR-0011), with the test acting as the worker."""

import uuid
from datetime import timedelta
from typing import Any

import pytest

from studio.connectors import CONNECTORS, MANIFESTS
from studio.secrets.internal.vault import VaultSecretStore
from studio.shared.context import TenantContext
from studio.workflow import DataType, Options, run, validate
from tests.conftest import AUDITOR, VIEWER, Studio
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_interpreter import FakeHost
from tests.test_workforce import Worker, new_worker
from tests.wf import StubEnvironment, Wf

SQL, EMAIL = "connector:sql:1", "connector:email:1"
CONFIG = {"database": "postgresql", "host": "db.example.com", "name": "erp"}


@pytest.fixture
def credential(studio: Studio, store: VaultSecretStore) -> str:  # noqa: F811
    created: str = studio.post("/credentials", {
        "name": "erp_login", "type": "BASIC", "allowedHosts": ["db.example.com"],
        "values": {"username": "robot", "password": "very-secret"}})["id"]
    return created


def body(credential: str | None, **changes: Any) -> dict[str, Any]:
    return {"name": "erp", "connector": "sql", "config": CONFIG, "credentialId": credential, **changes}


def workflow(**config: Any) -> Wf:
    settings = {"connector": "sql", "connectorVersion": 1, "operation": "query", "connection": "erp",
                "inputs": {"statement": "select n from t where id = :id", "parameters": "{'id': id}"},
                "resultVariable": "r", **config}
    return (Wf().arg("id", "INTEGER").out("n", "INTEGER").var("r", "OBJECT", "{}").node("start", "start")
            .node("read", "connectorOperation", **settings)
            .node("end", "end", outputs={"n": "int(r.rows[0].n)"}).link("start>read", "read>end"))


# Manifests

def test_manifests_are_complete() -> None:
    assert set(CONNECTORS) == {"ai", "sql", "email", "microsoft365", "sftp", "files"}
    for manifest in MANIFESTS:
        connector = CONNECTORS[manifest["key"]]
        assert manifest["errors"] and connector.capability == f"connector:{connector.key}:1"
        for operation in connector.operations.values():
            assert operation.outputs
            for p in (*operation.inputs.values(), *operation.outputs.values()):
                assert p.type in DataType.__members__, p


@pytest.mark.parametrize("change, message", [
    ({"host": None}, "Server is required"), ({"host": "https://db.example.com"}, "must be a host name"),
    ({"port": 0}, "from 1 to 65535"), ({"port": "5432"}, "whole number"), ({"port": True}, "whole number"),
    ({"database": "oracle"}, "must be one of"), ({"tls": "off"}, "only for the worker's own machine"),
    ({"name": "a\nb"}, "single line"), ({"password": "x"}, "no setting 'password'")])
def test_settings_are_checked(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        CONNECTORS["sql"].check_config({**CONFIG, **change})


def test_defaults_are_filled_in() -> None:
    assert CONNECTORS["sql"].check_config({**CONFIG, "host": " DB.Example.com "}) == {**CONFIG, "tls": "verify"}
    assert CONNECTORS["sql"].check_config({**CONFIG, "host": "localhost", "tls": "off"})["tls"] == "off"


# Workflows

@pytest.mark.parametrize("config, code", [
    ({}, None), ({"connector": "sap"}, "unknown-connector"), ({"connectorVersion": 2}, "connector-version"),
    ({"operation": "drop"}, "unknown-operation"), ({"inputs": {}}, "missing-input"), ({"connection": ""}, "required"),
    ({"connection": "a b"}, "invalid-name"), ({"inputs": {"statement": "select 1", "x": "1"}}, "unknown-input"),
    ({"inputs": {"statement": "select 1", "maxRows": "'many'"}}, "type-mismatch"),
    ({"operationTimeoutSeconds": 301}, "out-of-range")])
def test_workflows_are_checked_against_the_manifest(config: dict[str, Any], code: str | None) -> None:
    issues = [i.code for i in validate(workflow(**config).build(), StubEnvironment()).errors]
    assert (code in issues) if code else issues == [], issues


def test_a_statement_is_never_computed_from_data() -> None:
    environment, host = StubEnvironment(), FakeHost()
    environment.connections["erp"] = {"id": "c1", "name": "erp", "connector": "sql", "version": 1, "config": CONFIG,
                                      "pool": "dc", "operationsPerMinute": 5, "credential": {"id": "k1"}}
    run(workflow().build(), {"id": 7}, environment, Options(host=host))
    assert host.pending["main||read@1"].details == {
        "capability": SQL, "interactive": False, "pool": "dc", "connectionId": "c1", "operationsPerMinute": 5,
        "attempt": 1, "task": {
            "type": "connector", "connector": "sql", "version": 1, "operation": "query",
            "connection": {"id": "c1", "name": "erp"}, "config": CONFIG, "credential": {"id": "k1"},
            "inputs": {"statement": "select n from t where id = :id", "parameters": {"id": 7}}, "timeoutSeconds": 30}}
    limited = workflow(inputs={"statement": "select 1", "maxRows": "id"}).build()
    trace = run(limited, {"id": 0}, environment, Options(host=FakeHost()))
    assert trace.error and trace.error.code == "InvalidInput"


# Connections

def test_management(studio: Studio, credential: str) -> None:
    offered = [m["key"] for m in studio.get("/connectors", user=studio.with_role(VIEWER))]
    assert offered == ["ai", "email", "files", "microsoft365", "sftp", "sql"]
    created = studio.post("/connections", body(credential, description=" ERP "))
    path = f"/connections/{created['id']}"
    assert (created["config"]["tls"], created["health"], created["description"]) == ("verify", "UNKNOWN", "ERP")
    studio.post("/connections", body(credential), 409)
    changed = studio.patch(path, {"version": 0, "connection": body(credential, operationsPerMinute=5, enabled=False)})
    assert (changed["operationsPerMinute"], changed["enabled"], changed["version"]) == (5, False, 1)
    studio.patch(path, {"version": 0, "connection": body(credential)}, 409)
    studio.patch(path, {"version": 1, "connection": body(credential, name="other")}, 400)
    # A credential in use cannot disappear.
    studio.delete(f"/credentials/{credential}", 409)
    studio.delete(path)
    studio.delete(f"/credentials/{credential}")
    assert {"CONNECTION_CREATED", "CONNECTION_UPDATED", "CONNECTION_DELETED"} <= set(studio.audited())


def test_invalid_connections_are_refused(studio: Studio, credential: str) -> None:
    token = studio.post("/credentials", {"name": "token", "type": "BEARER_TOKEN", "allowedHosts": ["db.example.com"],
                                         "values": {"token": "x"}})["id"]
    production = studio.post("/environments", {"name": "Production", "type": "PRODUCTION"})["id"]
    bound = studio.post("/credentials", {
        "name": "prod", "type": "BASIC", "allowedHosts": ["db.example.com"], "environmentId": production,
        "values": {"username": "a", "password": "b"}})["id"]
    for changes in ({"name": "a b"}, {"connector": "sap"}, {"config": {}}, {"credentialId": None},
                    {"credentialId": token}, {"credentialId": str(uuid.uuid4())}, {"credentialId": bound},
                    {"config": {**CONFIG, "host": "other.example.com"}}, {"pool": "A B"},
                    {"operationsPerMinute": 0}, {"checkIntervalMinutes": 1}, {"environmentId": str(uuid.uuid4())}):
        studio.post("/connections", body(credential, **changes), 400)
    assert studio.get("/connections") == []
    studio.post("/connections", body(bound, environmentId=production))


def test_permissions_and_isolation(studio: Studio, credential: str) -> None:
    created = studio.post("/connections", body(credential))
    auditor, viewer = studio.with_role(AUDITOR), studio.with_role(VIEWER)
    assert len(studio.get("/connections", user=auditor)) == 1
    studio.post("/connections", body(credential, name="x"), 403, auditor)
    studio.post(f"/connections/{created['id']}/test", None, 403, auditor)
    studio.get("/connections", 403, viewer)
    other = Studio(studio.api, studio.platform, studio.clock, studio.owner_url)
    other.get(f"/connections/{created['id']}", 404)
    # Another tenant's credential cannot be used.
    other.post("/connections", body(credential), 400)
    for table in ("connection", "connection_check"):
        with TenantContext.run_as(uuid.UUID(other.id)):
            assert studio.platform.db.scalar(f"select count(*) from {table}") == 0


# Tests and monitoring

def finish(w: Worker, check: dict[str, Any], status: str = "OK", message: str = "fine") -> None:
    w.post(f"/connection-checks/{check['id']}/result", {"status": status, "message": message, "durationMs": 12}, 204)


def test_a_connection_is_tested_by_a_worker(studio: Studio, credential: str) -> None:
    path = f"/connections/{studio.post('/connections', body(credential, pool='dc'))['id']}"
    outside = new_worker(studio, "Outside", capabilities=[SQL])
    old = new_worker(studio, "Old", "dc", capabilities=[EMAIL])
    w = new_worker(studio, "Inside", "dc", capabilities=[SQL])
    assert studio.post(f"{path}/test", None, 200)["checking"]
    studio.post(f"{path}/test", None, 200)  # already waiting
    assert outside.heartbeat(capabilities=[SQL])["connectionChecks"] == []
    assert old.heartbeat(capabilities=[EMAIL])["connectionChecks"] == []
    [check] = w.heartbeat(capabilities=[SQL])["connectionChecks"]
    assert check["payload"]["config"]["host"] == "db.example.com" and "very-secret" not in str(check)
    credential_path = f"/connection-checks/{check['id']}/credential"
    assert w.post(credential_path)["values"] == {"username": "robot", "password": "very-secret"}
    outside.post(credential_path, expected=404)
    finish(w, check)
    w.post(credential_path, expected=409)
    seen = studio.get(path)
    assert (seen["health"], seen["healthMessage"], seen["checking"]) == ("OK", "fine", False)
    [entry] = studio.get(f"{path}/checks")
    assert (entry["status"], entry["requestedBy"], entry["durationMs"]) == ("OK", studio.admin, 12)
    # New settings make the old result meaningless.
    assert studio.patch(path, {"version": 0, "connection": body(credential)})["health"] == "UNKNOWN"


def test_tests_that_nobody_answers_end(studio: Studio, credential: str) -> None:
    path = f"/connections/{studio.post('/connections', body(credential))['id']}"
    studio.post(f"{path}/test", None, 200)
    studio.clock.advance(timedelta(seconds=61))
    assert "No online worker" in studio.get(path)["healthMessage"]
    w = new_worker(studio, capabilities=[SQL])
    studio.post(f"{path}/test", None, 200)
    [check] = w.heartbeat(capabilities=[SQL])["connectionChecks"]
    studio.clock.advance(timedelta(seconds=61))
    assert "did not finish" in studio.get(path)["healthMessage"]
    w.post(f"/connection-checks/{check['id']}/result", {"status": "OK"}, 409)


def test_regular_checks_report_failure_and_recovery(studio: Studio, credential: str) -> None:
    path = f"/connections/{studio.post('/connections', body(credential, checkIntervalMinutes=5))['id']}"
    w = new_worker(studio, capabilities=[SQL])

    def due() -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = w.heartbeat(capabilities=[SQL])["connectionChecks"]
        return checks

    # The first one came with the worker's registration heartbeat in new_worker.
    assert studio.get(path)["checking"] and due() == []
    first = studio.owner("select id::text from connection_check where status = 'RUNNING' and tenant_id = %s",
                         studio.id)[0]
    finish(w, {"id": first})
    for status, message in (("FAILED", "server down"), ("FAILED", "still down"), ("OK", "fine")):
        studio.clock.advance(timedelta(seconds=301))
        [check] = due()
        finish(w, check, status, message)
    audited = studio.audited()
    assert (audited.count("CONNECTION_FAILED"), audited.count("CONNECTION_RECOVERED")) == (1, 1)
    titles = [n["title"] for n in studio.get("/notifications")["items"]]
    assert titles.count("The connection erp stopped working") == 1
    studio.clock.advance(timedelta(minutes=16))
    assert studio.get(path)["health"] == "UNKNOWN", "no recent check: do not claim that it works"


# Executions

def started(studio: Studio, **config: Any) -> Any:
    return studio.start(studio.published("Read", workflow(**config).as_map()), id=7)


def test_an_operation_runs_through_its_connection(studio: Studio, credential: str) -> None:
    connection = studio.post("/connections", body(credential))
    w = new_worker(studio, capabilities=[SQL])
    e = started(studio)["id"]
    studio.run()
    assert new_worker(studio, "Mail only", capabilities=[EMAIL, "connector:sql:2"]).claim() is None
    task = w.claim()
    assert task["payload"]["inputs"]["parameters"] == {"id": 7} and "very-secret" not in str(task)
    w.post(f"/tasks/{task['taskId']}/start")
    assert w.post(f"/tasks/{task['taskId']}/credential")["values"]["password"] == "very-secret"
    # Disabling the connection stops workers from getting the credential at once.
    studio.patch(f"/connections/{connection['id']}", {"version": 0, "connection": body(credential, enabled=False)})
    w.post(f"/tasks/{task['taskId']}/credential", expected=409)
    assert w.result(task["taskId"], outputs={"rows": [{"n": 5, "text": "x" * 100_000}]})["accepted"]
    studio.run()
    assert studio.execution(e)["outputs"] == {"n": 5}
    disabled = studio.start(studio.published("Again", workflow().as_map()), id=1)
    assert "no enabled connection 'erp'" in disabled["error"]["message"]


def test_the_connection_of_the_environment_is_used(studio: Studio, credential: str) -> None:
    test = studio.post("/environments", {"name": "Test", "type": "TEST"})["id"]
    studio.post("/connections", body(credential))
    studio.post("/connections", body(credential, environmentId=test, config={**CONFIG, "name": "erp_test"}))
    w = new_worker(studio, capabilities=[SQL], slots=2)
    automation = studio.published("Read", workflow().as_map())
    for environment, database in ((test, "erp_test"), (None, "erp")):
        studio.post("/executions", {"automationId": automation, "inputs": {"id": 1}, "environmentId": environment})
        studio.run()
        assert w.claim()["payload"]["config"]["name"] == database


def test_a_connection_of_another_connector_is_refused(studio: Studio, credential: str) -> None:
    studio.post("/connections", body(credential, connector="email", config={
        "fromAddress": "a@example.com", "smtpHost": "db.example.com"}))
    failed = started(studio)
    assert failed["status"] == "FAILED" and "is for email version 1, not sql" in failed["error"]["message"]


def test_the_rate_limit_holds_across_workers(studio: Studio, credential: str) -> None:
    studio.post("/connections", body(credential, operationsPerMinute=2))
    a, b = (new_worker(studio, n, capabilities=[SQL], slots=5) for n in ("A", "B"))
    automation = studio.published("Read", workflow().as_map())
    for n in range(4):
        studio.start(automation, id=n)
    studio.run()
    assert [bool(w.claim()) for w in (a, b, a, b)] == [True, True, False, False]
    studio.clock.advance(timedelta(seconds=61))
    for w in (a, b):
        w.heartbeat(capabilities=[SQL], slots=5)
    assert [bool(w.claim()) for w in (a, b, a)] == [True, True, False]
