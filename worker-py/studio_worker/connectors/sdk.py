"""The contract for connectors (ADR-0011).

A connector is a class with one method per operation. Method names, and the names of their
parameters after the session, are those of the connector's manifest in the backend; a contract test
compares the two. To add a connector: write the manifest, subclass ``Connector``, add it to
``connectors/__init__.py``, and test it against the real system or an identified test environment.
"""

import base64
import binascii
import ssl
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from studio_worker.hosts import LOCAL_HOSTS
from studio_worker.results import Credential


class ConnectorError(Exception):
    """An operation failed. ``unknown``: a change may have taken effect without confirmation.

    ``code`` is one of the manifest's error codes. The message is shown to people and must not
    contain secrets.
    """

    def __init__(self, code: str, message: str, unknown: bool = False) -> None:
        super().__init__(message)
        self.code, self.unknown = code, unknown


@dataclass
class Session:
    """One use of a connection. ``summary`` becomes the task's evidence: say what was done, but do
    not write values of inputs or results into it. ``usage``: what was billed for, such as the tokens of
    a language model; it is recorded even when the operation fails."""

    config: dict[str, Any]
    credential: Credential | None
    timeout: float
    cancelled: Callable[[], bool] = lambda: False
    summary: list[str] = field(default_factory=list)
    usage: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.deadline = time.monotonic() + self.timeout

    def secret(self, name: str) -> str:
        if self.credential is None or name not in self.credential.values:
            raise ConnectorError("ConnectionFailed", "The connection has no suitable credential.")
        return self.credential.values[name]

    def note(self, text: str) -> None:
        self.summary.append(text)

    def tls(self, setting: str, host_setting: str) -> ssl.SSLContext | None:
        """The TLS settings for a security option: None for ``off``, which only the worker's own
        machine may use. With everything else, the server has to prove who it is."""
        if self.config.get(setting) == "off":
            if self.config[host_setting] not in LOCAL_HOSTS:
                raise ConnectorError("ConnectionFailed", "Unencrypted connections are allowed only to this machine.")
            return None
        return self.checked_tls()

    def checked_tls(self) -> ssl.SSLContext:
        """Trusts the authorities of this machine, and the private one that the connection names."""
        context = ssl.create_default_context()
        if authority := self.config.get("caCertificate"):
            try:
                context.load_verify_locations(cadata=authority)
            except (ssl.SSLError, ValueError):
                raise ConnectorError("ConnectionFailed", "The private certificate authority is not valid PEM text."
                                     ) from None
        return context

    def tls_of_database(self) -> ssl.SSLContext | None:
        """As ``tls``. Only databases also offer ``encrypt``, which does not check who the server is: many of them have
        a certificate that they made themselves."""
        context = self.tls("tls", "host")
        if context and self.config["tls"] == "encrypt":
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        return context


def decode_base64(text: str, name: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ConnectorError("InvalidInput", f"The content of '{name}' is not valid Base64.") from None


class Connector(ABC):
    """``repeatable``: operations that may run twice with the same effect as once."""

    key: ClassVar[str]
    version: ClassVar[int]
    host_settings: ClassVar[tuple[str, ...]]
    operations: ClassVar[tuple[str, ...]]
    repeatable: ClassVar[frozenset[str]]

    @abstractmethod
    def test(self, session: Session) -> str:
        """Signs in and does something harmless. Returns what was found, for example the server's version."""

    @property
    def capability(self) -> str:
        return f"connector:{self.key}:{self.version}"
