"""Tracing, metrics and logs for operators (ADR-0018), in the formats of OpenTelemetry.

Nothing leaves the process until ``OTEL_EXPORTER_OTLP_ENDPOINT`` names a collector, or the variables for traces
and metrics name one each. FastAPI records the requests. This module adds what it cannot know: the engine,
executions and the work of workers. All spans of an execution belong to one trace, from the request that
started it to the last task of a worker.

Spans and metrics hold ids, kinds, times and outcomes, never inputs, results or messages.
"""

import json
import logging
import os
import traceback
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi.telemetry import TelemetryConfig
from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Span as RecordedSpan
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.trace import StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from studio.shared.context import TenantContext

_tracer = trace.get_tracer("studio")
_meter = metrics.get_meter("studio")
_propagator = TraceContextTextMapPropagator()

ENGINE_TASK = _meter.create_histogram("studio.engine.task.duration", "s", "Time to process a task of the engine")
ENGINE_DELAY = _meter.create_histogram("studio.engine.task.delay", "s", "Time a due task waited for the engine")
EXECUTIONS = _meter.create_counter("studio.executions", "{execution}", "Executions that ended")
EXECUTION_TIME = _meter.create_histogram("studio.execution.duration", "s", "Time from creation to end")
WORKER_TASK = _meter.create_histogram("studio.worker.task.duration", "s", "Time a worker needed for a task")
WORKER_WAIT = _meter.create_histogram("studio.worker.task.wait", "s", "Time a task waited for a worker")
REFUSED = _meter.create_counter("studio.requests.refused", "{request}", "Requests refused before they were handled")

FASTAPI: TelemetryConfig = {"logs": False, "operation_spans": False, "auto_configure": False,
                            "exclude": lambda scope: scope.get("path", "").startswith("/actuator/")}


class _Discreet(SpanProcessor):
    """Queries can contain names of people, so a span keeps only the names of the parameters."""

    def on_start(self, span: RecordedSpan, parent_context: Context | None = None) -> None:
        if query := (span.attributes or {}).get("url.query"):
            span.set_attribute("url.query", "&".join(p.partition("=")[0] for p in str(query).split("&")))


def configure(version: str, *processors: SpanProcessor) -> Callable[[], None]:
    """Sends traces and metrics to the collector from the environment, if one is named. Returns what to call
    at the end. ``processors``: where spans go as well, for tests."""
    traces, measures = _collector("TRACES"), _collector("METRICS")
    if not (traces or measures or processors):
        return lambda: None
    resource = Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "studio-platform"),
                                "service.version": version, "service.instance.id": str(uuid.uuid4())})
    tracing = TracerProvider(resource=resource, shutdown_on_exit=False)
    tracing.add_span_processor(_Discreet())
    for processor in processors:
        tracing.add_span_processor(processor)
    closing: list[Callable[[], Any]] = [tracing.shutdown]
    if traces:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        tracing.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    if measures:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

        reader = PeriodicExportingMetricReader(OTLPMetricExporter())
        measuring = MeterProvider(resource=resource, metric_readers=[reader], shutdown_on_exit=False)
        metrics.set_meter_provider(measuring)
        closing.append(measuring.shutdown)
    if traces or processors:
        trace.set_tracer_provider(tracing)

    def close() -> None:
        for shutdown in closing:
            shutdown()

    return close


def _collector(signal: str) -> bool:
    env = os.environ
    return env.get(f"OTEL_{signal}_EXPORTER") != "none" and bool(
        env.get(f"OTEL_EXPORTER_OTLP_{signal}_ENDPOINT") or env.get("OTEL_EXPORTER_OTLP_ENDPOINT"))


def enabled() -> bool:
    return isinstance(trace.get_tracer_provider(), TracerProvider)


def _parent(trace_parent: str | None) -> Context | None:
    return _propagator.extract({"traceparent": trace_parent}) if trace_parent else None


def trace_parent() -> str | None:
    """The current position in a trace, to go on from it later or elsewhere; None when nothing is recorded."""
    carrier: dict[str, str] = {}
    _propagator.inject(carrier)
    return carrier.get("traceparent")


def trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return trace.format_trace_id(context.trace_id) if context.is_valid else None


def failed(error: Exception) -> None:
    """Marks the current span. The message stays in the log, because it can hold data of a business."""
    span = trace.get_current_span()
    span.set_attribute("error.type", type(error).__name__)
    span.set_status(StatusCode.ERROR)


def annotate(**attributes: str) -> None:
    """Adds ids to the current span, named ``studio.*``."""
    trace.get_current_span().set_attributes(_named({**attributes}))


@contextmanager
def span(name: str, trace_parent: str | None = None, **attributes: str | int) -> Iterator[None]:
    with _tracer.start_as_current_span(name, context=_parent(trace_parent), record_exception=False,
                                       set_status_on_exception=False,
                                       attributes=_named(attributes)):
        try:
            yield
        except Exception as e:
            failed(e)
            raise


def completed(name: str, trace_parent: str | None, start: datetime, end: datetime, error: bool,
              **attributes: str | int) -> None:
    """A span for something that is over and happened elsewhere, such as the work of a worker."""
    if trace_parent is None:
        return
    current = _tracer.start_span(name, _parent(trace_parent), start_time=_nanos(start), attributes=_named(attributes))
    if error:
        current.set_status(StatusCode.ERROR)
    current.end(_nanos(end))


def _named(attributes: dict[str, str | int]) -> dict[str, str | int]:
    return {f"studio.{name.replace('_', '.')}": value for name, value in attributes.items()}


def _nanos(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000) * 1000


class JsonLog(logging.Formatter):
    """One JSON object per line, with the ids that connect it to a trace and a tenant."""

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname, "logger": record.name, "thread": record.threadName,
            "message": record.getMessage()}
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            line["traceId"] = trace.format_trace_id(context.trace_id)
            line["spanId"] = trace.format_span_id(context.span_id)
        if tenant := TenantContext.current():
            line["tenantId"] = str(tenant)
        if record.exc_info and record.exc_info[0]:
            line["exception"] = "".join(traceback.format_exception(*record.exc_info))
        return json.dumps(line, ensure_ascii=False)


def configure_logs(style: str) -> None:
    """``style``: ``text`` for people, ``json`` for log collectors."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLog() if style == "json" else logging.Formatter(
        "%(asctime)s %(levelname)-5s [%(threadName)s] %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error"):  # the web server brings its own format
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # httpx logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
