# ADR-0007: Workers and the browser automation runtime

- **Status:** Accepted (client decisions, 2026-12-07: "Java 25 worker", "Browser first")
- **Date:** 2026-12-07
- **Later changes:** the worker is now written in Python ([ADR-0009](0009-migration-to-python.md)); desktop automation is decided in [ADR-0010](0010-windows-desktop-automation.md); browser steps gained `fillSecret`, `upload` and `download`
- **Builds on:** [ADR-0006](0006-orchestration-engine.md) (durable replay, waits, engine tasks)

## Context

Phase 4 must dispatch an authorized workflow to a **real, registered worker**, perform a controlled desktop, browser or API operation there, verify the outcome and persist evidence. Until now every activity ran inside the control plane and had no external side effects. This changes three things:

- Work now happens on machines the platform does not control.
- The outcome of an operation can be **unknown**: a worker can die after it clicked "Submit" but before it reported back.
- Evidence (screenshots) must be stored and tied to the execution.

The client chose a Java 25 worker and asked for browser automation first. Windows desktop automation and the API request runtime follow later in the phase, on the same worker and task model.

## Decision

### 1. Worker program

- A separate Gradle project, `worker/`, written in Java 25 without Spring. It is packaged as a self-contained distribution: a launcher script plus jars.
- **Browser automation:** Playwright for Java. By default it drives the **installed** Chrome or Edge (`channel`), so no browser binaries are downloaded at runtime.
- **Windows desktop automation (later in Phase 4):** Windows UI Automation, called through a PowerShell/.NET bridge that ships with Windows.
- **Outbound only:** the worker only makes outbound HTTPS requests to the control plane. It opens no ports.

### 2. Identity and authentication

1. A tenant administrator creates a worker record in the Control Center: a name, a pool and a description. The platform returns a **one-time registration key**: random, valid for 1 hour, shown once, and stored only as a SHA-256 hash.
2. On the worker machine, `worker register --server … --key …` exchanges the key for the worker's **secret**: 256 random bits, shown to the worker program once, and stored on the server as a SHA-256 hash. A secret with this much entropy does not need a slow hash.
3. The worker stores its secret encrypted with **Windows DPAPI**, which binds it to the worker's Windows account. It is never stored in plain text.
4. Every worker request sends `Authorization: Worker <workerId>.<secret>`. The secret is compared in constant time.
5. Worker endpoints live under `/api/v1/worker/**`, in their own security filter chain. A worker can reach only these endpoints, only within its own tenant, and only for tasks assigned to it. User tokens are refused there, and worker credentials are refused everywhere else.
6. Disabling or revoking a worker takes effect on its next request.

### 3. Worker tasks: a new durable wait

- Worker activities use a new wait kind, `WORKER`.
- **Before dispatch:** the interpreter evaluates every CEL expression in the activity (URL, values to type and so on). The task payload therefore contains only concrete values, and the worker never evaluates expressions. Replays reproduce the same payload.
- **When the wait is registered:** the engine inserts a `worker_task` row in the same transaction. It carries the tenant, execution, wait key, required capability (`browser`), optional pool and the payload.
- **Worker task lifecycle:** `QUEUED → ASSIGNED → RUNNING`, then one of `SUCCEEDED`, `FAILED`, `UNKNOWN` or `CANCELLED`.
  - **Claim:** an available worker claims a task (long poll, `SKIP LOCKED`, matching capability, pool and tenant). The task becomes `ASSIGNED`, with a lease.
  - **Start:** the worker calls `start` immediately before it touches the target system. The task becomes `RUNNING`.
  - **Result:** the worker reports the outcome, outputs and evidence. Reporting the result resolves the wait and schedules an ADVANCE, in one transaction.
- **Heartbeats:** workers send a heartbeat every 10 seconds. The heartbeat renews the leases of their tasks, and its response lists tasks to abort.
- **Lease expiry (the worker died or lost its connection):**
  - If the task is still `ASSIGNED`, nothing was done, so it goes back to `QUEUED`. This is safe.
  - If it is `RUNNING`, the outcome is **unknown**. The wait resolves as `UNKNOWN`, and the execution moves to `UNKNOWN`. It is never retried automatically, because a browser step may have had an effect that cannot be seen from outside. This is the first real use of the `UNKNOWN` state, and an operator must review it.
