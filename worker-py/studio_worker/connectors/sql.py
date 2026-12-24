"""PostgreSQL, MySQL, MariaDB and SQL Server.

The statement is fixed text from the workflow; data is always bound as parameters. Changes run in
one transaction, so every failure before the commit leaves the database as it was. Only a
connection lost during the commit itself leaves the outcome unknown.
"""

import base64
import json
import math
import re
import ssl
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Protocol
from uuid import UUID

import psycopg
import pymysql
import pymysql.cursors
from psycopg.types.json import Jsonb
from pymysql.constants import CLIENT

from studio_worker.connectors.sdk import Connector, ConnectorError, Session
from studio_worker.connectors.sqlserver import SqlServer

MAX_ITEMS = 10_000
MAX_STATEMENT = 50_000  # characters. The search for parameters gets slow with much longer ones
MAX_RESULT_CHARACTERS = 1_500_000
_NOTHING = ";" + "".join(c for c in map(chr, range(0x3001)) if c.isspace())  # at the end of a statement
_READS = ("select", "with", "values", "table")
_CHANGES = ("insert", "update", "delete", "merge", "replace", "with")
# Text in which ':name' and ';' mean nothing: strings, quoted names, comments, PostgreSQL's $$ and ::type.
_COMMON = r"--[^\n]*|/\*.*?\*/|::"
_REST = r")|:(?P<name>[A-Za-z_]\w*)|(?P<end>;)|(?P<percent>%)"
_POSTGRESQL = re.compile(r"""(?P<skip>'(?:[^']|'')*'|"[^"]*"|\$(?P<tag>\w*)\$.*?\$(?P=tag)\$|"""
                         + _COMMON + _REST, re.DOTALL)
# In MySQL a backslash escapes a quote, and double quotes make strings.
_MYSQL = re.compile(r"""(?P<skip>'(?:[^'\\]|''|\\.)*'|"(?:[^"\\]|""|\\.)*"|`[^`]*`|#[^\n]*|"""
                    + _COMMON + _REST, re.DOTALL)


class _Database(Protocol):
    """What the databases do differently."""

    tokens: re.Pattern[str]
    errors: tuple[type[Exception], ...]
    version_query: str
    refused_in_queries: frozenset[str]  # words that a query may not contain

    @contextmanager
    def connect(self, session: Session, read_only: bool) -> Iterator[Any]: ...

    def reader(self, connection: Any, limit: int) -> Any:
        """A cursor that does not load a result far larger than the limit."""

    def bind(self, value: Any) -> Any: ...

    def error(self, e: Exception) -> ConnectorError: ...

    def lost(self, connection: Any, e: Exception) -> bool:
        """Whether the connection broke, as opposed to the database refusing something."""


class SqlConnector(Connector):
    key, version = "sql", 1
    host_settings = ("host",)
    operations = ("query", "execute", "executeMany")
    repeatable = frozenset(["query"])
    _databases: ClassVar[dict[str, _Database]] = {}

    def test(self, session: Session) -> str:
        database = self._database(session)
        with database.connect(session, True) as connection, connection.cursor() as cursor:
            cursor.execute(database.version_query)
            return f"Signed in. Server: {' '.join(str(cursor.fetchone()[0]).split())[:200]}"

    def query(self, session: Session, statement: str, parameters: dict[str, Any] | None = None,
              maxRows: int = 1000) -> dict[str, Any]:
        database = self._database(session)
        sql, values = _prepare(statement, parameters or {}, _READS, database)
        session.note(f"Statement: {statement.strip()}")
        session.note(f"Parameters: {', '.join(values) or 'none'} (values are not recorded)")
        with database.connect(session, True) as connection:
            try:
                with database.reader(connection, maxRows + 1) as cursor:
                    cursor.execute(sql, values)
                    found = cursor.fetchmany(maxRows + 1)
                    names = _columns(cursor)
            except ConnectorError:
                raise
            except database.errors as e:
                raise database.error(e) from None
        rows = _rows(names, found[:maxRows])
        session.note(f"Rows: {len(rows)}{', more were left out' if len(found) > maxRows else ''}")
        return {"rows": rows, "columns": names, "rowCount": len(rows), "truncated": len(found) > maxRows}

    def execute(self, session: Session, statement: str, parameters: dict[str, Any] | None = None,
                expectedRows: int | None = None) -> dict[str, Any]:
        affected, rows = self._change(session, statement, [parameters or {}], expectedRows)
        return {"affectedRows": affected, "rows": rows}

    def executeMany(self, session: Session, statement: str, items: list[Any]) -> dict[str, Any]:
        if len(items) > MAX_ITEMS or not all(isinstance(i, dict) for i in items):
            raise ConnectorError("InvalidInput", f"Items must be a list of at most {MAX_ITEMS} objects.")
        return {"affectedRows": self._change(session, statement, items, None)[0] if items else 0}

    def _change(self, session: Session, statement: str, items: list[dict[str, Any]], expected: int | None
                ) -> tuple[int, list[dict[str, Any]]]:
        database = self._database(session)
        prepared = [_prepare(statement, item, _CHANGES, database) for item in items]
        session.note(f"Statement: {statement.strip()}")
        session.note(f"Parameters: {', '.join(prepared[0][1]) or 'none'} (values are not recorded)")
        session.note(f"Runs: {len(items)}")
        with database.connect(session, False) as connection:
            affected, rows = 0, []
            try:
                with connection.cursor() as cursor:
                    for sql, values in prepared:
                        if session.cancelled():
                            raise ConnectorError("Cancelled", "The task was cancelled. Nothing was changed.")
                        cursor.execute(sql, values)
                        affected += max(cursor.rowcount, 0)
                        if cursor.description and len(items) == 1:
                            rows = _rows(_columns(cursor), cursor.fetchmany(MAX_ITEMS))
            except ConnectorError:
                _roll_back(database, connection)
                raise
            except database.errors as e:
                _roll_back(database, connection)
                raise database.error(e) from None
            if expected is not None and affected != expected:
                _roll_back(database, connection)
                raise ConnectorError("UnexpectedRowCount", f"The statement would have changed {affected} row(s), "
                                     f"expected {expected}. Nothing was changed.")
            try:
                connection.commit()
            except database.errors as e:
                if database.lost(connection, e):
                    raise ConnectorError("ConnectionFailed", "The connection was lost while the change was being "
                                         "confirmed.", unknown=True) from None
                raise database.error(e) from None  # for example a deferred constraint
        session.note(f"Changed rows: {affected}")
        return affected, rows

    def _database(self, session: Session) -> _Database:
        kind = str(session.config.get("database"))
        if kind not in self._databases:
            raise ConnectorError("InvalidInput", f"This worker does not know the database type '{kind}'. Update the "
                                 "worker program.")
        return self._databases[kind]


