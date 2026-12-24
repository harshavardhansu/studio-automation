"""The worker's settings file and the secret in it."""

import json
import os
from pathlib import Path

import pytest

from studio_worker import dpapi
from studio_worker.config import WorkerConfig


def saved(home: Path) -> Path:
    return WorkerConfig("https://studio.test", "w1", "t1", "Robot", "default", dpapi.protect("secret-1")).save(home)


def test_the_settings_come_back(tmp_path: Path) -> None:
    file = saved(tmp_path / "worker")
    config = WorkerConfig.load(tmp_path / "worker")
    assert (config.name, dpapi.unprotect(config.protected_secret)) == ("Robot", "secret-1")
    assert json.loads(file.read_text(encoding="utf-8"))["protection"] == dpapi.PROTECTION
    assert "secret-1" not in repr(config) + file.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "posix", reason="Windows encrypts the secret instead")
def test_only_the_workers_user_may_read_the_file(tmp_path: Path) -> None:
    file = saved(tmp_path)
    assert file.stat().st_mode & 0o777 == 0o600
    file.chmod(0o644)
    with pytest.raises(PermissionError, match="other users can read it"):
        WorkerConfig.load(tmp_path)
