# ADR-0006: Orchestration engine on PostgreSQL

- **Status:** Accepted (client decision, 2026-12-07: "PostgreSQL engine")
- **Date:** 2026-12-07
- **Supersedes:** the provisional "Orchestration (Phase 3)" row of [ADR-0002](0002-technology-stack.md)

## Context

Phase 3 must turn published workflow versions into durable executions: scheduled, queued, dispatched, tracked through an explicit lifecycle, and not silently lost when the service restarts. ADR-0002 left the engine open between Temporal and a PostgreSQL-backed state machine.

The deployment target is still unknown. Every tenant-owned row is protected by row-level security and composite foreign keys (ADR-0004), and every state change is audited in the same transaction (conventions). ADR-0005 gave us a reference interpreter whose semantics the engine must match.

Options considered:

| | Temporal | PostgreSQL engine |
|---|---|---|
| Durability, timers, retries | Proven, built in | Ours to build and test |
| New infrastructure | Temporal server plus its database (or Temporal Cloud) | None |
| Tenant isolation and audit | Execution state lives outside our RLS and audit chain; a projection back into PostgreSQL is needed | Same tables, same RLS, same transaction as the audit record |
| Interpreter changes | Need Temporal's determinism versioning for every change | Plain code changes, guarded by the replay rules below |
| Fit with the unknown deployment target | Another stateful service to approve, secure and back up | Already covered by the PostgreSQL backup and restore procedure |

The client chose the PostgreSQL engine.

## Decision

### 1. One module, one interpreter

- A new module, `orchestration`, owns executions, waits, queues, work items, triggers and the engine itself.
- Executions are interpreted by the **same** `WorkflowInterpreter` that runs Studio debug runs (ADR-0005). The interpreter gains an optional `ExecutionHost`. Without a host it behaves exactly as before (debug runs). With a host, Delay, Human approval, Parallel and sub-workflow retries become durable.
- There is no second, overlapping engine.

### 2. Durable execution by deterministic replay

Workflow logic is deterministic: CEL has no clock, no randomness and no I/O. Everything that is not deterministic goes through the host as a **wait** with a stable key:

- a timer (Delay, retry backoff),
- a human decision (Human approval),
- a deadline (activity timeouts).

To advance an execution, the engine **replays** the published definition from the start, with the execution's stored inputs. When the interpreter reaches a wait:

- if the wait has a stored resolution, it uses it and continues;
- otherwise it registers the wait and suspends that path.

The whole replay, the new waits, the new steps, the status transition and the audit record are written in **one transaction**, with the execution row locked. If the process dies mid-replay, the transaction rolls back and nothing is half-written. The next replay starts again from the same stored state and reaches the same result. Pure steps (Assign, If, Log…) may be computed more than once. Waits are never performed more than once, because their results are history.

Wait keys are **structural**: the path of sub-workflow calls and attempts, the enclosing loop iterations and parallel branches, and the node id, for example `main|loop#3/par.b2|approve`. A key does not depend on the order in which branches happen to reach their waits, so replays stay consistent when several waits are pending.

Rules that keep replay sound:

