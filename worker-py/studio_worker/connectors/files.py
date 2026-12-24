"""Files, Excel and CSV in a folder of this machine (ADR-0016). The worker's owner decides which
folders workflows may use, and whether they may change anything there."""

import base64
import errno
import fnmatch
import json
import os
import re
import secrets
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

import httpx

from studio_worker.connectors import sheets
from studio_worker.connectors.sdk import Connector, ConnectorError, Session, decode_base64
from studio_worker.folders import Folder
from studio_worker.hosts import checked_url, host_allowed

MAX_CONTENT = 1024 * 1024  # travels through the workflow
MAX_FILE = 20 * 1024 * 1024
MAX_RESULT = 1_900_000
MAX_ITEMS = 1000
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)


class FilesConnector(Connector):
    key, version = "files", 1
    host_settings = ()
    operations = ("listFiles", "fileInfo", "readFile", "writeFile", "moveFile", "copyFile", "deleteFile",
                  "createFolder", "download", "readSheet", "writeSheet", "writeCells")
    repeatable = frozenset(["listFiles", "fileInfo", "readFile", "createFolder", "readSheet"])

    def __init__(self, allowed: Callable[[], dict[str, Folder]] = dict, transport: httpx.BaseTransport | None = None
                 ) -> None:
        self.allowed = allowed
        self._transport = transport

    def test(self, session: Session) -> str:
        base = self._base(session)
        with _file_errors(base.name):
            count = sum(1 for _ in base.root.iterdir())
        return f"The folder is {base.root} and has {count} item(s)." + (" It is read-only." if base.read_only else "")

    # Files

    def listFiles(self, session: Session, folder: str = "", pattern: str = "*") -> dict[str, Any]:
        base = self._base(session)
        place = base.inside(folder)
        with _file_errors(folder):
            if not place.is_dir():
                raise ConnectorError("NotFound", f"There is no folder '{folder}'.")
            wanted = (pattern or "*").casefold()  # the same on every operating system
            found = sorted((p for p in place.iterdir() if fnmatch.fnmatchcase(p.name.casefold(), wanted)),
                           key=lambda p: p.name)
            items = [_describe(p, base) for p in found[:MAX_ITEMS]]
        session.note(f"Folder '{folder}': {len(found)} item(s) match")
        return {"items": items, "more": len(found) > MAX_ITEMS}

    def fileInfo(self, session: Session, path: str) -> dict[str, Any]:
        base = self._base(session)
        place = base.inside(path)
        with _file_errors(path):
            if not place.exists():
                return {"exists": False, "isFolder": False, "sizeBytes": 0, "modified": "",
                        "path": base.relative(place)}
            return {"exists": True, **_describe(place, base)}

    def readFile(self, session: Session, path: str, asText: bool = True) -> dict[str, Any]:
        content = self._read(session, path, MAX_CONTENT)
        if not asText:
            text = base64.b64encode(content).decode()
        else:
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                if b"\x00" in content:
                    raise ConnectorError("InvalidInput", f"'{path}' is not text. Read it as Base64 instead.") from None
                text = content.decode("cp1252", "replace")
        return {"name": PureWindowsPath(path).name, "content": text, "sizeBytes": len(content)}

    def writeFile(self, session: Session, path: str, content: str, isBase64: bool = False, overwrite: bool = False,
                  append: bool = False) -> dict[str, Any]:
        data = decode_base64(content, path) if isBase64 else content.encode()
        base = self._base(session, writing=True)
        place = base.inside(path)
        if append:
            data = (self._read(session, path, MAX_FILE) if place.exists() else b"") + data
        self._write(session, base, place, path, data, overwrite or append)
        return {"path": base.relative(place), "sizeBytes": len(data)}

    def moveFile(self, session: Session, path: str, target: str, overwrite: bool = False) -> dict[str, Any]:
        base, source, place = self._pair(session, path, target, overwrite)
        with _file_errors(path, changing=True):
            place.parent.mkdir(parents=True, exist_ok=True)
            if overwrite:
                source.replace(place)
            else:
                source.rename(place)  # Windows refuses if the target appeared meanwhile
        session.note(f"Moved '{path}' to '{target}'")
        return {"path": base.relative(place)}

    def copyFile(self, session: Session, path: str, target: str, overwrite: bool = False) -> dict[str, Any]:
        base, _, place = self._pair(session, path, target, overwrite)
        self._write(session, base, place, target, self._read(session, path, MAX_FILE), overwrite)
        return {"path": base.relative(place)}

    def deleteFile(self, session: Session, path: str) -> dict[str, Any]:
        place = self._base(session, writing=True).inside(path)
        with _file_errors(path, changing=True):
            if place.is_dir():
                raise ConnectorError("InvalidInput", f"'{path}' is a folder. Only files can be deleted.")
            place.unlink()
        session.note(f"Deleted '{path}'")
        return {"deleted": True}

    def createFolder(self, session: Session, path: str) -> dict[str, Any]:
        base = self._base(session, writing=True)
        place = base.inside(path)
        with _file_errors(path, changing=True):
            created = not place.exists()
            place.mkdir(parents=True, exist_ok=True)
        session.note(f"Folder '{path}' {'created' if created else 'exists already'}")
        return {"path": base.relative(place), "created": created}

    def download(self, session: Session, url: str, path: str, overwrite: bool = False) -> dict[str, Any]:
        """Fetches a file from one of the connection's download servers, without signing in."""
        base = self._base(session, writing=True)
        place, hosts = base.inside(path), str(session.config.get("downloadHosts") or "").split()
        content = b""
        try:
            with httpx.Client(transport=self._transport, verify=ssl.create_default_context(),
                              timeout=min(session.timeout, 60)) as client:
                for _ in range(5):
                    address = checked_url(url)
                    if not host_allowed(hosts, address.host):
                        raise ConnectorError("HostNotAllowed", f"Files may not be downloaded from {address.host}. Add "
                                             "it to the connection's download servers.")
                    with client.stream("GET", address) as response:
                        if response.has_redirect_location:
                            url = str(address.join(response.headers["Location"]))
                            continue
                        if response.status_code != 200:
                            raise ConnectorError("DownloadFailed", f"{address.host} answered {response.status_code}.")
                        for chunk in response.iter_bytes():
                            content += chunk
                            if len(content) > MAX_FILE:
                                raise ConnectorError("DownloadFailed", "The file is larger than 20 MB.")
                        break
                else:
                    raise ConnectorError("DownloadFailed", "The server redirected too often.")
        except ValueError as e:
            raise ConnectorError("InvalidInput", f"{e}.") from None
        except httpx.HTTPError as e:
            raise ConnectorError("DownloadFailed", f"The download failed: {str(e)[:200] or type(e).__name__}") from None
        self._write(session, base, place, path, content, overwrite)
        return {"path": base.relative(place), "sizeBytes": len(content)}

    # Tables

    def readSheet(self, session: Session, path: str = "", content: str = "", sheet: str = "", header: bool = True,
                  cells: bool = False) -> dict[str, Any]:
        if bool(path) == bool(content):
            raise ConnectorError("InvalidInput", "Give either a file or its content.")
        data = self._read(session, path, MAX_FILE) if path else decode_base64(content, "content")
        table = sheets.read_table(data, path or "content.xlsx", sheet, header, cells)
        if len(json.dumps(table, ensure_ascii=False)) > MAX_RESULT:
            raise ConnectorError("InvalidFile", "The sheet is too large to be used in a workflow at once.")
        session.note(f"Read {table['count']} row(s) with {len(table['columns'])} column(s)")
        return table

    def writeSheet(self, session: Session, path: str, rows: list[Any], sheet: str = "", header: bool = True,
                   append: bool = False, startCell: str = "", overwrite: bool = False,
                   columns: list[str] | None = None) -> dict[str, Any]:
        """``append`` adds rows below the existing ones; ``overwrite`` starts a new file in place of the old one."""
        base = self._base(session, writing=True)
        place = base.inside(path)
        exists = place.exists()
        old = self._read(session, path, MAX_FILE) if exists and not (overwrite and not append) else None
        if exists and sheets.is_csv(path) and not (append or overwrite):
            raise ConnectorError("AlreadyExists", f"'{path}' exists already. Append to it or replace it.")
        data, count = sheets.write_table(old, place.name, sheet, rows, header, append, startCell, columns)
        self._write(session, base, place, path, data, True)
        session.note(f"Wrote {count} row(s)")
        return {"path": base.relative(place), "count": count}

    def writeCells(self, session: Session, path: str, cells: dict[str, Any], sheet: str = "") -> dict[str, Any]:
        base = self._base(session, writing=True)
        place = base.inside(path)
        old = self._read(session, path, MAX_FILE) if place.exists() else None
        self._write(session, base, place, path, sheets.write_cells(old, place.name, sheet, cells.items()), True)
        session.note(f"Wrote {len(cells)} cell(s)")
        return {"path": base.relative(place), "count": len(cells)}

    # Helpers

    def _base(self, session: Session, writing: bool = False) -> "_Base":
        name = str(session.config.get("folder") or "")
        folder = self.allowed().get(name)
        if folder is None:
            raise ConnectorError("FolderNotAllowed", f"The owner of this worker has not allowed a folder '{name}'. On "
                                 f"that machine: studio-worker allow-folder {name} <path>")
        if writing and folder.read_only:
            raise ConnectorError("AccessDenied", f"The folder '{name}' may only be read.")
        return _Base(name, Path(folder.path).resolve(), folder.read_only)

    def _pair(self, session: Session, path: str, target: str, overwrite: bool) -> tuple["_Base", Path, Path]:
        base = self._base(session, writing=True)
        source, place = base.inside(path), base.inside(target)
        with _file_errors(path):
            if place.is_dir():
                place = place / source.name
            if not source.is_file():
                raise ConnectorError("NotFound", f"There is no file '{path}'.")
            if place.exists() and not overwrite:
                raise ConnectorError("AlreadyExists", f"'{target}' exists already. Nothing was changed.")
        return base, source, place

    def _read(self, session: Session, path: str, most: int) -> bytes:
        place = self._base(session).inside(path)
        with _file_errors(path):
            if place.is_dir():
                raise ConnectorError("InvalidInput", f"'{path}' is a folder.")
            size = place.stat().st_size
            if size > most:
                raise ConnectorError("InvalidInput", f"'{path}' has {size} bytes; at most {most} can be read.")
            content = place.read_bytes()
        session.note(f"File '{path}': read {len(content)} bytes")
        return content

    @staticmethod
    def _write(session: Session, base: "_Base", place: Path, path: str, content: bytes, overwrite: bool) -> None:
        """Under a temporary name first, so nobody ever sees half a file."""
        if len(content) > MAX_FILE:
            raise ConnectorError("InvalidInput", "The content is larger than 20 MB.")
        temporary = place.with_name(f".{secrets.token_hex(8)}.part")
        with _file_errors(path, changing=True):
            if place.is_dir():
                raise ConnectorError("InvalidInput", f"'{path}' is a folder.")
            if place.exists() and not overwrite:
                raise ConnectorError("AlreadyExists", f"'{path}' exists already. Nothing was changed.")
            place.parent.mkdir(parents=True, exist_ok=True)
            try:
                temporary.write_bytes(content)
                if overwrite:
                    os.replace(temporary, place)
                else:
                    os.rename(temporary, place)
            finally:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
        session.note(f"File '{path}': wrote {len(content)} bytes")


