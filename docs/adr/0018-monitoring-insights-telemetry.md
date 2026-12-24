# ADR-0018: Monitoring, insights and telemetry

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0006](0006-orchestration-engine.md) (engine), [ADR-0007](0007-workers-and-browser-runtime.md) (workers)

## Context

Phase 8 asks for alerts, service levels, tracing, metrics and business figures. The client's rule: measured results and estimates must stay apart, and no figure may be invented.

## Decision

### 1. Alerts come from rules over recorded facts

- The engine applies every rule once a minute, as a durable task per tenant. If a server dies, another one goes on.
- A problem that lasts is **one** alert. It closes by itself when the problem is gone. Two kinds need a person: an unclear outcome cannot be seen by the platform.
- Recipients are members with a role; they get a message in the platform. A rule can start an automation, which can use every connector, for example to send a mail. There is no separate mail setup.

### 2. Service levels

An automation may take at most so many minutes for so many percent of its executions. Optionally it has to be done by a time of day. Cancelled executions do not count, failed ones count as missed.

### 3. Three kinds of numbers

| Kind | Example | Source |
|---|---|---|
| Measured | executions, times, failures, tokens | what the platform recorded |
| Calculated | cost per execution | measured time, multiplied by rates somebody entered |
| Estimated | savings, payback | measured successes, multiplied by an assumption somebody entered |

Rates and assumptions need a source, and the page shows who entered them. Without them it says "unknown", not zero. Estimates carry a mark.

An execution belongs to the day on which it was created. Worker utilization is counted from heartbeats, since the update to this version.

### 4. Telemetry in the format of OpenTelemetry

- Off until an address of a collector is set. FastAPI records requests; the platform adds the engine, executions and the work of workers.
- All parts of an execution are one trace, also the requests of the worker. The id is on the page of the execution.
- Spans and metrics hold ids, kinds, times and outcomes, never inputs, results, messages or search texts.
- Logs can be written as JSON with the ids of trace and tenant.

### 5. Limits for requests

Every caller has a limit per minute, and every request a largest size. The counters are per process.

## Alternatives

- **Alert rules in a monitoring system (Prometheus, Grafana):** fine for the servers, and possible with the metrics. But tenants must see only their own problems, and the facts are in the platform's database.
- **A data warehouse for figures:** not needed at this size. Reading the operational tables is measured in the Phase 9 benchmark.

## Consequences

- Insights and monitoring read tables of other modules. Changing those tables means checking these queries; tests cover each of them.
- An alert about the platform itself being down has to come from outside: monitor `/actuator/health/readiness`.
