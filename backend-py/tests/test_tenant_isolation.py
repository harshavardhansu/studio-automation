"""Tenant isolation enforced by the database, independent of application checks."""

from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from studio.app import Platform
from studio.shared.context import TenantContext
from studio.shared.db import Database, conninfo
from tests.conftest import APP_PASSWORD, APP_USER, Api, Tenant


@pytest.fixture
def db(api: Api, platform: Platform) -> Database:
    return platform.db


def test_runtime_database_role_is_subject_to_row_level_security(db: Database) -> None:
    role = db.one("select rolsuper, rolbypassrls from pg_roles where rolname = current_user")
    assert role == {"rolsuper": False, "rolbypassrls": False}


def test_startup_refuses_a_role_that_bypasses_row_level_security(postgres: str) -> None:
    owner = Database(postgres, "owner", "owner", 1)
    owner.open()
    try:
        with pytest.raises(RuntimeError, match="bypasses row-level security"):
            owner.verify_restricted_role()
    finally:
        owner.close()


def test_rows_of_other_tenants_are_invisible_and_unwritable(api: Api, tenant: Tenant, db: Database) -> None:
    other = Tenant(api)
    workspace = tenant.post("/workspaces", {"name": "Payroll"})["id"]
    count = "select count(*) from workspace where id = cast(:id as uuid)"

    # Tenant B's session cannot see tenant A's workspace, even by id and without a tenant filter.
    with TenantContext.run_as(other.id):  # type: ignore[arg-type]
        assert db.scalar(count, id=workspace) == 0
    with TenantContext.run_as(tenant.id):  # type: ignore[arg-type]
        assert db.scalar(count, id=workspace) == 1
    # Without any tenant context, tenant tables appear empty.
    assert db.scalar("select count(*) from workspace") == 0

    other_admin = api.get("/api/v1/me", other.admin)["id"]
    with TenantContext.run_as(other.id):  # type: ignore[arg-type]
        # Writing a row for another tenant is refused by the database.
        with pytest.raises(psycopg.Error, match="violates row-level security policy"):
            db.execute("insert into workspace (tenant_id, name, created_by) values (:t, 'Injected', :u)",
                       t=tenant.id, u=other_admin)
        # Updates and deletes across tenants silently affect nothing.
        assert db.execute("update workspace set name = 'Hijacked' where id = :id", id=workspace) == 0


def test_pooled_connections_never_leak_the_tenant_of_a_previous_request(tenant: Tenant, db: Database) -> None:
    setting = "select current_setting('app.tenant_id')"

    def alternate(_: int) -> None:
        with TenantContext.run_as(tenant.id):  # type: ignore[arg-type]
            assert db.scalar(setting) == tenant.id
        assert db.scalar(setting) == ""

    with ThreadPoolExecutor(8) as threads:
        list(threads.map(alternate, range(100)))


def test_runtime_role_cannot_modify_audit_history_or_schema(postgres: str, tenant: Tenant) -> None:
    with psycopg.connect(conninfo(postgres, APP_USER, APP_PASSWORD), autocommit=True) as app:
        with pytest.raises(psycopg.Error, match="permission denied"):
            app.execute("delete from audit_event")
        with pytest.raises(psycopg.Error, match="must be owner"):
            app.execute("drop table workspace")
        app.execute("select count(*) from flyway_schema_history")  # may look whether the schema fits, but not change it
        with pytest.raises(psycopg.Error, match="permission denied"):
            app.execute("delete from flyway_schema_history")
    with psycopg.connect(postgres) as owner:
        row = owner.execute("select count(*) from audit_event").fetchone()
        assert row and row[0] > 0


def test_an_independent_transaction_survives_the_rollback_of_the_surrounding_one(tenant: Tenant, db: Database) -> None:
    def insert(name: str) -> None:
        db.execute("""insert into user_group (tenant_id, name) values (:t, :n)""", t=tenant.id, n=name)

    with TenantContext.run_as(tenant.id):  # type: ignore[arg-type]
        with pytest.raises(ZeroDivisionError), db.tx():
            insert("lost")
            with db.tx(new=True):
                insert("kept")
            raise ZeroDivisionError
        assert db.scalars("select name from user_group") == ["kept"]
