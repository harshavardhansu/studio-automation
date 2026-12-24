# Protocol between worker and platform

For whoever writes another worker, or looks for an error between the two. The reason for this design: [ADR-0007](../adr/0007-workers-and-browser-runtime.md). All fields: [openapi.json](../api/openapi.json), paths under `/api/v1/worker`.

**The worker always asks; the platform never calls it.** JSON over HTTPS.

## Signing in

1. An administrator creates the worker and gets a registration key, which works once.
2. `POST /register` with the key gives `workerId` and `secret`. The secret is shown only here; the platform keeps its hash.
3. From then on every request carries `Authorization: Worker <workerId>.<secret>`.

## Heartbeat

`POST /heartbeat` every 10 seconds. The worker says what it is, what it can do, how the machine is doing, and **which tasks it is running**. The answer says:

| Field | Meaning |
|---|---|
| `worker` | its state: active, paused, in quarantine; free slots |
| `abort` | tasks it should stop: cancelled, or no longer its own |
| `connectionChecks`, `questions` | tests of connections, questions for an AI model |
| `endSessions` | browsers it may close, because their executions are over |

After 45 seconds without a heartbeat, a worker counts as offline.

## A task

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> ASSIGNED: claim
  ASSIGNED --> QUEUED: lease ended, nothing was done
  ASSIGNED --> RUNNING: start
  RUNNING --> SUCCEEDED: result
  RUNNING --> FAILED: result
  RUNNING --> UNKNOWN: result, or lease ended
  QUEUED --> CANCELLED
  ASSIGNED --> CANCELLED
  RUNNING --> CANCELLED
```

1. `POST /tasks/claim?waitSeconds=20` waits until there is a task that fits (capability, pool, session, free slot), or answers 204.
2. `POST /tasks/{id}/start` **right before the first contact with the other system.** If the answer says `accepted: false`, the worker does nothing.
3. `POST /tasks/{id}/credential` and `GET /tasks/{id}/document`, if the task needs them. Only while it runs.
4. `POST /tasks/{id}/evidence` for screenshots and logs.
5. `POST /tasks/{id}/result` with `SUCCEEDED`, `FAILED` or `UNKNOWN`.

A lease lasts 60 seconds; each heartbeat that names the task renews it.

## The rule that matters most

`start` is the border. Before it, anybody may take over the task. After it, **nobody repeats it**, because something may have been done. So a worker that lost the connection during a change reports `UNKNOWN`, not `FAILED`.

`FAILED` means: certainly not done, or the other system said no.

## Repeating requests

`start` and `result` may be sent again if the answer was lost: the platform recognizes them. `claim` may also be sent again; a task that got lost on the way comes back after its lease.
