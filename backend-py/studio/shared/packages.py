"""Signed packages (ADR-0019): workflow templates and connectors in one file, ``*.studiopkg``.

A package is a zip file with ``package.json``, ``signature.json`` and the files that ``package.json`` lists
with their SHA-256. The signature (Ed25519) covers ``package.json`` and thereby everything. Reading a
package checks all of this; nothing in it is ever executed here.
"""

import base64
import hashlib
import io
import json
import re
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

FORMAT = 1
KINDS = ("WORKFLOWS", "CONNECTOR")
MAX_PACKAGE, MAX_FILE, MAX_TOTAL, MAX_FILES = 20 * 1024**2, 5 * 1024**2, 50 * 1024**2, 200
_SIGNED = b"studio-package-1\n"  # so that a signature can never be used for anything else
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,59}")
_VERSION = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")
_PATH = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}/){0,4}[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
_BOUND = re.compile(r"(>=|<=|<|>|=)?(\d{1,6}(?:\.\d{1,6}){0,2})")


class PackageError(ValueError):
    """The file is not a usable package. The message can be shown to people."""


@dataclass(frozen=True)
class Package:
    """``public_key``: of the publisher, in Base64; None for templates that are part of the platform."""

    manifest: dict[str, Any]
    files: dict[str, bytes]
    public_key: str | None

    @property
    def id(self) -> str:
        return str(self.manifest["id"])

    @property
    def version(self) -> str:
        return str(self.manifest["version"])

    @property
    def kind(self) -> str:
        return str(self.manifest["kind"])

    @property
    def fingerprint(self) -> str | None:
        return fingerprint(self.public_key) if self.public_key else None


def fingerprint(public_key: str) -> str:
    """Identifies a publisher's key; people compare it, so it is short and in groups."""
    digest = hashlib.sha256(base64.b64decode(public_key, validate=True)).hexdigest()[:32]
    return "-".join(digest[i:i + 4] for i in range(0, 32, 4))


def public_key(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def satisfies(version: str, requirement: str) -> bool:
    """Whether a version meets something like ``>=0.1 <1``."""
    have = (*version_key(version), 0, 0)[:3]
    for part in requirement.split():
        match = _BOUND.fullmatch(part)
        if match is None:
            raise PackageError(f"'{requirement}' is not a version requirement.")
        want = (*version_key(match.group(2)), 0, 0)[:3]
        if not {">=": have >= want, "<=": have <= want, "<": have < want, ">": have > want}.get(
                match.group(1) or "=", have == want):
            return False
    return True


def pack(manifest: Mapping[str, Any], files: Mapping[str, bytes], key: Ed25519PrivateKey) -> bytes:
    complete = {**manifest, "format": FORMAT,
                "files": {name: hashlib.sha256(files[name]).hexdigest() for name in sorted(files)}}
    check_manifest(complete)
    body = json.dumps(complete, ensure_ascii=False, sort_keys=True, indent=1).encode()
    signature = {"algorithm": "Ed25519", "publicKey": public_key(key),
                 "signature": base64.b64encode(key.sign(_SIGNED + body)).decode()}
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in [("package.json", body), ("signature.json", json.dumps(signature).encode()),
                              *sorted(files.items())]:
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content, zipfile.ZIP_DEFLATED)
    content = target.getvalue()
    unpack(content)
    return content


def unpack(content: bytes) -> Package:
    """Reads a package and checks its limits, checksums and signature. Whom to trust is up to the caller."""
    if len(content) > MAX_PACKAGE:
        raise PackageError(f"A package may have at most {MAX_PACKAGE // 1024**2} MB.")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            files = _read(archive)
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError, ValueError) as e:
        raise e if isinstance(e, PackageError) else PackageError(f"This is not a package: {e}") from None
    try:
        body, signature = files.pop("package.json"), json.loads(files.pop("signature.json"))
        manifest, key = json.loads(body), str(signature["publicKey"])
        proof, raw = base64.b64decode(signature["signature"], validate=True), base64.b64decode(key, validate=True)
    except (KeyError, ValueError, TypeError):
        raise PackageError("The package has no readable description or signature.") from None
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(proof, _SIGNED + body)
    except (InvalidSignature, ValueError):
        raise PackageError("The signature does not match. The package was changed or is damaged.") from None
    check_manifest(manifest)
    if {name: hashlib.sha256(data).hexdigest() for name, data in files.items()} != manifest["files"]:
        raise PackageError("The files do not match their checksums.")
    return Package(manifest, files, key)


def _read(archive: zipfile.ZipFile) -> dict[str, bytes]:
    entries = archive.infolist()
    if len(entries) > MAX_FILES:
        raise PackageError(f"A package may have at most {MAX_FILES} files.")
    files: dict[str, bytes] = {}
    total = 0
    for entry in entries:
        if not _PATH.fullmatch(entry.filename) or entry.filename in files:
            raise PackageError(f"The file name '{entry.filename[:100]}' is not allowed.")
        with archive.open(entry) as source:  # the stated size is not trusted
            data = source.read(MAX_FILE + 1)
        total += len(data)
        if len(data) > MAX_FILE or total > MAX_TOTAL:
            raise PackageError("The package has too much data.")
        files[entry.filename] = data
    return files


def check_manifest(m: Any) -> None:
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise PackageError("The package has a format this version does not know.")
    texts = {"id": 100, "version": 20, "kind": 20, "name": 100, "summary": 500, "publisher": 100, "license": 100}
    for name, most in texts.items():
        if not isinstance(m.get(name), str) or not 0 < len(m[name].strip()) <= most:
            raise PackageError(f"'{name}' is missing in the description of the package or too long.")
    if not _ID.fullmatch(m["id"]):
        raise PackageError("The id has to look like 'publisher/name', in lowercase letters, digits and '-'.")
    if not _VERSION.fullmatch(m["version"]):
        raise PackageError("The version has to look like 1.2.3.")
    if m["kind"] not in KINDS:
        raise PackageError(f"The kind '{m['kind']}' is not known.")
    files, requires = m.get("files"), m.get("requires", {})
    if not isinstance(files, dict) or not all(isinstance(v, str) and _PATH.fullmatch(k) for k, v in files.items()):
        raise PackageError("The list of files is not usable.")
    if not isinstance(requires, dict) or not isinstance(requires.get("connectors", {}), dict):
        raise PackageError("'requires' is not usable.")
    satisfies("0.0.0", str(requires.get("platform", "")))
    if m["kind"] == "CONNECTOR":
        if not {"connector/manifest.json", "connector/worker/connector.py"} <= files.keys():
            raise PackageError("A connector needs connector/manifest.json and connector/worker/connector.py.")
        return
    workflows = m.get("workflows")
    if not isinstance(workflows, list) or not workflows:
        raise PackageError("The package has no workflows.")
    keys = [w.get("key") if isinstance(w, dict) else None for w in workflows]
    for w, key in zip(workflows, keys, strict=True):
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", key) or keys.count(key) > 1 \
                or not isinstance(w.get("name"), str) or not w["name"].strip() \
                or f"workflows/{key}.json" not in files \
                or not all(isinstance(c, str) and c in keys for c in w.get("calls", [])):
            raise PackageError("The list of workflows is not usable.")
