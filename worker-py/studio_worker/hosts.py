"""Where requests and credentials may go (ADR-0008). The engine has checked this before; the worker
checks again, because it is the one that sends."""

from collections.abc import Collection

import httpx

LOCAL_HOSTS = frozenset(["localhost", "127.0.0.1", "::1"])


def host_allowed(allowed_hosts: Collection[str], host: str) -> bool:
    name = _plain(host)
    return bool(name) and any(
        name == allowed or (allowed.startswith("*.") and name.endswith(allowed[1:]) and len(name) >= len(allowed))
        for allowed in map(_plain, allowed_hosts))


def checked_url(text: str) -> httpx.URL:
    """The URL as it will be requested. ValueError when it may not be."""
    try:
        url = httpx.URL(text)
    except httpx.InvalidURL as e:
        raise ValueError(f"The URL is not valid: {e}") from None
    if not url.host or url.userinfo:
        raise ValueError("The URL must name a host and may not contain a user name or password")
    if url.scheme != "https" and not (url.scheme == "http" and url.host in LOCAL_HOSTS):
        raise ValueError("The URL must use https; http is allowed only for the worker's own machine")
    return url


def _plain(host: str) -> str:
    return host.strip().lower().removeprefix("[").removesuffix("]")
