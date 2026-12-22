"""OAuth2 sign-in against the stand-in, and its use in API requests."""

import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from studio_worker.api_request import ApiRequestRunner
from studio_worker.oauth2 import SignInError, TokenSource
from studio_worker.results import Context, Credential
from tests.graph_stand_in import BOX, CLIENT, SCOPE, SECRET, StandIn


def rsa_certificate(password: bytes | None = None) -> tuple[str, str]:
    key = rsa.generate_private_key(65537, 2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "studio test")])
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(datetime.now(UTC) - timedelta(days=1))
            .not_valid_after(datetime.now(UTC) + timedelta(days=2)).sign(key, hashes.SHA256()))
    encryption = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    return made.public_bytes(serialization.Encoding.PEM).decode(), key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption).decode()


@pytest.fixture
def service() -> Iterator[StandIn]:
    stand_in = StandIn()
    yield stand_in
    stand_in.server.shutdown()


def secret(service: StandIn, value: str = SECRET) -> Credential:
    return Credential("OAUTH2_SECRET", None, ["127.0.0.1"], {"clientId": CLIENT, "clientSecret": value},
                      service.token_url, SCOPE)


def test_a_token_is_fetched_once_and_renewed_when_needed(service: StandIn, monkeypatch: pytest.MonkeyPatch) -> None:
    source, credential = TokenSource(), secret(service)
    first = source.token(credential)
    assert source.token(credential) == first and service.signed_in == 1
    second = source.token(credential, refused=first)
    assert second != first and source.token(credential, refused=first) == second
    # Shortly before it expires, a new one is fetched.
    now = time.monotonic()
    monkeypatch.setattr("studio_worker.oauth2.time.monotonic", lambda: now + 3599 - 299)
    assert source.token(credential) not in (first, second)
    # A replaced secret does not live on through the old token.
    with pytest.raises(SignInError):
        source.token(secret(service, "wrong-secret-1"))


def test_a_certificate_signs_in(service: StandIn) -> None:
    service.certificate, key = rsa_certificate()
    credential = Credential("OAUTH2_CERTIFICATE", None, ["127.0.0.1"], {
        "clientId": CLIENT, "privateKey": key, "certificate": service.certificate}, service.token_url, SCOPE)
    assert TokenSource().token(credential) in service.tokens
    other, _ = rsa_certificate()
    for values, message in [({"certificate": other}, "does not belong"), ({"privateKey": "x"}, "cannot be used"),
                            ({"privateKey": rsa_certificate(b"pw")[1]}, "cannot be used")]:
        with pytest.raises(SignInError, match=message):
            TokenSource().token(replace(credential, values={**credential.values, **values}))


def test_refusals_are_explained_without_the_secret(service: StandIn) -> None:
    with pytest.raises(SignInError) as refused:
        TokenSource().token(secret(service, "wrong-secret-1"))
    assert "AADSTS7000215: Invalid client secret provided: [credential]" in str(refused.value)
    assert "Trace" not in str(refused.value)
    for changes in ({"token_url": "http://login.example.com/token"}, {"allowed_hosts": ["graph.example.com"]},
                    {"token_url": "http://localhost:1/token"}):
        with pytest.raises(SignInError):
            TokenSource().token(replace(secret(service), **changes))


def test_api_requests_can_sign_in_with_oauth2(service: StandIn) -> None:
    def send(credential: Credential) -> Any:
        return ApiRequestRunner().run({"method": "GET", "url": f"{service.url}{BOX}/mailFolders/inbox",
                                       "credential": {}, "timeoutSeconds": 5},
                                      Context(lambda: False, lambda: credential))

    done = send(secret(service))
    assert done.outputs["body"] == {"totalItemCount": 7}
    assert "token-value" not in repr(done) and SECRET not in repr(done)
    refused = send(secret(service, "wrong-secret-1"))
    assert (refused.error_code, refused.unknown) == ("SignInFailed", False)
    assert "wrong-secret-1" not in repr(refused) and len(service.requests) == 1