class _Base:
    def __init__(self, name: str, root: Path, read_only: bool) -> None:
        self.name, self.root, self.read_only = name, root, read_only

    def inside(self, path: str) -> Path:
        """The place a path means. Relative to the folder, or a full path that lies in it."""
        text = path.strip().removeprefix("file://").replace("\\", "/")
        if re.match(r"/[A-Za-z]:", text):
            text = text[1:]
        parts = PureWindowsPath(text)
        names = [p for p in parts.parts[1 if parts.anchor else 0:] if p not in (".", "..")]
        if "\x00" in text or any(":" in n or n.rstrip(" .") != n or _DEVICE.fullmatch(n) for n in names):
            raise ConnectorError("InvalidInput", f"'{path[:200]}' is not a usable path.")
        with _file_errors(path):
            place = Path(self.root, *parts.parts) if not parts.anchor else Path(text)
            resolved = place.resolve()  # follows links, so they cannot lead out of the folder
        if resolved != self.root and self.root not in resolved.parents:
            raise ConnectorError("AccessDenied", f"'{path[:200]}' is outside the folder '{self.name}'.")
        return resolved

    def relative(self, place: Path) -> str:
        return place.relative_to(self.root).as_posix() if place != self.root else ""


def _describe(place: Path, base: _Base) -> dict[str, Any]:
    status = place.stat()
    return {"name": place.name, "path": base.relative(place), "isFolder": place.is_dir(), "sizeBytes": status.st_size,
            "modified": datetime.fromtimestamp(status.st_mtime, UTC).isoformat(timespec="seconds")}


@contextmanager
def _file_errors(path: str, changing: bool = False) -> Iterator[None]:
    try:
        yield
    except FileNotFoundError:
        raise ConnectorError("NotFound", f"'{path}' does not exist.") from None
    except FileExistsError:
        raise ConnectorError("AlreadyExists", f"'{path}' exists already. Nothing was changed.") from None
    except PermissionError:
        raise ConnectorError("FileInUse", f"'{path}' cannot be {'changed' if changing else 'read'}. It may be open in "
                             "another program, or this worker's user has no right to it.") from None
    except OSError as e:
        full = e.errno == errno.ENOSPC
        raise ConnectorError("InvalidInput", "The disk is full." if full else f"'{path}' cannot be used: "
                             f"{e.strerror or type(e).__name__}") from None
