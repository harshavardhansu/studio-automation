"""Checks of access tokens and the keys behind them."""

import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from starlette.applications import Starlette

from studio.shared.security import AuthenticationMiddleware, InvalidToken, SigningKeys, TokenVerifier
from tests.conftest import AUDIENCE, ISSUER, SIGNING_KEY, Api, bearer, token


class Provider:
    """An identity provider whose keys change."""

    def __init__(self, **keys: Any) -> None:
        self.keys, self.requests, self.now = keys, 0, 1000.0

    def fetch(self) -> dict[str, Any]:
        self.requests += 1
        if not self.keys:
            raise httpx.ConnectError("down")
        return dict(self.keys)

    def wait_for(self, requests: int) -> None:
        deadline = time.monotonic() + 5
        while self.requests < requests and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.requests == requests


def test_keys_are_renewed_beside_requests_and_a_withdrawn_key_is_refused() -> None:
    p = Provider(a="A")
    keys = SigningKeys(ISSUER, p.fetch, lambda: p.now)
    assert [keys.get("a"), keys.get("a")] == ["A", "A"] and p.requests == 1
    p.now += 301
    p.keys = {"b": "B"}
    assert keys.get("a") == "A"  # nobody waits for the renewal
    p.wait_for(2)
    with pytest.raises(InvalidToken):
        keys.get("a")
    assert keys.get("b") == "B" and p.requests == 2


def test_unknown_keys_do_not_flood_the_provider() -> None:
    p = Provider(a="A")
    keys = SigningKeys(ISSUER, p.fetch, lambda: p.now)
    keys.get("a")
    for n in range(50):
        with pytest.raises(InvalidToken):
            keys.get(f"invented-{n}")
    assert p.requests == 1
    p.now += 11
    p.keys["new"] = "N"
    assert keys.get("new") == "N" and p.requests == 2


def test_keys_do_not_outlive_an_unreachable_provider_for_long() -> None:
    p = Provider(a="A")
    keys = SigningKeys(ISSUER, p.fetch, lambda: p.now)
    keys.get("a")
    p.keys = {}
    p.now += 600
    assert keys.get("a") == "A"
    p.wait_for(2)
    p.now += 301
    with pytest.raises(httpx.ConnectError):
        keys.get("a")
    p.keys = {"a": "A"}
    assert keys.get("a") == "A"


@pytest.mark.parametrize("changed", [
    {"iss": "https://elsewhere.test"}, {"aud": "another-api"}, {"exp": int(time.time()) - 120}, {"sub": None}])
def test_tokens_with_a_wrong_claim_are_refused(changed: dict[str, Any]) -> None:
    verifier = TokenVerifier(ISSUER, AUDIENCE, lambda _: SIGNING_KEY.public_key())
    assert verifier.verify(token("a@test.local"))["email"] == "a@test.local"
    with pytest.raises(InvalidToken):
        verifier.verify(token("a@test.local", **changed))


def test_forged_tokens_are_refused(api: Api) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {"iss": ISSUER, "sub": "x", "aud": AUDIENCE, "exp": int(time.time()) + 600, "email": "a@test.local"}
    public = SIGNING_KEY.public_key()
    forged = [token("a@test.local", key=other), jwt.encode(claims, None, algorithm="none"),
              jwt.encode(claims, "x" * 40, algorithm="HS256"), "a.b.c", ""]
    verifier = TokenVerifier(ISSUER, AUDIENCE, lambda _: public)
    for text in forged:
        with pytest.raises(InvalidToken):
            verifier.verify(text)
        assert api.client.get("/api/v1/me", headers={"Authorization": f"Bearer {text}"}).status_code == 401
    assert api.client.get("/api/v1/me", headers={**bearer("a@test.local"), "Authorization": "Basic YTpi"}
                          ).status_code == 401


def test_only_signing_keys_of_the_configured_provider_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    public = jwt.algorithms.RSAAlgorithm.to_jwk(SIGNING_KEY.public_key(), as_dict=True)
    answers: dict[str, Any] = {
        f"{ISSUER}/.well-known/openid-configuration": {"issuer": ISSUER, "jwks_uri": "http://idp.test/keys"},
        "http://idp.test/keys": {"keys": [{**public, "kid": "sign", "use": "sig"},
                                          {**public, "kid": "encrypt", "use": "enc"}]}}

    def get(url: str, timeout: float) -> httpx.Response:
        answer = answers[url]
        return httpx.Response(200 if isinstance(answer, dict) else answer[0], request=httpx.Request("GET", url),
                              **({"json": answer} if isinstance(answer, dict) else {"text": answer[1]}))

    monkeypatch.setattr(httpx, "get", get)
    def signed(kid: str) -> str:
        claims = jwt.decode(token("a@test.local"), options={"verify_signature": False})
        return jwt.encode(claims, SIGNING_KEY, algorithm="RS256", headers={"kid": kid})

    good = signed("sign")
    assert TokenVerifier(ISSUER, AUDIENCE).verify(good)["email"] == "a@test.local"
    with pytest.raises(InvalidToken, match="unknown key"):
        TokenVerifier(ISSUER, AUDIENCE).verify(signed("encrypt"))

    # Whatever the provider answers instead, nobody gets in and the caller learns to try again.
    configuration = f"{ISSUER}/.well-known/openid-configuration"
    for url, wrong in ((configuration, {"issuer": "http://evil.test", "jwks_uri": "http://idp.test/keys"}),
                       (configuration, {"issuer": ISSUER}), (configuration, (200, "<html>Maintenance</html>")),
                       (configuration, (502, "Bad gateway")), ("http://idp.test/keys", {"keys": []}),
                       ("http://idp.test/keys", (200, "null"))):
        before, answers[url] = answers[url], wrong
        web = Starlette()
        web.add_middleware(AuthenticationMiddleware, verifier=TokenVerifier(ISSUER, AUDIENCE))
        response = TestClient(web).get("/api/v1/me", headers={"Authorization": f"Bearer {good}"})
        assert response.status_code == 503, wrong
        assert response.json()["type"].endswith(":identity-provider-unavailable")
        answers[url] = before
