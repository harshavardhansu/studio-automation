# Monitoring the platform

For administrators. Design: [ADR-0018](../adr/0018-monitoring-insights-telemetry.md).

## Alerts in the platform

1. **Monitoring > Rules > Add the usual rules.** Tenant administrators then get messages about failed executions, unclear outcomes, workers that are offline, and more.
2. To get a mail as well: build an automation with an object argument, for example `alert`, that sends it with the Email connector. Choose it in the rule under *Start an automation*. The argument holds `rule`, `severity`, `subject`, `message` and `openedAt`.
3. **An alert "Unclear outcome" needs a person:** look in the other system whether the work was done, then close the alert and say what you found.

## Watching the servers from outside

| What | How |
|---|---|
| Is the platform up? | `GET /actuator/health/liveness` and `/actuator/health/readiness` (503 when the database cannot be reached) |
| Engine, database, secret store | Platform administration > System |

The platform cannot report its own outage. Let something outside check readiness every minute.

## Traces and metrics

Set these variables for the backend. Any collector that understands OTLP over HTTP works.

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318
OTEL_SERVICE_NAME=studio-platform        # optional
STUDIO_LOG_FORMAT=json                   # logs for a log collector
```

Traces and metrics can go to different places with `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` (full addresses, ending in `/v1/traces` and `/v1/metrics`).

| Metric | Watch for |
|---|---|
| `http.server.request.duration` | slow or failing requests, by route and status |
| `studio.engine.task.delay` | grows when the engine cannot keep up |
| `studio.engine.task.duration` | slow kinds of work |
| `studio.executions`, `studio.execution.duration` | by status and trigger |
| `studio.worker.task.wait` | grows when workers are missing |
| `studio.worker.task.duration` | by capability and status |
| `studio.requests.refused` | too many or too large requests |

To follow one execution: copy the trace id from its page into the trace viewer. An error message with a reference shows the same kind of id.

## Limits

`STUDIO_REQUESTS_PER_MINUTE` (1200) and `STUDIO_REQUEST_BURST` (300) per member or worker; `0` switches the limit off, if a gateway in front does it.

## Investigating a failure

1. Open the execution: the error, the step, its variables, the worker's screenshot and log.
2. *Explain* asks the platform's own rules, or an assistant.
3. **Insights > Why executions fail** shows whether it is the first time.
4. *More > Download everything as evidence* gives a zip with checksums for others.
5. *More > Keep the details* protects them from the retention rules.
