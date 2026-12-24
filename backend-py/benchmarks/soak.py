"""Endurance: ordinary work without a pause, watched every few minutes for anything that grows or slows down."""

import threading
import time
from typing import Any

import httpx

from benchmarks import load
from benchmarks.data import World
from benchmarks.run import Robots, member_calls, tokens
from benchmarks.stack import Stack, Watch, spread
from tests.conftest import bearer

DELAY = """select coalesce(extract(epoch from max(now() - due_at)), 0)::float from engine_task
            where due_at <= now() and lease_until is null and kind in ('ADVANCE', 'FIRE_TRIGGER', 'DISPATCH_QUEUE')"""


def soak(s: Stack, world: World, minutes: int, window: int = 300, per_second: float = 2) -> dict[str, Any]:
    stop, failed = threading.Event(), [0]
    started = s.sql("select now()")[0][0]

    def begin_executions() -> None:
        names = ("Calculation", "Request")
        with httpx.Client(base_url=s.servers[0].url, timeout=60) as client:
            n = 0
            while not stop.is_set():
                clock = time.monotonic()
                try:
                    r = client.post(world.tenant.path("/executions"), headers=bearer(world.tenant.admin), json={
                        "automationId": world.automations[names[n % 2]], "inputs": {"n": n}})
                    failed[0] += r.status_code != 201
                except httpx.HTTPError:
                    failed[0] += 1
                n += 1
                stop.wait(max(0, 1 / per_second - (time.monotonic() - clock)))

    starter = threading.Thread(target=begin_executions, daemon=True)
    windows, end = [], time.monotonic() + minutes * 60
    with Robots(s, world, 3, 4) as robots:
        starter.start()
        while time.monotonic() < end:
            length = min(window, max(20, end - time.monotonic()))
            with Watch(s) as watch:
                rows = load.run([x.url for x in s.servers], tokens(world), member_calls(s, world), 25, length, pause=2)
            good = [r[1] for r in rows if 200 <= r[2] < 400]
            connections = s.sql("select count(*) from pg_stat_activity where usename = 'studio_app_user'")[0][0]
            windows.append({"requests": len(rows), "failed": len(rows) - len(good), **spread(good),
                            **watch.summary(*load.span(rows)),
                            "databaseConnections": connections, "oldestDueWorkSeconds": round(s.sql(DELAY)[0][0], 2)})
            print(windows[-1], flush=True)
        stop.set()
        starter.join()
        time.sleep(5)
    outcome = dict(s.sql("select status, count(*) from execution where created_at >= %s group by 1", started))
    return {"assumptions": f"{minutes} minutes: 25 people, a request every 2 s each; {per_second:g} executions per "
                           "second, half of them with a task for a worker", "windows": windows, "outcome": outcome,
            "startsThatFailed": failed[0], "tasksDoneTwice": len(robots.done) - len(set(robots.done)),
            "requestsOfWorkersRepeated": robots.errors}
