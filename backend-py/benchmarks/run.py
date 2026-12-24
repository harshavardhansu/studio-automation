"""``python -m benchmarks [--quick] [--out result.json] [scenario ...]``: measures the platform on this machine.

Scenarios: api, engine, schedule, queue, workers, kill, outage. Each says in ``assumptions`` what it stands for.
"""

import argparse
import json
import platform
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import psycopg

from benchmarks import load
from benchmarks.data import World, build, calculation
from benchmarks.load import Call
from benchmarks.stack import Stack, Watch, spread, stack
from tests import conftest
from tests.conftest import bearer
from tests.test_workforce import agent, register

Result = dict[str, Any]


def member_calls(stack_: Stack, world: World) -> list[Call]:
    """What the pages of a developer ask for while the person looks around."""
    base = f"/api/v1/tenants/{world.tenant.id}"
    execution = stack_.sql("select id::text from execution order by created_at limit 1")[0][0]
    automation = world.automations["Calculation"]
    return [Call("list executions", "GET", f"{base}/executions?size=25", 25),
            Call("one execution", "GET", f"{base}/executions/{execution}", 15),
            Call("steps of an execution", "GET", f"{base}/executions/{execution}/steps", 10),
            Call("list automations", "GET", f"{base}/automations?size=50", 10),
            Call("one automation", "GET", f"{base}/automations/{automation}", 10),
            Call("dashboard", "GET", f"{base}/dashboard", 10),
            Call("unread notifications", "GET", f"{base}/notifications/unread-count", 10),
            Call("open a workflow", "GET", f"{base}/automations/{automation}/workflow", 5),
            Call("check a workflow", "POST", f"{base}/automations/{automation}/workflow/validate", 5,
                 load.json_body({"definition": calculation().as_map()}))]


def tokens(world: World) -> list[str]:
    return [conftest.token(m) for m in world.members]


def summed(rows: list[tuple[str, float, int, float]], seconds: float) -> Result:
    good = [r for r in rows if 200 <= r[2] < 400]
    names = sorted({r[0] for r in rows})
    return {
        "requestsPerSecond": round(len(good) / seconds),
        "failed": len(rows) - len(good),
        **spread([r[1] for r in good]),
        "byRequest": {n: spread([r[1] for r in good if r[0] == n]) for n in names},
    }


def api(s: Stack, world: World, quick: bool) -> Result:
    """Closed loop: every caller sends its next request as soon as it has the answer to the last one."""
    calls, found = member_calls(s, world), {}
    seconds = 8 if quick else 20
    urls = [server.url for server in s.servers]
    load.run(urls, tokens(world), calls, 4, 3)  # warm up
    for callers in (1, 10, 50) if quick else (1, 5, 10, 25, 50, 100, 200):
        with Watch(s) as watch:
            rows = load.run(urls, tokens(world), calls, callers, seconds, seed=callers)
        found[f"{callers} callers"] = summed(rows, seconds) | watch.summary(*load.span(rows))
    after = summed(load.run(urls, tokens(world), calls, 1, 5), 5)
    people = {}
    for count in (25,) if quick else (50, 200):
        with Watch(s) as watch:
            rows = load.run(urls, tokens(world), calls, count, seconds, pause=2)
        people[f"{count} people, a request every 2 s"] = summed(rows, seconds) | watch.summary(*load.span(rows))
    return {"assumptions": "Reading pages, 5 % checking a workflow. No pause between requests", "load": found,
            "oneCallerAfterwards": {k: after[k] for k in ("p50", "p95", "failed")}, "people": people}


def _start_many(s: Stack, world: World, name: str, count: int, threads: int = 8) -> None:
    def part(first: int) -> None:
        with s.client(first) as client:
            for n in range(first, count, threads):
                r = client.post(world.tenant.path("/executions"), headers=bearer(world.tenant.admin),
                                json={"automationId": world.automations[name], "inputs": {"n": n}})
                assert r.status_code == 201, r.text

    started = [threading.Thread(target=part, args=(n,)) for n in range(threads)]
    for t in started:
        t.start()
    for t in started:
        t.join()


def _until(s: Stack, question: str, *params: Any, seconds: float = 300) -> None:
    """Waits until the query counts nothing any more."""
    limit = time.monotonic() + seconds
    while s.sql(question, *params)[0][0]:
        if time.monotonic() > limit:
            raise TimeoutError(question)
        time.sleep(0.1)


OPEN = "select count(*) from execution where automation_id = %s and ended_at is null and created_at >= %s"
TIMES = """select extract(epoch from started_at - created_at)::float, extract(epoch from ended_at - started_at)::float,
                  extract(epoch from ended_at - created_at)::float, status
             from execution where automation_id = %s and created_at >= %s"""


