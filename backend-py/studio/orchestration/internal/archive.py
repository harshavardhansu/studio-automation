"""Everything recorded about an execution as files, for evidence packages."""

import json
import re
from collections.abc import Iterator
from uuid import UUID

from pydantic import BaseModel

from studio.orchestration.internal.executions import ExecutionService
from studio.orchestration.internal.worker_tasks import WorkerTasks
from studio.shared.models import iso_instant


class ExecutionArchiveService:
    """Implements ``ExecutionArchive``. The services it asks check the member's permissions."""

    def __init__(self, executions: ExecutionService, tasks: WorkerTasks) -> None:
        self._executions = executions
        self._tasks = tasks

    def files(self, execution_id: UUID) -> Iterator[tuple[str, bytes]]:
        yield "execution.json", _json(self._executions.get(execution_id))
        yield "steps.json", _json(*self._executions.steps(execution_id))
        yield "log.txt", "".join(f"{iso_instant(line.logged_at)} {line.level:<5} {line.message}\n"
                                 for line in self._executions.logs(execution_id)).encode()
        yield "worker-tasks.json", _json(*self._tasks.for_execution(execution_id))
        for number, e in enumerate(self._tasks.evidence(execution_id), 1):
            suffix = "png" if e.content_type == "image/png" else "txt"
            name = re.sub(r"[^\w.-]+", "-", e.name)[:80].strip("-.") or "evidence"
            yield f"evidence/{number:03}-{name}.{suffix}", bytes(
                self._tasks.evidence_content(execution_id, e.id)["content"])


def _json(*records: BaseModel) -> bytes:
    plain = [r.model_dump(mode="json", by_alias=True) for r in records]
    return json.dumps(plain[0] if len(plain) == 1 and records[0].__class__.__name__ == "ExecutionDetail" else plain,
                      ensure_ascii=False, indent=2).encode()
