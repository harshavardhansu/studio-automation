"""Every connector must do exactly what its manifest in the backend promises (ADR-0011)."""

import inspect
import json
import ssl
from pathlib import Path
from typing import Any

import pytest

from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.connectors.sdk import Connector, ConnectorError, Session
from studio_worker.results import Context, Credential

MANIFESTS = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(
    (Path(__file__).parents[2] / "backend-py" / "studio" / "connectors").glob("*.json"))]


def test_worker_and_platform_have_the_same_connectors() -> None:
    assert {(m["key"], int(m["version"].split(".")[0])) for m in MANIFESTS} == {
        (c.key, c.version) for c in CONNECTORS.values()}


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda m: m["key"])
def test_implementation_matches_the_manifest(manifest: dict[str, Any]) -> None:
    connector = CONNECTORS[manifest["key"]]
    operations = {o["name"]: o for o in manifest["operations"]}
    assert set(connector.operations) == set(operations)
    assert connector.repeatable == {name for name, o in operations.items() if o["repeatable"]}
    assert list(connector.host_settings) == [c["name"] for c in manifest["config"] if c["type"] == "HOST"]
    for name, operation in operations.items():
        parameters = list(inspect.signature(getattr(connector, name)).parameters.values())[1:]
        assert {p.name: p.default is p.empty for p in parameters} == {
            i["name"]: i["required"] for i in operation["inputs"]}, name


class Fake(Connector):
    key, version = "fake", 2
    host_settings = ("host",)
    operations = ("look", "change")
    repeatable = frozenset(["look"])

    def test(self, session: Session) -> str:
        if session.secret("password") != "long-secret":
            raise ConnectorError("ConnectionFailed", f"wrong password {session.secret('password')}")
        return "hello"

    def look(self, session: Session, what: str) -> dict[str, Any]:
        if what == "crash":
            raise RuntimeError("bug with long-secret")
        return {"found": what}

    def change(self, session: Session, how: str = "ok") -> dict[str, Any]:
        if how == "crash":
            raise RuntimeError("bug")
        raise ConnectorError("Refused", "no", unknown=how == "lost")


RUNNER = ConnectorRunner({"fake": Fake()})


def credential(password: str = "long-secret", host: str = "db.example.com") -> Credential:
    return Credential("BASIC", None, [host], {"username": "u", "password": password})


def run(operation: str, *, version: int = 2, host: str = "db.example.com", cancelled: bool = False,
        **inputs: Any) -> Any:
    return RUNNER.run({"type": "connector", "connector": "fake", "version": version, "operation": operation,
                       "connection": {"id": "c", "name": "erp"}, "config": {"host": "db.example.com"},
                       "credential": {"id": "k"}, "inputs": inputs},
                      Context(lambda: cancelled, lambda: credential(host=host)))


def test_results_carry_evidence_and_errors_their_outcome() -> None:
    done = run("look", what="x")
    assert done.outputs == {"found": "x"} and b"fake.look through connection erp to db.example.com" in \
        done.evidence[0].content
    for inputs, code, unknown in [({"how": "no"}, "Refused", False), ({"how": "lost"}, "Refused", True),
                                  ({"how": "crash"}, "ConnectorFailed", True)]:
        result = run("change", **inputs)
        assert (result.error_code, result.unknown) == (code, unknown)
    crash = run("look", what="crash")
    assert (crash.error_code, crash.unknown) == ("ConnectorFailed", False)
    assert "long-secret" not in repr(crash) and "[credential]" in str(crash.error_message)


def test_tasks_that_do_not_fit_are_refused() -> None:
    assert run("look", version=1, what="x").error_code == "UnsupportedTask"
    assert run("test").error_code == run("_secret").error_code == "UnsupportedTask"
    assert run("look").error_code == run("look", what="x", more=1).error_code == "InvalidTask"
    assert run("look", what="x", host="other.example.com").error_code == "HostNotAllowed"
    assert run("change", cancelled=True).error_code == "Cancelled"


def test_connection_tests_explain_and_hide_secrets() -> None:
    payload = {"connector": "fake", "version": 2, "config": {"host": "db.example.com"}, "credential": {}}
    assert RUNNER.check(payload, credential) == (True, "hello")
    assert RUNNER.check(payload, lambda: credential("wrong-secret")) == (False, "wrong password [credential]")
    assert not RUNNER.check({**payload, "version": 1}, credential)[0]


def test_unencrypted_connections_stay_on_this_machine() -> None:
    session = Session({"tls": "off", "host": "db.example.com"}, None, 5)
    with pytest.raises(ConnectorError, match="only to this machine"):
        session.tls("tls", "host")
    assert Session({"tls": "off", "host": "localhost"}, None, 5).tls("tls", "host") is None


def test_only_databases_may_skip_the_check_of_the_server() -> None:
    session = Session({"tls": "encrypt", "host": "db.example.com"}, None, 5)
    always, database = session.tls("tls", "host"), session.tls_of_database()
    assert always and always.verify_mode == ssl.CERT_REQUIRED and always.check_hostname
    assert database and database.verify_mode == ssl.CERT_NONE
    checked = Session({"tls": "verify", "host": "db.example.com"}, None, 5).tls_of_database()
    assert checked and checked.verify_mode == ssl.CERT_REQUIRED and checked.check_hostname
