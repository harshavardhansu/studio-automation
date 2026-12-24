"""Evidence packages: everything recorded about an execution in one file, with a checksum for each part."""

import hashlib
import json
import tempfile
import zipfile
from collections.abc import Callable
from datetime import datetime
from typing import IO, Any
from uuid import UUID

from studio import __version__
from studio.identity import CurrentUserProvider
from studio.orchestration import ExecutionArchive
from studio.shared.audit import AuditPublisher
from studio.shared.db import Database
from studio.shared.models import iso_instant

IN_MEMORY = 20 * 1024 * 1024


class EvidencePackages:
    """``history``: the audit entries about an execution, for members who may read them."""

    def __init__(self, db: Database, clock: Callable[[], datetime], current_user: CurrentUserProvider,
                 archive: ExecutionArchive, history: Callable[[UUID], list[dict[str, Any]] | None],
                 audit: AuditPublisher) -> None:
        self._db = db
        self._now = clock
        self._current_user = current_user
        self._archive = archive
        self._history = history
        self._audit = audit

    def create(self, execution_id: UUID) -> IO[bytes]:
        user, now = self._current_user.get(), self._now()
        sums: dict[str, str] = {}
        target: IO[bytes] = tempfile.SpooledTemporaryFile(max_size=IN_MEMORY)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:

            def add(name: str, content: bytes) -> None:
                sums[name] = hashlib.sha256(content).hexdigest()
                package.writestr(zipfile.ZipInfo(name, now.timetuple()[:6]), content, zipfile.ZIP_DEFLATED)

            for name, content in self._archive.files(execution_id):
                add(name, content)
            history = self._history(execution_id)
            if history is not None:
                add("audit.json", json.dumps(history, ensure_ascii=False, indent=2, default=str).encode())
            manifest = {"executionId": str(execution_id), "createdAt": iso_instant(now), "createdBy": user.email,
                        "platformVersion": __version__, "auditIncluded": history is not None, "sha256": sums}
            package.writestr(zipfile.ZipInfo("manifest.json", now.timetuple()[:6]),
                             json.dumps(manifest, ensure_ascii=False, indent=2))
        with self._db.tx():
            self._audit.record(user.actor, "EVIDENCE_EXPORTED", "execution", execution_id, {"files": len(sums)})
        target.seek(0)
        return target
