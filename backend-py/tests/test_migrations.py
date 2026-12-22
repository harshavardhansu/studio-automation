"""The migration runner continues databases that Flyway created."""

from pathlib import Path

import psycopg
import pytest

from studio.shared.migrations import MigrationError, load, migrate
from studio.shared.settings import MIGRATIONS

# Checksums recorded by Flyway in a database created by the Java backend.
FLYWAY = {"1": 1946609711, "2": 1610323389, "3": -113577797, "4": -45374293}


def test_checksums_equal_those_flyway_recorded() -> None:
    assert {m.version: m.checksum for m in load(MIGRATIONS) if m.version in FLYWAY} == FLYWAY


@pytest.fixture
def database(postgres: str) -> str:
    with psycopg.connect(postgres, autocommit=True) as owner:
        owner.execute("drop database if exists migration_test")
        owner.execute("create database migration_test")
    return postgres.rsplit("/", 1)[0] + "/migration_test"


def test_migrations_apply_once_and_changed_files_are_refused(database: str, tmp_path: Path) -> None:
    (tmp_path / "V1__first.sql").write_text("create table a (id int);")
    assert migrate(database, tmp_path) == 1
    assert migrate(database, tmp_path) == 0
    (tmp_path / "V2__second.sql").write_text("create table b (id int); insert into nowhere values (1);")
    with pytest.raises(psycopg.Error):
        migrate(database, tmp_path)
    (tmp_path / "V2__second.sql").write_text("create table b (id int);")
    assert migrate(database, tmp_path) == 1  # the failed attempt left nothing behind
    (tmp_path / "V1__first.sql").write_text("create table a (id bigint);")
    with pytest.raises(MigrationError, match="changed after it was applied"):
        migrate(database, tmp_path)


def test_a_database_with_tables_but_no_history_is_refused(database: str, tmp_path: Path) -> None:
    (tmp_path / "V1__first.sql").write_text("create table a (id int);")
    with psycopg.connect(database, autocommit=True) as connection:
        connection.execute("create table existing (id int)")
    with pytest.raises(MigrationError, match="no migration history"):
        migrate(database, tmp_path)
