"""Connectors from others on a worker (ADR-0019), with a package built by the platform's own code."""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio_worker import extensions
from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.results import Context

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "extensions" / "format-checks"


def platform_format() -> Any:
    """The platform's module for packages. It needs nothing else of the platform."""
    spec = importlib.util.spec_from_file_location("studio_packages", ROOT / "backend-py/studio/shared/packages.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["studio_packages"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    files = {f.relative_to(EXAMPLE).as_posix(): f.read_bytes() for f in EXAMPLE.rglob("*")
             if f.is_file() and "__pycache__" not in f.parts}
    manifest = json.loads(files.pop("package.json"))
    file = tmp_path_factory.mktemp("package") / "format-checks.studiopkg"
    file.write_bytes(platform_format().pack(manifest, files, Ed25519PrivateKey.generate()))
    return file


def call(connector: Any, operation: str, config: dict[str, Any] | None = None, **inputs: Any) -> Any:
    return ConnectorRunner({connector.key: connector}).run({
        "connector": connector.key, "version": 1, "operation": operation, "connection": {"name": "c"},
        "config": config or {}, "credential": None, "inputs": inputs}, Context(lambda: False, lambda: None))  # type: ignore[arg-type,return-value]


def test_an_extension_is_installed_used_and_removed(package: Path, tmp_path: Path) -> None:
    mark = extensions.read(package.read_bytes())[2]
    with pytest.raises(extensions.ExtensionError, match="do not trust the publisher"):
        extensions.add(tmp_path, package, None)
    assert extensions.load(tmp_path, set(CONNECTORS)) == {}
    assert "is installed" in extensions.add(tmp_path, package, mark)
    connector = extensions.load(tmp_path, set(CONNECTORS))["format-checks"]
    assert connector.capability == "connector:format-checks:1"
    good = call(connector, "iban", number="DE89 3704 0044 0532 0130 00")
    assert good.outputs == {"valid": True, "country": "DE", "formatted": "DE89 3704 0044 0532 0130 00"}
    assert call(connector, "iban", number="DE88 3704 0044 0532 0130 00").outputs["valid"] is False
    assert call(connector, "iban", {"countries": "FR"}, number="DE89370400440532013000").outputs["valid"] is False
    assert call(connector, "luhn", number="79927398713").outputs == {"valid": True}
    assert call(connector, "luhn", number="no digits").error_code == "InvalidInput"
    # Files that were changed on the disk are replaced by the signed ones at the next start.
    [code] = (tmp_path / "extensions" / "unpacked").glob("*/connector.py")
    code.write_text("raise SystemExit", encoding="utf-8")
    assert "format-checks" in extensions.load(tmp_path, set(CONNECTORS))
    assert extensions.load(tmp_path, {"format-checks"}) == {}  # never replaces a connector
    # Without trust it is not loaded any more.
    (tmp_path / "extensions" / "trusted.json").write_text("{}", encoding="utf-8")
    assert extensions.load(tmp_path, set(CONNECTORS)) == {}
    assert extensions.remove(tmp_path, "example/format-checks") and extensions.installed(tmp_path) == []


def test_a_damaged_package_is_not_loaded(package: Path, tmp_path: Path) -> None:
    """Wherever the damage is: it is refused, or it changed nothing that matters, such as a date in the archive."""
    good = package.read_bytes()
    description, files, _ = extensions.read(good)
    refused = 0
    for position in range(0, len(good), 23):
        content = bytearray(good)
        content[position] ^= 0x55
        try:
            assert extensions.read(bytes(content))[:2] == (description, files)
        except extensions.ExtensionError:
            refused += 1
    assert refused > len(good) // 23 // 2


def test_code_has_to_fit_the_manifest(package: Path, tmp_path: Path) -> None:
    manifest = json.loads(extensions.read(package.read_bytes())[1]["connector/manifest.json"])
    extensions.add(tmp_path, package, extensions.read(package.read_bytes())[2])
    connector = extensions.load(tmp_path, set())["format-checks"]
    assert extensions.problem(connector, manifest) is None
    assert "inputs of luhn differ" in str(extensions.problem(connector, {**manifest, "operations": [
        o if o["name"] == "iban" else {**o, "inputs": []} for o in manifest["operations"]]}))
    assert extensions.problem(connector, {**manifest, "key": "other"}) == "key or version differ"
    assert extensions.problem(object(), manifest) == "connector.py has no CONNECTOR"
