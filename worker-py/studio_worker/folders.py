"""Folders on this machine that workflows may use, chosen by the worker's owner.

A connection only names a folder. Designing a workflow gives nobody access to other files here.
"""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

MAX_FOLDERS = 50
_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")


@dataclass(frozen=True)
class Folder:
    path: str
    read_only: bool = False


def load(home: Path) -> dict[str, Folder]:
    file = home / "folders.json"
    if not file.is_file():
        return {}
    return {name: Folder(**f) for name, f in json.loads(file.read_text(encoding="utf-8")).items()}


def allow(home: Path, name: str, path: str, read_only: bool = False) -> Folder:
    if not _NAME.fullmatch(name):
        raise ValueError("The name must be 1-31 lowercase letters, digits or '-', starting with a letter.")
    folder = Path(path)
    if not folder.is_absolute() or not folder.is_dir():
        raise ValueError(f"{path} is not the full path of a folder on this machine.")
    if folder.resolve() == Path(folder.resolve().anchor):
        raise ValueError("A whole drive cannot be allowed. Choose a folder.")
    folders = load(home)
    folders[name] = Folder(str(folder.resolve()), read_only)
    if len(folders) > MAX_FOLDERS:
        raise ValueError(f"At most {MAX_FOLDERS} folders can be allowed.")
    _save(home, folders)
    return folders[name]


def disallow(home: Path, name: str) -> bool:
    folders = load(home)
    known = folders.pop(name, None) is not None
    if known:
        _save(home, folders)
    return known


def _save(home: Path, folders: dict[str, Folder]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    temporary = home / "folders.json.tmp"
    temporary.write_text(json.dumps({name: asdict(f) for name, f in folders.items()}, indent=2), encoding="utf-8")
    temporary.replace(home / "folders.json")