def _outcome(s: Stack, automation: str, since: datetime) -> Result:
    rows = s.sql(TIMES, automation, since)
    begin, end = s.sql(
        "select min(created_at), max(ended_at) from execution where automation_id = %s and created_at >= %s",
        automation,
        since,
    )[0]
    states: dict[str, int] = {}
    for r in rows:
        states[r[3]] = states.get(r[3], 0) + 1
    return {
        "executions": len(rows),
        "outcome": states,
        "perSecond": round(len(rows) / (end - begin).total_seconds(), 1),
        "waitUntilStart": spread([r[0] for r in rows if r[0] is not None]),
        "run": spread([r[1] for r in rows if r[1] is not None]),
        "wholeTime": spread([r[2] for r in rows if r[2] is not None]),
    }


def _now(s: Stack) -> datetime:
    return s.sql("select now()")[0][0]  # type: ignore[no-any-return]


def engine(s: Stack, world: World, quick: bool) -> Result:
    """Eight programs start executions of ten activities as fast as they can."""
    single, since = [], _now(s)
    with s.client() as client:
        for n in range(20):
            clock = time.perf_counter()
            client.post(world.tenant.path("/executions"), headers=bearer(world.tenant.admin),
                        json={"automationId": world.automations["Calculation"], "inputs": {"n": n}})
            single.append(time.perf_counter() - clock)
            _until(s, OPEN, world.automations["Calculation"], since)
    alone = _outcome(s, world.automations["Calculation"], since)
    since = _now(s)
    with Watch(s) as watch:
        _start_many(s, world, "Calculation", 300 if quick else 2000)
        _until(s, OPEN, world.automations["Calculation"], since)
    return {
        "assumptions": "Ten activities with a loop over five items, no worker",
        "startRequest": spread(single),
        "oneAtATime": alone,
        "burst": _outcome(s, world.automations["Calculation"], since) | watch.summary(),
    }


def schedule(s: Stack, world: World, quick: bool) -> Result:
    """Many schedules for the same second, as at a full hour."""
    count = 50 if quick else 500
    at = (_now(s) + timedelta(seconds=30 if quick else 60)).replace(microsecond=0)
    since = _now(s)
    for n in range(count):
        world.tenant.post(
            "/triggers",
            {
                "automationId": world.automations["Calculation"],
                "versionNumber": 1,
                "name": f"T{n} {since}",
                "kind": "SCHEDULE",
                "scheduleType": "ONCE",
                "runAt": at.isoformat(),
                "inputs": {"n": n},
            },
        )
    time.sleep(max(0, (at - _now(s)).total_seconds()))
    limit = time.monotonic() + 120
    while (
        s.sql(
            "select count(*) from execution where trigger_type = 'SCHEDULE' and created_at >= %s "
            "and ended_at is not null",
            since,
        )[0][0]
        < count
    ):
        assert time.monotonic() < limit
        time.sleep(0.2)
    rows = s.sql(
        """select extract(epoch from created_at - %s)::float, extract(epoch from started_at - %s)::float from execution
                     where trigger_type = 'SCHEDULE' and created_at >= %s""",
        at,
        at,
        since,
    )
    return {"assumptions": f"{count} schedules due in the same second", "created": spread([r[0] for r in rows]),
            "started": spread([r[1] for r in rows])}


def queue(s: Stack, world: World, quick: bool) -> Result:
    """A work queue that is filled at once and worked off with 50 items at the same time."""
    t, count = world.tenant, 200 if quick else 2000
    q = t.post(
        "/queues",
        {
            "name": f"Q {_now(s)}",
            "automationId": world.automations["Item"],
            "versionNumber": 1,
            "itemArgument": "item",
            "maxConcurrency": 50,
            "maxAttempts": 1,
            "retryInitialSeconds": 0,
            "retryBackoff": 1,
        },
    )["id"]
    begin = time.monotonic()
    with s.client() as client:
        for n in range(count):
            assert (
                client.post(
                    t.path(f"/queues/{q}/items"), headers=bearer(t.admin), json={"payload": {"n": n}}
                ).status_code
                == 201
            )
    filled = time.monotonic() - begin
    with Watch(s) as watch:
        _until(s, "select count(*) from work_item where queue_id = %s and status in ('NEW', 'IN_PROGRESS')", q)
    rows = s.sql("""select extract(epoch from e.started_at - i.created_at)::float, i.status from work_item i
                     join execution e on e.id = i.execution_id where i.queue_id = %s""", q)
    return {
        "assumptions": f"{count} items, 50 at the same time",
        "itemsPerSecond": round(count / (time.monotonic() - begin), 1),
        "addedPerSecond": round(count / filled, 1),
        "waitUntilStart": spread([r[0] for r in rows]),
        "succeeded": sum(r[1] == "SUCCEEDED" for r in rows),
    } | watch.summary()


