"""HTTP client for the worker API of the control plane (``/api/v1/worker/**``)."""

from typing import Any

import httpx

from studio_worker import __version__


class ApiError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status = status


class ControlPlane:
    """Safe to use from several threads."""

    def __init__(self, server: str, worker_id: str | None = None, secret: str = "") -> None:
        headers = {"Accept": "application/json", "User-Agent": f"studio-worker/{__version__}"}
        if worker_id:
            headers["Authorization"] = f"Worker {worker_id}.{secret}"
        self._http = httpx.Client(base_url=f"{server.rstrip('/')}/api/v1/worker", headers=headers,
                                  timeout=httpx.Timeout(20, connect=10))

    def register(self, key: str, agent: dict[str, Any]) -> dict[str, Any]:
        return self._post("/register", {"registrationKey": key, "agent": agent}) or {}

    def heartbeat(self, agent: dict[str, Any], running: list[str], sessions: list[str]) -> dict[str, Any]:
        return self._post("/heartbeat", {"agent": agent, "runningTaskIds": running, "sessions": sessions}) or {}

    def claim(self, wait_seconds: int) -> dict[str, Any] | None:
        return self._post(f"/tasks/claim?waitSeconds={wait_seconds}", timeout=wait_seconds + 15)

    def start(self, task_id: str) -> dict[str, Any]:
        return self._post(f"/tasks/{task_id}/start") or {}

    def evidence(self, task_id: str, kind: str, name: str, content: bytes) -> None:
        content_type = "image/png" if kind == "SCREENSHOT" else "text/plain; charset=utf-8"
        _checked(self._http.post(f"/tasks/{task_id}/evidence", params={"kind": kind, "name": name}, content=content,
                                 headers={"Content-Type": content_type}, timeout=60))

    def credential(self, task_id: str) -> dict[str, Any]:
        return self._post(f"/tasks/{task_id}/credential") or {}

    def document(self, task_id: str) -> bytes:
        return _checked(self._http.get(f"/tasks/{task_id}/document", timeout=60)).content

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
        return self._post(f"/tasks/{task_id}/result", result) or {}

    def _post(self, path: str, body: Any = None, timeout: float = 20) -> dict[str, Any] | None:
        response = _checked(self._http.post(path, json=body, timeout=timeout) if body is not None
                            else self._http.post(path, timeout=timeout))
        if response.status_code == 204:
            return None
        parsed: dict[str, Any] = response.json()
        return parsed


def _checked(response: httpx.Response) -> httpx.Response:
    if response.status_code >= 300:
        raise ApiError(response.status_code, response.text)
    return response
