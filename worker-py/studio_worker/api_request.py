"""Sends one API request (ADR-0008) and checks the response.

A request that may have reached the server without an answer is UNKNOWN for POST and PATCH, because
the server may have acted on it. The other methods may be repeated safely, so they just fail.
"""

import base64
import hashlib
import json
import ssl
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from studio_worker import __version__, oauth2
from studio_worker.hosts import checked_url, host_allowed
from studio_worker.results import Context, Credential, CredentialUnavailable, Evidence, Result

MAX_RESPONSE_BYTES = 1024 * 1024
MAX_OUTPUT_CHARACTERS = 1_900_000  # the control plane accepts slightly more
MAX_RATE_LIMIT_WAITS = 3
MAX_RETRY_AFTER = 60
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
REPEATABLE = ("GET", "PUT", "DELETE")
# Raised before anything reached the server.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol,
             httpx.LocalProtocolError)


class _Failed(Exception):
    def __init__(self, code: str, message: str, unknown: bool = False) -> None:
        super().__init__(message)
        self.code, self.unknown = code, unknown


class ApiRequestRunner:
    def __init__(self, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._transport = transport
        self._sleep = sleep
        self._tokens = oauth2.TokenSource(transport)
        # The certificate authorities this machine trusts, including those of the company.
        self._tls = ssl.create_default_context()

    def run(self, payload: dict[str, Any], context: Context) -> Result:
        summary: list[str] = []
        try:
            outputs = self._request(payload, context, summary)
            return Result(outputs, evidence=[_evidence(summary)])
        except _Failed as e:
            summary.append(f"Result: {e.code}: {e}")
            return Result(error_code=e.code, error_message=str(e), unknown=e.unknown, evidence=[_evidence(summary)])

    def _request(self, payload: dict[str, Any], context: Context, summary: list[str]) -> dict[str, Any]:
        method = str(payload.get("method"))
        if method not in METHODS:
            raise _Failed("InvalidTask", f"The method {method} is not supported.")
        try:
            url = checked_url(str(payload.get("url")))
        except ValueError as e:
            raise _Failed("InvalidTask", f"{e}.") from None
        headers = {str(k): str(v) for k, v in (payload.get("headers") or {}).items()}
        secrets: list[str] = []
        if payload.get("credential") is not None:
            try:
                credential = context.credential()
            except CredentialUnavailable as e:
                raise _Failed("CredentialUnavailable", str(e)) from None
            if not host_allowed(credential.allowed_hosts, url.host):
                raise _Failed("HostNotAllowed", f"The credential may not be sent to {url.host}.")
            if credential.token_url:
                try:
                    token = self._tokens.token(credential)
                except oauth2.SignInError as e:
                    raise _Failed("SignInFailed", f"{e} The request was not sent.") from None
                credential = replace(credential, type="BEARER_TOKEN", values={"token": token})
            name, value, secrets = _authentication(credential)
            headers = {k: v for k, v in headers.items() if k.lower() != name.lower()} | {name: value}
        content = None
        if "body" in payload:
            content = json.dumps(payload["body"], ensure_ascii=False).encode()
            headers.setdefault("Content-Type", "application/json")
        headers.setdefault("User-Agent", f"studio-worker/{__version__}")
        timeout = float(payload.get("timeoutSeconds") or 30)
        summary += [f"Request: {method} {url}", f"Request headers: {', '.join(headers)} (values are not recorded)",
                    f"Request body: {_digest(content)}"]
        with httpx.Client(transport=self._transport, verify=self._tls, follow_redirects=False,
                          timeout=timeout) as client:
            request = client.build_request(method, url, headers=headers, content=content)
            for waited in range(MAX_RATE_LIMIT_WAITS + 1):
                if context.cancelled():
                    raise _Failed("Cancelled", "The task was cancelled.")
                response, body, millis = self._send(client, request, method, timeout, context, summary)
                if response.status_code != 429 or _expected(429, payload):
                    return _result(response, body, millis, payload, secrets)
                delay = _retry_after(response.headers.get("Retry-After"))
                if delay is None or waited == MAX_RATE_LIMIT_WAITS:
                    raise _Failed("RateLimited", f"{url.host} refused the request because of too many requests "
                                  f"({waited + 1} attempt(s)).")
                summary.append(f"Waiting {delay:g} s, as the server asked")
                self._pause(delay, context)
        raise AssertionError("unreachable")

    def _send(self, client: httpx.Client, request: httpx.Request, method: str, timeout: float, context: Context,
              summary: list[str]) -> tuple[httpx.Response, bytes, int]:
        started = time.monotonic()
        summary.append(f"Sent: {datetime.now(UTC):%Y-%m-%dT%H:%M:%S.%fZ}")

        def lost(what: str) -> _Failed:
            unknown = method not in REPEATABLE
            return _Failed("OutcomeUnknown" if unknown else "ApiRequestFailed", f"{method} {request.url.host}: {what} "
                           + ("The server may have processed the request." if unknown else ""), unknown)

        try:
            response = client.send(request, stream=True)
            try:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_RESPONSE_BYTES:
                        # The status is known, so for a changing request the outcome is, too.
                        raise _Failed("ResponseTooLarge", f"The response (HTTP {response.status_code}) is larger than "
                                      "1 MB.")
                    if time.monotonic() - started > timeout:
                        raise lost(f"The response was not complete after {timeout:g} s.")
                    if context.cancelled():
                        raise _Failed("Cancelled", "The task was cancelled while the response arrived.")
            finally:
                response.close()
        except _NOT_SENT as e:
            raise _Failed("ApiRequestFailed", f"{method} {request.url.host}: nothing was sent, because the connection "
                          f"failed: {type(e).__name__}: {str(e)[:300]}") from None
        except httpx.TimeoutException:
            raise lost(f"No answer within {timeout:g} s.") from None
        except httpx.HTTPError as e:
            raise lost(f"The connection was lost: {type(e).__name__}.") from None
        millis = int((time.monotonic() - started) * 1000)
        summary += [f"Response: HTTP {response.status_code} after {millis} ms",
                    f"Response body: {_digest(bytes(body))}"]
        return response, bytes(body), millis

    def _pause(self, seconds: float, context: Context) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0 and not context.cancelled():
            self._sleep(min(left, 0.5))


def _result(response: httpx.Response, content: bytes, millis: int, payload: dict[str, Any],
            secrets: list[str]) -> dict[str, Any]:
    status, kind = response.status_code, payload.get("expectedType")

    def clean(text: str) -> str:
        """Some services repeat the request; the credential must not end up in workflow data."""
        for secret in secrets:
            text = text.replace(secret, "[credential]")
        return text.replace("\0", "")  # the database cannot store it

    try:
        text = clean(content.decode(response.encoding or "utf-8", "replace"))
    except LookupError:
        text = clean(content.decode("utf-8", "replace"))
    if not _expected(status, payload):
        wanted = ", ".join(payload.get("expectedStatus") or ["2xx"])
        raise _Failed("HttpStatusError", f"{response.request.method} {response.request.url.host} answered HTTP "
                      f"{status}, expected {wanted}. Response: {text[:500]}")
    declared = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    body: Any = text
    if kind == "json" or (kind != "text" and (declared == "application/json" or declared.endswith("+json"))):
        try:
            body = json.loads(text, parse_constant=_no_constant) if text.strip() or kind == "json" else None
        except (ValueError, RecursionError):
            if kind == "json":
                raise _Failed("InvalidResponse", f"HTTP {status}, but the response is not valid JSON.") from None
    # Cookies are session secrets; the platform does not keep them.
    headers = {k.lower(): clean(v) for k, v in response.headers.items() if k.lower() != "set-cookie"}
    outputs = {"status": status, "headers": headers, "body": body, "durationMs": millis}
    if len(json.dumps(outputs)) > MAX_OUTPUT_CHARACTERS:
        raise _Failed("ResponseTooLarge", f"The response (HTTP {status}) is too large to store.")
    return outputs


def _authentication(c: Credential) -> tuple[str, str, list[str]]:
    """The header, its value, and the texts to remove from anything the server sends back."""
    if c.type == "BASIC":
        encoded = base64.b64encode(f"{c.values['username']}:{c.values['password']}".encode()).decode()
        return "Authorization", f"Basic {encoded}", [encoded, *_long(c.values["password"])]
    if c.type == "API_KEY" and c.header_name:
        return c.header_name, c.values["key"], _long(c.values["key"])
    if c.type == "BEARER_TOKEN":
        return "Authorization", f"Bearer {c.values['token']}", _long(c.values["token"])
    raise _Failed("InvalidTask", f"Credentials of type {c.type} cannot be used here.")


def _long(secret: str) -> list[str]:
    """Very short values would also match ordinary text."""
    return [secret, json.dumps(secret)[1:-1]] if len(secret) >= 6 else []


def _expected(status: int, payload: dict[str, Any]) -> bool:
    return any(e in (str(status), f"{status // 100}xx") for e in payload.get("expectedStatus") or ["2xx"])


def _retry_after(value: str | None) -> float | None:
    """Seconds to wait; None when the server names no time, or one too far away."""
    if not value:
        return None
    try:
        seconds = float(value) if value.strip().isdigit() else (
            parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
    except (ValueError, TypeError):
        return None
    return max(seconds, 0.0) if seconds <= MAX_RETRY_AFTER else None


def _digest(content: bytes | None) -> str:
    return f"{len(content)} bytes, SHA-256 {hashlib.sha256(content).hexdigest()}" if content else "none"


def _evidence(summary: list[str]) -> Evidence:
    return Evidence("LOG", "api-request", "\n".join(summary).encode())


def _no_constant(name: str) -> Any:
    raise ValueError(name)
