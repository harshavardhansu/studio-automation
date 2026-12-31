"""Command line of the worker program.

    studio-worker register --server http://localhost:8080 --key -     (reads the key from standard input)
    studio-worker run [--slots 1] [--session attended|unattended]
    studio-worker allow-app invoice-client "C:\\Program Files\\Invoices\\client.exe"
    studio-worker allow-folder invoices "D:\\Invoices" [--read-only]
"""

import argparse
import logging
import os
import platform
import re
import signal
import socket
import sys
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import httpx
import psutil

from studio_worker import __version__, applications, documents, dpapi, extensions, folders
from studio_worker.agent import Agent
from studio_worker.api_request import ApiRequestRunner
from studio_worker.browser import BrowserRunner
from studio_worker.config import WorkerConfig
from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.files import FilesConnector
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.connectors.sdk import Connector
from studio_worker.control_plane import ApiError, ControlPlane
from studio_worker.desktop import DesktopRunner, session_ready

if sys.platform == "win32":
    import win32ts

_WINDOWS_BROWSERS = {"chrome": "Google/Chrome/Application/chrome.exe",
                     "msedge": "Microsoft/Edge/Application/msedge.exe"}
_LINUX_BROWSERS = {"chrome": ("/usr/bin/google-chrome", "/opt/google/chrome/chrome"),
                   "msedge": ("/usr/bin/microsoft-edge", "/opt/microsoft/msedge/msedge")}


def installed_browsers() -> list[str]:
    if sys.platform == "win32":
        roots = [os.environ[v] for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(v)]
        return [name for name, path in _WINDOWS_BROWSERS.items() if any(Path(root, path).is_file() for root in roots)]
    return [name for name, paths in _LINUX_BROWSERS.items() if any(Path(p).exists() for p in paths)]


def interactive() -> bool:
    """Whether this process belongs to a user's session. Services do not and have no desktop."""
    if sys.platform == "win32":
        return bool(win32ts.ProcessIdToSessionId(os.getpid()) != 0)
    return False


def describe(home: Path, slots: int, session: str | None, added: Iterable[Connector] = ()) -> dict[str, Any]:
    """What the worker reports about itself. Desktop applications count only while the session is
    attended and unlocked, so their tasks wait instead of failing on a locked screen."""
    browsers = installed_browsers()
    attended = session == "attended" or (session is None and interactive())
    desktop = [f"desktop:{name}" for name in applications.load(home)] if attended and session_ready() else []
    return {
        "capabilities": ["http", "document:1", *(["browser"] if browsers else []), *(f"browser:{b}" for b in browsers),
                         *(c.capability for c in (*CONNECTORS.values(), *added)), *desktop],
        "agentVersion": __version__, "os": f"{platform.system()} {platform.version()} ({platform.machine()})",
        "hostName": socket.gethostname(), "slots": min(max(slots, 1), 16),
        "sessionType": "ATTENDED" if attended else "UNATTENDED", "machine": machine(home)}


def machine(home: Path) -> dict[str, Any]:
    """How the machine is doing: processor since the last report, memory, and space where the worker's files are."""
    place = next(p for p in (home, *home.parents) if p.exists())
    return {"cpuPercent": psutil.cpu_percent(), "memoryPercent": psutil.virtual_memory().percent,
            "diskFreeMb": psutil.disk_usage(str(place)).free // 1024**2}


def register(home: Path, server: str, key: str) -> None:
    server = server.strip().rstrip("/")
    if not re.match(r"https?://[^/\s]", server):
        raise ValueError("The server's address must begin with https:// or http://, for example "
                         "https://studio.example.com.")
    key = sys.stdin.readline() if key == "-" else key
    try:
        r = ControlPlane(server).register(key.strip(), describe(home, 1, None))
    except httpx.TransportError as e:
        raise ConnectionError(f"Cannot reach {server}. Is the address right, and is the platform running? ({e})") from e
    file = WorkerConfig(server, r["workerId"], r["tenantId"], r["name"], r["pool"],
                        dpapi.protect(r["secret"])).save(home)
    kept = "encrypted with Windows DPAPI" if dpapi.PROTECTION.startswith("dpapi") else "readable for this user only"
    print(f"Registered as worker '{r['name']}' (pool {r['pool']}). Settings: {file}; the secret is {kept}.")


def run(home: Path, slots: int, session: str | None) -> None:
    config = WorkerConfig.load(home)
    logging.getLogger("studio-worker").info("studio-worker %s starting as '%s' against %s", __version__, config.name,
                                            config.server)
    added = extensions.load(home, set(CONNECTORS))
    available = CONNECTORS | {"files": FilesConnector(lambda: folders.load(home))} | added
    connectors, browser = ConnectorRunner(available), BrowserRunner()
    agent = Agent(ControlPlane(config.server, config.worker_id, dpapi.unprotect(config.protected_secret)),
                  lambda: describe(home, slots, session, added.values()), {
                      "connector": connectors.run, "document": documents.run,
                      "browser": browser.run, "http": ApiRequestRunner().run,
                      "desktop": DesktopRunner(lambda: applications.load(home)).run},
                  checker=connectors.check, sessions=browser.sessions, end_sessions=browser.end_sessions)
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: agent.stop())
    try:
        agent.run()
    finally:
        browser.end_sessions()