- Inputs, resolutions and configuration values are always read back from the database (`jsonb`), never from the request that created them. The first replay therefore sees exactly what later replays see.
- Configuration parameters and sub-workflow versions are resolved once and **memoized** in the execution's snapshot. A later configuration change or version retirement does not change a running execution.
- The engine checks that the published definition still has the hash recorded on the execution before every replay.
- After each replay, pending waits that the replay did not ask for are cancelled (for example the other branch's timer after a sibling branch failed).
- A replay that asks for a wait that was cancelled earlier means non-determinism. The execution moves to `NEEDS_REVIEW` instead of guessing.

**Cost.** Replay is O(steps) per advance. Limits keep this bounded: 50,000 steps per replay, 1,000 waits per execution, 30 seconds of CPU per replay, 5 sub-workflow levels. Executions that exceed them fail with a clear error. Snapshotting the interpreter state is a possible later optimization, if measurements show it is needed.

### 3. Parallel semantics

Parallel branches still compute one after another inside a replay. When a branch reaches an unresolved wait, the engine suspends that branch and continues with the next one, so **waits** in different branches overlap in time: two branches that each wait 10 seconds finish after about 10 seconds, not 20. Branches do not share CPU time. The validator already forbids two branches from writing the same variable. A branch that reads a variable written by a sibling sees the replay order (branch 1 before branch 2), which is deterministic but may differ from wall-clock order. The Studio documentation says not to rely on it.

### 4. Lifecycle

States (from the specification): `CREATED`, `VALIDATING`, `QUEUED`, `DISPATCHED`, `RUNNING`, `WAITING_FOR_APPROVAL`, `RETRYING`, `COMPENSATING`, `SUCCEEDED`, `FAILED`, `CANCELLED`, `TIMED_OUT`, `UNKNOWN`, `NEEDS_REVIEW`.

Every transition is checked against an explicit table (`ExecutionStatus.canMoveTo`) and stored in the append-only `execution_transition` table, together with an audit event. In Phase 3:

- `COMPENSATING` and `UNKNOWN` are defined and allowed by the transition table, but nothing enters them yet. They need activities with external side effects (worker actions in Phase 4, connectors in Phase 5). Phase 3 activities have none, so there is nothing to compensate and every outcome is known.
- `NEEDS_REVIEW` is used when the engine cannot safely continue: integrity failures (definition hash mismatch), non-determinism, or engine retries exhausted.
- Pause and resume are a flag on the execution, not a state. A paused execution keeps its status, is not advanced, and still records its waits as they become due.

### 5. Engine tasks, leases and crash recovery

- `engine_task` is a platform table: no RLS and no business data, only `(kind, tenant_id, subject_id, due_at, lease)`. Its task kinds are: advance an execution, time out an execution, fire a trigger, dispatch a queue. Engine nodes claim due tasks with `FOR UPDATE SKIP LOCKED` and take a time-limited lease. Then they process each task inside the task's tenant context, so RLS still applies to all tenant data.
- Engine nodes register in `engine_node` and send heartbeats. When a node's lease expires (crash, kill, network loss), any other node reclaims its tasks. Nodes whose heartbeat is stale have their leases released early.
- **Engine retries.** A failed advance (a database error or a bug, not a workflow error) is retried with exponential backoff (1 s doubling, capped at 5 minutes), and the execution shows `RETRYING`. After 8 failed attempts, the execution moves to `NEEDS_REVIEW`.
- All engine time comes from an injected `Clock`. Tests drive time explicitly.

### 6. Queues and work items

- A queue belongs to a workspace and is bound to an automation version. A **work item** is added with a JSON payload, a priority, and an optional business `reference`. The reference is unique per queue (duplicate detection).
- **Dispatch.** The queue dispatcher locks the highest-priority items (`SKIP LOCKED`), within the queue's concurrency limit, and starts one execution per item. The item's payload goes into the configured IN argument.
- **Outcomes.**
  - Success: the item is marked `SUCCEEDED` and the execution's outputs are stored on it.
  - Failure: the item is retried with exponential backoff until `maxAttempts`, then moves to `DEAD_LETTER`.
  - Errors whose code starts with `Business` are business exceptions: the item goes straight to `FAILED`, with no retry.
  - `NEEDS_REVIEW` or `UNKNOWN`: the item goes to `DEAD_LETTER` and is never retried automatically. Its outcome must be reviewed first.
- Every item change is recorded in `work_item_event` (transaction history).

### 7. Triggers

- **Schedules.** One-time, or recurring with a cron expression in an IANA time zone. DST is handled by computing in the zone. Optional start and end dates. Excluded calendar dates (for example holidays).
- **Missed fires** (the engine was down) follow the trigger's misfire policy: `SKIP`, or `RUN_ONCE` to catch up once.
- **Completion triggers** start an automation when another automation's execution ends in chosen statuses (dependency chaining).
- **No duplicate executions per fire.** Each fire creates its execution with a unique trigger key (`trigger id` + fire time), so a fire that two nodes process at once still produces one execution.
- **Pinned versions.** Triggers name an automation version, so a scheduled run never silently picks up a newly published version.
- **Authority.** A trigger runs with its owner's authority, re-checked at every fire. If the owner has lost `execution:run`, the fire is recorded as a failure and no execution is created.

### 8. Idempotency

`POST` requests that create executions or work items accept an `Idempotency-Key` header. The key, a hash of the request and the created resource are stored per tenant:

- a repeated request with the same key and body returns the original resource;
- the same key with a different body is rejected (`422`).

This implements the idempotency convention that Phase 1 listed but did not build.

### 9. Authorization

New workspace-scoped permissions:

| Permission | Allows |
|---|---|
| `execution:read` | View executions |
| `execution:run` | Start executions |
| `execution:manage` | Cancel, pause, resume and re-run executions |
| `queue:read` | View queues and work items |
| `queue:manage` | Manage queues and add work items |
| `trigger:manage` | Manage schedules and other triggers |

- **Runner roles.** If a workflow declares runner roles, the user who starts it must also hold one of them, tenant-wide or for the automation's workspace.
- **Approvals.** A Human approval is decided by members of its approver role, in the execution's workspace.
- **Design-only activities.** Executions refuse definitions that use activities that cannot run yet. API request (Phase 5) fails during `VALIDATING`, with an explanation.

## Consequences

- No new infrastructure. Execution state is covered by the existing tenant isolation, audit chain and backup procedure.
- We own the durability code, so it needs failure tests: lease expiry, a node that dies mid-advance, and a real process kill and restart on the live stack.
- Replay cost grows with history. The limits above bound it, and the performance report measures it.
- Debug runs and executions share one interpreter, so their semantics cannot drift. A differential test runs the same definitions through both modes.
- Phase 3 has no external side effects. Compensation, `UNKNOWN` outcomes and external reconciliation become real only with workers (Phase 4) and connectors (Phase 5); the states and transition rules are already in place for them.

## Implementation notes (end of Phase 3, 2026-12-07)

The decision stands. The Phase 3 build differs from the text above in these points:

- **Wait limit.** The 1,000-waits-per-execution limit is not enforced separately. Waits are bounded only through the 50,000-step limit per replay. The step limit, the 30-second time limit per advance and the 5 sub-workflow levels are enforced (`WorkflowInterpreter.Limits.EXECUTION`).
- **Pause.** A paused execution is not advanced at all. A timer that comes due during the pause is resolved on the first advance after resume, not at its due time. A workflow time limit (`timeoutSeconds`) keeps counting while paused.
- **Engine retries.** Failed advances are retried with backoff, and after 8 attempts the execution moves to `NEEDS_REVIEW`. The execution does not show `RETRYING` during engine retries: `RETRYING` is used only while a sub-workflow retry backoff timer is pending. The give-up path has no automated test yet.
- **Idempotency.** `Idempotency-Key` is implemented for `POST /executions`. Work items are deduplicated by their business `reference` (409 on a duplicate), not by `Idempotency-Key`.
- **Completion chains** stop at depth 10. The eleventh link is recorded as a failed trigger event.
- **Replay cost** has not been measured yet. There is no performance report for Phase 3.
