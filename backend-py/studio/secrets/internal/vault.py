"""HashiCorp Vault, KV version 2 (ADR-0008). Logs in with AppRole and keeps the token until shortly
before it expires, or until Vault refuses it. Values are never logged."""

import logging
import re
import threading
import time
from typing import Any, Protocol

import httpx

from studio.shared.errors import ApiError
from studio.shared.settings import VaultSettings

log = logging.getLogger(__name__)
_PATH = re.compile(r"tenants/[0-9a-f-]{36}/credentials/[0-9a-f-]{36}")
_RENEW_BEFORE = 300


class SecretStore(Protocol):
    """Where credential values live. Paths are ``tenants/<tenantId>/credentials/<credentialId>``."""

    @property
    def configured(self) -> bool:
        """False when no secret store is configured: nothing can be written or read."""

    def write(self, path: str, values: dict[str, str]) -> int:
        """Stores a new version of the values; returns its version number."""

    def read(self, path: str, version: int) -> dict[str, str]: ...

    def delete(self, path: str) -> None:
        """Deletes every version and the metadata."""


class VaultSecretStore:
    """Implements ``SecretStore``."""

    def __init__(self, settings: VaultSettings) -> None:
        self._settings = settings
        self._http = httpx.Client(base_url=settings.address.strip().rstrip("/"), timeout=settings.timeout,
                                  follow_redirects=False, trust_env=False)
        self._lock = threading.Lock()
        self._token = ""
        self._token_expires = 0.0
        if self.configured:
            log.info("Credential values are stored in Vault at %s", settings.address)
        else:
            log.warning("No secret store is configured (STUDIO_VAULT_ADDRESS, STUDIO_VAULT_SECRET_ID): credentials "
                        "cannot be created or used")

    @property
    def configured(self) -> bool:
        return bool(self._settings.address.strip() and self._settings.secret_id)

    def write(self, path: str, values: dict[str, str]) -> int:
        version: int = self._call("POST", "data", path, {"data": values})["data"]["version"]
        return version

    def read(self, path: str, version: int) -> dict[str, str]:
        values: dict[str, str] | None = self._call("GET", "data", path, version=version)["data"]["data"]
        if values is None:
            raise _unavailable(f"Version {version} of the credential value no longer exists in the secret store.")
        return values

    def delete(self, path: str) -> None:
        self._call("DELETE", "metadata", path)

    def state(self) -> str:
        """For operators: whether the store can be reached and used."""
        if not self.configured:
            return "NOT_CONFIGURED"
        try:
            status = self._http.get("/v1/sys/health").status_code
        except httpx.HTTPError:
            return "UNREACHABLE"
        return {200: "OK", 429: "STANDBY", 501: "NOT_INITIALIZED", 503: "SEALED"}.get(status, f"HTTP_{status}")

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, area: str, path: str, body: Any = None, **query: int) -> Any:
        if not _PATH.fullmatch(path):
            raise ValueError(f"Not a credential path: {path}")
        if not self.configured:
            raise ApiError(503, "secret-store-not-configured", "Secret store not configured",
                           "No secret store is configured, so credentials cannot be created or used. Configure "
                           "HashiCorp Vault (see ADR-0008).")
        url = f"/v1/{self._settings.mount}/{area}/{path}"
        token = self._login()
        response = self._send(method, url, token, body, query)
        if response.status_code == 403:  # the token may have been revoked
            response = self._send(method, url, self._login(refused=token), body, query)
        if response.is_success:
            return response.json() if response.content else {}
        if response.status_code == 404:
            raise _unavailable("The credential value was not found in the secret store.")
        log.error("Vault answered %s %s with HTTP %d", method, url, response.status_code)
        raise _unavailable(f"The secret store answered with HTTP {response.status_code}.")

    def _login(self, refused: str | None = None) -> str:
        with self._lock:
            if self._token and self._token != refused and time.monotonic() < self._token_expires - _RENEW_BEFORE:
                return self._token
            response = self._send("POST", "/v1/auth/approle/login", None, {
                "role_id": self._settings.role_id, "secret_id": self._settings.secret_id}, {})
            if response.status_code != 200:
                self._token = ""
                log.error("Vault refused the platform's AppRole login (HTTP %d)", response.status_code)
                raise _unavailable("The secret store refused the platform's login. Check the Vault AppRole settings.")
            auth = response.json()["auth"]
            token: str = auth["client_token"]
            self._token = token
            self._token_expires = time.monotonic() + max(60, auth["lease_duration"])
            return token

    def _send(self, method: str, url: str, token: str | None, body: Any, query: dict[str, int]) -> httpx.Response:
        try:
            return self._http.request(method, url, json=body, params=query,
                                      headers={"X-Vault-Token": token} if token else {})
        except httpx.HTTPError as e:
            log.error("Vault at %s is unreachable: %s", self._settings.address, type(e).__name__)
            raise _unavailable("The secret store is unreachable.") from None


def _unavailable(detail: str) -> ApiError:
    return ApiError(503, "secret-store-unavailable", "Secret store unavailable", detail)
