"""The SQL connector against real PostgreSQL and MySQL servers."""

import io
import tarfile
import threading
import time
from collections.abc import Iterator
from typing import Any

import psycopg
import pymysql
import pytest
from testcontainers.core.container import DockerContainer

from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.connectors.sdk import ConnectorError, Session
from studio_worker.connectors.sql import SqlConnector, _MySql, _PostgreSql, _prepare
from studio_worker.results import Context, Credential, Result
from tests.containers import ALL, certificate, need_docker, server

PASSWORD = "p@ss 'word\" %s"
SETUP = ("create table supplier (id int primary key, name varchar(50) not null unique, credit decimal(20,4), "
         "since date, seen timestamp null, raw {bytes}, note {json})")


class Db:
    def __init__(self, kind: str, port: int, authority: str = "") -> None:
        self.kind, self.port, self.authority = kind, port, authority

    def payload(self, operation: str, config: dict[str, Any], **inputs: Any) -> dict[str, Any]:
        return {"connector": "sql", "version": 1, "operation": operation, "timeoutSeconds": 10, "credential": {},
                "connection": {"name": "erp"}, "inputs": inputs, "config": {
                    "database": self.kind, "host": "localhost", "port": self.port, "name": "erp", "tls": "off",
                    **config}}

    def run(self, operation: str, config: dict[str, Any] | None = None, password: str = PASSWORD, **inputs: Any
            ) -> Result:
        credential = Credential("BASIC", None, ["localhost"], {"username": "robot", "password": password})
        return ConnectorRunner(CONNECTORS).run(self.payload(operation, config or {}, **inputs),
                                               Context(lambda: False, lambda: credential))

    def ok(self, operation: str, **inputs: Any) -> dict[str, Any]:
        result = self.run(operation, **inputs)
        assert result.succeeded, result.error_message
        return result.outputs

    def check(self, password: str = PASSWORD, **config: Any) -> tuple[bool, str]:
        credential = Credential("BASIC", None, ["localhost"], {"username": "robot", "password": password})
        return ConnectorRunner(CONNECTORS).check(self.payload("", config), lambda: credential)

    def count(self) -> int:
        found: int = self.ok("query", statement="select count(*) as n from supplier")["rows"][0]["n"]
        return found


@pytest.fixture(scope="module")
def postgresql() -> Iterator[Db]:
    need_docker()
    public, private = certificate()
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name, text in (("server.crt", public), ("server.key", private)):
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode, entry.uid, entry.gid = len(text), 0o600, 999, 999
            tar.addfile(entry, io.BytesIO(text.encode()))
    container = (DockerContainer("postgres:18.7").with_env("POSTGRES_USER", "robot").with_env("POSTGRES_DB", "erp")
                 .with_env("POSTGRES_PASSWORD", PASSWORD).with_exposed_ports(5432))

    def ready(c: DockerContainer) -> None:
        with psycopg.connect(host="localhost", port=int(c.get_exposed_port(5432)), user="robot", dbname="erp",
                             password=PASSWORD, autocommit=True) as connection:
            if not connection.execute("select to_regclass('supplier')").fetchone()[0]:  # type: ignore[index]
                connection.execute(SETUP.format(bytes="bytea", json="jsonb"))
                c.get_wrapped_container().put_archive("/var/lib/postgresql", archive.getvalue())
                connection.execute("alter system set ssl_cert_file = '/var/lib/postgresql/server.crt'")
                connection.execute("alter system set ssl_key_file = '/var/lib/postgresql/server.key'")
                connection.execute("alter system set ssl = on")
                connection.execute("select pg_reload_conf()")

    with server(container, ready) as c:
        yield Db("postgresql", int(c.get_exposed_port(5432)), public)


@pytest.fixture(scope="module")
def mysql() -> Iterator[Db]:
    if not ALL:
        pytest.skip("the MySQL image is downloaded only with STUDIO_CONNECTOR_TESTS=all")
    need_docker()
    container = (DockerContainer("mysql:8.4").with_env("MYSQL_USER", "robot").with_env("MYSQL_DATABASE", "erp")
                 .with_env("MYSQL_PASSWORD", "first-password").with_env("MYSQL_RANDOM_ROOT_PASSWORD", "yes")
                 .with_exposed_ports(3306))

    def ready(c: DockerContainer) -> None:
        # The image's own setup cannot handle a password with quotes, so it is set here.
        with pymysql.connect(host="127.0.0.1", port=int(c.get_exposed_port(3306)), user="robot", database="erp",
                             password="first-password", autocommit=True) as connection, connection.cursor() as cursor:
            cursor.execute(SETUP.format(bytes="varbinary(50)", json="json").replace("table", "table if not exists"))
            cursor.execute("alter user user() identified by %s", (PASSWORD,))

    with server(container, ready) as c:
        yield Db("mysql", int(c.get_exposed_port(3306)))


