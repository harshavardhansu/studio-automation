"""The SQL connector against real PostgreSQL, MySQL and SQL Server servers."""

import contextlib
import io
import os
import socket
import tarfile
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pymysql
import pytds
import pytest
from testcontainers.core.container import DockerContainer

from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.connectors.sdk import ConnectorError, Session
from studio_worker.connectors.sql import SqlConnector, _MySql, _PostgreSql, _prepare
from studio_worker.connectors.sqlserver import SqlServer
from studio_worker.results import Context, Credential, Result
from tests.containers import certificate, need_docker, need_large_image, server

PASSWORD = "p@ss 'word\" %s"
SETUP = ("create table supplier (id int primary key, name varchar(50) not null unique, credit decimal(20,4), "
         "since date, seen timestamp null, raw {bytes}, note {json})")


class Db:
    def __init__(self, kind: str, port: int, authority: str = "", slow: str = "",
                 cut: Callable[[], object] | None = None) -> None:
        """``slow``: a condition that takes many seconds. ``cut``: ends the connector's sessions."""
        self.kind, self.port, self.authority, self.slow, self.cut = kind, port, authority, slow, cut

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

    def cut() -> None:
        with psycopg.connect(host="localhost", port=int(container.get_exposed_port(5432)), user="robot",
                             dbname="erp", password=PASSWORD) as c:
            c.execute("select pg_terminate_backend(pid) from pg_stat_activity where application_name = 'studio-worker'")

    with server(container, ready) as c:
        yield Db("postgresql", int(c.get_exposed_port(5432)), public, "pg_sleep(20) is not null", cut)


@pytest.fixture(scope="module")
def mysql() -> Iterator[Db]:
    need_large_image("mysql")
    yield from _mysql("mysql:8.4", "alter user user() identified by %s")


@pytest.fixture(scope="module")
def mariadb() -> Iterator[Db]:
    """With the connector's setting for MySQL, as the page of the connection says."""
    need_large_image("mariadb")
    yield from _mysql("mariadb:11.8", "set password = password(%s)")


def _mysql(image: str, new_password: str) -> Iterator[Db]:
    container = (DockerContainer(image).with_env("MYSQL_USER", "robot").with_env("MYSQL_DATABASE", "erp")
                 .with_env("MYSQL_PASSWORD", "first-password").with_env("MYSQL_RANDOM_ROOT_PASSWORD", "yes")
                 .with_exposed_ports(3306))

    def ready(c: DockerContainer) -> None:
        # The image's own setup cannot handle a password with quotes, so it is set here.
        with pymysql.connect(host="127.0.0.1", port=int(c.get_exposed_port(3306)), user="robot", database="erp",
                             password="first-password", autocommit=True) as connection, connection.cursor() as cursor:
            cursor.execute(SETUP.format(bytes="varbinary(50)", json="json").replace("table", "table if not exists"))
            cursor.execute(new_password, (PASSWORD,))

    with server(container, ready) as c:
        yield Db("mysql", int(c.get_exposed_port(3306)), slow="sleep(20) = 0")


@pytest.fixture(scope="module")
def sqlserver(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Db]:
    """The Developer edition, which may be used only for development and tests. The project's owner
    accepted Microsoft's licence terms for that on 2026-12-23."""
    need_large_image("sqlserver")
    folder, (public, private) = tmp_path_factory.mktemp("certificate"), certificate(use_rsa=True)
    (folder / "server.crt").write_text(public)
    (folder / "server.key").write_text(private)
    (folder / "mssql.conf").write_text("[network]\ntlscert = /certificate/server.crt\ntlsprotocols = 1.2\n"
                                       "tlskey = /certificate/server.key\nforceencryption = 0\n")
    for entry in (folder, *folder.iterdir()):
        os.chmod(entry, 0o755)  # read by another account in the container
    admin = "Admin-pass-1"
    container = (DockerContainer("mcr.microsoft.com/mssql/server:2022-latest").with_env("ACCEPT_EULA", "Y")
                 .with_env("MSSQL_PID", "Developer").with_env("MSSQL_SA_PASSWORD", admin)
                 .with_volume_mapping(str(folder), "/certificate", "ro")
                 .with_volume_mapping(str(folder / "mssql.conf"), "/var/opt/mssql/mssql.conf", "ro")
                 .with_exposed_ports(1433))

    def sql(text: str) -> None:
        code, output = container.exec(["/opt/mssql-tools18/bin/sqlcmd", "-C", "-S", "localhost", "-U", "sa",
                                       "-P", admin, "-b", "-Q", text])
        assert code == 0, output

    def ready(_: DockerContainer) -> None:
        quoted = PASSWORD.replace("'", "''")
        table = SETUP.format(bytes="varbinary(50)", json="nvarchar(max)").replace("timestamp", "datetime2").replace(
            "name varchar(50)", "name nvarchar(60)")
        sql("if db_id('erp') is null create database erp")
        sql(f"if suser_id('robot') is null create login robot with password = '{quoted}', check_policy = off")
        sql(f"use erp; if object_id('supplier') is null exec('{table}'); if user_id('robot') is null begin "
            "create user robot for login robot; grant select, insert, update, delete to robot end")

    with server(container, ready) as c:
        yield Db("sqlserver", int(c.get_exposed_port(1433)), public,
                 # A plain count would not do: the server only looks for the first row then.
                 "(select max(checksum(a.name, b.name, c.name)) from sys.all_objects a, sys.all_objects b, "
                 "sys.all_objects c) is not null",
                 lambda: sql("declare @s nvarchar(max) = ''; select @s += concat('kill ', session_id, ';') from "
                             "sys.dm_exec_sessions where program_name = 'studio-worker'; exec(@s)"))


