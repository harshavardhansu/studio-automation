"""Connectors from others (ADR-0019). The operator of the platform puts their packages into a folder.

The platform only reads the manifest. The code runs on workers, whose owners install the same package there.
"""

import json
import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from studio.connectors import CONNECTORS, MANIFESTS, parse
from studio.shared.packages import Package, PackageError, satisfies, unpack, version_key

log = logging.getLogger(__name__)
TRUSTED = "trusted.json"
_KEY = re.compile(r"[a-z][a-z0-9-]{0,24}")
_NAME = re.compile(r"[a-z][A-Za-z0-9]{0,39}")
_TYPES = {"STRING", "INTEGER", "NUMBER", "BOOLEAN", "LIST", "OBJECT", "ANY"}
_SETTINGS = {"STRING", "INTEGER", "HOST", "DECIMAL"}
_CREDENTIALS = {"BEARER_TOKEN", "API_KEY", "BASIC", "OAUTH2_SECRET", "OAUTH2_CERTIFICATE", "SSH_KEY"}


def accepted_publishers(folder: Path) -> dict[str, str]:
    """The publishers this installation trusts: name by fingerprint."""
    file = folder / TRUSTED
    return dict(json.loads(file.read_text(encoding="utf-8"))) if file.is_file() else {}


def manifest_of(package: Package) -> dict[str, Any]:
    """The connector's manifest, checked. Raises PackageError."""
    if package.kind != "CONNECTOR":
        raise PackageError("The package holds workflows. A member installs it on the page Marketplace.")
    try:
        manifest = json.loads(package.files["connector/manifest.json"])
        problem = _problem(manifest)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        problem = f"it cannot be read ({type(e).__name__}: {e})"
    if problem:
        raise PackageError(f"The connector's manifest is not usable: {problem}.")
    return dict(manifest)


def _problem(m: dict[str, Any]) -> str | None:
    if not _KEY.fullmatch(m["key"]) or not re.fullmatch(r"\d{1,4}\.\d{1,4}", m["version"]):
        return "key or version"
    if not all(isinstance(m[k], str) and m[k].strip() for k in ("name", "description")):
        return "name or description"
    if not set(m["credentialTypes"]) <= _CREDENTIALS or not isinstance(m["localOnly"], dict):
        return "credentialTypes or localOnly"
    if not all(_NAME.fullmatch(p["name"]) and p["label"] and p["type"] in _SETTINGS for p in m["config"]):
        return "config"
    if not m["operations"]:
        return "it has no operations"
    for o in m["operations"]:
        flags = o["repeatable"], o["changes"]
        if not _NAME.fullmatch(o["name"]) or not all(isinstance(f, bool) for f in flags) or not o["label"] \
                or o["name"] == "test" or o.get("internal"):
            return f"operation {o['name']}"
        if not all(_NAME.fullmatch(p["name"]) and p["label"] and p["type"] in _TYPES
                   for p in (*o["inputs"], *o["outputs"])):
            return f"inputs or outputs of {o['name']}"
    if not all(re.fullmatch(r"[A-Z][A-Za-z0-9]{0,63}", code) and text for code, text in m["errors"].items()):
        return "errors"
    parse(m)
    return None


def load(folder: Path, platform_version: str) -> list[str]:
    """Adds the connectors of all packages in the folder. A package that cannot be used is skipped, so that it
    cannot stop the platform; the reason goes to the log. Returns the keys that were added."""
    found = dict[str, tuple[Package, dict[str, Any]]]()
    try:
        publishers, files = accepted_publishers(folder), sorted(folder.glob("*.studiopkg"))
    except (OSError, ValueError) as e:
        log.error("No extensions were loaded, because their folder %s cannot be read: %s", folder, e)
        return []
    for file in files:
        try:
            package = unpack(file.read_bytes())
            if package.fingerprint not in publishers:
                raise PackageError(f"nobody trusts its publisher {package.fingerprint} here")
            if not satisfies(platform_version, str(package.manifest.get("requires", {}).get("platform", ""))):
                raise PackageError(f"it does not fit version {platform_version} of the platform")
            manifest = manifest_of(package)
            known = found.get(manifest["key"])
            if known is None or version_key(package.version) > version_key(known[0].version):
                found[manifest["key"]] = package, manifest
        except (PackageError, OSError) as e:
            log.error("The extension %s was not loaded: %s", file.name, e)
    added = []
    for key, (package, manifest) in found.items():
        if key in CONNECTORS:
            log.error("The extension %s was not loaded: the platform already has a connector '%s'", package.id, key)
            continue
        CONNECTORS[key] = parse(manifest)
        MANIFESTS.append({**manifest, "extension": origin(package, publishers)})
        added.append(key)
        log.info("Connector '%s' comes from the extension %s %s of %s", key, package.id, package.version,
                 publishers[str(package.fingerprint)])
    return added


def origin(package: Package, publishers: Mapping[str, str]) -> dict[str, Any]:
    return {"package": package.id, "version": package.version, "publisher": publishers[str(package.fingerprint)],
            "fingerprint": package.fingerprint}