def test_a_large_table_is_not_read_to_the_end(mysql: Db) -> None:
    ten = "(select 0 n union select 1 union select 2 union select 3 union select 4 union select 5 union select 6 " \
          "union select 7 union select 8 union select 9)"
    joined = ", ".join(f"{ten} t{i}" for i in range(9))  # a thousand million rows
    begin = time.monotonic()
    found = mysql.ok("query", statement=f"select t0.n as a, t8.n as b from {joined}", maxRows=3)
    assert (found["rowCount"], found["truncated"]) == (3, True) and time.monotonic() - begin < 5


@pytest.fixture(params=["postgresql", "mysql"])
def db(request: pytest.FixtureRequest) -> Db:
    database: Db = request.getfixturevalue(request.param)
    database.ok("execute", statement="delete from supplier")
    return database


INSERT = "insert into supplier (id, name, credit) values (:id, :name, :credit)"


def test_values_go_in_and_come_out_unchanged(db: Db) -> None:
    nasty = "O'Neil \\' \"; drop table supplier; -- %s :id ü 日本 🙂"
    added = db.run("execute", statement="insert into supplier values (:id, :name, :credit, :since, :seen, null, :note)",
                   parameters={"id": 1, "name": nasty, "credit": 1234.5, "since": "2026-12-22",
                               "seen": "2026-12-22 10:00:00", "note": {"a": [1, None, "x"]}}, expectedRows=1)
    assert added.succeeded, added.error_message
    assert added.outputs == {"affectedRows": 1, "rows": []}
    text = added.evidence[0].content.decode()
    assert "insert into supplier" in text and "Neil" not in text and "1234" not in text
    found = db.ok("query", statement="select id, name, credit, since, seen from supplier where name = :n and id = :i;",
                  parameters={"n": nasty, "i": 1})
    assert found == {"rowCount": 1, "truncated": False, "rows": [
        {"id": 1, "name": nasty, "credit": 1234.5, "since": "2026-12-22", "seen": "2026-12-22T10:00:00"}]}


def test_reading_is_limited_and_cannot_change_data(db: Db) -> None:
    db.ok("executeMany", statement=INSERT, items=[{"id": n, "name": f"s{n}", "credit": None} for n in range(5)])
    some = db.ok("query", statement="select id from supplier order by id", maxRows=2)
    assert some == {"rows": [{"id": 0}, {"id": 1}], "rowCount": 2, "truncated": True}
    assert db.ok("query", statement="select id from supplier where id < 0")["rows"] == []
    for statement in ("delete from supplier", "select 1; delete from supplier", "drop table supplier"):
        assert db.run("query", statement=statement).error_code == "InvalidInput"
    if db.kind == "postgresql":  # a change hidden in a WITH is stopped by the read-only transaction
        hidden = db.run("query", statement="with d as (delete from supplier returning id) select * from d")
        assert hidden.error_code == "SqlError"
    assert db.count() == 5


def test_a_failed_change_leaves_nothing_behind(db: Db) -> None:
    db.ok("execute", statement=INSERT, parameters={"id": 1, "name": "one", "credit": 1})
    many = db.run("executeMany", statement=INSERT, items=[
        {"id": 2, "name": "two", "credit": 1}, {"id": 3, "name": "one", "credit": 1}])
    assert (many.error_code, many.unknown) == ("SqlError", False)
    wrong = db.run("execute", statement="update supplier set credit = 5", expectedRows=2)
    assert wrong.error_code == "UnexpectedRowCount" and "changed 1 row(s), expected 2" in str(wrong.error_message)
    assert db.ok("query", statement="select id, credit from supplier")["rows"] == [{"id": 1, "credit": 1}]
    # A row that already has the value still counts, in both databases.
    assert db.ok("execute", statement="update supplier set credit = 1", expectedRows=1)["affectedRows"] == 1


