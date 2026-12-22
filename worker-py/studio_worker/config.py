"""The worker's registration, stored in ``worker.json`` in the worker's folder. The secret is stored
only in protected form. The file format is the one of the earlier Java worker."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class WorkerConfig:
    server: str
    worker_id: str
    tenant_id: str
    name: str
    pool: str
    protected_secret: str = field(repr=False)

    @staticmethod
    def default_home() -> Path:
        local = os.environ.get("LOCALAPPDATA")
        return Path(local, "StudioAutomation", "worker") if local else Path.home() / ".studio-worker"

    @staticmethod
    def load(home: Path) -> "WorkerConfig":
        file = home / "worker.json"
        if not file.is_file():
            raise FileNotFoundError(f"This worker is not registered yet ({file} is missing). Run 'register' first.")
        c = json.loads(file.read_text(encoding="utf-8"))
        return WorkerConfig(c["server"], c["workerId"], c["tenantId"], c["name"], c["pool"], c["protectedSecret"])

    def save(self, home: Path) -> Path:
        home.mkdir(parents=True, exist_ok=True)
        file, temporary = home / "worker.json", home / "worker.json.tmp"
        temporary.write_text(json.dumps({
            "server": self.server, "workerId": self.worker_id, "tenantId": self.tenant_id, "name": self.name,
            "pool": self.pool, "protection": "dpapi-current-user", "protectedSecret": self.protected_secret},
            indent=2), encoding="utf-8")
        temporary.replace(file)
        return file
