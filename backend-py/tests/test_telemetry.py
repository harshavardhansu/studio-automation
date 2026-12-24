"""Tracing, structured logs and limits for requests (ADR-0018)."""

import json
import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from studio.shared import errors, telemetry
from studio.shared.limits import Buckets, LimitMiddleware
from tests.conftest import PLATFORM_ADMIN, Studio, bearer
from tests.test_workforce import new_worker, register_vendor


@pytest.fixture(scope="module")
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    telemetry.configure("test", SimpleSpanProcessor(exporter))
    yield exporter


def test_one_trace_follows_an_execution_through_engine_and_worker(studio: Studio, spans: InMemorySpanExporter) -> None:
    robot = new_worker(studio)
    a = studio.published("Register vendor", register_vendor())
    spans.clear()
    e = studio.start(a, vendor="Mrs Secret")["id"]
    studio.run()
    task = robot.claim()
    parent = {"traceparent": task["traceParent"]}
    for path, body in (("start", None), ("result", {"status": "SUCCEEDED", "outputs": {
            "extracted": {"reference": "V-1"}}})):
        r = studio.api.client.post(f"/api/v1/worker/tasks/{task['taskId']}/{path}", json=body,
                                   headers={**robot.headers, **parent})
        assert r.status_code == 200
    studio.run()
    trace_id = task["traceParent"].split("-")[1]
    assert studio.execution(e)["traceParent"].split("-")[1] == trace_id
    mine: list[ReadableSpan] = [x for x in spans.get_finished_spans()
                                if x.context and trace.format_trace_id(x.context.trace_id) == trace_id]
    names = [x.name for x in mine]
    assert {"POST /api/v1/tenants/{tenantId}/executions", "engine advance", "worker task", "execution",
            "POST /api/v1/worker/tasks/{task_id}/result"} <= set(names)
    whole = next(x for x in mine if x.name == "execution")
    assert whole.attributes and whole.attributes["studio.status"] == "SUCCEEDED"
    work = next(x for x in mine if x.name == "worker task")
    assert work.attributes and work.attributes["studio.worker"] == "Robot" and work.start_time and work.end_time
    assert whole.start_time and whole.end_time
    assert whole.start_time <= work.start_time <= work.end_time <= whole.end_time
    request = next(x for x in mine if x.name.endswith("/executions"))
    assert request.attributes and request.attributes["studio.tenant.id"] == studio.id
    # No business data anywhere.
    assert "Secret" not in json.dumps([x.to_json() for x in spans.get_finished_spans()])


def test_spans_keep_no_search_texts_and_errors_can_be_found(studio: Studio, spans: InMemorySpanExporter) -> None:
    spans.clear()
    studio.get("/audit-events?q=mrs.secret%40example.com&size=5")
    [span] = [x for x in spans.get_finished_spans() if x.name.endswith("/audit-events")]
    assert span.attributes and span.attributes["url.query"] == "q&size"

    app = FastAPI(telemetry=telemetry.FASTAPI)
    errors.install(app)

    @app.get("/broken")
    def broken() -> None:
        raise RuntimeError("secret detail")

    body = TestClient(app, raise_server_exceptions=False).get("/broken").json()
    assert "secret detail" not in json.dumps(body)
    [span] = [x for x in spans.get_finished_spans() if x.name == "GET /broken"]
    assert span.context and body["errorId"] == trace.format_trace_id(span.context.trace_id)


def test_logs_for_collectors_are_json_with_the_trace(spans: InMemorySpanExporter) -> None:
    record = logging.LogRecord("studio.x", logging.WARNING, __file__, 1, "Hello %s", ("Zoë",), None)
    with telemetry.span("something"):
        line = json.loads(telemetry.JsonLog().format(record))
        assert (line["level"], line["message"], line["traceId"]) == ("WARNING", "Hello Zoë", telemetry.trace_id())
    assert "traceId" not in json.loads(telemetry.JsonLog().format(record))


# Limits


def test_a_caller_gets_a_burst_and_then_a_steady_rate() -> None:
    now = [0.0]
    buckets = Buckets(per_minute=60, burst=3, clock=lambda: now[0])
    assert [buckets.take("a") for _ in range(3)] == [0, 0, 0]
    assert buckets.take("a") == pytest.approx(1)
    assert buckets.take("b") == 0
    now[0] = 1.0
    assert buckets.take("a") == 0 and buckets.take("a") > 0


def test_too_many_and_too_large_requests_are_refused(studio: Studio) -> None:
    app = FastAPI()
    errors.install(app)
    app.add_middleware(LimitMiddleware, per_minute=60, burst=3)

    @app.post("/size")
    async def size(request: Request) -> int:
        return len(await request.body())

    client = TestClient(app)
    assert client.post("/size", content=b"x" * 10).json() == 10
    huge = client.post("/size", content=b"x" * (26 * 1024 * 1024))
    assert huge.status_code == 413 and "25 MB" in huge.json()["detail"]

    def endless() -> Iterator[bytes]:  # without a length in front
        for _ in range(27):
            yield b"x" * 1024 * 1024

    assert client.post("/size", content=endless()).status_code == 413
    refused = client.post("/size", content=b"x")
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) >= 1
    # The real application has the limits too.
    big = studio.api.client.post(studio.path("/executions"), headers=bearer(studio.admin),
                                 content=b"x" * (26 * 1024 * 1024))
    assert big.status_code == 413
    assert studio.api.client.get("/api/v1/me", headers=bearer(PLATFORM_ADMIN)).status_code == 200