def log_to_file(home: Path) -> None:
    (home / "logs").mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(home / "logs" / "worker.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    logging.getLogger().addHandler(handler)


def main() -> None:
    parser = argparse.ArgumentParser(prog="studio-worker", description="STUDIO AUTOMATION worker")
    parser.add_argument("--version", action="version", version=f"studio-worker {__version__}")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--home", type=Path, default=WorkerConfig.default_home(), help="the worker's folder")
    commands = parser.add_subparsers(dest="command", required=True)
    registering = commands.add_parser("register", parents=[shared], help="connect this machine to the platform")
    registering.add_argument("--server", required=True)
    registering.add_argument("--key", required=True, help="the registration key, or - to read it from standard input")
    running = commands.add_parser("run", parents=[shared], help="run tasks until stopped")
    running.add_argument("--slots", type=int, default=1, help="tasks at the same time (1-16)")
    running.add_argument("--session", choices=["attended", "unattended"])
    allowing = commands.add_parser("allow-app", parents=[shared],
                                   help="let workflows start a desktop application on this machine")
    allowing.add_argument("name", help="the name workflows use, for example invoice-client")
    allowing.add_argument("path", help="the full path of the program")
    allowing.add_argument("arguments", nargs=argparse.REMAINDER, help="fixed arguments for the program")
    removing = commands.add_parser("disallow-app", parents=[shared], help="take the permission back")
    removing.add_argument("name")
    commands.add_parser("apps", parents=[shared], help="list the allowed applications")
    opening = commands.add_parser("allow-folder", parents=[shared], help="let workflows use a folder on this machine")
    opening.add_argument("name", help="the name connections use, for example invoices")
    opening.add_argument("path", help="the full path of the folder")
    opening.add_argument("--read-only", action="store_true", help="workflows may not change anything there")
    closing = commands.add_parser("disallow-folder", parents=[shared], help="take the permission back")
    closing.add_argument("name")
    commands.add_parser("folders", parents=[shared], help="list the allowed folders")
    adding = commands.add_parser("add-extension", parents=[shared], help="install a connector from a signed package")
    adding.add_argument("file", type=Path)
    adding.add_argument("--trust", metavar="FINGERPRINT", help="trust the publisher with this key from now on")
    deleting = commands.add_parser("remove-extension", parents=[shared], help="remove it")
    deleting.add_argument("id", help="for example acme/warehouse")
    commands.add_parser("extensions", parents=[shared], help="list the installed extensions")
    options = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        if options.command == "register":
            register(options.home, options.server, options.key)
        elif options.command == "allow-app":
            allowed = applications.allow(options.home, options.name, options.path, options.arguments)
            print(f"Workflows may now start {allowed.path} on this machine as '{allowed.name}'.")
        elif options.command == "disallow-app":
            print("Removed." if applications.disallow(options.home, options.name) else "It was not allowed.")
        elif options.command == "apps":
            for a in applications.load(options.home).values():
                print(a.name, a.path, *a.arguments)
        elif options.command == "allow-folder":
            folder = folders.allow(options.home, options.name, options.path, options.read_only)
            print(f"Workflows may now {'read' if folder.read_only else 'use'} {folder.path} on this machine as "
                  f"'{options.name}'.")
        elif options.command == "disallow-folder":
            print("Removed." if folders.disallow(options.home, options.name) else "It was not allowed.")
        elif options.command == "folders":
            for name, folder in folders.load(options.home).items():
                print(name, folder.path, "(read-only)" if folder.read_only else "")
        elif options.command == "add-extension":
            print(extensions.add(options.home, options.file, options.trust))
        elif options.command == "remove-extension":
            print("Removed. Restart the worker." if extensions.remove(options.home, options.id) else
                  "It is not installed.")
        elif options.command == "extensions":
            for e in extensions.installed(options.home):
                print(e["id"], e["version"], "by", e["publisher"])
        else:
            log_to_file(options.home)
            run(options.home, options.slots, options.session)
    except (ApiError, httpx.HTTPError, OSError, ValueError) as e:
        sys.exit(f"studio-worker: {e}")


if __name__ == "__main__":
    main()
