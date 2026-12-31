"""The damage test, a plugin for pytest: after real requests of the other tests it sends damaged copies of them.

    python -m pytest -p tests.damage [--damage-seed 7] [-n 3 --dist loadfile] [test files]

The platform may refuse a copy, but it must never fail: every answer of 500 or more, and every error in its own
background work, is listed at the end. The other tests may fail here, because a copy that is accepted changes what
they look at; only the list counts. Tests that switch something off on purpose show up in it with 503."""

import json
import random
import re
import traceback
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ODD: list[Any] = [
    None, "", " ", 0, -1, 2**31, 2**63, -2**63 - 1, 1e308, 1.5, True, [], {}, [None], [[]], {"a": None}, "a" * 5000,
    "\0", "\U0001f600" * 40, "\u202e\u0301x", "'; drop table x; --", "${1}", "{{x}}", "../../etc/passwd", "=cmd()",
    "2026-02-30", "2026-13-01T00:00:00Z", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "2026-01-01T00:00:00",
    "Europe", "* * * * *", "99 99 * * *", "00000000-0000-7000-8000-000000000001", "not-a-uuid", "http://",
    "1" * 400, "NaN", "Infinity", "null", "[", "(" * 200, "x +", "1/0", "a.b.c", "\\", "%s", "\n", "\u00e9" * 300]
ODD_QUERY = ["", "-1", "0", "9" * 20, "Europe", "%00", "x" * 2000, "2026-02-30", "%27", "null", "9999-12-31",
             "0001-01-01", "1e5", "%F0%9F%98%80", "%25", "%5C"]
SHARE, COPIES = 0.25, 12


def places(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    if path:
        yield path
    children = value.items() if isinstance(value, dict) else enumerate(value[:6]) if isinstance(value, list) else ()
    for key, child in children:
        yield from places(child, (*path, key))


class Damage:
    def __init__(self, seed: int) -> None:
        self.chance, self.sent, self.busy = random.Random(seed), 0, False
        self.found: dict[tuple[str, ...], str] = {}

    def body(self, real: Any) -> Any:
        value = deepcopy(real)
        for _ in range(self.chance.choice((1, 1, 1, 2))):
            spots = list(places(value))
            if not spots:
                return self.chance.choice(ODD)
            *way, last = self.chance.choice(spots)
            at = value
            for key in way:
                at = at[key]
            old, how = at[last], self.chance.random()
            if how < 0.12:
                del at[last]
            elif how < 0.22 and isinstance(old, str):
                at[last] = old + self.chance.choice(("\0", " ", "x" * 300, "(", "'", "\n"))
            elif how < 0.3 and isinstance(old, list):
                at[last] = old * 40
            else:
                at[last] = deepcopy(self.chance.choice(ODD))
        return value

    def file(self, real: bytes) -> bytes:
        content = bytearray(real[:200_000])
        if not content or self.chance.random() < 0.3:
            return bytes(content[:self.chance.randrange(len(content) + 1)])
        for _ in range(self.chance.choice((1, 5, 60))):
            content[self.chance.randrange(len(content))] = self.chance.randrange(256)
        return bytes(content)

    def path(self, real: str) -> str:
        base, _, query = real.partition("?")
        pairs = [p.partition("=")[::2] for p in query.split("&")] if query else [
            (self.chance.choice(("page", "size", "from", "to", "status", "q", "search")), "")]
        changed = self.chance.randrange(len(pairs))
        return base + "?" + "&".join(f"{k}={self.chance.choice(ODD_QUERY) if n == changed else v}"
                                     for n, (k, v) in enumerate(pairs))

    def note(self, method: str, path: str, sent: Any, status: int, error: BaseException | None = None) -> None:
        where = re.sub(r"[0-9a-f-]{36}", "*", path.split("?")[0])
        frames = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)
                  if "studio" in Path(f.filename).parts] if error else []
        self.found.setdefault((method, where, str(status), *frames[-1:]),
                              f"{method} {path[:300]} -> {status} {error!r:.200} {' '.join(frames[-2:])}\n"
                              f"      {str(sent)[:600]}")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--damage-seed", type=int, default=1, help="another number sends other copies")


def pytest_configure(config: pytest.Config) -> None:
    damage, real = Damage(config.getoption("--damage-seed")), TestClient.request
    config.stash[KEY] = damage

    def request(client: TestClient, method: str, url: Any, **options: Any) -> Any:
        answer, path = real(client, method, url, **options), str(url)
        # Without its organization and tenant, a test would have nothing left to do.
        if (damage.busy or not path.startswith("/api/") or damage.chance.random() > SHARE
                or re.search(r"/platform/(organizations|tenants)", path)):
            return answer
        damage.busy = True
        try:
            for _ in range(COPIES):
                way, copy = path, dict(options)
                body, content = copy.pop("json", None), copy.get("content")
                if body is not None and damage.chance.random() < 0.85:
                    body = damage.body(body)
                elif isinstance(content, bytes) and damage.chance.random() < 0.8:
                    copy["content"] = damage.file(content)
                elif method == "DELETE":
                    break
                else:
                    way = damage.path(path)
                if body is not None:
                    copy["content"] = json.dumps(body)
                    copy["headers"] = {**dict(copy.get("headers") or {}), "Content-Type": "application/json"}
                damage.sent += 1
                try:
                    status, error = real(client, method, way, **copy).status_code, None
                except Exception as e:
                    status, error = 500, e
                if status >= 500:
                    damage.note(method, way, copy.get("content"), status, error)
        finally:
            damage.busy = False
        return answer

    TestClient.request = request  # type: ignore[method-assign]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
    """An accepted copy can also make the platform's own work fail later on."""
    report = yield
    error = call.excinfo.value if call.excinfo else None
    if error and not isinstance(error, AssertionError) and "studio" in Path(
            traceback.extract_tb(error.__traceback__)[-1].filename).parts:
        item.config.stash[KEY].note("(background)", item.nodeid, "", 500, error)
    return report


def pytest_sessionfinish(session: pytest.Session) -> None:
    """With -n, every process has a list of its own."""
    if hasattr(session.config, "workeroutput"):
        damage = session.config.stash[KEY]
        session.config.workeroutput["damage"] = [damage.sent, list(damage.found.values())]


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any) -> None:
    sent, found = getattr(node, "workeroutput", {}).get("damage", (0, []))
    damage = node.config.stash[KEY]
    damage.sent += sent
    damage.found |= {(line,): line for line in found}


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    damage = config.stash[KEY]
    terminalreporter.section(f"{damage.sent} damaged requests, {len(damage.found)} different failures")
    for line in damage.found.values():
        terminalreporter.write_line(line)


KEY = pytest.StashKey[Damage]()
