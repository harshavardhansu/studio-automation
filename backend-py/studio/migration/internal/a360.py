"""Reads bots exported from Automation Anywhere Automation 360: an export (zip with ``manifest.json``)
or the content of a single bot (JSON).

The format is not documented by the vendor. It was derived from bots the vendor publishes as examples.
What comes in is untrusted: sizes are limited, nothing in it is executed, and secrets that people typed
into a bot are removed before anything is stored.
"""

import hashlib
import io
import json
import re
import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

MAX_UPLOAD = 100 * 1024 * 1024
MAX_FILES = 20_000
MAX_BOTS = 1000
MAX_BOT = 20 * 1024 * 1024
MAX_UNPACKED = 200 * 1024 * 1024
MAX_NODES = 20_000
MAX_DEPTH = 100
TASK_BOT = "application/vnd.aa.taskbot"
REMOVED = "[secret removed]"

_OLD_BOTS = (".atmx", ".mbot", ".aapkg")
_NO_BOT = (".jar", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".pdf", ".docx", ".xlsx", ".dll", ".exe", ".md", ".txt")
_SECRET_NAME = re.compile(r"pass(?:word|wd|phrase)|pwd|secret|token|api_?key|private_?key|credential", re.IGNORECASE)
# Names that contain such a word but hold no secret.
_NO_SECRET = re.compile(r"tokenUrl|tokenEndpoint|authType|passwordtextAction|_Help$|grant|expires|count", re.IGNORECASE)
_SECRET_HEADER = re.compile(r"authorization|cookie|.*(?:api-?key|token|secret).*", re.IGNORECASE)
_SECRET_TEXT = [re.compile(p) for p in (
    r"(?i)(?:password|pwd|passwd|secret|api_?key)\s*[=:]\s*[^\s;,&\"'$]{3,}",
    r"://[^/\s:@$]+:[^/\s@$]+@", r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}=*", r"(?i)\bbasic\s+[A-Za-z0-9+/]{12,}=*",
    r"\bAKIA[0-9A-Z]{16}\b", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*", r"\bsk-[A-Za-z0-9_-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}", r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")]


class UnreadableExport(Exception):
    """The message is meant for the person who uploaded the file."""


@dataclass
class Bot:
    """``content`` is the bot without secrets and pictures. ``secrets`` says where something was removed."""

    path: str
    content: dict[str, Any]
    sha256: str
    declared: list[str] = field(default_factory=list)  # dependencies according to the manifest
    secrets: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


@dataclass
class Export:
    bots: list[Bot]
    packages: list[dict[str, str]]
    other_files: list[dict[str, str]]  # forms, processes, documents ... that no bot contains
    problems: list[str]


def read_export(name: str, content: bytes) -> Export:
    if len(content) > MAX_UPLOAD:
        raise UnreadableExport("The file is larger than 100 MB. Export the bots without their packages, or in parts.")
    if name.lower().endswith(_OLD_BOTS):
        raise UnreadableExport("This is a bot of Automation Anywhere Enterprise 10 or 11. Migrate it to Automation 360 "
                               "there first, then export it.")
    if zipfile.is_zipfile(io.BytesIO(content)):
        return _read_archive(content)
    title = re.sub(r"\.json$", "", name, flags=re.IGNORECASE).strip() or "bot"
    bot = _read_bot(title[:300], content)
    if bot is None:
        raise UnreadableExport("The file is neither an export of Automation 360 (zip) nor the content of a bot (JSON).")
    return Export([bot], [{"name": str(p.get("name")), "version": str(p.get("version"))}
                          for p in _objects(bot.content.get("packages"))], [], [])


