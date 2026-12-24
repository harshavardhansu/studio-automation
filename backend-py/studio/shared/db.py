"""Database access: plain SQL over psycopg, with the tenant stamped on every transaction."""

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from studio.shared.context import TenantContext

log = logging.getLogger(__name__)

Row = dict[str, Any]
_TOKENS = re.compile(r"'(?:[^']|'')*'|::|:([A-Za-z_][A-Za-z0-9_]*)|%")
_hooks: ContextVar["_Hooks | None"] = ContextVar("studio_transaction_hooks", default=None)
_connection: ContextVar[psycopg.Connection[Row] | None] = ContextVar("studio_connection", default=None)


@dataclass
class _Hooks:
    """Work to do at the end of a transaction (``last``, while it can still fail), and once its outcome is certain."""

    last: dict[Callable[[list[Any]], None], list[Any]] = field(default_factory=dict)
    committed: list[Callable[[], None]] = field(default_factory=list)
    rolled_back: list[Callable[[], None]] = field(default_factory=list)

    @staticmethod
    def run(actions: list[Callable[[], None]]) -> None:
        for action in actions:
            try:
                action()
            except Exception:
                log.exception("An action after a transaction failed")


@lru_cache(maxsize=2048)
def _translate(sql: str) -> str:
    """Turns ``:name`` parameters into psycopg's ``%(name)s``, leaving literals and casts alone."""

    def replace(match: re.Match[str]) -> str:
        if match.group(1):
            return f"%({match.group(1)})s"
        return match.group(0).replace("%", "%%")

    return _TOKENS.sub(replace, sql)


def conninfo(url: str, username: str, password: str) -> str:
    parts = urlsplit(url)
    return psycopg.conninfo.make_conninfo(
        host=parts.hostname or "localhost",
        port=parts.port or 5432,
        dbname=parts.path.lstrip("/"),
        user=username,
        password=password,
        connect_timeout=10,
    )


def _pool(info: str, name: str, size: int) -> ConnectionPool[psycopg.Connection[Row]]:
    kwargs = {"autocommit": True, "row_factory": dict_row, "options": "-c timezone=UTC"}
    return ConnectionPool(info, connection_class=psycopg.Connection[Row], min_size=1, max_size=size, kwargs=kwargs,
                          open=False, name=name)


