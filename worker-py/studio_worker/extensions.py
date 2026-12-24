"""Connectors from others, installed by the owner of this machine (ADR-0019).

An extension's code runs with all rights of the worker's user. So it is only installed when the owner trusts the
key of its publisher, and its signature is checked again at every start. The format of packages is described in
the platform's ``studio/shared/packages.py``.
"""

import base64
import hashlib
import importlib.util
import inspect
import io
import json
import logging
import re
import shutil
import sys
import zipfile
import zlib
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from studio_worker.connectors.sdk import Connector

log = logging.getLogger("studio-worker")
MAX_PACKAGE, MAX_FILE, MAX_FILES = 20 * 1024**2, 5 * 1024**2, 200
_PATH = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}/){0,4}[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
_SIGNED = b"studio-package-1\n"


class ExtensionError(ValueError):
    pass


def read(content: bytes) -> tuple[dict[str, Any], dict[str, bytes], str]:
    """Description, files and fingerprint of a package, after checking checksums and signature."""
    if len(content) > MAX_PACKAGE:
        raise ExtensionError("The package is too large.")
    files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for entry in archive.infolist():
                if len(files) >= MAX_FILES or entry.filename in files or not _PATH.fullmatch(entry.filename):
                    raise ExtensionError(f"The file name '{entry.filename[:100]}' is not allowed.")
                with archive.open(entry) as source:
                    files[entry.filename] = source.read(MAX_FILE + 1)
                if len(files[entry.filename]) > MAX_FILE:
                    raise ExtensionError(f"'{entry.filename}' is too large.")
        body, signature = files.pop("package.json"), json.loads(files.pop("signature.json"))
        key = base64.b64decode(signature["publicKey"], validate=True)
        Ed25519PublicKey.from_public_bytes(key).verify(base64.b64decode(signature["signature"], validate=True),
                                                       _SIGNED + body)
        description: dict[str, Any] = json.loads(body)
        listed = description["files"]
    except InvalidSignature:
        raise ExtensionError("The signature does not match. The package was changed or is damaged.") from None
    except (zipfile.BadZipFile, zlib.error, KeyError, TypeError, RuntimeError, EOFError, OSError,
            NotImplementedError) as e:
        raise ExtensionError(f"This is not a package: {type(e).__name__}") from None
    except ValueError as e:
        raise e if isinstance(e, ExtensionError) else ExtensionError("This is not a package.") from None
    if {name: hashlib.sha256(data).hexdigest() for name, data in files.items()} != listed:
        raise ExtensionError("The files do not match their checksums.")
    if description.get("format") != 1 or description.get("kind") != "CONNECTOR":
        raise ExtensionError("The package does not hold a connector.")
    digest = hashlib.sha256(key).hexdigest()[:32]
    return description, files, "-".join(digest[i:i + 4] for i in range(0, 32, 4))


def problem(connector: Any, manifest: dict[str, Any]) -> str | None:
    """Why the code does not do what the manifest promises, or None."""
    if not isinstance(connector, Connector):
        return "connector.py has no CONNECTOR"
    operations = {o["name"]: o for o in manifest["operations"]}
    if (connector.key, connector.version) != (manifest["key"], int(manifest["version"].split(".")[0])):
        return "key or version differ"
    if set(connector.operations) != set(operations):
        return "the operations differ"
    if connector.repeatable != {n for n, o in operations.items() if o["repeatable"]}:
        return "the repeatable operations differ"
    if list(connector.host_settings) != [c["name"] for c in manifest["config"] if c["type"] == "HOST"]:
        return "the settings for servers differ"
    for name, o in operations.items():
        found = list(inspect.signature(getattr(connector, name)).parameters.values())[1:]
        if {p.name: p.default is p.empty for p in found} != {i["name"]: i["required"] for i in o["inputs"]}:
            return f"the inputs of {name} differ"
    return None


def _trusted(home: Path) -> dict[str, str]:
    file = home / "extensions" / "trusted.json"
    return dict(json.loads(file.read_text(encoding="utf-8"))) if file.is_file() else {}


def add(home: Path, file: Path, trust: str | None) -> str:
    """Installs a package. Returns what to tell the owner."""
    content = file.read_bytes()
    description, files, mark = read(content)
    publishers = _trusted(home)
    if mark not in publishers and trust != mark:
        raise ExtensionError(
            f"You do not trust the publisher '{description['publisher']}' yet. The code of an extension can do "
            f"everything you can do on this machine. Compare the key {mark} with the publisher over another way, "
            f"then add --trust {mark}.")
    connector = _import(home, description, files)
    folder = home / "extensions"
    publishers[mark] = str(description["publisher"])
    (folder / "trusted.json").write_text(json.dumps(publishers, indent=2), encoding="utf-8")
    for old in folder.glob("*.studiopkg"):
        if read(old.read_bytes())[0]["id"] == description["id"]:
            old.unlink()
    (folder / f"{description['id'].replace('/', '-')}.studiopkg").write_bytes(content)
    return f"{description['name']} {description['version']} is installed as connector '{connector.key}'. Restart the " \
           "worker."


def remove(home: Path, package_id: str) -> bool:
    for file in (home / "extensions").glob("*.studiopkg"):
        if read(file.read_bytes())[0]["id"] == package_id:
            file.unlink()
            return True
    return False


def installed(home: Path) -> list[dict[str, Any]]:
    return [read(f.read_bytes())[0] for f in sorted((home / "extensions").glob("*.studiopkg"))]


def load(home: Path, taken: set[str]) -> dict[str, Connector]:
    """The connectors of all installed extensions. One that cannot be used is left out."""
    found: dict[str, Connector] = {}
    publishers = _trusted(home)
    for file in sorted((home / "extensions").glob("*.studiopkg")):
        try:
            description, files, mark = read(file.read_bytes())
            if mark not in publishers:
                raise ExtensionError("its publisher is not trusted")
            connector = _import(home, description, files)
            if connector.key in taken or connector.key in found:
                raise ExtensionError(f"there is already a connector '{connector.key}'")
            found[connector.key] = connector
            log.info("Connector '%s' comes from the extension %s %s", connector.key, description["id"],
                     description["version"])
        except Exception as e:
            log.error("The extension %s was not loaded: %s", file.name, e)
    return found


def _import(home: Path, description: dict[str, Any], files: dict[str, bytes]) -> Connector:
    """Unpacks the signed files anew, so that nothing else can be in the folder, and imports them."""
    name = "studio_extension_" + re.sub(r"[^a-z0-9]", "_", str(description["id"]))
    folder = home / "extensions" / "unpacked" / name
    shutil.rmtree(folder, ignore_errors=True)
    for path, data in files.items():
        if path.startswith("connector/worker/"):
            target = folder / path.removeprefix("connector/worker/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    spec = importlib.util.spec_from_file_location(name, folder / "connector.py",
                                                  submodule_search_locations=[str(folder)])
    if spec is None or spec.loader is None:
        raise ExtensionError("The package has no connector.py.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as e:
        raise ExtensionError(f"Its code cannot be loaded: {type(e).__name__}: {e}") from None
    connector = getattr(module, "CONNECTOR", None)
    if reason := problem(connector, json.loads(files["connector/manifest.json"])):
        raise ExtensionError(f"Its code does not fit its manifest: {reason}")
    assert isinstance(connector, Connector)
    return connector
