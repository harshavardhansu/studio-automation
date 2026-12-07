# STUDIO AUTOMATION: Phase 3 report

- **Date:** 2026-12-07
- **Covers:** Phase 3, Orchestration Engine and Execution Management
- **Status:** built and verified; **awaiting client approval**. Phase 4 has not started.
- **Design:** [ADR-0006](../adr/0006-orchestration-engine.md), a PostgreSQL engine (the client's decision), including implementation notes on where the build differs from the ADR
- **Evidence log:** [implementation-status.md](../implementation-status.md#phase-3--orchestration-engine-and-execution-management-built-awaiting-approval)

Evidence classes are as in the [Phase 1–2 report](phase-1-2-build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

---

## 1. Exit criterion

> A published workflow can be scheduled, persisted, dispatched and tracked through a durable lifecycle. Restarting the orchestration service must not silently lose execution state.

| Part | Result |
|---|---|
| Scheduled | VERIFIED: cron and one-time schedules, completion triggers (`OrchestrationIT`) |
| Persisted | VERIFIED: executions, steps, logs, waits and transitions are stored in PostgreSQL under RLS |
| Dispatched | VERIFIED: engine tasks claimed with `SKIP LOCKED` leases; queue dispatch within concurrency limits |
| Tracked through a durable lifecycle | VERIFIED: the transition table is enforced; every transition is stored and audited; the UI shows the lifecycle |
| Restart does not lose state | VERIFIED: a real process kill on the live stack (section 4), plus an automated dead-node takeover test |

**The exit criterion is met.**

## 2. What was built

### Backend (`orchestration` module)

- **Engine:** an engine node with its own heartbeat. A virtual-thread loop claims due `engine_task` rows (advance, timeout, dispatch queue, fire trigger) with time-limited leases. Leases of dead nodes are released. Failed advances are retried with backoff, and after 8 failures the execution moves to NEEDS_REVIEW.
- **Durable replay:** each advance replays the published definition through the same `WorkflowInterpreter` that Studio debug runs use. Timers, approvals and deadlines are persisted waits with structural keys. One transaction holds the execution lock, the steps, logs, waits, transition and audit record.
- **Executions API:** start (with `Idempotency-Key`), list with filters, detail, steps, logs, approvals, summary, cancel, pause, resume, re-run.
- **Human approvals:** an inbox filtered by approver role, decisions with comments, and notifications to role holders.
- **Work queues:** concurrency, priority, retries with exponential backoff, dead letter, business exceptions with no retry, duplicate references refused, requeue and cancel, and per-item history.
- **Triggers:** cron (time-zone aware) and one-time schedules, excluded dates, `SKIP` and `RUN_ONCE` misfire policies, enable and disable, cron preview, completion triggers with chaining up to depth 10, and the owner's authority re-checked at every fire.
- **Data:** migration `V3__orchestration.sql` adds 13 tables, all tenant-owned ones under RLS. There are 30 new REST endpoints, 92 in total.

### Frontend

- **Executions:** a list with status filters, and a detail page with steps, logs, lifecycle and waits, plus cancel, pause, resume and re-run.
- **Run dialog:** version, environment, priority, and inputs prefilled from the IN arguments.
- **Approvals inbox:** with a count badge in the navigation.
- **Work queues:** a list and a detail page (items, add item, requeue, cancel).
- **Triggers panel:** on the automation page.
- **Dashboard:** execution figures.

## 3. Verification

| Suite | Result |
|---|---|
| Backend, all tests (real PostgreSQL 18.7 via Testcontainers) | **79/79 pass** |
| of which `OrchestrationIT` (engine, API, queues, triggers, isolation) | 10/10 |
| of which `DurableReplayTests` (replay semantics, differential test against debug runs) | 10/10 |
| `ModularityTests` (module boundaries) | pass |
| Frontend: `tsc -b`, oxlint, vitest | clean, clean, 19/19 |

The integration tests drive time with an injected test clock, so timers, backoff, schedules and time limits are tested without sleeping.

## 4. Live crash-recovery test (VERIFIED, 2026-12-07)

On the live stack (Windows 11, Docker Desktop, backend via `bootRun`):

1. Built and published "Payment release": log, then a 20-second delay, then a Human approval (Tenant Administrator), then end.
2. Started it with `amount = 4800`. The execution was RUNNING with its timer due at 10:17:37 UTC.
3. **Killed the backend** with `taskkill /F` at 10:17:24, before the timer was due. The old engine node's heartbeat stopped at 10:17:20, and it never recorded a clean stop.
4. Restarted the backend. The new node started at 10:18:10, resolved the overdue timer at 10:18:11, and moved the execution to WAITING_FOR_APPROVAL at 10:18:12.
5. Approved "Release payment of 4800" in the Approvals inbox in the browser.
6. Result: **SUCCEEDED**, outputs `{"released": true}`, 5 steps, 2 waits (both resolved), 8 transitions. No step, wait or transition was lost or duplicated.

## 5. Security and tenancy

- All 13 new tables are tenant-scoped under RLS except the platform tables `engine_node` and `engine_task`, which hold no business data. Engine work runs inside the task's tenant context. VERIFIED by the isolation test.
- New permissions: `execution:read|run|manage`, `queue:read|manage`, `trigger:manage`. Approvals require the approver role. Triggers run with their owner's authority, re-checked at every fire.
- Every state change is audited in the same transaction. No secrets were added.

## 6. Known limitations and deviations

- **No compensation and no reconciliation.** Phase 3 activities have no external side effects, so `COMPENSATING` and `UNKNOWN` are defined but never entered. They arrive with Phase 4 workers and Phase 5 connectors.
- **API request** remains design-only; executions that use it fail validation.
- **Not covered by automated tests (INFERRED from code):**
  - the `RUN_ONCE` misfire policy;
  - an owner losing `execution:run` before a fire;
  - DST transitions;
  - the engine giving up after 8 failed advances;
  - the definition-hash integrity check.
- **Pause** stops advancing. A timer that comes due during a pause resolves on resume, and the workflow time limit keeps counting.
- **RETRYING** shows only during sub-workflow retry backoff, not during engine retries.
- **Limits:** the ADR's separate 1,000-wait limit is not enforced. Waits are bounded only by the 50,000-step limit per replay.
- **Idempotency-Key** covers starting executions only. Work items are deduplicated by their business reference.
- **Notifications** cover failures and approvals only.
- **Not measured yet:** replay cost.
- **Not automated:** end-to-end browser tests (Playwright is planned). The queue and trigger screens were OBSERVED only.

## 7. Status of the work

- **Not committed yet:** all Phase 3 changes are uncommitted on `main`.
- **Next:** Phase 4, Digital Workforce and Automation Runtime. It starts only after the client approves Phase 3.
