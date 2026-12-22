"""Applies the SQL migrations, using Flyway's history table so databases created by the Java
backend continue without a rebuild (ADR-0009)."""

import logging
import re
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

import psycopg

log = logging.getLogger(__name__)

_FILE = re.compile(r"^V(\d+(?:[._]\d+)*)__(.+)\.sql$")
_LOCK = 7_301_944_120_251

_HISTORY = """
CREATE TABLE flyway_schema_history (
    installed_rank integer NOT NULL CONSTRAINT flyway_schema_history_pk PRIMARY KEY,
    version varchar(50),
    description varchar(200) NOT NULL,
    type varchar(20) NOT NULL,
    script varchar(1000) NOT NULL,
    checksum integer,
    installed_by varchar(100) NOT NULL,
    installed_on timestamp NOT NULL DEFAULT now(),
    execution_time integer NOT NULL,
    success boolean NOT NULL
);
CREATE INDEX flyway_schema_history_s_idx ON flyway_schema_history (success);
"""


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: str
    description: str
    script: str
    sql: str
    checksum: int

    @property
    def order(self) -> tuple[int, ...]:
        return tuple(int(p) for p in self.version.split("."))


def flyway_checksum(text: str) -> int:
    """Flyway's checksum: CRC-32 over the lines without their line endings, as a signed integer."""
    crc = 0
    for line in re.split(r"\r\n|\r|\n", text.removeprefix("\ufeff")):
        crc = zlib.crc32(line.encode("utf-8"), crc)
    return crc - (1 << 32) if crc >= 1 << 31 else crc


def load(directory: Path) -> list[Migration]:
    migrations = []
    for path in directory.glob("V*.sql"):
        match = _FILE.match(path.name)
        if not match:
            raise MigrationError(f"Invalid migration file name: {path.name}")
        sql = path.read_text(encoding="utf-8")
        version = match.group(1).replace("_", ".")
        migrations.append(Migration(version, match.group(2).replace("_", " "), path.name, sql, flyway_checksum(sql)))
    if not migrations:
        raise MigrationError(f"No migrations found in {directory}")
    return sorted(migrations, key=lambda m: m.order)


def migrate(info: str, directory: Path) -> int:
    """Applies pending migrations as the schema owner; returns how many were applied."""
    migrations = load(directory)
    with psycopg.connect(info, autocommit=True) as connection:
        connection.execute("select pg_advisory_lock(%s)", [_LOCK])
        applied = _applied(connection)
        for migration in migrations:
            checksum = applied.get(migration.version)
            if migration.version in applied and checksum != migration.checksum:
                raise MigrationError(
                    f"{migration.script} was changed after it was applied (checksum {checksum} in the database, "
                    f"{migration.checksum} in the file). Add a new migration instead."
                )
        pending = [m for m in migrations if m.version not in applied]
        latest = max((tuple(int(p) for p in v.split(".")) for v in applied), default=(0,))
        for migration in pending:
            if migration.order < latest:
                raise MigrationError(f"{migration.script} is older than the database's latest migration")
            _apply(connection, migration)
        return len(pending)


def _applied(connection: psycopg.Connection) -> dict[str, int]:
    row = connection.execute("select to_regclass('flyway_schema_history') is not null").fetchone()
    if row and row[0]:
        failed = connection.execute("select script from flyway_schema_history where not success").fetchone()
        if failed:
            raise MigrationError(f"{failed[0]} failed earlier; repair the database first")
        rows = connection.execute("select version, checksum from flyway_schema_history where version is not null")
        return {version: checksum for version, checksum in rows}
    tables = connection.execute(
        "select count(*) from pg_class where relnamespace = current_schema()::regnamespace and relkind = 'r'"
    ).fetchone()
    if tables and tables[0]:
        raise MigrationError("The database has tables but no migration history; refusing to migrate it")
    connection.execute(_HISTORY)
    return {}


def _apply(connection: psycopg.Connection, migration: Migration) -> None:
    started = time.monotonic()
    with connection.transaction():
        connection.execute(migration.sql)
        connection.execute(
            """insert into flyway_schema_history (installed_rank, version, description, type, script, checksum,
                                                  installed_by, execution_time, success)
               select coalesce(max(installed_rank), 0) + 1, %s, %s, 'SQL', %s, %s, current_user, %s, true
                 from flyway_schema_history""",
            [migration.version, migration.description, migration.script, migration.checksum,
             int((time.monotonic() - started) * 1000)],
        )
    log.info("Applied migration %s", migration.script)
