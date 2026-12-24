"""The worker's registration, stored in ``worker.json`` in the worker's folder. The secret is stored
only in protected form. The file format is the one of the earlier Java worker."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from studio_worker import dpapi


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
        if os.name == "posix" and file.stat().st_mode & 0o077:
            raise PermissionError(f"{file} holds the worker's secret, and other users can read it. Run: "
                                  f"chmod 600 {file}")
        c = json.loads(file.read_text(encoding="utf-8"))
        return WorkerConfig(c["server"], c["workerId"], c["tenantId"], c["name"], c["pool"], c["protectedSecret"])

    def save(self, home: Path) -> Path:
        home.mkdir(parents=True, exist_ok=True)
        file, temporary = home / "worker.json", home / "worker.json.tmp"
        # Readable for this user only from the first moment. Windows ignores the mode; there the secret is encrypted.
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as target:
            json.dump({
                "server": self.server, "workerId": self.worker_id, "tenantId": self.tenant_id, "name": self.name,
                "pool": self.pool, "protection": dpapi.PROTECTION, "protectedSecret": self.protected_secret},
                target, indent=2)
        temporary.replace(file)
        return file
