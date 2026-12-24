"""Callers of the API, in processes of their own so that measuring does not slow down what is measured."""

import json
import multiprocessing as mp
import random
import threading
import time
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Call:
    """``share``: how often it is chosen, in relation to the others."""

    name: str
    method: str
    path: str
    share: int
    body: str | None = None


@dataclass(frozen=True)
class Job:
    urls: list[str]
    tokens: list[str]
    calls: list[Call]
    seconds: float
    callers: int
    pause: float  # seconds that a caller thinks between two requests
    seed: int


def _caller(job: Job, number: int, found: list[tuple[str, float, int, float]]) -> None:
    draw = random.Random(job.seed * 1000 + number)
    address = urlsplit(job.urls[number % len(job.urls)])
    headers = {"Authorization": f"Bearer {job.tokens[number % len(job.tokens)]}", "Content-Type": "application/json"}
    connection = HTTPConnection(address.hostname or "", address.port, timeout=60)
    weights = [c.share for c in job.calls]
    begin = time.time()
    if job.pause:  # people do not all click in the same moment
        time.sleep(draw.random() * job.pause)
    while (now := time.time()) - begin < job.seconds:
        call = draw.choices(job.calls, weights)[0]
        clock = time.perf_counter()
        try:
            connection.request(call.method, call.path, call.body, headers)
            answer = connection.getresponse()
            answer.read()
            status = answer.status
        except (OSError, HTTPException):
            connection.close()
            status = 0
        found.append((call.name, time.perf_counter() - clock, status, now))
        if status == 0:
            time.sleep(0.2)
        if job.pause:
            time.sleep(draw.uniform(0.5, 1.5) * job.pause)
    connection.close()


def _process(job: Job, first: int, together: Any, results: Any) -> None:
    found: list[tuple[str, float, int, float]] = []
    together.wait(60)  # processes start one after the other; without waiting, fewer callers than stated are at work
    threads = [threading.Thread(target=_caller, args=(job, first + n, found)) for n in range(job.callers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    results.put(found)


def run(urls: list[str], tokens: list[str], calls: list[Call], callers: int, seconds: float, pause: float = 0,
        seed: int = 1) -> list[tuple[str, float, int, float]]:
    """(name, seconds, status or 0, time of day) of every request."""
    processes = min(4, callers)
    context = mp.get_context("spawn")
    results, together = context.Queue(), context.Barrier(processes)
    parts = [callers // processes + (n < callers % processes) for n in range(processes)]
    started = [context.Process(target=_process, args=(
        Job(urls, tokens, calls, seconds, part, pause, seed), sum(parts[:n]), together, results))
        for n, part in enumerate(parts)]
    for p in started:
        p.start()
    found = [row for _ in started for row in results.get()]
    for p in started:
        p.join()
    return found


def span(rows: list[tuple[str, float, int, float]]) -> tuple[float, float]:
    """When the callers were at work."""
    times = [r[3] for r in rows]
    return min(times), max(times)


def json_body(value: Any) -> str:
    return json.dumps(value)