class _PostgreSql:
    tokens = _POSTGRESQL
    errors: tuple[type[Exception], ...] = (psycopg.Error,)
    version_query = "select version()"
    refused_in_queries: frozenset[str] = frozenset()  # the transaction is read-only

    @contextmanager
    def connect(self, session: Session, read_only: bool) -> Iterator[Any]:
        config, context = session.config, session.tls_of_database()
        with tempfile.TemporaryDirectory(prefix="studio-worker-") as folder:
            options: dict[str, Any] = {"sslmode": "disable"}
            if context:
                options = {"sslmode": "require"}
                if context.verify_mode == ssl.CERT_REQUIRED:
                    # libpq reads authorities from a file: those this machine trusts, plus the private one.
                    authorities = Path(folder, "authorities.pem")
                    authorities.write_text("".join(ssl.DER_cert_to_PEM_cert(c)
                                                   for c in context.get_ca_certs(binary_form=True)), encoding="ascii")
                    options = {"sslmode": "verify-full", "sslrootcert": str(authorities)}
            try:
                connection = psycopg.connect(
                    host=config["host"], port=config.get("port", 5432), dbname=config["name"],
                    user=session.secret("username"), password=session.secret("password"), gssencmode="disable",
                    connect_timeout=max(2, int(min(session.timeout, 15))), application_name="studio-worker",
                    options=f"-c statement_timeout={int(session.timeout * 1000)}", **options)
            except psycopg.Error as e:
                raise ConnectorError("ConnectionFailed", _first_line(e)) from None
        try:
            connection.read_only = read_only
            yield connection
        finally:
            connection.close()

    @staticmethod
    def reader(connection: Any, limit: int) -> Any:
        return connection.cursor(name="studio")

    @staticmethod
    def bind(value: Any) -> Any:
        return Jsonb(value) if isinstance(value, dict) else value

    @staticmethod
    def error(e: Exception) -> ConnectorError:
        if isinstance(e, psycopg.errors.QueryCanceled):
            return ConnectorError("OperationTimeout", "The statement took too long and was stopped. Nothing was "
                                  "changed.")
        return ConnectorError("SqlError", _first_line(e))

    @staticmethod
    def lost(connection: Any, e: Exception) -> bool:
        return bool(connection.closed)


class _MySql:
    tokens = _MYSQL
    errors: tuple[type[Exception], ...] = (pymysql.Error,)
    version_query = "select version()"
    refused_in_queries: frozenset[str] = frozenset()  # the transaction is read-only

    @contextmanager
    def connect(self, session: Session, read_only: bool) -> Iterator[Any]:
        config, context = session.config, session.tls_of_database()
        try:
            connection = pymysql.connect(
                host=config["host"], port=config.get("port", 3306), database=config["name"],
                user=session.secret("username"), password=session.secret("password"), charset="utf8mb4",
                connect_timeout=max(2, int(min(session.timeout, 15))), read_timeout=session.timeout,
                write_timeout=session.timeout, autocommit=False, local_infile=False,
                # Count matched rows, as PostgreSQL does, not only those whose values differ.
                client_flag=CLIENT.FOUND_ROWS,
                **({"ssl": context} if context else {"ssl_disabled": True}))
        except (pymysql.Error, RuntimeError, OSError) as e:
            raise ConnectorError("ConnectionFailed", _first_line(e)) from None
        try:
            if read_only:
                with connection.cursor() as cursor:
                    cursor.execute("start transaction read only")
            yield connection
        finally:
            with suppress(pymysql.Error):
                connection.close()

    @staticmethod
    def reader(connection: Any, limit: int) -> Any:
        # The driver reads an open result to its end when it closes it, so the server must stop early.
        with connection.cursor() as cursor:
            cursor.execute("set session sql_select_limit = %s", (limit,))
        return connection.cursor(pymysql.cursors.SSCursor)

    @staticmethod
    def bind(value: Any) -> Any:
        return json.dumps(value) if isinstance(value, dict | list) else value

    @staticmethod
    def error(e: Exception) -> ConnectorError:
        if "timed out" in str(e):
            return ConnectorError("OperationTimeout", "The statement took too long and was stopped. Nothing was "
                                  "changed.")
        return ConnectorError("SqlError", _first_line(e))

    @staticmethod
    def lost(connection: Any, e: Exception) -> bool:
        return isinstance(e, pymysql.OperationalError | pymysql.InterfaceError) and (
            not connection.open or bool(e.args and e.args[0] in (0, 2006, 2013, 2014)))