class Robots:
    """Programs that speak the workers' language and do every task in no time, so only the platform is measured."""

    def __init__(self, s: Stack, world: World, count: int, slots: int) -> None:
        self._stop, self.errors = threading.Event(), 0
        self.done: list[str] = []
        self._threads = []
        for n in range(count):
            created = world.tenant.post("/workers", {"name": f"Robot {n} {time.time()}", "pool": "default"})
            api_ = conftest.Api(s.client(n))  # type: ignore[arg-type]
            registered = register(api_, created["registrationKey"])
            for slot in range(slots):
                self._threads.append(threading.Thread(target=self._work, args=(
                    s, n, slot, registered["workerId"], registered["secret"], slots), daemon=True))

    def __enter__(self) -> "Robots":
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(40)

    def _work(self, s: Stack, server: int, slot: int, worker_id: str, secret: str, slots: int) -> None:
        w, client = {"Authorization": f"Worker {worker_id}.{secret}"}, s.client(server)
        beat, running = 0.0, ""

        def post(path: str, body: Any = None, wait: str = "") -> Any:
            nonlocal client, server
            while not self._stop.is_set():
                try:
                    r = client.post(f"/api/v1/worker{path}{wait}", headers=w, json=body)
                    if r.status_code < 500:
                        return r.json() if r.status_code == 200 and r.content else None
                except Exception:
                    client.close()
                    server += 1  # as a load balancer would: ask another server
                    client = s.client(server)
                self.errors += 1
                time.sleep(0.5)
            return None

        while not self._stop.is_set():
            if slot == 0 and time.monotonic() - beat > 10:
                post(
                    "/heartbeat",
                    {
                        "agent": agent(capabilities=["http"], slots=slots),
                        "runningTaskIds": [running] if running else [],
                    },
                )
                beat = time.monotonic()
            task = post("/tasks/claim", None, "?waitSeconds=5")
            if task:
                running = task["taskId"]
                if (post(f"/tasks/{running}/start") or {}).get("accepted"):
                    answer = post(
                        f"/tasks/{running}/result", {"status": "SUCCEEDED", "outputs": {"status": 200, "body": {}}}
                    )
                    if (answer or {}).get("accepted"):
                        self.done.append(running)
                running = ""


def workers(s: Stack, world: World, quick: bool) -> Result:
    """Workers that finish a task at once. Real tasks take seconds; this shows what the platform adds."""
    count = 100 if quick else 1000
    with Robots(s, world, 5, 4):
        time.sleep(1)
        since = _now(s)
        with Watch(s) as watch:
            _start_many(s, world, "Request", count)
            _until(s, OPEN, world.automations["Request"], since)
    rows = s.sql(
        """select extract(epoch from assigned_at - created_at)::float,
                  extract(epoch from finished_at - assigned_at)::float
                      from worker_task where created_at >= %s""",
        since,
    )
    return {
        "assumptions": f"{count} executions with one task each, 5 workers with 4 slots",
        **_outcome(s, world.automations["Request"], since),
        "waitForWorker": spread([r[0] for r in rows]),
        "claimStartResult": spread([r[1] for r in rows]),
    } | watch.summary()


def kill(s: Stack, world: World, quick: bool) -> Result:
    """Two servers share the work. One is killed in the middle, without any warning."""
    count = 200 if quick else 1000
    since = _now(s)
    with Robots(s, world, 4, 4) as robots:
        _start_many(s, world, "Request", count)
        ended = "select count(*) from execution where automation_id = %s and created_at >= %s and ended_at is not null"
        while s.sql(ended, world.automations["Request"], since)[0][0] < count // 4:
            time.sleep(0.05)
        done = s.sql(ended, world.automations["Request"], since)[0][0]
        held = s.sql("select count(*) from engine_task where lease_until > now()")[0][0]
        s.servers[1].kill()
        moment = time.monotonic()
        _until(s, OPEN, world.automations["Request"], since)
        took = time.monotonic() - moment
        restart = s.servers[1].start() or s.servers[1].ready()
    doubled = s.sql(
        "select count(*) from (select execution_id from worker_task where created_at >= %s group by 1 "
        "having count(*) > 1) x",
        since,
    )[0][0]
    return {
        "assumptions": f"{count} executions, killed after {done} had ended; it held {held} engine tasks",
        "secondsUntilAllEnded": round(took, 1),
        **_outcome(s, world.automations["Request"], since),
        "tasksDoneTwice": len(robots.done) - len(set(robots.done)),
        "executionsWithTwoTasks": doubled,
        "secondsUntilTheServerIsBack": round(restart, 1),
    }


