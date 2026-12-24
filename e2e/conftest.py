"""Sets up the production composition (deploy/) on this machine as a customer would, with the scripts of the guide, and
signs people in with a real browser. Run it with the worker's environment; see README.md.

E2E_KEEP=1     leave everything running afterwards
E2E_ATTACH=x   go on with the installation in this folder, which a run with E2E_KEEP left
E2E_VERSION=x  use images that exist instead of building them
"""

import base64
import hashlib
import hmac
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect, sync_playwright


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        found: int = s.getsockname()[1]
        return found


ROOT = Path(__file__).resolve().parents[1]
ATTACH = Path(os.environ["E2E_ATTACH"]) if os.environ.get("E2E_ATTACH") else None
STATE: dict[str, Any] = json.loads((ATTACH / "state.json").read_text()) if ATTACH else {}
# Every run has a name and ports of its own, so it meets nothing that runs already.
PROJECT: str = STATE.get("project") or f"studio-e2e-{os.getpid()}"
PORTS: list[int] = STATE.get("ports") or [free_port(), free_port()]
STUDIO, AUTH = (f"localhost:{port}" for port in PORTS)
ADMIN = "admin@example.test"
FAILED = pytest.StashKey[bool]()
PICTURES = Path(os.environ.get("E2E_PICTURES") or tempfile.gettempdir()) / "studio-e2e-pictures"
BASH = shutil.which("bash", path=r"C:\Program Files\Git\bin") or "bash" if sys.platform == "win32" else "bash"
OVERRIDE = f"""
name: {PROJECT}
services:
  gateway:
    ports: !override ["127.0.0.1:{PORTS[0]}:{PORTS[0]}", "127.0.0.1:{PORTS[1]}:{PORTS[1]}"]
"""


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Any:
    report = yield
    if report.when == "call":
        item.stash[FAILED] = report.failed
    return report


def run(*command: str, folder: Path = ROOT, text: str | None = None, data: bytes | None = None) -> str:
    # Git's shell on Windows would turn paths inside containers into Windows paths.
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    done = subprocess.run(command, cwd=folder, env=env, capture_output=True, check=False, timeout=900,
                          input=text.encode() if text is not None else data)
    out = done.stdout.decode("utf-8", "replace")
    if done.returncode:
        raise AssertionError(
            f"{' '.join(command)[:300]}\n{out[-3000:]}\n{done.stderr.decode('utf-8', 'replace')[-3000:]}"
        )
    return out


