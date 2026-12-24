"""Worker tasks over REST (ADR-0007). ``worker_routes`` is called by the worker program with worker
credentials; ``tenant_routes`` is for members."""

import asyncio
import threading
import time
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from studio.orchestration.internal.worker_tasks import (
    MAX_EVIDENCE_BYTES,
    Assignment,
    EvidenceResponse,
    EvidenceView,
    HeartbeatResponse,
    ResultRequest,
    ResultResponse,
    WorkerTasks,
    WorkerTaskView,
)
from studio.shared.errors import bad_request
from studio.shared.models import ApiModel
from studio.workforce import AgentReport, WorkerRegistry

CLAIM_INTERVAL = 0.5
EVIDENCE_TYPES = ("image/png", "text/plain", "application/octet-stream")


class HeartbeatRequest(ApiModel):
    agent: AgentReport | None = None
    running_task_ids: list[UUID] | None = None
    sessions: list[str] | None = None  # browsers kept open for executions


async def _evidence_body(request: Request) -> bytes:
    """The raw body, refused as soon as it is too large."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_EVIDENCE_BYTES:
            raise bad_request("Evidence must be between 1 byte and 5 MB.")
    return bytes(content)


def worker_routes(router: APIRouter, tasks: WorkerTasks, workers: WorkerRegistry, ending: threading.Event) -> None:
    """``ending``: set when this server is asked to end."""

    @router.post("/heartbeat")
    def worker_heartbeat(request: HeartbeatRequest) -> HeartbeatResponse:
        return tasks.heartbeat(workers.current(), request.agent, request.running_task_ids or [], request.sessions)

    @router.post("/tasks/claim", response_model=Assignment, responses={204: {"description": "No task"}})
    async def claim_task(request: Request, waitSeconds: int = 20) -> Assignment | Response:
        """Waits up to 25 seconds for a task. Waiting does not occupy a thread or a database connection."""
        worker = workers.current()
        deadline = time.monotonic() + min(max(waitSeconds, 0), 25)
        while not (ending.is_set() or await request.is_disconnected()):
            assignment = await run_in_threadpool(tasks.claim, worker)
            if assignment:
                return assignment
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(CLAIM_INTERVAL)
        return Response(status_code=204)

    @router.post("/tasks/{task_id}/start")
    def start_task(task_id: UUID) -> ResultResponse:
        return tasks.start(workers.current(), task_id)

    @router.post("/tasks/{task_id}/evidence")
    def add_evidence(task_id: UUID, kind: str, name: str, content_type: Annotated[str, Header()],
                     content: Annotated[bytes, Depends(_evidence_body)]) -> EvidenceResponse:
        if not content_type.startswith(EVIDENCE_TYPES):
            raise HTTPException(415)
        return tasks.add_evidence(workers.current(), task_id, kind, name, content_type, content)

    @router.post("/tasks/{task_id}/credential")
    def task_credential(task_id: UUID, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return tasks.credential(workers.current(), task_id).for_worker()

    @router.get("/tasks/{task_id}/document")
    def task_document(task_id: UUID) -> Response:
        return Response(tasks.document(workers.current(), task_id), media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store"})

    @router.post("/tasks/{task_id}/result")
    def report_result(task_id: UUID, request: ResultRequest) -> ResultResponse:
        return tasks.result(workers.current(), task_id, request)


def tenant_routes(router: APIRouter, tasks: WorkerTasks) -> None:
    @router.get("/executions/{execution_id}/worker-tasks")
    def execution_worker_tasks(execution_id: UUID) -> list[WorkerTaskView]:
        return tasks.for_execution(execution_id)

    @router.get("/workers/{worker_id}/tasks")
    def worker_tasks(worker_id: UUID, limit: int = 50) -> list[WorkerTaskView]:
        return tasks.for_worker(worker_id, limit)

    @router.get("/executions/{execution_id}/evidence")
    def execution_evidence(execution_id: UUID) -> list[EvidenceView]:
        return tasks.evidence(execution_id)

    @router.get("/executions/{execution_id}/evidence/{evidence_id}/content")
    def evidence_content(execution_id: UUID, evidence_id: UUID) -> Response:
        found = tasks.evidence_content(execution_id, evidence_id)
        suffix = ".png" if found["content_type"] == "image/png" else ".txt"
        return Response(found["content"], media_type=found["content_type"], headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(found['name'] + suffix, safe='')}"})
