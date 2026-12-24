"""Runs connector operations and connection tests for the agent."""

import inspect
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from studio_worker.connectors.sdk import Connector, ConnectorError, Session
from studio_worker.hosts import host_allowed
from studio_worker.results import Context, Credential, CredentialUnavailable, Evidence, Result

log = logging.getLogger("studio-worker")


class ConnectorRunner:
    def __init__(self, connectors: Mapping[str, Connector]) -> None:
        self._connectors = connectors

    def run(self, payload: dict[str, Any], context: Context) -> Result:
        connector = self._find(payload)
        name = str(payload.get("operation"))
        if connector is None or name not in connector.operations:
            return Result(error_code="UnsupportedTask", error_message=f"This worker cannot run {name} of "
                          f"{payload.get('connector')} version {payload.get('version')}.")
        operation: Callable[..., dict[str, Any]] = getattr(connector, name)
        inputs = payload.get("inputs") or {}
        try:
            inspect.signature(operation).bind(None, **inputs)
        except TypeError as e:
            return Result(error_code="InvalidTask", error_message=f"The inputs of {name} are not valid: {e}.")
        session = None
        begin = time.monotonic()
        try:
            session = self._session(connector, payload, context.credential, context.cancelled)
            session.note(f"{connector.key}.{name} through connection "
                         f"{(payload.get('connection') or {}).get('name')} to "
                         f"{', '.join(dict.fromkeys(_hosts(connector, session.config)))}")
            if context.cancelled():
                raise ConnectorError("Cancelled", "The task was cancelled.")
            outputs = operation(session, **inputs)
            session.note(f"Succeeded after {time.monotonic() - begin:.2f} s")
            return Result(outputs, evidence=[_evidence(session)], usage=session.usage)
        except CredentialUnavailable as e:
            return Result(error_code="CredentialUnavailable", error_message=str(e))
        except ConnectorError as e:
            return _failed(session, e.code, str(e), e.unknown)
        except Exception as e:
            log.exception("The connector %s ended with an unexpected error", connector.key)
            # Nobody knows how far it got, so a change must not be repeated.
            return _failed(session, "ConnectorFailed", f"Unexpected error: {type(e).__name__}: {e}",
                           name not in connector.repeatable)

    def check(self, payload: dict[str, Any], credential: Callable[[], Credential]) -> tuple[bool, str]:
        """Tests a connection. Returns whether it works and a message for people."""
        connector = self._find(payload)
        if connector is None:
            return False, "This worker does not have the connector."
        session = None
        try:
            session = self._session(connector, payload, credential, lambda: False)
            return True, connector.test(session)
        except (ConnectorError, CredentialUnavailable) as e:
            return False, _clean(session, str(e))
        except Exception as e:
            log.exception("Testing a %s connection ended with an unexpected error", connector.key)
            return False, _clean(session, f"Unexpected error: {type(e).__name__}: {e}")

    def _find(self, payload: dict[str, Any]) -> Connector | None:
        connector = self._connectors.get(str(payload.get("connector")))
        return connector if connector and connector.version == payload.get("version") else None

    @staticmethod
    def _session(connector: Connector, payload: dict[str, Any], fetch: Callable[[], Credential],
                 cancelled: Callable[[], bool]) -> Session:
        config = payload.get("config") or {}
        credential = fetch() if payload.get("credential") is not None else None
        for host in _hosts(connector, config):
            if credential and not host_allowed(credential.allowed_hosts, host):
                raise ConnectorError("HostNotAllowed", f"The credential may not be sent to {host}.")
        return Session(config, credential, float(payload.get("timeoutSeconds") or 20), cancelled)


def _hosts(connector: Connector, config: dict[str, Any]) -> list[str]:
    return [str(config[s]) for s in connector.host_settings if config.get(s)]


def _failed(session: Session | None, code: str, message: str, unknown: bool) -> Result:
    message = _clean(session, message)
    if unknown:
        message += " The change may have taken effect."
    evidence = []
    if session:
        session.note(f"{'Outcome unknown' if unknown else 'Failed'}: {code}: {message}")
        evidence.append(_evidence(session))
    return Result(error_code=code, error_message=message[:2000], unknown=unknown, evidence=evidence,
                  usage=session.usage if session else [])


def _clean(session: Session | None, text: str) -> str:
    """Some drivers and servers repeat the sign-in data in their messages."""
    for secret in session.credential.values.values() if session and session.credential else ():
        if len(secret) >= 6:
            text = text.replace(secret, "[credential]")
    return text


def _evidence(session: Session) -> Evidence:
    return Evidence("LOG", "connector", _clean(session, "\n".join(session.summary)).encode())