class Installation:
    """One installation in a folder of its own."""

    def __init__(self, folder: Path, version: str) -> None:
        self.folder, self.keys = folder, list[str]()
        if not (folder / ".env").exists():
            shutil.copytree(ROOT / "deploy", folder, dirs_exist_ok=True)
            (folder / "compose.override.yaml").write_text(OVERRIDE, encoding="utf-8")
            settings = (folder / ".env.example").read_text(encoding="utf-8")
            for name, value in {"STUDIO_VERSION": version, "STUDIO_HOST": STUDIO, "AUTH_HOST": AUTH,
                                "STUDIO_TLS": "internal", "FIRST_ADMIN_EMAIL": ADMIN,
                                "ADMIN_NETWORK": "0.0.0.0/0"}.items():
                settings = "\n".join(f"{name}={value}" if line.startswith(f"{name}=") else line
                                     for line in settings.splitlines()) + "\n"
            (folder / ".env").write_text(settings, encoding="utf-8", newline="\n")
        self.script("setup.sh")

    def script(self, name: str, *arguments: str, text: str | None = None) -> str:
        # On Linux as the guide says it, which also shows that the script may be executed.
        command = [BASH, name] if sys.platform == "win32" else [f"./{name}"]
        return run(*command, *arguments, folder=self.folder, text=text)

    def compose(self, *arguments: str, data: bytes | None = None) -> str:
        return run("docker", "compose", *arguments, folder=self.folder, data=data)

    def start(self) -> None:
        self.compose("up", "-d", "--no-build", "--quiet-pull")

    def open_vault(self) -> None:
        """What the holders of the keys do."""
        said = self.script("vault-setup.sh")
        self.keys = [line.strip() for line in said.splitlines() if line.startswith("  ")]
        assert len(self.keys) == 5, said

    def ready(self, seconds: float = 180) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if (
                    httpx.get(f"https://{STUDIO}/actuator/health/readiness", verify=False, timeout=5).status_code == 200
                    and httpx.get(f"https://{AUTH}/realms/studio-automation", verify=False, timeout=5).is_success
                ):
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise AssertionError("not ready:\n" + self.compose("ps", "-a") + self.compose("logs", "--tail", "40"))

    def certificate(self) -> Path:
        """The authority that signed the certificates of this test installation. Workers check it."""
        file = self.folder / "authority.crt"
        file.write_text(self.compose("exec", "-T", "gateway", "cat", "/data/caddy/pki/authorities/local/root.crt"))
        return file

    def person(self, email: str, password: str) -> None:
        """Somebody the company knows already, without a second factor, for tests only."""
        admin = (self.folder / "secrets" / "keycloak_admin").read_text()
        self.compose(
            "exec",
            "-T",
            "keycloak",
            "bash",
            "-c",
            f"""
            set -e; k() {{ /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/k; }}
            k config credentials --server http://localhost:8080 --realm master --user admin \\
              --password {admin} 2>/dev/null
            id=$(k create users -r studio-automation -s username={email} -s email={email} -s emailVerified=true \
                 -s enabled=true -s firstName=Test -s lastName=Person -i)
            k set-password -r studio-automation --username {email} --new-password '{password}'
            k update users/$id -r studio-automation -s 'requiredActions=[]'""",
        )

    def sql(self, statement: str) -> list[str]:
        return self.compose("exec", "-T", "postgres", "psql", "-U", "studio", "-d", "studio_automation", "-Atc",
                            statement).split("\n")[:-1]

    def remove(self) -> None:
        self.compose("down", "--volumes", "--timeout", "5")


@pytest.fixture(scope="session")
def version() -> str:
    if given := os.environ.get("E2E_VERSION"):
        return given
    run("docker", "build", "-q", "-t", "studio-automation/backend:e2e", "backend-py")
    run("docker", "build", "-q", "-f", "frontend/Dockerfile", "-t", "studio-automation/gateway:e2e", ".")
    return "e2e"


@pytest.fixture(scope="session")
def installation(version: str) -> Iterator[Installation]:
    if ATTACH:
        found = Installation(ATTACH, version)
        found.keys = STATE["keys"]
        yield found
        return
    folder = Path(tempfile.mkdtemp(prefix="studio-e2e-")) / "deploy"
    made = Installation(folder, version)
    try:
        made.start()
        made.open_vault()
        made.ready()
        STATE.update(project=PROJECT, ports=PORTS, keys=made.keys)
        yield made
    finally:
        if not os.environ.get("E2E_KEEP"):
            made.remove()
            shutil.rmtree(folder.parent, ignore_errors=True)


# People