def outage(s: Stack, world: World, quick: bool) -> Result:
    """The database stops while everything runs, and comes back after ten seconds."""
    count = 200 if quick else 1000
    since, database = _now(s), s.container.get_wrapped_container()
    calls, rows = member_calls(s, world), list[Any]()
    with Robots(s, world, 4, 4) as robots:
        _start_many(s, world, "Request", count)
        reading = threading.Thread(
            target=lambda: rows.extend(load.run([x.url for x in s.servers], tokens(world), calls, 5, 30))
        )
        reading.start()
        time.sleep(5)
        down = time.time()
        database.restart(timeout=2) if quick else (database.stop(timeout=2), time.sleep(10), database.start())
        database.reload()
        s.owner = s.container.get_connection_url()
        limit = time.monotonic() + 60
        while time.monotonic() < limit:
            try:
                s.sql("select 1")
                break
            except Exception:
                time.sleep(0.1)
        up = time.time()
        reading.join()
        _until(s, OPEN, world.automations["Request"], since)
    failed = [r for r in rows if not 200 <= r[2] < 400]
    return {
        "assumptions": f"{count} executions and 5 readers",
        "databaseAwaySeconds": round(up - down, 1),
        "requestsFailed": len(failed),
        "firstGoodAnswerAfterReturn": round(min(r[3] + r[1] for r in rows if r[3] > up and 200 <= r[2] < 400) - up, 2),
        "failedAfterReturn": sum(r[3] > up + 2 for r in failed),
        **_outcome(s, world.automations["Request"], since),
        "tasksDoneTwice": len(robots.done) - len(set(robots.done)),
    }


def round_trip(s: Stack) -> Result:
    """The smallest question to the database. Every request asks several."""
    found = []
    with psycopg.connect(s.owner, autocommit=True) as connection:
        for _ in range(300):
            clock = time.perf_counter()
            connection.execute("select 1").fetchone()
            found.append(time.perf_counter() - clock)
    return spread(found)


SCENARIOS: dict[str, Callable[[Stack, World, bool], Result]] = {
    "api": api,
    "engine": engine,
    "schedule": schedule,
    "queue": queue,
    "workers": workers,
    "kill": kill,
    "outage": outage,
}


def main() -> None:
    from benchmarks.soak import soak  # it builds on this module

    parser = argparse.ArgumentParser(prog="benchmarks")
    parser.add_argument("scenarios", nargs="*", help=", ".join(SCENARIOS))
    parser.add_argument("--quick", action="store_true", help="small amounts, to see that everything works")
    parser.add_argument("--servers", type=int, default=1)
    parser.add_argument("--history", type=int, help="executions of the past (50000, or 2000 with --quick)")
    parser.add_argument("--minutes", type=int, default=30, help="for soak")
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    names = options.scenarios or list(SCENARIOS)
    if unknown := set(names) - set(SCENARIOS) - {"soak"}:
        parser.error(f"unknown: {', '.join(sorted(unknown))}")
    result: dict[str, Any] = {
        "machine": {
            "processor": platform.processor(),
            "cores": psutil.cpu_count(False),
            "threads": psutil.cpu_count(),
            "os": platform.platform(),
            "memoryGb": round(psutil.virtual_memory().total / 1024**3),
            "python": platform.python_version(),
            "onBattery": bool((b := psutil.sensors_battery()) and not b.power_plugged),
        },
        "servers": options.servers,
        "quick": options.quick,
    }
    with stack(max(options.servers, 2 if "kill" in names else 1)) as s:
        begin = time.monotonic()
        world = build(s, history=options.history or (2000 if options.quick else 50_000))
        result["databaseRoundTrip"] = round_trip(s)
        result["data"] = {
            t: s.sql(f"select count(*) from {t}")[0][0]
            for t in ("automation", "execution", "execution_step", "audit_event")
        }
        print(f"data ready after {time.monotonic() - begin:.0f} s: {result['data']}", flush=True)
        for name in names:
            s.sql("select pg_stat_statements_reset()")
            begin = time.monotonic()
            result[name] = soak(s, world, options.minutes) if name == "soak" else SCENARIOS[name](
                s, world, options.quick)
            result[name]["slowestQueries"] = s.slow_queries()
            print(
                f"--- {name} ({time.monotonic() - begin:.0f} s)\n"
                + json.dumps({k: v for k, v in result[name].items() if k != "slowestQueries"}, indent=1),
                flush=True,
            )
            if options.out:
                options.out.write_text(json.dumps(result, indent=1), encoding="utf-8")