class Database:
    """Connections of the restricted application role.

    A transaction opened while another is active joins it. ``new=True`` opens an independent one,
    which commits even if the surrounding one rolls back. Independent transactions use their own
    small pool: otherwise requests that each hold one connection could wait forever for a second.
    """

    def __init__(self, url: str, username: str, password: str, pool_size: int = 10) -> None:
        info = conninfo(url, username, password)
        self.schema_version = ""  # known once the migrations have run
        self._pool = _pool(info, "studio", pool_size)
        self._independent = _pool(info, "studio-independent", max(2, pool_size // 2))

    def connections(self) -> dict[str, int]:
        """How busy the pools are."""
        return {f"{pool.name.removeprefix('studio').lstrip('-') or 'main'}{suffix}": stats.get(key, 0)
                for pool in (self._pool, self._independent) if (stats := pool.get_stats()) is not None
                for key, suffix in (("pool_size", "Open"), ("pool_available", "Idle"), ("pool_max", "Most"),
                                    ("requests_waiting", "Waiting"))}

    def open(self) -> None:
        for pool in (self._pool, self._independent):
            pool.open(wait=True, timeout=30)

    def close(self) -> None:
        for pool in (self._pool, self._independent):
            pool.close()

    @contextmanager
    def tx(self, *, readonly: bool = False, new: bool = False) -> Iterator[None]:
        current = _connection.get()
        if current is not None and not new:
            yield
            return
        pool = self._pool if current is None else self._independent
        hooks = _Hooks()
        try:
            with pool.connection() as connection:  # which commits, or rolls back after an exception
                # Transaction-local, so a pooled connection can never carry a tenant into its next use. Both
                # statements go in one trip to the database; a tenant id is a UUID and needs no escaping.
                tenant_id = TenantContext.current()
                connection.execute(f"begin{' read only' if readonly else ''}; "
                                   f"select set_config('app.tenant_id', '{tenant_id or ''}', true)")
                token, hooks_token = _connection.set(connection), _hooks.set(hooks)
                try:
                    yield
                    for action, collected in hooks.last.items():
                        action(collected)
                finally:
                    _connection.reset(token)
                    _hooks.reset(hooks_token)
        except BaseException:
            hooks.run(hooks.rolled_back)
            raise
        hooks.run(hooks.committed)

    @staticmethod
    def collect(action: Callable[[list[Any]], None], item: Any) -> None:
        """Keeps the item until the current transaction is about to commit. Then ``action`` gets all of its items,
        still inside the transaction: for work that needs a lock which many others wait for."""
        hooks = _hooks.get()
        assert hooks is not None
        hooks.last.setdefault(action, []).append(item)

    @staticmethod
    def after_commit(action: Callable[[], None]) -> None:
        """Runs once the current transaction has committed. Its failure is only logged."""
        hooks = _hooks.get()
        assert hooks is not None
        hooks.committed.append(action)

    @staticmethod
    def after_rollback(action: Callable[[], None]) -> None:
        hooks = _hooks.get()
        assert hooks is not None
        hooks.rolled_back.append(action)

    @staticmethod
    def in_transaction() -> bool:
        return _connection.get() is not None

    def _run(self, sql: str, params: dict[str, Any]) -> psycopg.Cursor[Row]:
        connection = _connection.get()
        assert connection is not None
        return connection.execute(_translate(sql), params)

    def execute(self, sql: str, **params: Any) -> int:
        """Runs a statement; returns the number of affected rows."""
        with self.tx():
            return self._run(sql, params).rowcount

    def execute_many(self, sql: str, rows: list[dict[str, Any]]) -> None:
        with self.tx():
            connection = _connection.get()
            assert connection is not None
            connection.cursor().executemany(_translate(sql), rows)

    def all(self, sql: str, **params: Any) -> list[Row]:
        with self.tx():
            return self._run(sql, params).fetchall()

    def optional(self, sql: str, **params: Any) -> Row | None:
        with self.tx():
            return self._run(sql, params).fetchone()

    def one(self, sql: str, **params: Any) -> Row:
        row = self.optional(sql, **params)
        if row is None:
            raise LookupError("The query returned no row")
        return row

    def scalar(self, sql: str, **params: Any) -> Any:
        """The first column of the first row, or None if there is no row."""
        row = self.optional(sql, **params)
        return None if row is None else next(iter(row.values()))

    def scalars(self, sql: str, **params: Any) -> list[Any]:
        return [next(iter(row.values())) for row in self.all(sql, **params)]

    def verify_schema(self) -> None:
        """Refuses a database that is behind this program. One that is ahead is fine: during an update, the servers
        of the version before go on until they are replaced."""
        try:
            found = self.scalar(
                "select max(string_to_array(version, '.')::int[]) from flyway_schema_history where success")
        except psycopg.errors.InsufficientPrivilege:  # version 13 is the first that lets the program look
            found = None
        if found is None or found < [int(part) for part in self.schema_version.split(".")]:
            raise RuntimeError(f"The database does not have the schema {self.schema_version} that this program needs "
                               f"(it has {'.'.join(map(str, found)) if found else 'an older one'}). Run python -m "
                               "studio.migrate as the owner of the tables first.")

    def verify_restricted_role(self) -> None:
        """Superusers and BYPASSRLS roles ignore row-level security, which would silently disable
        tenant isolation. Refuses to start with such a role."""
        role = self.one("""
            select current_user as name, rolsuper as superuser, rolbypassrls as bypass_rls
              from pg_roles where rolname = current_user""")
        if role["superuser"] or role["bypass_rls"]:
            raise RuntimeError(
                f"Database user '{role['name']}' bypasses row-level security. Configure STUDIO_DB_APP_USERNAME "
                "to a restricted role that is a member of studio_app."
            )
        log.info("Tenant isolation active: role '%s' is subject to row-level security", role["name"])
