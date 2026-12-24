# ADR-0020: Resting connections and a limit for open executions

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0006](0006-orchestration-engine.md) (engine), [ADR-0011](0011-connector-framework.md) (connectors)

## Context

Phase 9 asks for circuit breakers and backpressure. Two things could still go wrong at scale:

1. A database is down. Every task that needs it fails, one after the other, and each has to be repeated later. With a wrong password, the account may even be locked.
2. A trigger or a program starts far more executions than can run.

## Decision

### 1. A connection rests when its system cannot be reached

- After **5 failures in a row** the connection rests for 30 seconds. Its tasks wait in the queue; they do not fail.
- Then **one** task tries. If it fails too, the rest doubles, up to 15 minutes. If it gets through, everything flows again.
- Only failures to reach the system count: `ConnectionFailed`, `SignInFailed`, `ModelUnavailable`, `RateLimited`. If a database refuses a statement, it is alive.
- Tasks that ran at the same time count as one step, so that ten parallel failures do not cause a long rest.
- When a rest begins, the platform asks for a test of the connection. A failed test raises the usual alert. A successful one ends the rest at once, and so do new settings.
- The page of the connection and the waiting task say why nothing happens.

The state is in the database, so it holds for all servers and workers.

### 2. A tenant may have at most 10,000 open executions

Waiting ones count. `STUDIO_MAX_OPEN_EXECUTIONS` changes the number. Above it, a start through the API is refused with status 429, a trigger records the reason, and items of a work queue wait.

### 3. What was there before

Limits of requests per caller (ADR-0018), parallel items per queue, slots per worker, operations per minute per connection, size limits, and leases with heartbeats.

## Alternatives

- **Counting on each worker:** ten workers would each have to fail five times.
- **Failing the tasks at once while the connection rests:** the usual way for web requests. Here nobody waits in front of a screen, and a task that waits needs no repetition.

## Consequences

- Tasks can wait long when a system is down. The alerts for waiting tasks and connections tell people.
- An activity's own time limit still applies while it waits.
- API requests without a connection are not covered; their retries are set in the workflow.