def one_time_code(secret: str) -> str:
    """The six digits that an app on the phone would show (RFC 6238)."""
    key = base64.b32decode(secret.replace(" ", "").upper() + "=" * (-len(secret.replace(" ", "")) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    start = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[start:start + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


class Person:
    """Somebody with a browser of their own."""

    def __init__(self, browser: Browser, email: str, password: str) -> None:
        self.email, self.password, self.secret = email, password, ""
        self.context: BrowserContext = browser.new_context(ignore_https_errors=True, accept_downloads=True,
                                                           viewport={"width": 1500, "height": 950})
        self.context.set_default_timeout(20_000)
        self.page: Page = self.context.new_page()
        self.problems: list[str] = []
        self.page.on("console", lambda m: self.problems.append(m.text) if m.type == "error" else None)
        self.page.on("pageerror", lambda e: self.problems.append(str(e)))
        # One connection for all questions: on Windows, looking up "localhost" for a new one takes two seconds.
        self.client = httpx.Client(base_url=f"https://{STUDIO}/api/v1", timeout=60,
                                   transport=httpx.HTTPTransport(verify=False, retries=2))

    def sign_in(self) -> "Person":
        self.page.goto(f"https://{STUDIO}/")
        self.page.get_by_label("Username or email").fill(self.email)
        self.page.locator("#password").fill(self.password)
        self.page.get_by_role("button", name="Sign In").click()
        if self.secret:
            self.page.locator("#otp").fill(one_time_code(self.secret))
            self.page.get_by_role("button", name="Sign In").click()
        return self

    def go(self, path: str) -> None:
        self.page.goto(f"https://{STUDIO}{path}")

    def click(self, name: str, role: Any = "button", exact: bool = True) -> None:
        self.page.get_by_role(role, name=name, exact=exact).first.click()

    def choose(self, field: str, option: str) -> None:
        """In the open dialog."""
        self.page.get_by_role("dialog").get_by_role("combobox", name=field).click()
        self.page.get_by_role("option", name=option).first.click()

    def sees(self, text: str, seconds: float = 20) -> None:
        expect(self.page.get_by_text(text).first).to_be_visible(timeout=seconds * 1000)

    @property
    def token(self) -> str:
        """The page's own token, for questions that no page asks."""
        found: str = self.page.evaluate(
            "JSON.parse(sessionStorage.getItem(Object.keys(sessionStorage).find(k => k.startsWith('oidc.user'))))"
            ".access_token"
        )
        return found

    def api(self, method: str, path: str, body: Any = None, expected: int = 200, **headers: str) -> Any:
        r = self.client.request(method, path, headers={"Authorization": f"Bearer {self.token}", **headers},
                                **({} if body is None else {"json": body}))
        assert r.status_code == expected, f"{method} {path}: {r.status_code} {r.text[:600]}"
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else r.content


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as p:
        name = os.environ.get("E2E_BROWSER", "chrome")
        kind, channel = (p.firefox, None) if name == "firefox" else (p.chromium, name)
        found = kind.launch(channel=channel, headless=os.environ.get("E2E_HEADED") is None)
        yield found
        found.close()


# The other systems of the company

@pytest.fixture(scope="session")
def shop() -> Iterator[str]:
    """A small supplier portal, as a website on this machine."""
    handler = partial(SimpleHTTPRequestHandler, directory=str(ROOT / "infra" / "demo-portal"))
    server = ThreadingHTTPServer(("127.0.0.1", STATE.get("shop", 0)), handler)
    STATE["shop"] = server.server_address[1]
    server.RequestHandlerClass.log_message = lambda *_: None  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


class Orders:
    """The company's database for orders."""

    PASSWORD = "orders-test-1"

    def __init__(self) -> None:
        if known := STATE.get("orders"):
            self.port = int(known)
            return
        self.port = STATE["orders"] = free_port()
        run("docker", "run", "-d", "--rm", "--name", f"{PROJECT}-orders", "-p", f"127.0.0.1:{self.port}:5432", "-e",
            f"POSTGRES_PASSWORD={self.PASSWORD}", "postgres:18.7")
        for _ in range(120):
            try:
                self.sql("create table orders (reference text primary key, amount numeric, vendor text)")
                return
            except psycopg.OperationalError:
                time.sleep(0.5)
        raise AssertionError("the database for orders did not start")

    def sql(self, statement: str) -> list[tuple[Any, ...]]:
        with psycopg.connect(host="127.0.0.1", port=self.port, user="postgres", password=self.PASSWORD,
                             dbname="postgres", autocommit=True, connect_timeout=3) as connection:
            cursor = connection.execute(statement)  # type: ignore[arg-type]
            return cursor.fetchall() if cursor.description else []


@pytest.fixture(scope="session")
def orders() -> Iterator[Orders]:
    yield Orders()
    if ATTACH or os.environ.get("E2E_KEEP"):
        return
    subprocess.run(["docker", "stop", f"{PROJECT}-orders"], capture_output=True, check=False)


def write(file: Path, value: Any) -> Path:
    file.write_text(json.dumps(value), encoding="utf-8")
    return file
