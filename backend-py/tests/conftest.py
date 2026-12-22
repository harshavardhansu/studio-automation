"""End-to-end test support: the whole application against a real PostgreSQL, called through HTTP
with real signed access tokens."""

import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from testcontainers.community.postgres import PostgresContainer

from studio.app import Platform
from studio.shared.security import TokenVerifier
from studio.shared.settings import EngineSettings, Settings

ISSUER = "http://localhost:8180/realms/studio-automation"
AUDIENCE = "studio-api"
PLATFORM_ADMIN = "platform.admin@test.local"
APP_USER = "studio_app_user"
APP_PASSWORD = "test-app-password"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

TENANT_ADMINISTRATOR, AUTOMATION_DEVELOPER, VIEWER, AUDITOR = (
    f"00000000-0000-7000-8000-00000000000{n}" for n in range(1, 5))

# Mirrors infra/postgres/init: a restricted runtime login subject to row-level security.
ROLES = f"""
CREATE ROLE studio_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE {APP_USER} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{APP_PASSWORD}' IN ROLE studio_app;
"""


def token(email: str, *, key: Any = SIGNING_KEY, **claims: Any) -> str:
    now = int(time.time())
    return jwt.encode({"iss": ISSUER, "sub": f"sub-{email}", "aud": AUDIENCE, "iat": now, "exp": now + 3600,
                       "email": email, "email_verified": True, "sid": f"session-{email}", **claims},
                      key, algorithm="RS256")


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}@test.local"


def bearer(email: str, **claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(email, **claims)}"}