def test_slow_statements_are_stopped(db: Db) -> None:
    sleep = "select pg_sleep(20)" if db.kind == "postgresql" else "select sleep(20) as s"
    payload = {**db.payload("query", {}, statement=sleep), "timeoutSeconds": 1}
    credential = Credential("BASIC", None, ["localhost"], {"username": "robot", "password": PASSWORD})
    begin = time.monotonic()
    result = ConnectorRunner(CONNECTORS).run(payload, Context(lambda: False, lambda: credential))
    assert result.error_code == "OperationTimeout", result.error_message
    assert time.monotonic() - begin < 8


def test_a_connection_lost_before_the_commit_changes_nothing(db: Db) -> None:
    if db.kind == "mysql":
        pytest.skip("the test user may not end its own sessions in MySQL")
    db.ok("execute", statement=INSERT, parameters={"id": 1, "name": "one", "credit": 1})

    def cut() -> None:
        time.sleep(1)
        with psycopg.connect(host="localhost", port=db.port, user="robot", dbname="erp", password=PASSWORD) as c:
            c.execute("select pg_terminate_backend(pid) from pg_stat_activity where application_name = 'studio-worker'")

    threading.Thread(target=cut).start()
    slow = db.run("execute", statement="update supplier set credit = 9 where pg_sleep(4) is not null")
    assert (slow.error_code, slow.unknown) == ("SqlError", False)
    assert db.ok("query", statement="select credit from supplier")["rows"] == [{"credit": 1}]


def test_a_connection_lost_during_the_commit_is_unknown(postgresql: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    def lose(self: Any) -> None:
        self.close()
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(psycopg.Connection, "commit", lose)
    result = postgresql.run("execute", statement="update supplier set credit = 1")
    assert (result.error_code, result.unknown, result.body()["status"]) == ("ConnectionFailed", True, "UNKNOWN")


def test_connection_tests(db: Db) -> None:
    works, message = db.check()
    assert works and message.startswith("Signed in. Server:")
    refused, why = db.check(password="wrong-password")
    assert not refused and "wrong-password" not in why
    assert not db.check(name="nothing")[0]
    assert not db.check(port=1)[0]


def test_certificates_are_checked(postgresql: Db) -> None:
    assert postgresql.check(tls="verify", caCertificate=postgresql.authority)[0]
    refused, why = postgresql.check(tls="verify")
    assert not refused and "certificate verify failed" in why
    assert postgresql.check(tls="encrypt")[0]
    assert "not valid PEM" in postgresql.check(tls="verify", caCertificate="nonsense")[1]


def test_mysql_certificates_are_checked(mysql: Db) -> None:
    refused, why = mysql.check(tls="verify")
    assert not refused and "certificate" in why.lower()
    assert mysql.check(tls="encrypt")[0]


@pytest.mark.parametrize("statement, expected", [
    ("select * from t where a = :a and b like '%:x' -- :y ;x\n", "select * from t where a = %(a)s and b like '%%:x' "
                                                                "-- :y ;x"),
    ("select :a::text, \"q:r\", $$ ; :z $$, $t$ ' $t$ /* ; :c */", "select %(a)s::text, \"q:r\", $$ ; :z $$, $t$ ' $t$ "
                                                                  "/* ; :c */"),
    (r"select '\', :a", r"select '\', %(a)s")])
def test_parameters_are_found_only_outside_strings_and_comments(statement: str, expected: str) -> None:
    assert _prepare(statement, {"a": 1}, ("select",), _PostgreSql())[0] == expected


def test_mysql_strings_and_bad_statements() -> None:
    assert _prepare(r"select 'it\'s :b;', :a # :c", {"a": 1}, ("select",), _MySql())[0] == \
        r"select 'it\'s :b;', %(a)s # :c"
    for statement, parameters in [("select :b", {}), ("select 1", {"a": 1}), ("select 1; select 2", {}), ("", {}),
                                  ("commit", {}), ("copy t from program 'x'", {})]:
        with pytest.raises(ConnectorError) as refused:
            _prepare(statement, parameters, ("select",), _PostgreSql())
        assert refused.value.code == "InvalidInput"
    with pytest.raises(ConnectorError, match="only to this machine"):
        SqlConnector().test(Session({"database": "mysql", "host": "db.example.com", "name": "x", "tls": "off"},
                                    Credential("BASIC", None, [], {"username": "u", "password": "p"}), 5))
