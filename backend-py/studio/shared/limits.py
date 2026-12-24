"""Limits for requests: how many one caller may send, and how large they may be.

The numbers are kept per process. With several processes behind a load balancer, a caller gets the limit in
each of them.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from studio.shared import telemetry
from studio.shared.context import current_request
from studio.shared.errors import problem

MAX_CALLERS = 10_000
MAX_BODY = 25 * 1024 * 1024
MAX_UPLOAD = 110 * 1024 * 1024  # exports of bots
UPLOADS = "/exports"
RETRY = "Too many requests. Wait a moment, then try again."


class Buckets:
    """Token buckets: every caller may send ``burst`` requests at once and ``per_minute`` in the long run."""

    def __init__(self, per_minute: int, burst: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._rate = per_minute / 60
        self._burst = burst
        self._clock = clock
        self._callers: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def take(self, caller: str) -> float:
        """0 if the request may go on, otherwise the seconds to wait."""
        now = self._clock()
        with self._lock:
            tokens, since = self._callers.pop(caller, (float(self._burst), now))
            tokens = min(self._burst, tokens + (now - since) * self._rate)
            wait = 0.0 if tokens >= 1 else (1 - tokens) / self._rate
            self._callers[caller] = (tokens - 1 if wait == 0 else tokens, now)
            if len(self._callers) > MAX_CALLERS:
                self._callers.popitem(last=False)
        return wait


class LimitMiddleware:
    """Runs after authentication, so people are counted by their account and not by their address. Workers and
    callers without a token are counted by address and, for workers, by their id."""

    def __init__(self, app: ASGIApp, per_minute: int, burst: int) -> None:
        self._app = app
        self._buckets = Buckets(per_minute, burst) if per_minute else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/actuator/"):
            await self._app(scope, receive, send)
            return
        if self._buckets and (wait := self._buckets.take(_caller(scope))):
            telemetry.REFUSED.add(1, {"studio.reason": "rate"})
            await problem(429, "too-many-requests", "Too many requests", RETRY,
                          headers={"Retry-After": str(int(wait) + 1)})(scope, receive, send)
            return
        limit = MAX_UPLOAD if scope["path"].endswith(UPLOADS) else MAX_BODY
        length = _header(scope, b"content-length")
        if length and length.isdigit() and int(length) > limit:
            await self._too_large(limit)(scope, receive, send)
            return
        received = 0

        async def counted() -> Message:
            """The length a caller states can be wrong or missing."""
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413)
            return message

        await self._app(scope, counted, send)

    @staticmethod
    def _too_large(limit: int) -> Any:
        telemetry.REFUSED.add(1, {"studio.reason": "size"})
        return problem(413, "too-large", "Request too large", f"A request may have at most {limit // 1024**2} MB.")


def _header(scope: Scope, name: bytes) -> str | None:
    return next((value.decode("latin-1") for key, value in scope["headers"] if key == name), None)


def _caller(scope: Scope) -> str:
    request = current_request()
    if request and request.claims:
        return f"user:{request.claims.get('sub')}"
    address = scope["client"][0] if scope.get("client") else "unknown"
    scheme, _, token = (_header(scope, b"authorization") or "").partition(" ")
    return f"worker:{address}:{token.partition('.')[0][:40]}" if scheme == "Worker" else f"address:{address}"