class Api:
    """Calls the API as a user and checks the status code."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def send(self, method: str, path: str, user: str, expected: int, body: Any = None, **claims: Any) -> Any:
        response = self.client.request(method, path, headers=bearer(user, **claims),
                                       **({} if body is None else {"json": body}))
        assert response.status_code == expected, f"{method} {path}: {response.status_code} {response.text}"
        return response.json() if response.content else None

    def get(self, path: str, user: str, expected: int = 200, **claims: Any) -> Any:
        return self.send("GET", path, user, expected, **claims)

    def post(self, path: str, user: str, body: Any, expected: int = 201) -> Any:
        return self.send("POST", path, user, expected, body)

    def patch(self, path: str, user: str, body: Any, expected: int = 200) -> Any:
        return self.send("PATCH", path, user, expected, body)

    def put(self, path: str, user: str, body: Any, expected: int = 200) -> Any:
        return self.send("PUT", path, user, expected, body)

    def delete(self, path: str, user: str, expected: int = 204) -> Any:
        return self.send("DELETE", path, user, expected)

    def new_tenant(self, admin: str) -> str:
        """A fresh organization and tenant whose first Tenant Administrator is ``admin``."""
        suffix = uuid.uuid4().hex[:8]
        organization = self.post("/api/v1/platform/organizations", PLATFORM_ADMIN,
                                 {"name": f"Org {suffix}", "slug": f"org-{suffix}"})
        tenant_id: str = self.post("/api/v1/platform/tenants", PLATFORM_ADMIN, {
            "organizationId": organization["id"], "name": f"Tenant {suffix}", "slug": f"tenant-{suffix}",
            "initialAdminEmail": admin, "initialAdminDisplayName": f"Admin {suffix}"})["id"]
        return tenant_id


class Tenant:
    """A fresh tenant with its administrator; paths are relative to the tenant."""

    def __init__(self, api: Api) -> None:
        self.api = api
        self.admin = unique("admin")
        self.id = api.new_tenant(self.admin)

    def path(self, suffix: str) -> str:
        return f"/api/v1/tenants/{self.id}{suffix}"

    def get(self, path: str, expected: int = 200, user: str | None = None) -> Any:
        return self.api.get(self.path(path), user or self.admin, expected)

    def post(self, path: str, body: Any = None, expected: int = 201, user: str | None = None) -> Any:
        return self.api.post(self.path(path), user or self.admin, body, expected)

    def patch(self, path: str, body: Any, expected: int = 200, user: str | None = None) -> Any:
        return self.api.patch(self.path(path), user or self.admin, body, expected)

    def put(self, path: str, body: Any, expected: int = 200, user: str | None = None) -> Any:
        return self.api.put(self.path(path), user or self.admin, body, expected)

    def delete(self, path: str, expected: int = 204, user: str | None = None) -> Any:
        return self.api.delete(self.path(path), user or self.admin, expected)

    def member(self, prefix: str) -> tuple[str, str]:
        """Adds a member without any role; returns their email and user id."""
        email = unique(prefix)
        return email, self.post("/members", {"email": email, "displayName": prefix})["userId"]

    def assign(self, role: str, **target: str) -> Any:
        return self.post("/role-assignments", {"roleId": role, **target})


class MovableClock:
    """The engine's clock in tests: real time plus an offset that tests move forward, so timers,
    deadlines, retries and schedules can be reached without waiting."""

    def __init__(self) -> None:
        self._offset = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self._offset

    def advance(self, by: timedelta) -> None:
        self._offset += by


class Studio(Tenant):
    """A tenant with one project, and shortcuts for running workflows in it."""

    def __init__(self, api: Api, platform: Platform, clock: MovableClock, owner_url: str) -> None:
        super().__init__(api)
        self.platform, self.clock, self.owner_url = platform, clock, owner_url
        self.workspace = self.post("/workspaces", {"name": "Finance"})["id"]
        self.project = self.post(f"/workspaces/{self.workspace}/projects", {"name": "AP"})["id"]

    def published(self, name: str, definition: dict[str, Any]) -> str:
        """Creates an automation, saves the workflow and publishes it as version 1."""
        a: str = self.post(f"/projects/{self.project}/automations", {"name": name, "criticality": "MEDIUM"})["id"]
        saved = self.put(f"/automations/{a}/workflow", {"definition": definition})
        assert not [i for i in saved["issues"] if i["severity"] == "ERROR"]
        self.post(f"/automations/{a}/versions", {"draftVersion": saved["version"]})
        return a

    def with_role(self, role: str) -> str:
        email, user_id = self.member("member")
        self.assign(role, userId=user_id)
        return email

    def start(self, automation: str, **inputs: Any) -> dict[str, Any]:
        started: dict[str, Any] = self.post("/executions", {"automationId": automation, "inputs": inputs})
        return started

    def start_with_key(self, key: str, body: dict[str, Any]) -> Any:
        return self.api.client.post(self.path("/executions"), json=body,
                                    headers={**bearer(self.admin), "Idempotency-Key": key})

    def run(self, seconds: float = 0) -> None:
        """Moves the clock and processes everything that is due."""
        self.clock.advance(timedelta(seconds=seconds))
        self.platform.engine.run_due_tasks()

    def execution(self, execution_id: str) -> dict[str, Any]:
        found: dict[str, Any] = self.get(f"/executions/{execution_id}")["execution"]
        return found

    def item(self, item_id: str) -> dict[str, Any]:
        found: dict[str, Any] = self.get(f"/work-items/{item_id}")["item"]
        return found

    def owner(self, sql: str, *params: Any) -> list[Any]:
        """Runs SQL as the database owner; returns the first column."""
        with psycopg.connect(self.owner_url, autocommit=True) as connection:
            cursor = connection.execute(sql, params)  # type: ignore[arg-type]
            return [row[0] for row in cursor.fetchall()] if cursor.description else [cursor.rowcount]

    def audited(self) -> list[Any]:
        return self.owner("select action from audit_event where tenant_id = %s", self.id)

    def notifications(self, category: str) -> list[Any]:
        return self.owner("select severity from notification where tenant_id = %s and category = %s", self.id, category)


@pytest.fixture(scope="session")
def postgres() -> Iterator[str]:
    """The owner's connection string of a fresh database (a superuser, so it bypasses RLS)."""
    with PostgresContainer("postgres:18.7", username="owner", password="owner", dbname="studio",
                           driver=None) as container:
        url = container.get_connection_url()
        with psycopg.connect(url, autocommit=True) as connection:
            connection.execute(ROLES)  # type: ignore[arg-type]
        yield url


@pytest.fixture(scope="session")
def clock() -> MovableClock:
    return MovableClock()


@pytest.fixture(scope="session")
def platform(postgres: str, clock: MovableClock) -> Iterator[Platform]:
    settings = Settings(db_url=postgres, db_app_username=APP_USER, db_app_password=APP_PASSWORD,
                        db_migration_username="owner", db_migration_password="owner",
                        bootstrap_platform_admin_email=PLATFORM_ADMIN,
                        # Tests drive the engine themselves with run_due_tasks().
                        engine=EngineSettings(enabled=False))
    platform = Platform(settings, TokenVerifier(ISSUER, AUDIENCE, lambda _: SIGNING_KEY.public_key()), clock)
    yield platform


@pytest.fixture(scope="session")
def api(platform: Platform) -> Iterator[Api]:
    with TestClient(platform.web, raise_server_exceptions=False) as client:
        yield Api(client)


@pytest.fixture
def tenant(api: Api) -> Tenant:
    return Tenant(api)


@pytest.fixture
def studio(api: Api, platform: Platform, clock: MovableClock, postgres: str) -> Studio:
    return Studio(api, platform, clock, postgres)
