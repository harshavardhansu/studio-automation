"""Applications this worker may start for desktop tasks, chosen by the worker's owner on this machine.

A workflow only names an application. It can never pass a path or arguments, so designing a workflow
does not give anyone the right to run programs of their choice here.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

MAX_APPLICATIONS = 25
_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")


@dataclass(frozen=True)
class Application:
    name: str
    path: str
    arguments: list[str] = field(default_factory=list)


def load(home: Path) -> dict[str, Application]:
    file = home / "applications.json"
    if not file.is_file():
        return {}
    return {name: Application(name, a["path"], a["arguments"])
            for name, a in json.loads(file.read_text(encoding="utf-8")).items()}


def allow(home: Path, name: str, path: str, arguments: list[str]) -> Application:
    if not _NAME.fullmatch(name):
        raise ValueError("The name must be 1-31 lowercase letters, digits or '-', starting with a letter.")
    program = Path(path)
    if not program.is_absolute() or not program.is_file():
        raise ValueError(f"{path} is not the full path of a program on this machine.")
    applications = load(home)
    applications[name] = Application(name, str(program), arguments)
    if len(applications) > MAX_APPLICATIONS:
        raise ValueError(f"At most {MAX_APPLICATIONS} applications can be allowed.")
    _save(home, applications)
    return applications[name]


def disallow(home: Path, name: str) -> bool:
    applications = load(home)
    known = applications.pop(name, None) is not None
    if known:
        _save(home, applications)
    return known


def _save(home: Path, applications: dict[str, Application]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    temporary = home / "applications.json.tmp"
    temporary.write_text(json.dumps({a.name: {"path": a.path, "arguments": a.arguments}
                                     for a in applications.values()}, indent=2), encoding="utf-8")
    temporary.replace(home / "applications.json")
