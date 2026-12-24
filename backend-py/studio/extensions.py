"""Command line for packages: ``python -m studio.extensions <command>``.

For publishers: create a key, build a signed package from a folder. For the operator of the platform: look at
a package, install a connector, trust a publisher.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)

from studio.connectors.extensions import TRUSTED, accepted_publishers, manifest_of
from studio.shared.packages import Package, PackageError, fingerprint, pack, public_key, unpack


def _password() -> bytes | None:
    return os.environ.get("STUDIO_SIGNING_PASSWORD", "").encode() or None


def keygen(target: Path) -> None:
    if target.exists():
        raise PackageError(f"{target} exists already.")
    key = Ed25519PrivateKey.generate()
    password = _password()
    encryption = BestAvailableEncryption(password) if password else NoEncryption()
    target.touch(mode=0o600)
    target.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, encryption))
    print(f"Key written to {target}. Keep it secret{'' if password else '; it is not encrypted'}.\n"
          f"Fingerprint for those who are to trust you: {fingerprint(public_key(key))}")


def read_key(file: Path) -> Ed25519PrivateKey:
    try:
        key = load_pem_private_key(file.read_bytes(), _password())
    except (ValueError, TypeError) as e:
        raise PackageError(f"{file} is not a usable key: {e}") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise PackageError(f"{file} is not an Ed25519 key.")
    return key


def build(folder: Path, key: Ed25519PrivateKey) -> tuple[str, bytes]:
    manifest = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    files = {f.relative_to(folder).as_posix(): f.read_bytes() for f in sorted(folder.rglob("*"))
             if f.is_file() and f.name != "package.json" and "__pycache__" not in f.parts}
    content = pack(manifest, files, key)
    package = unpack(content)
    if package.kind == "CONNECTOR":
        manifest_of(package)
    return f"{package.id.replace('/', '-')}-{package.version}.studiopkg", content


def describe(package: Package) -> None:
    m = package.manifest
    print(f"{m['name']} ({package.id} {package.version}), {m['kind'].lower()}, licence {m['license']}\n{m['summary']}\n"
          f"Publisher: {m['publisher']}, key {package.fingerprint}\nThe signature and all checksums are right.")
    if package.kind == "CONNECTOR":
        for o in manifest_of(package)["operations"]:
            print(f"  {o['name']}: {o['label']}{' (changes something)' if o['changes'] else ''}")
        print("Its code runs on workers with all rights of the worker's user:")
        for name in sorted(package.files):
            if name.endswith(".py"):
                print(f"  {name}: {len(package.files[name].splitlines())} lines")


def main(arguments: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="studio.extensions", description="Signed packages for STUDIO AUTOMATION")
    commands = parser.add_subparsers(dest="command", required=True)
    making = commands.add_parser("keygen", help="create a key for signing")
    making.add_argument("file", type=Path)
    building = commands.add_parser("build", help="build and sign a package from a folder")
    building.add_argument("folder", type=Path)
    building.add_argument("--key", type=Path, required=True)
    building.add_argument("--out", type=Path, default=Path("."))
    commands.add_parser("inspect", help="check a package and show what it is").add_argument("file", type=Path)
    adding = commands.add_parser("add", help="install a connector on the platform; takes effect after a restart")
    adding.add_argument("file", type=Path)
    adding.add_argument("--folder", type=Path, default=os.environ.get("STUDIO_EXTENSIONS_DIR"))
    adding.add_argument("--trust", metavar="FINGERPRINT", help="trust the publisher with this key from now on")
    options = parser.parse_args(arguments)
    try:
        if options.command == "keygen":
            keygen(options.file)
        elif options.command == "build":
            name, content = build(options.folder, read_key(options.key))
            (options.out / name).write_bytes(content)
            print(f"{options.out / name}: {len(content)} bytes")
        else:
            package = unpack(options.file.read_bytes())
            describe(package)
            if options.command == "add":
                add(package, options.file, options.folder, options.trust)
    except (PackageError, OSError, ValueError) as e:
        sys.exit(f"studio.extensions: {e}")


def add(package: Package, file: Path, folder: Path | None, trust: str | None) -> None:
    if folder is None:
        raise PackageError("Name the folder with --folder or STUDIO_EXTENSIONS_DIR.")
    folder.mkdir(parents=True, exist_ok=True)
    manifest_of(package)
    publishers, mark = accepted_publishers(folder), str(package.fingerprint)
    if mark not in publishers:
        if trust != mark:
            raise PackageError(f"Nobody trusts this publisher here. Compare the key {mark} with the publisher over "
                               f"another way, then add --trust {mark}.")
        publishers[mark] = str(package.manifest["publisher"])
        (folder / TRUSTED).write_text(json.dumps(publishers, indent=2), encoding="utf-8")
    (folder / f"{package.id.replace('/', '-')}-{package.version}.studiopkg").write_bytes(file.read_bytes())
    print("Installed. Restart the platform, and install the package on the workers too.")


if __name__ == "__main__":
    main()