def _read_archive(content: bytes) -> Export:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entries = {e.filename.replace("\\", "/"): e for e in archive.infolist() if not e.is_dir()}
        if len(entries) > MAX_FILES:
            raise UnreadableExport(f"The export has more than {MAX_FILES} files. Export the bots in parts.")
        left = MAX_UNPACKED

        def read(path: str) -> bytes:
            nonlocal left
            try:
                with archive.open(entries[path]) as file:
                    data = file.read(MAX_BOT + 1)  # the size in the directory may be wrong
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, zlib.error, EOFError, OSError):
                raise UnreadableExport(f"'{path}' in the export is damaged or encrypted.") from None
            left -= len(data)
            if len(data) > MAX_BOT or left < 0:
                raise UnreadableExport("The export is too large when unpacked. Export the bots in parts.")
            return data

        if any(p.lower().endswith(_OLD_BOTS) for p in entries) and "manifest.json" not in entries:
            raise UnreadableExport("The archive contains bots of Automation Anywhere Enterprise 10 or 11. Migrate them "
                                   "to Automation 360 there first, then export them.")
        manifest = _json(read("manifest.json")) if "manifest.json" in entries else {}
        if manifest is None:
            raise UnreadableExport("The export's manifest.json cannot be read.")
        listed = {str(f.get("path")).replace("\\", "/"): f for f in _objects(manifest.get("files"))}
        bots, others, problems = [], [], []
        for path in sorted(set(entries) | set(listed)):
            entry = listed.get(path, {})
            kind = str(entry.get("contentType") or "")
            if path == "manifest.json" or path.lower().endswith(_NO_BOT) or "Metadata/" in path:
                continue
            if kind and kind != TASK_BOT:
                others.append({"path": path, "type": kind})
                continue
            if path not in entries:
                problems.append(f"'{path}' is listed in the export but missing.")
                continue
            bot = _read_bot(path, read(path))
            if bot is None:
                if kind == TASK_BOT:
                    problems.append(f"'{path}' cannot be read as a bot.")
                continue
            bot.declared = sorted({str(d).replace("\\", "/") for key in ("scannedDependencies", "manualDependencies")
                                   for d in _list(entry.get(key)) if isinstance(d, str)})
            bots.append(bot)
            if len(bots) > MAX_BOTS:
                raise UnreadableExport(f"The export has more than {MAX_BOTS} bots. Export them in parts.")
    if not bots:
        raise UnreadableExport("The archive contains no bots of Automation 360. An export has a manifest.json and the "
                               "bots in the folder 'Automation Anywhere'.")
    packages = [{"name": str(p.get("name")), "version": str(p.get("version"))}
                for p in _objects(manifest.get("packages"))]
    return Export(bots, packages, others, problems)


