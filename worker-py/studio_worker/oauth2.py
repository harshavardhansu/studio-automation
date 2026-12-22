"""OAuth2 client credentials (ADR-0012): exchanges a client secret or certificate for an access token.

Access tokens are kept in memory until shortly before they expire. A changed credential has a
different fingerprint, so it never uses a token of the earlier one.
"""

import base64
import hashlib
import json
import ssl
import threading
import time
import uuid
from typing import Any

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, load_pem_private_key

from studio_worker import __version__
from studio_worker.hosts import checked_url, host_allowed
from studio_worker.results import Credential

RENEW_BEFORE = 300
TIMEOUT = 20
_ASSERTION = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


class SignInError(Exception):
    """No access token could be obtained. The message contains no secrets."""


class TokenSource:
    """Safe to use from several threads."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}

    def token(self, credential: Credential, refused: str | None = None) -> str:
        """An access token. ``refused``: a token the service no longer accepts."""
        key = _fingerprint(credential)
        with self._lock:
            token, expires = self._tokens.get(key, ("", 0.0))
            if token and token != refused and time.monotonic() < expires - RENEW_BEFORE:
                return token
            self._tokens = {k: v for k, v in self._tokens.items() if v[1] > time.monotonic()}
            token, lifetime = self._request(credential)
            self._tokens[key] = (token, time.monotonic() + lifetime)
            return token

    def _request(self, c: Credential) -> tuple[str, float]:
        try:
            url = checked_url(c.token_url or "")
        except ValueError as e:
            raise SignInError(f"The token address is not valid: {e}.") from None
        if not host_allowed(c.allowed_hosts, url.host):
            raise SignInError(f"The credential may not be sent to {url.host}.")
        form = {"grant_type": "client_credentials", "client_id": c.values["clientId"]}
        if c.scope:
            form["scope"] = c.scope
        if c.type == "OAUTH2_CERTIFICATE":
            form |= {"client_assertion_type": _ASSERTION, "client_assertion": _assertion(c, str(url))}
        else:
            form["client_secret"] = c.values["clientSecret"]
        try:
            with httpx.Client(transport=self._transport, verify=ssl.create_default_context(), timeout=TIMEOUT,
                              follow_redirects=False) as client:
                response = client.post(url, data=form, headers={"Accept": "application/json",
                                                                "User-Agent": f"studio-worker/{__version__}"})
        except httpx.HTTPError as e:
            raise SignInError(f"The sign-in service {url.host} cannot be reached: {type(e).__name__}.") from None
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        answer = answer if isinstance(answer, dict) else {}
        token, kind = answer.get("access_token"), str(answer.get("token_type", "Bearer"))
        if response.status_code != 200 or not isinstance(token, str) or not token or kind.lower() != "bearer":
            raise SignInError(f"{url.host} refused the sign-in (HTTP {response.status_code}): "
                              f"{_explanation(answer, form)}")
        try:
            lifetime = float(answer.get("expires_in", 3600))
        except (TypeError, ValueError):
            lifetime = 3600
        return token, max(0.0, min(lifetime, 86_400))


def _assertion(c: Credential, audience: str) -> str:
    """A short-lived proof of owning the certificate's key, as Microsoft describes it (RFC 7523)."""
    try:
        certificate = x509.load_pem_x509_certificate(c.values["certificate"].encode())
        key = load_pem_private_key(c.values["privateKey"].encode(), None)
        if certificate.public_key() != key.public_key():
            raise SignInError("The certificate does not belong to the private key.")
        now = int(time.time())
        thumbprint = base64.urlsafe_b64encode(hashlib.sha256(certificate.public_bytes(Encoding.DER)).digest())
        return jwt.encode({"aud": audience, "iss": c.values["clientId"], "sub": c.values["clientId"],
                           "jti": str(uuid.uuid4()), "nbf": now - 60, "iat": now, "exp": now + 540},
                          key, algorithm="PS256",  # type: ignore[arg-type]  # an RSA key, or it raises
                          headers={"x5t#S256": thumbprint.decode().rstrip("=")})
    except (ValueError, TypeError, jwt.PyJWTError):
        raise SignInError("The certificate or private key cannot be used. An RSA key without a password is needed."
                          ) from None


def _explanation(answer: dict[str, Any], form: dict[str, str]) -> str:
    lines = str(answer.get("error_description") or answer.get("error") or "no explanation").splitlines()
    text = " ".join(lines[:1])[:400]
    for name in ("client_secret", "client_assertion"):
        if form.get(name):
            text = text.replace(form[name], "[credential]")
    return text


def _fingerprint(c: Credential) -> str:
    return hashlib.sha256(json.dumps([c.type, c.token_url, c.scope, sorted(c.values.items())]).encode()).hexdigest()
