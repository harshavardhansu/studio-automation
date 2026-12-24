"""Command line of the worker program.

    studio-worker register --server http://localhost:8080 --key -     (reads the key from standard input)
    studio-worker run [--slots 1] [--session attended|unattended]
    studio-worker allow-app invoice-client "C:\\Program Files\\Invoices\\client.exe"
"""

import argparse
import logging
import os
import platform
import signal
import socket
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import httpx

from studio_worker import __version__, applications, documents, dpapi
from studio_worker.agent import Agent
from studio_worker.api_request import ApiRequestRunner
from studio_worker.browser import BrowserRunner
from studio_worker.config import WorkerConfig
from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.runner import ConnectorRunner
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


def describe(home: Path, slots: int, session: str | None) -> dict[str, Any]:
    """What the worker reports about itself. Desktop applications count only while the session is
    attended and unlocked, so their tasks wait instead of failing on a locked screen."""
    browsers = installed_browsers()
    attended = session == "attended" or (session is None and interactive())
    desktop = [f"desktop:{name}" for name in applications.load(home)] if attended and session_ready() else []
    return {
        "capabilities": ["http", "document:1", *(["browser"] if browsers else []), *(f"browser:{b}" for b in browsers),
                         *(c.capability for c in CONNECTORS.values()), *desktop],
        "agentVersion": __version__, "os": f"{platform.system()} {platform.version()} ({platform.machine()})",
        "hostName": socket.gethostname(), "slots": min(max(slots, 1), 16),
        "sessionType": "ATTENDED" if attended else "UNATTENDED"}


def register(home: Path, server: str, key: str) -> None:
    key = sys.stdin.readline() if key == "-" else key
    r = ControlPlane(server).register(key.strip(), describe(home, 1, None))
    file = WorkerConfig(server, r["workerId"], r["tenantId"], r["name"], r["pool"],
                        dpapi.protect(r["secret"])).save(home)
    print(f"Registered as worker '{r['name']}' (pool {r['pool']}). Settings: {file}; the secret is encrypted with "
          "Windows DPAPI.")


def run(home: Path, slots: int, session: str | None) -> None:
    config = WorkerConfig.load(home)
    logging.getLogger("studio-worker").info("studio-worker %s starting as '%s' against %s", __version__, config.name,
                                            config.server)
    connectors = ConnectorRunner(CONNECTORS)
    agent = Agent(ControlPlane(config.server, config.worker_id, dpapi.unprotect(config.protected_secret)),
                  lambda: describe(home, slots, session), {
                      "connector": connectors.run, "document": documents.run,
                      "browser": BrowserRunner().run, "http": ApiRequestRunner().run,
                      "desktop": DesktopRunner(lambda: applications.load(home)).run},
                  checker=connectors.check)
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: agent.stop())
    agent.run()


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
        else:
            log_to_file(options.home)
            run(options.home, options.slots, options.session)
    except (ApiError, httpx.HTTPError, OSError, ValueError) as e:
        sys.exit(f"studio-worker: {e}")


if __name__ == "__main__":
    main()