- **Timeouts and cancellation:**
  - The activity's timeout (its error policy) uses the existing deadline mechanism. When the deadline passes, the wait is released, the worker task is cancelled, and the worker is told to abort on its next heartbeat.
  - Cancelling an execution cancels its worker tasks.
- **Failures:**
  - A `FAILED` result raises a normal workflow error. Its codes are `BrowserActionFailed`, `ExpectationFailed` and `WorkerInfrastructureFailure`, so Try/Catch and retry policies apply.
  - Retrying after a failure is safe, because the worker reported a definite outcome.
- **Debug runs** have no host, so browser activities stop there with a clear message, as Human approval did before Phase 3.

### 4. Browser actions activity

`browserActions` (category Automation) runs a short, declarative script in **one fresh browser context**. It has:

- a start URL;
- a browser (`chrome` or `msedge`) and a headless flag;
- up to 100 steps: `goto`, `click`, `fill`, `select`, `check`, `press`, `waitFor`, `expectText`, `expectVisible`, `extractText` and `screenshot`. Selectors are Playwright selectors. Values are CEL expressions;
- an optional result variable, which receives `{extracted: {name: text}, url, title}`.

It is not a general-purpose scripting language. Everything it can do is visible in the definition, validated, and shown in the Studio.

A screenshot is taken after the last step and on failure, so every task leaves evidence.

### 5. Evidence

- **Storage:** evidence is uploaded by the worker before it reports the result, and stored in `execution_evidence`: kind, name, content type, size, SHA-256 and the bytes in `bytea`. The table is under RLS.
- **Limits:** 5 MB per file, 20 files per task.
- **Display:** the execution page shows evidence with its hash.
- **Future storage:** object storage is a deployment decision. It is still UNKNOWN, and `bytea` keeps backup and tenant isolation simple until then.

### 6. Worker management

- **Workers** are tenant resources, grouped into **pools**. A worker reports its capabilities (for example `browser`, `browser:chrome`, `windows-desktop`), version, operating system, host name, slots and session type (`attended` or `unattended`).
- **Status** is derived from heartbeats: `ONLINE`, or `OFFLINE` after 45 s of silence. Administrators can additionally set:
  - **Maintenance:** the worker takes no new tasks and finishes its current ones.
  - **Quarantine:** the worker takes no tasks. It is set manually, or automatically after 3 consecutive infrastructure failures, and is released manually.
  - **Revoked:** the worker's credentials are rejected.
- **Logs:** every lifecycle change and task assignment is recorded in `worker_event`, and the worker can upload its own log lines for each task as evidence.
- **Versions:** the worker reports its version, and the Control Center shows it. A minimum supported version is configurable; older workers are refused with a clear error.
- **Permissions:** `worker:read` (view) and `worker:manage` (create, maintenance, quarantine, revoke). Worker administration is tenant-wide.

### 7. Isolation and resource limits on the worker

- Each task runs in a fresh browser context with no shared cookies or storage, and its own temporary download folder. Both are deleted afterwards.
- Each step has a timeout, the task has an overall timeout, steps and screenshots are capped, and each worker runs a configured number of tasks at once (`slots`, default 1).
- **Graceful shutdown:** the worker stops claiming, finishes its running tasks within a grace period, then reports. Tasks it cannot finish will be marked `UNKNOWN` when their lease expires.
- **Attended and unattended:**
  - Headless browser tasks need no interactive session, so they can run unattended.
  - Headed browser and desktop tasks need a logged-in Windows session. The worker reports which session it has, and tasks that require an interactive session go only to such workers.
  - Unattended desktop automation is not claimed until it has been tested on a real Windows session setup.

## Consequences

- **`UNKNOWN` is real now.** Operators will see it after worker crashes during a step, and must check the target system before re-running.
- **Network trust:** the control plane must be reachable from worker machines. In production that means HTTPS; locally the stack uses plain HTTP.
- **CI** needs a browser for the worker's browser tests. The worker tests use a locally served test page, not the internet.
- **Credentials** for the target systems (for example logging in to a portal) still need the secret store, so the Phase 4 browser activity has no credential field yet. That is listed as a limitation, not simulated.
