"""HTTP client for the worker API of the control plane (``/api/v1/worker/**``)."""

import json
from typing import Any

import httpx

from studio_worker import __version__


class ApiError(Exception):
    """The server refused a request. The text is the reason that the server gives."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(_reason(status, body))
        self.status = status


def _reason(status: int, body: str) -> str:
    try:
        return f"{json.loads(body)['detail']} (HTTP {status})"
    except (ValueError, KeyError, TypeError):
        return f"HTTP {status}: {body[:500]}"


class ControlPlane:
    """Safe to use from several threads."""

    def __init__(self, server: str, worker_id: str | None = None, secret: str = "") -> None:
        headers = {"Accept": "application/json", "User-Agent": f"studio-worker/{__version__}"}
        if worker_id:
            headers["Authorization"] = f"Worker {worker_id}.{secret}"
        self._traces: dict[str, str] = {}
        # Gives idle connections up before any server or proxy does. Otherwise a request can meet a connection
        # that is being closed at that moment.
        self._http = httpx.Client(base_url=f"{server.rstrip('/')}/api/v1/worker", headers=headers,
                                  timeout=httpx.Timeout(20, connect=10), limits=httpx.Limits(keepalive_expiry=2))

    def trace(self, task_id: str, trace_parent: str | None) -> None:
        """Requests about this task belong to the trace of its execution. None: the task is over."""
        if trace_parent:
            self._traces[task_id] = trace_parent
        else:
            self._traces.pop(task_id, None)

    def _headers(self, task_id: str) -> dict[str, str]:
        parent = self._traces.get(task_id)
        return {"traceparent": parent} if parent else {}

    def register(self, key: str, agent: dict[str, Any]) -> dict[str, Any]:
        return self._post("/register", {"registrationKey": key, "agent": agent}) or {}

    def heartbeat(self, agent: dict[str, Any], running: list[str], sessions: list[str]) -> dict[str, Any]:
        return self._post("/heartbeat", {"agent": agent, "runningTaskIds": running, "sessions": sessions}) or {}

    def claim(self, wait_seconds: int) -> dict[str, Any] | None:
        return self._post(f"/tasks/claim?waitSeconds={wait_seconds}", timeout=wait_seconds + 15)

    def start(self, task_id: str) -> dict[str, Any]:
        return self._post(f"/tasks/{task_id}/start", headers=self._headers(task_id)) or {}

    def evidence(self, task_id: str, kind: str, name: str, content: bytes) -> None:
        content_type = "image/png" if kind == "SCREENSHOT" else "text/plain; charset=utf-8"
        _checked(self._http.post(f"/tasks/{task_id}/evidence", params={"kind": kind, "name": name}, content=content,
                                 headers={"Content-Type": content_type, **self._headers(task_id)}, timeout=60))

    def credential(self, task_id: str) -> dict[str, Any]:
        return self._post(f"/tasks/{task_id}/credential", headers=self._headers(task_id)) or {}

    def document(self, task_id: str) -> bytes:
        return _checked(self._http.get(f"/tasks/{task_id}/document", headers=self._headers(task_id),
                                       timeout=60)).content

    def check_credential(self, check_id: str) -> dict[str, Any]:
        return self._post(f"/connection-checks/{check_id}/credential") or {}

    def check_result(self, check_id: str, works: bool, message: str, millis: int) -> None:
        self._post(f"/connection-checks/{check_id}/result", {
            "status": "OK" if works else "FAILED", "message": message[:1000], "durationMs": millis})

    def question_credential(self, question_id: str) -> dict[str, Any]:
        return self._post(f"/questions/{question_id}/credential") or {}

    def question_result(self, question_id: str, result: dict[str, Any]) -> None:
        self._post(f"/questions/{question_id}/result", result)

    def result(self, task_id: str, result: dict[str, Any]) -> dict[str, Any]:
        return self._post(f"/tasks/{task_id}/result", result, headers=self._headers(task_id)) or {}

    def _post(self, path: str, body: Any = None, timeout: float = 20,
              headers: dict[str, str] | None = None) -> dict[str, Any] | None:
        response = _checked(self._http.post(path, json=body, timeout=timeout, headers=headers) if body is not None
                            else self._http.post(path, timeout=timeout, headers=headers))
        if response.status_code == 204:
            return None
        try:
            parsed: dict[str, Any] = response.json()
        except ValueError:
            raise ApiError(response.status_code, f"This server is not the platform. It says: {response.text[:200]}") \
                from None
        return parsed


def _checked(response: httpx.Response) -> httpx.Response:
    if response.status_code >= 300:
        raise ApiError(response.status_code, response.text)
    return response
