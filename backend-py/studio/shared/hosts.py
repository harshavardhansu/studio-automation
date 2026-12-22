"""Host rules for outgoing requests (ADR-0008). The engine applies them before a request is queued and
the worker applies its own copy before anything is sent."""

import re
from collections.abc import Collection
from urllib.parse import urlsplit

LOCAL_HOSTS = frozenset(["localhost", "127.0.0.1", "::1"])


def host_allowed(allowed_hosts: Collection[str], host: str | None) -> bool:
    """Whether a credential restricted to ``allowed_hosts`` may be sent to ``host``."""
    name = _plain(host or "")
    if not name:
        return False
    for allowed in map(_plain, allowed_hosts):
        if name == allowed or (allowed.startswith("*.") and name.endswith(allowed[1:]) and len(name) >= len(allowed)):
            return True
    return False


def request_host(url: str) -> str:
    """The host an API request goes to. ValueError when the URL may not be requested."""
    if len(url) > 8000 or not re.fullmatch(r"[!-\[\]-~]+", url):
        raise ValueError("The URL must be at most 8000 characters, without spaces, '\\' or unencoded characters")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or "@" in parts.netloc:
        raise ValueError("The URL must name a host and may not contain a user name or password")
    if parts.scheme != "https" and not (parts.scheme == "http" and host in LOCAL_HOSTS):
        raise ValueError("The URL must use https; http is allowed only for the worker's own machine")
    _ = parts.port  # refuses an impossible port
    return host


def _plain(host: str) -> str:
    return host.strip().lower().removeprefix("[").removesuffix("]")
