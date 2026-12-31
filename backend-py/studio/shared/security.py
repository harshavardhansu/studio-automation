"""Authentication: every API request needs a valid bearer token from the configured OIDC issuer.

Authorization (roles, permissions, tenant scope) is decided by the application. There is no CSRF
protection because the API never authenticates with cookies.
"""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
from anyio import to_thread
from starlette.types import ASGIApp, Receive, Scope, Send

from studio.shared.context import RequestScope, request_scope
from studio.shared.errors import problem

log = logging.getLogger(__name__)

PUBLIC_PATHS = ("/actuator/", "/api/openapi", "/api/docs")
# Only the worker program calls these. They accept worker credentials (ADR-0007), checked by the
# worker router; user tokens are not accepted there, nor worker credentials anywhere else.
WORKER_PATHS = ("/api/v1/worker/",)


class InvalidToken(Exception):
    pass


class ProviderUnusable(Exception):
    """The identity provider cannot be reached, or does not answer as expected: a maintenance page, for example."""


class SigningKeys:
    """The keys the identity provider signs with.

    A key it no longer publishes is refused after ``MOST`` seconds at the latest. Keys older than ``FRESH`` are
    renewed beside the request, so nobody waits for that. A token with an unknown key leads to a request to
    the provider at most every ``PAUSE`` seconds: otherwise anybody could make the platform flood it.
    """

    FRESH, MOST, PAUSE = 300, 900, 10

    def __init__(self, issuer: str, fetch: Callable[[], dict[str, Any]] | None = None,
                 clock: Callable[[], float] = time.monotonic, discovery: str = "") -> None:
        self._issuer = issuer
        self._discovery = (discovery or issuer).rstrip("/")
        self._fetch = fetch or self._published
        self._clock = clock
        self._keys: dict[str, Any] = {}
        self._fetched = self._asked = float("-inf")
        self._lock = threading.Lock()

    def get(self, key_id: str) -> Any:
        keys, age = self._keys, self._clock() - self._fetched  # another thread may replace them meanwhile
        if key_id in keys and age < self.MOST:
            if age > self.FRESH and self._clock() - self._asked > self.PAUSE:
                self._asked = self._clock()
                threading.Thread(target=self._renew_quietly, name="signing-keys", daemon=True).start()
            return keys[key_id]
        with self._lock:  # everybody waits for the first who asks
            age = self._clock() - self._fetched
            if (key_id not in self._keys or age >= self.MOST) and self._clock() - self._asked > self.PAUSE:
                self._asked = self._clock()
                self._renew()
                age = 0
            keys = self._keys
        if key_id not in keys or age >= self.MOST:
            raise InvalidToken("The token was signed with an unknown key")
        return keys[key_id]

    def _renew(self) -> None:
        try:
            self._keys = self._fetch()
        except Exception:
            self._asked = float("-inf")  # the next request may try again
            raise
        self._fetched = self._clock()

    def _renew_quietly(self) -> None:
        try:
            self._renew()
        except Exception as e:
            log.warning("The keys of the identity provider could not be renewed: %s", e)

    def _published(self) -> dict[str, Any]:
        # The issuer is contacted on first use, so the platform starts even if it is still down.
        try:
            metadata = httpx.get(f"{self._discovery}/.well-known/openid-configuration", timeout=5)
            metadata.raise_for_status()
            if metadata.json().get("issuer") != self._issuer:
                raise ProviderUnusable("It reports a different issuer than configured")
            published = httpx.get(metadata.json()["jwks_uri"], timeout=5)
            published.raise_for_status()
            return {k.key_id: k.key for k in jwt.PyJWKSet.from_dict(published.json()).keys
                    if k.key_id and k.public_key_use in (None, "sig")}
        except (httpx.HTTPError, jwt.PyJWTError, ValueError, LookupError, TypeError, AttributeError) as e:
            raise ProviderUnusable(f"{type(e).__name__}: {e}") from e


class TokenVerifier:
    """Checks signature, issuer, audience and validity period of an access token."""

    def __init__(self, issuer: str, audience: str, signing_key: Callable[[str], Any] | None = None,
                 discovery: str = "") -> None:
        self._issuer = issuer
        self._audience = audience
        self._signing_key = signing_key or self._published_key
        self._keys = SigningKeys(issuer, discovery=discovery)

    def _published_key(self, token: str) -> Any:
        return self._keys.get(str(jwt.get_unverified_header(token).get("kid")))

    def verify(self, token: str) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                token, self._signing_key(token), algorithms=["RS256"], issuer=self._issuer, audience=self._audience,
                leeway=60, options={"require": ["exp", "iss", "aud", "sub"]},
            )
            return claims
        except jwt.PyJWTError as e:
            raise InvalidToken(str(e)) from e


class AuthenticationMiddleware:
    """Authenticates before routing, so a new endpoint is protected without further steps."""

    def __init__(self, app: ASGIApp, verifier: TokenVerifier) -> None:
        self._app = app
        self._verifier = verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        client = scope.get("client")
        with request_scope(RequestScope(client_ip=client[0] if client else None)) as request:
            if not scope["path"].startswith(PUBLIC_PATHS + WORKER_PATHS):
                token = _bearer(scope)
                if token is None:
                    await _unauthenticated("Bearer")(scope, receive, send)
                    return
                try:
                    request.claims = await to_thread.run_sync(self._verifier.verify, token)
                except InvalidToken as e:
                    log.info("Rejected an access token: %s", e)
                    await _unauthenticated('Bearer error="invalid_token"')(scope, receive, send)
                    return
                except (ProviderUnusable, httpx.HTTPError) as e:
                    log.error("The identity provider cannot be used: %s", e)
                    await problem(503, "identity-provider-unavailable", "Identity provider unavailable",
                                  "Sign-in cannot be checked right now. Try again shortly.")(scope, receive, send)
                    return
            await self._app(scope, receive, send)


def _bearer(scope: Scope) -> str | None:
    for name, value in scope["headers"]:
        if name == b"authorization":
            scheme, _, token = value.decode("latin-1").partition(" ")
            return token.strip() or None if scheme.lower() == "bearer" else None
    return None


def _unauthenticated(challenge: str) -> Any:
    return problem(401, "unauthenticated", "Unauthenticated", "Authentication is required.",
                   headers={"WWW-Authenticate": challenge})
