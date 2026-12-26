# Implementation status

Evidence classes follow [engineering conventions](engineering/conventions.md#evidence-classification). "Live stack" means the local deployment: PostgreSQL 18.7 and Keycloak 26.8.2 under Colima, the backend via `bootRun`, and the frontend via Vite.

## Phase 1 — Platform Foundation and Control Center: approved

Approved by the client on 2026-12-04 ("Approve, start Phase 2").

Exit criterion: *an authorized user can log in, access permitted workspaces, create and manage automation records, manage environments, and view persisted data through the real backend and database.* Every step below was VERIFIED on the live stack, through the browser and API, on 2026-12-04.

| Item | Evidence |
|---|---|
| Sign-in through Keycloak (Authorization Code + PKCE) and sign-out | VERIFIED in the browser: sign-in as tenant admin, developer and platform admin. Sign-out ends the identity-provider session. |
| Access tokens validated (issuer, signature, audience `studio-api`) | VERIFIED by the smoke test: no token → 401; token for the wrong audience → 401 |
| Controlled provisioning (no self-registration). First sign-in links the identity by verified email. | VERIFIED by `IdentityAndAccessIT` and the smoke test (unprovisioned user → 403, audited) |
| Organizations and tenants created and suspended by platform administrators | VERIFIED: `IdentityAndAccessIT` (including suspension refusing members until reactivated, and stale versions → 409); in the browser, created tenant "Acme Finance" with its initial admin |
| Platform administrators have no implicit tenant access | VERIFIED: in the browser, the new tenant returned 404 to the platform admin and the denial was audited; also `IdentityAndAccessIT` |
| Tenant members: add, disable, re-enable. Groups and group membership. | VERIFIED by `IdentityAndAccessIT`. The browser showed the member list; add and disable were not clicked through. |
| Roles: 4 built-in, custom roles, assignment to users or groups, tenant-wide or per workspace. Workspace-scoped assignments grant only workspace-level permissions. Every tenant keeps at least one admin. | VERIFIED by `IdentityAndAccessIT` and the smoke test. In the browser, a developer scoped to one workspace saw only that workspace, the server refused another workspace's automation, and the navigation hid what the user may not use. |
| Workspaces and projects: create, edit, archive | VERIFIED: `ControlCenterIT`; browser create of a workspace and project |
| Automation inventory: create, edit (optimistic concurrency), search and filter, archive; version registry with register and retire | VERIFIED: `ControlCenterIT`. In the browser: created, edited (criticality change), registered v1. |
| Environments (DEVELOPMENT/TEST/STAGING/PRODUCTION; type cannot change) | VERIFIED: `ControlCenterIT`, smoke test. Not clicked through in the browser. |
| Configuration entries: JSON values, per-environment overrides, rejects secret-like keys, 16 KB limit | VERIFIED: `AuditAndConfigurationIT`. In the browser, a secret-like key was rejected with an explanation and a JSON object was saved. |
| Notifications (role assigned, member added): list, unread count, mark read | VERIFIED: `IdentityAndAccessIT` (role assignment notifies the user). The browser showed the unread count. |
| Dashboard counts only within the user's permitted scope | VERIFIED in the browser: admin and developer saw different counts. The execution panel says execution is unavailable until Phase 3 and shows no invented data. |
| Tenant isolation: request check, explicit filters, PostgreSQL row-level security, composite foreign keys; app refuses to start with a role that bypasses RLS | VERIFIED: `TenantIsolationIT` (the database rejects cross-tenant reads and writes even with the filter omitted); startup log on the live stack |
| Audit log: append-only, one hash chain per tenant plus a platform chain, verification, filters, before/after details | VERIFIED: `AuditAndConfigurationIT`. In the browser: the actions above recorded with actor and changes; tenant chain (17 events) and platform chain (19) verified intact. |
| API conventions (Problem Details, validation errors, errorId, OpenAPI at `/api/docs`) | VERIFIED: `ApiConventionsTests` |
| Module boundaries | VERIFIED: `ModularityTests` |
| Database backup and restore | VERIFIED on the live stack: `scripts/db-backup.sh` and `scripts/db-restore-check.sh` passed (18 tables, 3 chain heads matched), and the check correctly failed when data changed after the backup |
| CI (backend build with Testcontainers; frontend typecheck, lint, tests, build) | VERIFIED: GitHub Actions passed on the latest commits |

Automated tests: backend 32 (0 failures, 0 skipped, against real PostgreSQL 18.7); frontend 11; live-stack smoke test 20 checks.

### Not covered, or known limitations

- **Browser coverage:** the browser checks were manual (OBSERVED, then recorded above). There is no automated end-to-end UI test suite yet; Playwright is planned.
- **Per-workspace existence:** inside a tenant, opening another workspace's automation returns 403 ("no permission for this workspace") rather than 404. That confirms the record exists to a fellow member. Tenants are never revealed to non-members (404).
- **Frontend bundle** is 845 kB minified (250 kB gzip) in the main chunk. The Studio is split into its own chunk (Phase 2); further splitting is a later optimization.
- **Identity provider** runs in Keycloak dev mode with seeded dev users. MFA, SSO federation and a production Keycloak deployment are UNVERIFIED and depend on the deployment target.
- **Deployment target, TLS, secret store, recovery objectives:** not decided; UNKNOWN.
- **Audit hash chains** detect tampering but cannot prevent a database owner from rewriting a whole chain. External anchoring is not built.
- **Idempotency keys** (listed in the API conventions) are not implemented yet. Duplicate submissions of creates are possible.

## Phase 2 — Studio Workflow Designer: approved

Approved by the client on 2026-12-04 ("Approve, start Phase 3"). Summary of Phases 1 and 2: [build report](reports/build-report.md).

Exit criterion: *a user can visually create a workflow, configure activities, validate it, save it, reload it and publish a version that the backend can interpret. The workflow uses a consistent, versioned definition shared between the Studio and the execution engine.* Design decisions are in [ADR-0005](adr/0005-workflow-definition-and-expressions.md).

The browser walkthrough ran on 2026-12-04 on the live stack as the tenant admin. It built "Vendor invoice matching": it sums the `amount` of each item in an `invoices` list into an OUT argument `total`.

| Item | Evidence |
|---|---|
| Canonical definition, schema `1.0`, shared by the Studio and the backend (`platform.workflow`, no DB or web layer) | VERIFIED: `WorkflowInterpreterTests`, `DefinitionDiffTests`, `ModularityTests`. The Studio reads the activity catalog from `GET /studio/catalog`. |
| Visual canvas: add activities (palette double-click; drag-and-drop), move, connect output ports, delete, region edges for loop bodies and branches | VERIFIED in the browser: added For each, Assign and Log, then connected Start→For each, For each Body→Assign and For each Done→End. Drag-and-drop: the drop handler was exercised with a scripted DragEvent, because the browser tool cannot perform native HTML5 drag; OBSERVED. |
| Activity configuration: properties panel per activity, typed fields, expression inputs, variable pickers | VERIFIED in the browser: For each (items, item variable, item type), Assign (`sum = sum + double(invoice.amount)`), End output mapping (`total = sum`) |
| Workflow arguments (IN/OUT/IN_OUT, types, defaults, constraints), variables, parameters, credentials (by name only), timeout, runner roles | VERIFIED: `StudioIT`, interpreter tests. In the browser: arguments `invoices` (IN, LIST) and `total` (OUT, NUMBER), variable `sum` (NUMBER, 0.0). Parameters, credentials and runner roles were covered by tests, not clicked through. |
| Validation by the server: graph (cycles, unreachable, dangling ports, region crossing), types, CEL expressions, references, configuration keys, roles, sub-workflow contracts. Issues are shown on nodes and in a Problems panel. | VERIFIED: validator and interpreter tests and `StudioIT`. In the browser, live validation flagged an unconnected activity, missing configuration and a missing output, and cleared to "Valid" once they were fixed. |
| Save draft (optimistic concurrency; invalid drafts can be saved), reload, unsaved-changes guard | VERIFIED: `StudioIT` (stale version → 409). In the browser: saved with Cmd+S, the reload restored nodes, configuration and layout, and leaving with unsaved changes asked for confirmation. |
| Debug runs (in memory, on the server): typed inputs, environment configuration, breakpoints with Continue, step trace, variables, outputs, logs, failures | VERIFIED: `StudioIT`, interpreter tests. In the browser: inputs `[{"amount":10},{"amount":20.5}]` paused at the breakpoint on Assign for each iteration, then completed with `total = 30.5`. A bad amount (`"x"`) failed on iteration 2 with the CEL error shown on the step and the node. |
| Publish: validated, immutable version with the definition and SHA-256 hash; 409 when nothing changed | VERIFIED: `StudioIT`. Browser: published v2. On the live database, v2 is stored as PUBLISHED with schema `1.0` and its hash, and an `UPDATE` of its definition was rejected by the trigger ("published workflow definitions are immutable"), even as the schema owner. |
| Backend can interpret a published version | VERIFIED: `StudioIT` runs debug runs against published versions, including a sub-workflow resolved to its published version. Durable execution is Phase 3. |
| Compare versions (structural diff and hashes) | VERIFIED: `DefinitionDiffTests`, `StudioIT`. Browser: v2 compared with the draft listed the added Log activity and the layout change. |
| Export / import JSON | VERIFIED: `StudioIT` (export). In the browser, export produced `vendor-invoice-matching-draft.workflow.json`; it was captured in the page rather than saved to disk. Importing it (edited) replaced the editor contents, and a malformed file was rejected with a message. |
| Read-only view of a published version; Copy into draft | VERIFIED in the browser: no palette, nodes cannot be dragged or connected, and properties are read-only. Copy into draft followed by Save gave "Same as v2", the same canonical hash. |
| Authorization: automation:manage to edit, debug and publish; viewers read only; tenant isolation | VERIFIED: `StudioIT` (viewer 403s, cross-tenant 404). The viewer's read-only Studio was not checked in the browser; it uses the same read-only path as the version view. |
| Audit: draft saves, debug runs, publishes | VERIFIED: `StudioIT` |
| CI | VERIFIED: GitHub Actions passed on the Phase 2 commits |

Automated tests: backend 60 (against real PostgreSQL 18.7); frontend 19.

### Fixed during the browser walkthrough

- Output ports could not be connected while a neighbouring node was selected, because edge hit areas covered the handles.
- Edges were nearly invisible in dark mode.
- New activities could be placed on top of tall nodes.
- A failed debug run crashed the page, because the error type did not match the API.
- Pages now show an error panel instead of a blank developer screen.

### Not covered, or known limitations

- **Design-only activities:** API request (Phase 4) and Human approval (Phase 3) can be designed and validated. Debug runs stop when they reach one. Browser automation (Phase 4) and document processing (Phase 6) are not in the palette yet.
- **Debug runs are not executions.** They run in memory, are limited to 2,000 steps, 10 s and 5 sub-workflow levels, and are not stored. Breakpoint Continue replays the run from the start. Durable execution, retries over time and runners are Phase 3. Error policies and timeouts are validated and interpreted only within a debug run.
- **Breakpoints** are editor state and are not saved with the draft.
- **One draft per automation.** Two editors saving the same draft get a 409 conflict, but there is no merging or live collaboration.
- **No automated end-to-end UI tests.** The browser walkthrough was manual; Playwright is planned.
- **Credentials** are declared by name. Values, the vault and their use are Phase 3/5.

## Phase 3 — Orchestration Engine and Execution Management: approved

Approved by the client on 2026-12-07 ("Approve Phase 3, start Phase 4"). Commit `e7e7967`. Summary of Phases 1–3: [build report](reports/build-report.md).

Started 2026-12-04. Built and verified on 2026-12-07. Design: [ADR-0006](adr/0006-orchestration-engine.md) (PostgreSQL engine, the client's decision). Report: [phase-3-report.md](reports/phase-3-report.md).

Exit criterion: *a published workflow can be scheduled, persisted, dispatched and tracked through a durable lifecycle. Restarting the orchestration service must not silently lose execution state.* Met: every part is VERIFIED below, and the restart was VERIFIED with a real process kill on the live stack.

Live stack for this phase: Windows 11, Docker Desktop (PostgreSQL 18.7, Keycloak), backend via `bootRun` with JDK 25, frontend via Vite.

| Item | Evidence |
|---|---|
| Durable executions by deterministic replay of the shared `WorkflowInterpreter` (ADR-0006 §2). Steps, logs, waits and transitions are written in one transaction. | VERIFIED: `DurableReplayTests` (10 tests, including a differential test showing executions match debug runs) and `OrchestrationIT` |
| Lifecycle: CREATED → VALIDATING → QUEUED → DISPATCHED → RUNNING → terminal. Every transition is checked against the transition table, stored in `execution_transition` and audited. | VERIFIED: `OrchestrationIT.manualExecutionRunsThroughTheLifecycle…`. In the browser, the Lifecycle tab of a live execution showed all 8 transitions. |
| Manual start with `Idempotency-Key` (same key and body → same execution, 200; different body → 422). Re-run. | VERIFIED: `OrchestrationIT`. In the browser, the Run dialog started "Vendor invoice matching" v1 → SUCCEEDED, total 200. |
| Validation before queueing (inputs, retired version, archived environment, runner roles, design-only activities) → FAILED with `ValidationFailed`. Viewers cannot start executions (403). | VERIFIED: `OrchestrationIT.invalidInputsFailValidation…` covers inputs and the 403. The other validation checks are INFERRED from code. |
| Durable timers (Delay) and Human approvals: inbox filtered by approver role, decisions with comments, audit `APPROVAL_DECIDED`, approval notification to role holders | VERIFIED: `OrchestrationIT.timersAndApprovalsAreDurableWaits`. In the browser, approved "Release payment of 4800" → SUCCEEDED, `released: true`. |
| Pause, resume, cancel | VERIFIED: `OrchestrationIT.pauseResumeAndCancel` |
| Workflow time limit (`timeoutSeconds`) → TIMED_OUT, with a failure notification | VERIFIED: `OrchestrationIT.workflowTimeLimitEndsTheExecution` |
| Engine tasks with `SKIP LOCKED` leases. Node heartbeats. A dead node's leases are taken over. | VERIFIED: `OrchestrationIT.tasksOfADeadEngineNodeAreTakenOver…` (simulated dead node, DISPATCHED execution completes) |
| **Crash recovery on the live stack** | VERIFIED 2026-12-07: "Payment release" was RUNNING with a 20 s timer when the backend was killed (`taskkill /F`). After the restart, the new node resolved the timer, moved the execution to WAITING_FOR_APPROVAL, and the approval completed it. Nothing was lost or duplicated: 5 steps, 2 waits, 8 transitions. |
| Work queues: concurrency limit, priority, retry with exponential backoff, DEAD_LETTER, `Business*` errors → FAILED with no retry, duplicate reference → 409, requeue, cancel, item history | VERIFIED: `OrchestrationIT.workQueueRunsItems…`. The queue pages were checked in the browser (OBSERVED: list and detail render; the item flow was exercised through the API). |
| Schedules: cron (5 or 6 fields) in an IANA time zone, one-time, excluded dates (SKIPPED_CALENDAR), missed fire skipped (`SKIP`), enable and disable, cron preview, idempotent fire keys | VERIFIED: `OrchestrationIT.schedulesFireOnce…` |
| Completion triggers with an upstream argument; chains stop at depth 10 | VERIFIED: `OrchestrationIT.completionTriggersChain…` |
| Tenant isolation and RLS on all 13 new tables | VERIFIED: `OrchestrationIT.executionsAndQueuesAreIsolatedBetweenTenants` |
| Notifications: FAILED and TIMED_OUT (warning), NEEDS_REVIEW and UNKNOWN (critical) to the run-as member; approvals to role holders | VERIFIED for TIMED_OUT and approvals. The others are INFERRED (same listener). |
| UI: Executions list and detail (steps, logs, lifecycle, waits, actions), Approvals inbox with count badge, Work queues, triggers panel and Run dialog on the automation page, execution figures on the dashboard | VERIFIED in the browser for the run, approval and execution detail. OBSERVED for queues and triggers. `tsc` clean, oxlint clean, vitest 19/19. |

**Test totals:** backend 79/79 (including `ModularityTests`, 10 `OrchestrationIT` and 10 `DurableReplayTests`), against real PostgreSQL 18.7 via Testcontainers. Frontend 19/19.

### Not covered, or known limitations

- **No external side effects yet,** so `COMPENSATING` and `UNKNOWN` are never entered, and there is no compensation or external reconciliation. These arrive with workers (Phase 4) and connectors (Phase 5).
- **API request** is still design-only: executions that use it fail validation with an explanation.
- **Not tested automatically:** the `RUN_ONCE` misfire policy, losing `execution:run` before a fire, DST transitions, the engine giving up after 8 failed advances (→ NEEDS_REVIEW), and the definition-hash check. These are INFERRED from code.
- **Pause** stops advancing. Timers that come due during a pause resolve on resume, and the workflow time limit keeps counting while paused.
- **Engine retries** do not show `RETRYING`; it is used only for sub-workflow retry backoff.
- **No 1,000-wait limit** separate from the 50,000-step limit per replay.
- **Idempotency-Key** is implemented for starting executions only. Work items use the business reference for deduplication.
- **Notifications** are sent only for failures and approvals, not for successes.
- **Replay cost not measured;** there is no performance report for this phase.
- **No automated end-to-end UI tests** (Playwright is still planned).

## Phase 4 — Digital Workforce and Automation Runtime: approved

Approved by the client on 2026-12-22 ("Approve Phase 4"), on the Python version. Started 2026-12-07. Design: [ADR-0007](adr/0007-workers-and-browser-runtime.md), [ADR-0008](adr/0008-credentials-and-api-runtime.md), [ADR-0010](adr/0010-windows-desktop-automation.md).

| Item | State |
|---|---|
| Workers, registration, health, pools, quarantine, leases, evidence, browser automation | Built in Python; evidence below |
| Credentials: API and page, values in Vault | VERIFIED: `test_credentials.py` against a real Vault; a credential was created through the page on the live stack |
| Credentials used by a worker | VERIFIED: only for a running task of that worker that refers to it; every use is audited |
| API requests | VERIFIED: `test_api_request.py`, `test_credentials.py` and live |
| Browser sign-in, uploads, downloads | VERIFIED: `test_browser.py`; sign-in also live. Downloads record name, size and SHA-256 only |
| Attended Windows desktop automation | VERIFIED: `test_desktop.py` on a real Windows Forms application, and live. Unattended: not offered, not tested |
| Exit criterion | VERIFIED live on 2026-12-22 with one workflow using all three. See the [Phase 4 report](reports/phase-4-report.md) |

Automated tests: backend 820, worker 51, frontend 22.

## Migration to Python: parity reached

Client decision of 2026-12-22 ([ADR-0009](adr/0009-migration-to-python.md)). Checked on 2026-12-22 on Windows 11 with Docker Desktop, on the database the Java backend had filled. Phases 1-3 were approved on the Java version; Phase 4 was approved on the Python version.

| Item | Evidence |
|---|---|
| All Java backend and worker tests ported | VERIFIED: at that point backend 803 test cases (parametrized comparisons with recorded Java answers included), worker 13; real PostgreSQL 18.7, Vault 2.2.2 and Chrome |
| Existing database taken over | VERIFIED: V5 applied on top of the V1-V4 Flyway had applied; 4 published versions and 4 drafts give the hashes Java stored; the audit chain begun by Java verifies with the entries added by Python |
| API with Keycloak tokens | VERIFIED: `scripts/api-smoke-test.sh`, all checks. The script was outdated since Phase 2 (publishing needs a saved draft) and was corrected. |
| Unchanged frontend | VERIFIED: vitest 19/19. OBSERVED in the browser: sign-in, dashboard, executions, approvals, queues, workers, environments, access, audit, configuration, automations and the Studio load, with no failed request. Editing was not clicked through. |
| Browser task on a real worker | VERIFIED: the worker registered under Java ran "Supplier registration (browser)" in Chrome, `VEN-6187`, with screenshot and log as evidence |
| Backend killed while a timer was pending | VERIFIED: "Payment release" continued after the restart, was approved and SUCCEEDED; 2 waits, 8 transitions |
| Worker killed during a task | VERIFIED: the execution ended as UNKNOWN 59 s later, with the reason |
| Continuous integration for the Python code | VERIFIED: [run 51117090457](https://github.com/harshavardhansu/studio-automation/actions/runs/51117090457) on 2026-12-22, backend 820 and worker 50 passed, none skipped |
| Performance compared with Java | UNKNOWN: not measured |

## Phase 5 — Enterprise Connectors and Integration Platform: approved

Approved by the client on 2026-12-26 ("Yes I approve"). Built 2026-12-22 to 2026-12-23. Design: [ADR-0011](adr/0011-connector-framework.md). Evidence and open points: [Phase 5 report](reports/phase-5-report.md). The exit criterion is met against test servers.

| Item | State |
|---|---|
| Connector framework, connections, tests and monitoring, Connections page | VERIFIED: `test_connections.py`, `test_connector_contract.py` and live |
| SQL connector | VERIFIED for PostgreSQL, SQL Server 2022, MySQL 8.4 and, since 2026-12-25, MariaDB 11.8 (MySQL and MariaDB in CI only) |
| Email connector (SMTP, IMAP) | VERIFIED against a test server, since 2026-12-25 also over TLS and STARTTLS |
| SFTP connector | VERIFIED against OpenSSH 10.3 and live. Design: [ADR-0013](adr/0013-sftp-connector.md) |
| OAuth2 credentials (secret or certificate) and the Microsoft 365 connector | SIMULATED: tested against a stand-in only. Design: [ADR-0012](adr/0012-oauth2-and-microsoft-365.md); to finish: [setup guide and checklist](operations/microsoft-365.md) |
| Further connectors | Not built |

## Phase 6 — AI, Agents and Document Processing: approved

Approved by the client on 2026-12-26 ("Yes I approve"). Built 2026-12-23 to 2026-12-24. Design: [ADR-0014](adr/0014-ai-models-agents-assistants.md), [ADR-0015](adr/0015-documents.md). Evidence and open points: [Phase 6 report](reports/phase-6-report.md). The exit criterion is met in a controlled environment.

| Item | State |
|---|---|
| AI connector with an OpenAI-compatible server | VERIFIED: Qwen2.5 1.5B on llama.cpp, in tests and live |
| AI connector with Claude | SIMULATED: tested against a stand-in only. To finish: [guide](operations/ai-models.md) and an API key |
| AI agent activity with approvals | VERIFIED: `test_agents.py` and live |
| Assistants | VERIFIED: `test_assistants.py`; failure analyst also live. Quality of drafts and reviews: UNVERIFIED |
| Documents: reading, review, history, comparison, accuracy | VERIFIED: `test_documents.py` and live, with generated documents in English |

## Phase 7 — Automation Anywhere Migration Platform: approved

Approved by the client on 2026-12-26 ("Yes I approve"). Built 2026-12-24. Design: [ADR-0016](adr/0016-automation-anywhere-migration.md). Evidence and open points: [Phase 7 report](reports/phase-7-report.md). The exit criterion is met with public example bots; none of the client's bots has been migrated yet.

| Item | State |
|---|---|
| Import, inventory, compatibility, conversion | VERIFIED: `test_migration_conversion.py` with the vendor's own example bots, and live |
| Tests, acceptance, cutover, rollback | VERIFIED: `test_migration.py` and live |
| Migrated bots on a real worker | VERIFIED live: a form filled in with 70 of 70 fields right, an Excel file with all 390 rows |
| Side-by-side run with the original in a Control Room | UNVERIFIED: no access to one |
| Files and Excel connector, browsers that stay open | VERIFIED: `test_connector_files.py`, `test_browser.py` and live |

## Phase 8 — Governance, Observability and Business Insights: approved

Approved by the client on 2026-12-26 ("Yes I approve"). Built 2026-12-24. Design: [ADR-0017](adr/0017-governance.md), [ADR-0018](adr/0018-monitoring-insights-telemetry.md). Evidence and open points: [Phase 8 report](reports/phase-8-report.md). The exit criterion is met on the live stack; the threat model and the scans follow with the security tests of Phase 9.

| Item | State |
|---|---|
| Releases, rules of environments, rollback, emergency stop | VERIFIED: `test_governance.py` and live |
| Access reviews, audit search and export | VERIFIED: `test_governance.py`. Completing a review: not done live |
| Alerts, service levels, evidence package | VERIFIED: `test_operations.py` and live |
| Retention | VERIFIED: `test_operations.py`. Live there was nothing old enough to delete |
| Insights: measured, calculated and estimated figures | VERIFIED: `test_insights.py`; live compared with direct queries. Savings on real processes: UNKNOWN |
| Traces, metrics, structured logs, limits | VERIFIED: `test_telemetry.py`, and live with Jaeger |

## Phase 9 — Enterprise Hardening, Marketplace and Production Readiness: approved

Approved by the client on 2026-12-26 ("Yes I approve"). Built 2026-12-24 to 2026-12-25. Design: [ADR-0019](adr/0019-packages-and-extensions.md), [ADR-0020](adr/0020-resilience.md). Evidence and open points: [Phase 9 report](reports/phase-9-report.md). **Assessment: ready for a pilot in a test environment, not for production.**

| Item | State |
|---|---|
| The twelve points of the final acceptance, on the production installation | VERIFIED: `e2e/test_acceptance.py` in Chrome, Edge and Firefox, with limits named in the report |
| Marketplace: templates, signed packages, versions, updates | VERIFIED: `test_packages.py`, live, and in the browser with a package from another company (`e2e/test_acceptance.py`) |
| Connectors from others, on platform and worker | VERIFIED: `test_extensions.py` and live |
| Resting connections, limit for open executions | VERIFIED: `test_resilience.py` and live |
| Performance, bursts, endurance, killed servers, database outage | VERIFIED on one laptop and, without endurance, on a small Linux machine: [performance report](reports/performance-report.md) |
| Installation on one host, backup and restore | VERIFIED: `e2e/test_acceptance.py`, on Windows with Docker Desktop and on Linux. The client's servers: UNVERIFIED |
| Rights of every endpoint, scans of libraries, images, secrets and code | VERIFIED: [security report](reports/security-report.md) |
| Penetration test | NOT DONE: needs an independent specialist |
| High availability across several hosts | Not built |
| Guides, runbooks, plan for pilot and training | Written. Nobody outside the developers has used them yet |