SqlConnector._databases = {"postgresql": _PostgreSql(), "mysql": _MySql(), "sqlserver": SqlServer()}


def _prepare(statement: str, parameters: dict[str, Any], allowed: tuple[str, ...], database: _Database
             ) -> tuple[str, dict[str, Any]]:
    """Turns ``:name`` into the drivers' ``%(name)s`` and checks that the text is one allowed statement."""
    used: dict[str, Any] = {}
    if len(statement) > MAX_STATEMENT:
        raise ConnectorError("InvalidInput", f"The statement is longer than {MAX_STATEMENT:,} characters.")
    text = statement.rstrip(_NOTHING)

    def replace(m: re.Match[str]) -> str:
        if m["skip"]:
            return m["skip"].replace("%", "%%")
        if m["percent"]:
            return "%%"
        if m["end"]:
            raise ConnectorError("InvalidInput", "Only one SQL statement is allowed.")
        name = m["name"]
        if name not in parameters:
            raise ConnectorError("InvalidInput", f"The statement uses :{name}, but there is no such parameter.")
        used[name] = database.bind(parameters[name])
        return f"%({name})s"

    sql = database.tokens.sub(replace, text)
    # What was skipped once is not tried again in another way (?>...), or "/**//**/..." would take for ever.
    word = re.match(r"(?>\s|--[^\n]*\n|/\*.*?\*/|\()*+([A-Za-z]+)", text, re.DOTALL)
    if not word or word[1].lower() not in allowed:
        raise ConnectorError("InvalidInput", f"The statement must start with {', '.join(w.upper() for w in allowed)}.")
    if allowed is _READS and database.refused_in_queries:
        bare = database.tokens.sub(lambda m: " " if m["skip"] else m[0], text)
        if refused := database.refused_in_queries & {w.lower() for w in re.findall(r"[A-Za-z_@#$][\w@#$]*", bare)}:
            raise ConnectorError("InvalidInput", f"A query may not contain {sorted(refused)[0].upper()}. Use 'Change "
                                 "data' to change data; put a column with that name in [brackets].")
    if unused := set(parameters) - set(used):
        raise ConnectorError("InvalidInput", f"The statement does not use the parameter '{sorted(unused)[0]}'.")
    return sql, used


def _columns(cursor: Any) -> list[str]:
    names = [c[0] for c in cursor.description or ()]
    if repeated := {n for n in names if names.count(n) > 1}:
        raise ConnectorError("InvalidInput", f"Two result columns are named '{sorted(repeated)[0]}'. Give one another "
                             "name with AS.")
    return names


def _rows(names: list[str], found: Any) -> list[dict[str, Any]]:
    rows, size = [], 0
    for values in found:
        row = {name: _json(value) for name, value in zip(names, values, strict=True)}
        size += len(str(row))
        if size > MAX_RESULT_CHARACTERS:
            raise ConnectorError("ResultTooLarge", "The result is too large. Read fewer rows or columns.")
        rows.append(row)
    return rows


def _json(value: Any) -> Any:
    """Database values as JSON. Numbers that JSON would round are given as text."""
    if value is None or isinstance(value, bool | str):
        return value.replace("\0", "") if isinstance(value, str) else value
    if isinstance(value, int):
        return value if abs(value) < 2**63 else str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        if value.is_finite() and value == value.to_integral_value() and value.as_tuple().exponent == 0:
            return _json(int(value))
        return float(value) if value.is_finite() and Decimal(repr(float(value))) == value else str(value)
    if isinstance(value, datetime | date | clock_time):
        return value.isoformat()
    if isinstance(value, timedelta | UUID):
        return str(value)
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode()
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_json(v) for v in value]
    return str(value)


def _roll_back(database: _Database, connection: Any) -> None:
    with suppress(*database.errors):  # a broken connection is rolled back by the server
        connection.rollback()


def _first_line(e: Exception) -> str:
    text = str(e.args[1]) if isinstance(e, pymysql.Error) and len(e.args) > 1 else str(e)
    return (text.strip() or type(e).__name__).splitlines()[0][:500]
