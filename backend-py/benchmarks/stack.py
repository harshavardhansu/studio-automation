"""A platform of its own for measuring: PostgreSQL in a container, an identity provider that only signs tokens,
and one or more real server processes. Nothing here touches the local development stack."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import jwt
import psutil
import psycopg
from testcontainers.community.postgres import PostgresContainer

from tests import conftest

KID = "benchmark"
LOGS = Path(os.environ.get("STUDIO_BENCH_DIR") or tempfile.gettempdir()) / "benchmark-logs"


class _Issuer(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        base = f"http://127.0.0.1:{self.server.server_address[1]}"
        if self.path.endswith("openid-configuration"):
            body = {"issuer": base, "jwks_uri": f"{base}/jwks"}
        else:
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(conftest.SIGNING_KEY.public_key()))
            body = {"keys": [{**key, "kid": KID, "use": "sig"}]}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_: Any) -> None:
        pass


class Server:
    """One process of the platform."""

    def __init__(self, port: int, env: dict[str, str]) -> None:
        self.port, self._env = port, env
        self.url = f"http://127.0.0.1:{port}"
        self.start()

    def start(self) -> None:
        LOGS.mkdir(parents=True, exist_ok=True)
        with (LOGS / f"server-{self.port}.log").open("ab") as log:
            self._popen = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "--factory", "studio.app:create_app", "--host", "127.0.0.1", "--port",
                 str(self.port), "--no-access-log", "--timeout-keep-alive", "75"], env={**os.environ, **self._env},
                stdout=log, stderr=log)
        # A virtual environment on Windows starts a second process that does the work.
        self.process = psutil.Process(self._popen.pid)

    def ready(self, seconds: float = 60) -> float:
        """Waits until it answers; returns how long that took."""
        begin = time.monotonic()
        while time.monotonic() - begin < seconds:
            try:
                if httpx.get(f"{self.url}/actuator/health/readiness", timeout=2).status_code == 200:
                    return time.monotonic() - begin
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        raise TimeoutError(f"The server on port {self.port} did not start; see {LOGS}")

    def family(self) -> list[psutil.Process]:
        try:
            return [self.process, *self.process.children(recursive=True)]
        except psutil.NoSuchProcess:
            return []

    def kill(self) -> None:
        """Without any chance to say goodbye, as when the machine dies."""
        for p in self.family():
            p.kill()
        self._popen.wait()


class Stack:
    def __init__(self, container: PostgresContainer, issuer: str, servers: int, env: dict[str, str]) -> None:
        self.container = container
        self.owner = container.get_connection_url()
        host, port = container.get_container_host_ip(), container.get_exposed_port(5432)
        self._env = {
            "STUDIO_DB_URL": f"postgresql://{host.replace('localhost', '127.0.0.1')}:{port}/studio",
            "STUDIO_DB_APP_USERNAME": conftest.APP_USER, "STUDIO_DB_APP_PASSWORD": conftest.APP_PASSWORD,
            "STUDIO_DB_MIGRATION_USERNAME": "owner", "STUDIO_DB_MIGRATION_PASSWORD": "owner",
            "STUDIO_OIDC_ISSUER_URI": issuer, "STUDIO_BOOTSTRAP_PLATFORM_ADMIN_EMAIL": conftest.PLATFORM_ADMIN,
            "STUDIO_REQUESTS_PER_MINUTE": "0", "STUDIO_PROFILE": "", **env}
        self.servers = [Server(18090, self._env)]
        self.servers[0].ready()
        for n in range(1, servers):
            self.servers.append(Server(18090 + n, self._env))
        for s in self.servers:
            s.ready()

    def sql(self, statement: str, *params: Any) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.owner, autocommit=True) as connection:
            cursor = connection.execute(statement, params)  # type: ignore[arg-type]
            return cursor.fetchall() if cursor.description else []

    def client(self, server: int = 0) -> httpx.Client:
        return httpx.Client(base_url=self.servers[server % len(self.servers)].url, timeout=60)

    def slow_queries(self, most: int = 12) -> list[dict[str, Any]]:
        return [
            {
                "calls": c,
                "meanMs": round(m, 2),
                "maxMs": round(x, 1),
                "totalMs": round(t),
                "query": " ".join(q.split())[:160],
            }
            for q, c, m, x, t in self.sql(
                """
                    select query, calls, mean_exec_time, max_exec_time, total_exec_time from pg_stat_statements
                     where query not like '%%pg_stat%%' order by total_exec_time desc limit %s""",
                most,
            )
        ]


@contextmanager
def stack(servers: int = 1, **env: str) -> Iterator[Stack]:
    issuer = ThreadingHTTPServer(("127.0.0.1", 0), _Issuer)
    threading.Thread(target=issuer.serve_forever, daemon=True).start()
    conftest.ISSUER = f"http://127.0.0.1:{issuer.server_address[1]}"
    conftest.token = _token
    container = PostgresContainer("postgres:18.7", username="owner", password="owner", dbname="studio", driver=None)
    with socket.socket() as s:  # a fixed port: Docker would give the database another one after a restart
        s.bind(("127.0.0.1", 0))
        container.with_bind_ports(5432, s.getsockname()[1])
    container.with_command("postgres -c shared_preload_libraries=pg_stat_statements -c max_connections=200")
    with container:
        with psycopg.connect(container.get_connection_url(), autocommit=True) as connection:
            connection.execute(conftest.ROLES)  # type: ignore[arg-type]
            connection.execute("create extension pg_stat_statements")
        found = Stack(container, conftest.ISSUER, servers, env)
        try:
            yield found
        finally:
            for s in found.servers:
                s.kill()
    issuer.shutdown()


def _token(email: str, **claims: Any) -> str:
    now = int(time.time())
    return jwt.encode({"iss": conftest.ISSUER, "sub": f"sub-{email}", "aud": conftest.AUDIENCE, "iat": now,
                       "exp": now + 8 * 3600, "email": email, "email_verified": True, "sid": f"session-{email}",
                       **claims}, conftest.SIGNING_KEY, algorithm="RS256", headers={"kid": KID})


class Watch:
    """Processor and memory of the servers and the database while something runs."""

    def __init__(self, stack_: Stack) -> None:
        self._stack, self._stop = stack_, threading.Event()
        self.samples = list[tuple[float, float, float, float, float]]()  # the first one is the time
        self._database = stack_.container.get_wrapped_container()

    def __enter__(self) -> "Watch":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._stop.set()
        self._thread.join(10)

    def _run(self) -> None:
        cpu = {p.pid: p for s in self._stack.servers for p in s.family()}
        for p in cpu.values():
            p.cpu_percent()
        for stats in self._database.stats(decode=True, stream=True):
            if self._stop.is_set():
                return
            busy = memory = 0.0
            for p in list(cpu.values()):
                try:
                    busy += p.cpu_percent()
                    memory += p.memory_info().rss
                except psutil.NoSuchProcess:
                    cpu.pop(p.pid)
            now, before = stats["cpu_stats"], stats["precpu_stats"]
            total = now["system_cpu_usage"] - before.get("system_cpu_usage", now["system_cpu_usage"])
            used = now["cpu_usage"]["total_usage"] - before["cpu_usage"]["total_usage"]
            database = used / total * now.get("online_cpus", 1) * 100 if total else 0.0
            self.samples.append(
                (time.time(), busy, memory / 1024**2, database, stats["memory_stats"].get("usage", 0) / 1024**2))

    def summary(self, begin: float = 0, end: float = float("inf")) -> dict[str, float]:
        """``begin`` and ``end``: the time when something really ran; starting the callers takes a moment."""
        rows = [s for s in self.samples[1:] if begin + 1 <= s[0] <= end + 0.5] or [(0.0, 0.0, 0.0, 0.0, 0.0)]
        return {
            "serverCpuPercent": round(sum(r[1] for r in rows) / len(rows)),
            "serverMemoryMb": round(max(r[2] for r in rows)),
            "databaseCpuPercent": round(sum(r[3] for r in rows) / len(rows)),
            "databaseMemoryMb": round(max(r[4] for r in rows)),
        }


def spread(values: list[float], unit: float = 1000) -> dict[str, float]:
    """The usual percentiles, in milliseconds."""
    ordered = sorted(values)
    if not ordered:
        return {"count": 0}

    def at(share: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(share * len(ordered)))] * unit, 1)

    return {"count": len(ordered), "p50": at(0.5), "p95": at(0.95), "p99": at(0.99), "max": at(1)}
