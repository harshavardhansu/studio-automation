"""Checks of access tokens and the keys behind them."""

import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from studio.shared.security import InvalidToken, SigningKeys, TokenVerifier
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