def _json(data: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _read_bot(path: str, data: bytes) -> Bot | None:
    content = _json(data)
    if content is None or not isinstance(content.get("nodes"), list) or not isinstance(content.get("variables"), list):
        return None
    kept = {k: content.get(k) for k in ("triggers", "nodes", "variables", "packages", "properties")}
    cleaner = _Cleaner()
    return Bot(path, cleaner.clean(kept), hashlib.sha256(data).hexdigest(), secrets=cleaner.found)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _objects(value: Any) -> list[dict[str, Any]]:
    return [v for v in _list(value) if isinstance(v, dict)]


# Actions


@dataclass(frozen=True)
class Action:
    """One line of a bot. ``line`` counts like the vendor's editor: every action and every else, catch or
    finally, from top to bottom."""

    line: int
    depth: int
    package: str
    command: str
    disabled: bool
    node: dict[str, Any]
    children: tuple["Action", ...] = ()
    branches: tuple["Action", ...] = ()

    @property
    def key(self) -> str:
        return f"{self.package}.{self.command}"

    def attribute(self, name: str) -> dict[str, Any]:
        """The attribute with its value, or an empty object."""
        return next((a for a in _objects(self.node.get("attributes")) if a.get("name") == name), {})

    def value(self, name: str) -> dict[str, Any]:
        value = self.attribute(name).get("value")
        return value if isinstance(value, dict) else {}

    def text(self, name: str) -> str:
        """A fixed setting, such as an option of a drop-down list."""
        return literal(self.value(name))

    def flag(self, name: str) -> bool:
        return self.text(name).lower() == "true"

    def every(self) -> Iterator["Action"]:
        yield self
        for part in (*self.children, *self.branches):
            yield from part.every()


def literal(value: dict[str, Any]) -> str:
    """The fixed value of a typed value, as text; empty if there is none or it is computed."""
    for name in ("string", "number", "boolean"):
        if name in value and value[name] is not None:
            found = value[name]
            return str(found).lower() if isinstance(found, bool) else str(found)
    return ""


def actions(bot: dict[str, Any]) -> list[Action]:
    line = 0

    def read(nodes: Any, depth: int) -> tuple[Action, ...]:
        nonlocal line
        found = []
        for node in _objects(nodes):
            line += 1
            if line > MAX_NODES or depth > MAX_DEPTH:
                raise UnreadableExport("The bot has too many or too deeply nested actions.")
            number = line
            children = read(node.get("children"), depth + 1)
            found.append(Action(number, depth, str(node.get("packageName") or "?"), str(node.get("commandName") or "?"),
                                node.get("disabled") is True, node, children, read(node.get("branches"), depth)))
        return tuple(found)

    return list(read(bot.get("nodes"), 0))


# Secrets and pictures


class _Cleaner:
    """Copies a bot without pictures and without secrets that stand in it as plain text."""

    def __init__(self) -> None:
        self.found: list[str] = []
        self._line = 0

    def clean(self, bot: dict[str, Any]) -> dict[str, Any]:
        variables = [self._variable(v) for v in _objects(bot.get("variables"))]
        nodes = self._nodes(bot.get("nodes"), 0)
        rest = {k: self._any(v, f"in the bot's {k}") for k, v in bot.items() if k not in ("nodes", "variables")}
        self.found = list(dict.fromkeys(self.found))
        return {"nodes": nodes, "variables": variables, **rest}

    def _variable(self, variable: dict[str, Any]) -> dict[str, Any]:
        name = str(variable.get("name") or "")
        where = f"default value of variable '{name}'"
        kept = {k: v for k, v in variable.items() if k != "defaultValue"}
        value = variable.get("defaultValue")
        if isinstance(value, dict):
            kept["defaultValue"] = self._typed(value, where, _is_secret(name))
        return kept

    def _nodes(self, nodes: Any, depth: int) -> list[dict[str, Any]]:
        if depth > MAX_DEPTH:
            raise UnreadableExport("The bot has too deeply nested actions.")
        result = []
        for node in _objects(nodes):
            self._line += 1
            where = f"line {self._line} ({node.get('packageName')}: {node.get('commandName')})"
            password_field = '"PASSWORD_TEXT"' in json.dumps(node.get("attributes"))
            result.append({
                k: self._nodes(v, depth + 1) if k in ("children", "branches") else [
                    self._attribute(a, where, password_field) for a in _objects(v)] if k == "attributes"
                else self._any(v, where) for k, v in node.items()})
        return result

    def _attribute(self, attribute: dict[str, Any], where: str, password_field: bool) -> dict[str, Any]:
        name = str(attribute.get("name") or "")
        secret = _is_secret(name) or (password_field and name == "value")
        place = f"{where}, setting '{name}'"
        kept = dict(attribute)
        if isinstance(attribute.get("value"), dict):
            kept["value"] = self._typed(attribute["value"], place, secret)
        if "attributes" in attribute:
            kept["attributes"] = [self._attribute(a, where, password_field) for a in _objects(attribute["attributes"])]
        return kept

    def _typed(self, value: dict[str, Any], where: str, secret: bool) -> dict[str, Any]:
        """A typed value such as ``{type, string}`` or ``{type, expression}``."""
        if secret and value.get("type") != "CREDENTIAL":
            for name in ("string", "expression"):
                text = value.get(name)
                # An expression that only names variables holds nothing secret itself.
                if isinstance(text, str) and re.sub(r"\$[^$]*\$", "", text).strip():
                    self.found.append(where)
                    return {**value, name: REMOVED}
        return {k: self._any(v, where) for k, v in value.items()}

    def _any(self, value: Any, where: str) -> Any:
        match value:
            case str():
                return self._text(value, where)
            case list():
                return [self._entry(v, where) for v in value]
            case dict() if isinstance(value.get("nodes"), list) and isinstance(value.get("variables"), list):
                return self._embedded(value, where)
            case dict():
                return {k: self._any(v, where) for k, v in value.items()
                        if k not in ("blob", "thumbnailMetadataPath", "screenshotMetadataPath", "uid")}
        return value

    def _embedded(self, bot: dict[str, Any], where: str) -> dict[str, Any]:
        """API tasks stand completely inside the bot that calls them, with secrets of their own."""
        inner = _Cleaner()
        cleaned = inner.clean(bot)
        self.found += [f"{where}, embedded task: {f}" for f in inner.found]
        return cleaned

    def _entry(self, value: Any, where: str) -> Any:
        """An item of a list. Headers and form fields are lists of ``{key: name, value}`` pairs."""
        if isinstance(value, dict) and value.get("type") == "DICTIONARY":
            pairs = _objects(value.get("dictionary"))
            named = next((literal(p["value"]) for p in pairs if p.get("key") == "name"
                          and isinstance(p.get("value"), dict)), "")
            if named and (_SECRET_HEADER.fullmatch(named) or _is_secret(named)):
                return {**value, "dictionary": [
                    {**p, "value": self._typed(p["value"], f"{where}, '{named}'", True)}
                    if p.get("key") == "value" and isinstance(p.get("value"), dict)
                    and not _only_scheme(p["value"]) else p for p in pairs]}
        return self._any(value, where)

    def _text(self, text: str, where: str) -> str:
        for pattern in _SECRET_TEXT:
            cleaned = pattern.sub(REMOVED, text)
            if cleaned != text:
                self.found.append(where)
                text = cleaned
        return text if len(text) <= 100_000 else text[:100_000]


def _is_secret(name: str) -> bool:
    return bool(_SECRET_NAME.search(name)) and not _NO_SECRET.search(name)


def _only_scheme(value: dict[str, Any]) -> bool:
    """Such as ``Bearer $token$``: the secret itself comes from a variable."""
    text = str(value.get("expression") or value.get("string") or "")
    return re.fullmatch(r"(?i)\s*(?:bearer|basic|token)?\s*", re.sub(r"\$[^$]*\$", "", text)) is not None


def walk(found: list[Action], visit: Callable[[Action], None]) -> None:
    for action in found:
        for each in action.every():
            visit(each)