@pytest.mark.parametrize("name", ["mysql", "mariadb", "sqlserver"])
def test_a_large_table_is_not_read_to_the_end(name: str, request: pytest.FixtureRequest) -> None:
    db: Db = request.getfixturevalue(name)
    ten = "(select 0 n union select 1 union select 2 union select 3 union select 4 union select 5 union select 6 " \
          "union select 7 union select 8 union select 9)"
    joined = ", ".join(f"{ten} t{i}" for i in range(9))  # a thousand million rows
    begin = time.monotonic()
    found = db.ok("query", statement=f"select t0.n as a, t8.n as b from {joined}", maxRows=3)
    assert (found["rowCount"], found["truncated"]) == (3, True) and time.monotonic() - begin < 5


@pytest.fixture(params=["postgresql", "mysql", "mariadb", "sqlserver"])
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
    assert found == {"rowCount": 1, "truncated": False, "columns": ["id", "name", "credit", "since", "seen"], "rows": [
        {"id": 1, "name": nasty, "credit": 1234.5, "since": "2026-12-22", "seen": "2026-12-22T10:00:00"}]}


def test_reading_is_limited_and_cannot_change_data(db: Db) -> None:
    db.ok("executeMany", statement=INSERT, items=[{"id": n, "name": f"s{n}", "credit": None} for n in range(5)])
    some = db.ok("query", statement="select id from supplier order by id", maxRows=2)
    assert some == {"rows": [{"id": 0}, {"id": 1}], "columns": ["id"], "rowCount": 2, "truncated": True}
    assert db.ok("query", statement="select id from supplier where id < 0")["rows"] == []
    for statement in ("delete from supplier", "select 1; delete from supplier", "drop table supplier"):
        assert db.run("query", statement=statement).error_code == "InvalidInput"
    if db.kind == "postgresql":  # a change hidden in a WITH is stopped by the read-only transaction
        hidden = db.run("query", statement="with d as (delete from supplier returning id) select * from d")
        assert hidden.error_code == "SqlError"
    if db.kind == "sqlserver":  # which SQL Server does not have
        for statement in ("with d as (select id from supplier) delete from d", "select * into copy from supplier",
                          "with d as (select id from supplier) delete d output deleted.id"):
            assert db.run("query", statement=statement).error_code == "InvalidInput", statement
        assert db.ok("query", statement="select 'delete' as [into], id as [update] from supplier where id = 0 "
                                        "-- insert")["rows"] == [{"into": "delete", "update": 0}]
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
    db.ok("execute", statement=INSERT, parameters={"id": 1, "name": "one", "credit": 1})
    credential = Credential("BASIC", None, ["localhost"], {"username": "robot", "password": PASSWORD})
    for operation, statement in (("query", f"select id from supplier where {db.slow}"),
                                 ("execute", f"update supplier set credit = 9 where {db.slow}")):
        payload = {**db.payload(operation, {}, statement=statement), "timeoutSeconds": 2}
        begin = time.monotonic()
        result = ConnectorRunner(CONNECTORS).run(payload, Context(lambda: False, lambda: credential))
        assert (result.error_code, result.unknown) == ("OperationTimeout", False), result.error_message
        assert time.monotonic() - begin < 9
    assert db.ok("query", statement="select credit from supplier")["rows"] == [{"credit": 1}]


def test_a_connection_lost_before_the_commit_changes_nothing(db: Db) -> None:
    if db.cut is None:
        pytest.skip("the test user may not end its own sessions in MySQL and MariaDB")
    db.ok("execute", statement=INSERT, parameters={"id": 1, "name": "one", "credit": 1})
    timer = threading.Timer(1.5, db.cut)
    timer.start()
    slow = db.run("execute", statement=f"update supplier set credit = 9 where {db.slow}")
    timer.join()
    assert (slow.error_code, slow.unknown) == ("SqlError", False), slow.error_message
    assert db.ok("query", statement="select credit from supplier")["rows"] == [{"credit": 1}]


