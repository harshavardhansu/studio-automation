"""What running a task produces."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Evidence:
    """``kind``: SCREENSHOT (PNG) or LOG (text)."""

    kind: str
    name: str
    content: bytes


@dataclass(frozen=True)
class Result:
    """``infrastructure_failure``: the worker could not run the task at all (for example the browser
    would not start), as opposed to the target system behaving unexpectedly. ``unknown``: something
    was sent to the target system, but not whether it took effect."""

    outputs: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    infrastructure_failure: bool = False
    unknown: bool = False
    evidence: list[Evidence] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    usage: list[dict[str, Any]] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.error_code is None

    def body(self) -> dict[str, Any]:
        status = "SUCCEEDED" if self.succeeded else "UNKNOWN" if self.unknown else "FAILED"
        return {"status": status, "outputs": self.outputs,
                "errorCode": self.error_code, "errorMessage": self.error_message,
                "infrastructureFailure": self.infrastructure_failure,
                **({"usage": self.usage} if self.usage else {})}


@dataclass(frozen=True)
class Credential:
    """A credential's value, fetched from the control plane for the running task. Kept in memory only."""

    type: str
    header_name: str | None
    allowed_hosts: list[str]
    values: dict[str, str] = field(repr=False)
    token_url: str | None = None  # OAuth2 only
    scope: str | None = None


class CredentialUnavailable(Exception):
    """The control plane did not hand out the task's credential."""


def _none() -> bytes:
    raise CredentialUnavailable("The task has no document.")


@dataclass(frozen=True)
class Context:
    """What a running task may ask for: whether it was cancelled, its credential and its document."""

    cancelled: Callable[[], bool]
    credential: Callable[[], Credential]
    document: Callable[[], bytes] = _none
    execution_id: str = ""
