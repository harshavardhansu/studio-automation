"""Authentication: every API request needs a valid bearer token from the configured OIDC issuer.

Authorization (roles, permissions, tenant scope) is decided by the application. There is no CSRF
protection because the API never authenticates with cookies.
"""

import logging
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


class TokenVerifier:
    """Checks signature, issuer, audience and validity period of an access token."""

    def __init__(self, issuer: str, audience: str, signing_key: Callable[[str], Any] | None = None) -> None:
        self._issuer = issuer
        self._audience = audience
        self._signing_key = signing_key or self._published_key
        self._keys: jwt.PyJWKClient | None = None

    def _published_key(self, token: str) -> Any:
        if self._keys is None:
            # The issuer is contacted on first use, so the platform starts even if it is still down.
            response = httpx.get(f"{self._issuer.rstrip('/')}/.well-known/openid-configuration", timeout=5)
            response.raise_for_status()
            metadata = response.json()
            if metadata.get("issuer") != self._issuer:
                raise RuntimeError("The identity provider reports a different issuer than configured")
            self._keys = jwt.PyJWKClient(metadata["jwks_uri"], cache_keys=True, timeout=5)
        return self._keys.get_signing_key_from_jwt(token).key

    def verify(self, token: str) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                token, self._signing_key(token), algorithms=["RS256"], issuer=self._issuer, audience=self._audience,
                leeway=60, options={"require": ["exp", "iss", "aud", "sub"]},
            )
            return claims
        except jwt.PyJWKClientConnectionError:
            raise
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
                except (httpx.HTTPError, jwt.PyJWKClientConnectionError) as e:
                    log.error("The identity provider is unreachable: %s", e)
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