def test_a_connection_lost_during_the_commit_is_unknown(postgresql: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    def lose(self: Any) -> None:
        self.close()
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(psycopg.Connection, "commit", lose)
    result = postgresql.run("execute", statement="update supplier set credit = 1")
    assert (result.error_code, result.unknown, result.body()["status"]) == ("ConnectionFailed", True, "UNKNOWN")


def test_a_lost_answer_to_the_commit_of_sql_server_is_unknown(sqlserver: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    commit = pytds.connection.NonMarsConnection.commit
    for problem in (ConnectionResetError("reset"), TimeoutError("timed out"), pytds.InterfaceError("closed")):
        def lose(self: Any, problem: Exception = problem) -> None:
            commit(self)
            raise problem

        monkeypatch.setattr(pytds.connection.NonMarsConnection, "commit", lose)
        result = sqlserver.run("execute", statement="update supplier set credit = 1")
        assert (result.error_code, result.body()["status"]) == ("ConnectionFailed", "UNKNOWN"), problem


def test_connection_tests(db: Db) -> None:
    works, message = db.check()
    assert works and message.startswith("Signed in. Server:")
    refused, why = db.check(password="wrong-password")
    assert not refused and "wrong-password" not in why
    assert not db.check(name="nothing")[0]
    assert not db.check(port=1)[0]


@pytest.mark.parametrize("name", ["postgresql", "sqlserver"])
def test_certificates_are_checked(name: str, request: pytest.FixtureRequest) -> None:
    db: Db = request.getfixturevalue(name)
    assert db.check(tls="verify", caCertificate=db.authority) == db.check(tls="encrypt")
    assert db.check(tls="encrypt")[0]
    refused, why = db.check(tls="verify")
    assert not refused and "certificate verify failed" in why
    assert "not valid PEM" in db.check(tls="verify", caCertificate="nonsense")[1]


def test_the_name_in_the_certificate_of_sql_server_is_checked(sqlserver: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same server under a name that its certificate does not have."""
    lookup = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: lookup(
        "127.0.0.1" if host == "erp.example.com" else host, *a, **k))
    credential = Credential("BASIC", None, ["erp.example.com"], {"username": "robot", "password": PASSWORD})
    payload = sqlserver.payload("", {"host": "erp.example.com", "tls": "verify", "caCertificate": sqlserver.authority})
    works, why = ConnectorRunner(CONNECTORS).check(payload, lambda: credential)
    assert not works and "erp.example.com" in why and "certificate verify failed" in why


@pytest.mark.parametrize("name", ["mysql", "mariadb"])
def test_mysql_certificates_are_checked(name: str, request: pytest.FixtureRequest) -> None:
    db: Db = request.getfixturevalue(name)
    refused, why = db.check(tls="verify")
    assert not refused and "certificate" in why.lower()
    assert db.check(tls="encrypt")[0]


@pytest.mark.parametrize("statement, expected", [
    ("select * from t where a = :a and b like '%:x' -- :y ;x\n", "select * from t where a = %(a)s and b like '%%:x' "
                                                                "-- :y ;x"),
    ("select :a::text, \"q:r\", $$ ; :z $$, $t$ ' $t$ /* ; :c */", "select %(a)s::text, \"q:r\", $$ ; :z $$, $t$ ' $t$ "
                                                                  "/* ; :c */"),
    (r"select '\', :a", r"select '\', %(a)s")])
def test_parameters_are_found_only_outside_strings_and_comments(statement: str, expected: str) -> None:
    assert _prepare(statement, {"a": 1}, ("select",), _PostgreSql())[0] == expected


def test_sql_server_strings_and_names() -> None:
    assert _prepare("select [a:b]]:c], 'it''s :d', \"e:f\", geography::Parse(:g) -- :h", {"g": 1}, ("select",),
                    SqlServer())[0] == "select [a:b]]:c], 'it''s :d', \"e:f\", geography::Parse(%(g)s) -- :h"


@pytest.mark.parametrize("statement", [
    "/*" + "*//*" * 10_000, "/**/" * 10_000 + "!", "/*" * 20_000, "--\n" * 15_000 + "-", "select '" + "''" * 20_000,
    "select " + "".join(f"$a{n}$" for n in range(7_000)), "select " + ";" * 40_000 + "x", " " * 49_000 + "!"])
def test_no_statement_keeps_the_worker_busy(statement: str) -> None:
    """Found by CodeQL: the time grew exponentially with some comments."""
    begin = time.monotonic()
    for database in (_PostgreSql(), _MySql(), SqlServer()):
        with contextlib.suppress(ConnectorError):
            _prepare(statement, {}, ("select",), database)
    assert time.monotonic() - begin < 5
    with pytest.raises(ConnectorError, match="longer than 50,000"):
        _prepare("select 1" + " " * 50_000, {}, ("select",), _PostgreSql())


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
