"""Authentication is required by default, and errors are Problem Details without internals."""

import time
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio.shared import errors
from studio.shared.models import ApiModel, NotBlank
from studio.shared.security import AuthenticationMiddleware, TokenVerifier
from tests.conftest import AUDIENCE, ISSUER, SIGNING_KEY, token


class ProbeRequest(ApiModel):
    name: NotBlank


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    errors.install(app)
    app.add_middleware(AuthenticationMiddleware,
                       verifier=TokenVerifier(ISSUER, AUDIENCE, lambda _: SIGNING_KEY.public_key()))

    @app.get("/probe/ok")
    def ok() -> str:
        return "ok"

    @app.get("/probe/boom")
    def boom() -> str:
        raise RuntimeError("secret-internal-detail")

    @app.post("/probe/validate")
    def validate(request: ProbeRequest) -> str:
        return request.name

    return TestClient(app, raise_server_exceptions=False)


def bearer(**claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token('someone@test.local', **claims)}"}


def test_unauthenticated_request_is_rejected(client: TestClient) -> None:
    response = client.get("/probe/ok")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert client.get("/no/such/path").status_code == 401


def test_authenticated_request_is_served(client: TestClient) -> None:
    assert client.get("/probe/ok", headers=bearer()).status_code == 200


@pytest.mark.parametrize("claims", [
    {"aud": "another-api"},
    {"iss": "http://evil.example/realms/studio-automation"},
    {"exp": int(time.time()) - 3600},
    {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},
], ids=["audience", "issuer", "expired", "signature"])
def test_token_for_someone_else_or_expired_is_rejected(client: TestClient, claims: dict[str, Any]) -> None:
    assert client.get("/probe/ok", headers=bearer(**claims)).status_code == 401


def test_unexpected_error_returns_problem_with_error_id_and_no_internal_details(client: TestClient) -> None:
    response = client.get("/probe/boom", headers=bearer())
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == "urn:studio-automation:problem:internal"
    assert response.json()["errorId"]
    assert "secret-internal-detail" not in response.text


def test_validation_error_returns_field_errors(client: TestClient) -> None:
    response = client.post("/probe/validate", headers=bearer(), json={"name": ""})
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == "urn:studio-automation:problem:validation"
    assert response.json()["errors"] == [{"field": "name", "message": "must not be blank"}]


def test_malformed_json_is_a_bad_request(client: TestClient) -> None:
    response = client.post("/probe/validate", headers={**bearer(), "Content-Type": "application/json"}, content="{")
    assert response.status_code == 400
