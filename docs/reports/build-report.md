# STUDIO AUTOMATION: build report for Phases 1 to 3

> This report describes the Java version. Backend and worker were migrated to Python on 2026-12-22 ([ADR-0009](../adr/0009-migration-to-python.md)), so file paths and commands below apply up to commit `86c87dc`. To run the platform today, see the [README](../../README.md).

- **Date:** 2026-12-07 (first edition 2026-12-04, covering Phases 1 and 2)
- **Covers:**
  - Phase 1: Platform Foundation and Control Center
  - Phase 2: Studio Workflow Designer
  - Phase 3: Orchestration Engine and Execution Management
- **Status:** all three phases built, verified and approved by the client. Phases 1 and 2 were approved on 2026-12-04, Phase 3 on 2026-12-07.
- **Repository:** `studio-automation` (branch `main`)
  - CI was green on the Phase 1 and 2 commits.
  - The Phase 3 commit (`e7e7967`) has not been pushed, so CI has not run on it yet. The same backend and frontend checks pass locally.
- **Phase reports:** [Phase 3 report](phase-3-report.md), which has the full detail of the crash-recovery test

This report summarises everything built so far, how it was verified, and what is deliberately not built yet. The item-by-item evidence log is in [implementation-status.md](../implementation-status.md). Design decisions are in the [ADRs](../adr/).

Evidence classes follow the [engineering conventions](../engineering/conventions.md#evidence-classification):

| Class | Meaning |
|---|---|
| **VERIFIED** | Proven by an automated test against real infrastructure, or exercised end to end on the live stack and checked. |
| **OBSERVED** | Seen working, but not through the normal user path or not checked in full. |
| **INFERRED** | Follows from the code, but no test or live check proves it. |
| **SIMULATED** | Behaviour imitated rather than real; always stated as such. |
| **UNVERIFIED / UNKNOWN** | Not yet proven, or not decided. |

---

## 1. Summary

| | Phase 1 | Phase 2 | Phase 3 |
|---|---|---|---|
| **Goal** | Platform foundation, identity and access, Control Center | Visual workflow designer and a canonical workflow definition | Durable executions, approvals, work queues and triggers |
| **Exit criterion** | An authorized user can log in, access permitted workspaces, create and manage automation records, manage environments and view persisted information through the real backend and database. | A user can visually create a workflow, configure activities, validate it, save it, reload it and publish a version that the backend can interpret, using one versioned definition shared by the Studio and the execution engine. | A published workflow can be scheduled, persisted, dispatched and tracked through a durable lifecycle. Restarting the orchestration service must not silently lose execution state. |
| **Result** | Met: all criteria VERIFIED | Met: all criteria VERIFIED | Met: all criteria VERIFIED, including a real process kill and restart |
| **Approval** | 2026-12-04 | 2026-12-04 | 2026-12-07 |
| **Commits** | `0d2cc36` → `153314d` | `b0f0a6a`, `0b395a2`, `a473ee3`, `babb1eb` | `e7e7967` |

**Scale at the end of Phase 3:**

- **Backend:** 9 modules (`orchestration` is new), 32 database tables, 3 migrations. Phase 2 ended with 64 REST endpoints; Phase 3 added 30.
- **Tests:** 79 backend tests against real PostgreSQL 18.7 and 19 frontend tests. The 20-check API smoke test from Phase 1 was not re-run in Phase 3.

---

## 2. Architecture

```
Browser (React SPA: Control Center + Studio)
        │  OIDC Authorization Code + PKCE (Keycloak)
        │  REST /api/v1, bearer access token
        ▼
Spring Boot 4 modular monolith (Java 25)
  identity · tenancy/access · controlcenter · configuration
  notification · audit · workflow · orchestration · shared
  └─ engine nodes: virtual-thread loop, leased engine tasks, heartbeats
        │  JdbcClient, explicit SQL, restricted DB role
        ▼
PostgreSQL 18 (Flyway migrations, row-level security, append-only hash-chained audit,
               execution state, waits, queues, triggers, engine tasks)
```

| Concern | Choice | Record |
|---|---|---|
| Backend | Java 25, Spring Boot 4.2, Gradle (Kotlin DSL) | [ADR-0002](../adr/0002-technology-stack.md) |
| Structure | One deployable modular monolith; Spring Modulith enforces module boundaries in every build | [ADR-0003](../adr/0003-modular-monolith.md) |
| Data access | `JdbcClient` with explicit SQL; optimistic concurrency through a `version` column | [ADR-0004](../adr/0004-data-access-and-tenant-isolation.md) |
| Database | PostgreSQL 18, Flyway, row-level security, composite tenant foreign keys | [ADR-0004](../adr/0004-data-access-and-tenant-isolation.md) |
| Identity | Keycloak (OIDC); authorization enforced inside the platform | [ADR-0002](../adr/0002-technology-stack.md) |
| Frontend | React 19, TypeScript, Vite, Mantine 9, TanStack Query, React Router; React Flow for the Studio canvas | [ADR-0002](../adr/0002-technology-stack.md) |
| Workflows | Canonical JSON definition (schema `1.0`), CEL expressions, immutable published versions | [ADR-0005](../adr/0005-workflow-definition-and-expressions.md) |
| Orchestration | PostgreSQL engine: deterministic replay, durable waits, `SKIP LOCKED` leases (no Temporal) | [ADR-0006](../adr/0006-orchestration-engine.md) |
| API | REST `/api/v1`, OpenAPI at `/api/docs`, RFC 9457 Problem Details | [conventions](../engineering/conventions.md) |
| CI | GitHub Actions: backend build with Testcontainers; frontend typecheck, lint, tests, build | `.github/workflows/ci.yml` |

**Backend modules** (`com.studioautomation.platform.*`):

| Module | Responsibility |
|---|---|
| `identity` | Users, organizations, tenants, membership, groups, roles, permissions, role assignments, platform administration |
| `controlcenter` | Workspaces, projects, environments, automations, version registry, dashboard, and the Studio API (drafts, validation, debug runs, publishing) |
| `workflow` | The canonical workflow definition shared by the Studio and the engine: model, activity catalog, validator, CEL expression engine, interpreter (debug runs and, through `ExecutionHost`, durable executions), diff. It has no database and no web layer. |
| `orchestration` | Executions, durable waits, Human approvals, work queues, triggers, idempotency keys, and the engine itself |
| `configuration` | Configuration entries with per-environment overrides |
| `notification` | In-app notifications |
| `audit` | Append-only, hash-chained audit events and chain verification |
| `shared` | Error handling, HTTP security and cross-cutting foundations |

---

## 3. Phase 1: Platform Foundation and Control Center

### 3.1 Engineering foundation

- **Repository layout:** `backend/`, `frontend/`, `infra/` (PostgreSQL init and the Keycloak dev realm), `scripts/`, `docs/`.
- **Configuration:** every environment-specific or sensitive value comes from an environment variable. No secrets are in the repository. `.env` is git-ignored.
- **Coding standards and API conventions:** [docs/engineering/conventions.md](../engineering/conventions.md).
- **Errors:** RFC 9457 Problem Details with an `errorId` for every server error, plus field-level validation errors.
- **Logging:** structured logs with Spring Boot Actuator health endpoints.
- **Migrations:** Flyway, run as the schema owner. The application connects with a separate restricted role.
- **CI:** GitHub Actions on every push.
- **ADRs:** 0001 to 0004 written in Phase 1; 0005 in Phase 2.

### 3.2 Identity and access management

- **Sign-in:** Keycloak OIDC with Authorization Code + PKCE. Sign-out ends the identity-provider session.
- **Access tokens:** validated for issuer, signature and audience (`studio-api`).
- **Controlled provisioning:** there is no self-registration. Platform administrators create organizations and tenants, and tenant administrators add members. On first sign-in, a provisioned identity is linked by its verified email.
- **Organizations and tenants:** created, suspended and reactivated by platform administrators. Platform administrators have **no** implicit access to tenant data.
- **Users and groups:** add members, disable and re-enable them; create groups and manage their membership.
- **Roles and permissions:**
  - 15 permissions, for example `workspace:read`, `automation:manage`, `audit:read` and `config:manage`.
  - Four built-in roles: Tenant Administrator, Automation Developer, Viewer and Auditor. Custom roles can be added.
  - A role can be assigned to a user or a group, tenant-wide or for one workspace.
  - Every tenant always keeps at least one administrator.
- **SSO and MFA readiness:** both are delegated to Keycloak (federation, MFA policies). They are not configured beyond the dev realm (UNVERIFIED for production).
- **Access audit:** sign-ins, provisioning, role changes and access denials are audited.

### 3.3 Control Center (web UI and API)

| Area | What it does |
|---|---|
| Dashboard | Counts of workspaces, automations, published versions and so on, limited to what the user may see. The execution panel states that execution arrives in Phase 3 and shows no invented data. |
| Workspaces and projects | Create, edit, archive; workspace-scoped permissions |
| Automation inventory | Create, edit, search, filter and archive automations, with metadata (owner, criticality, tags and so on) |
| Version registry | List and retire versions. Since Phase 2, versions are created only by publishing from the Studio. |
| Environments | DEVELOPMENT / TEST / STAGING / PRODUCTION; an environment's type cannot change |
| Users and access | Members, groups, roles, role assignments |
| Configuration | JSON configuration entries with per-environment overrides. Secret-like keys are rejected, and values are limited to 16 KB. |
| Notifications | List, unread count, mark one or all as read (for example, "role assigned") |
| Audit history | Filterable audit log with before/after details, and chain verification |
| Platform administration | Organizations and tenants (platform administrators only) |

### 3.4 Data foundation and tenant isolation

**Tables (V1):**

- `organization`, `tenant`, `app_user`, `tenant_membership`
- `permission`, `role`, `role_permission`, `role_assignment`, `user_group`, `group_member`
- `workspace`, `project`, `environment`
- `automation`, `automation_version`
- `configuration_entry`, `notification`, `audit_event`

**Tenant isolation has four independent layers** (ADR-0004):

1. **Request:** the caller's active membership is checked before the tenant is bound to the request. Non-members get 404, so a tenant's existence isn't revealed.
2. **Query:** every query filters by `tenant_id` explicitly.
3. **Database:** row-level security on every tenant-owned table. The application role cannot bypass it, and the backend refuses to start if it could.
4. **Schema:** composite `(tenant_id, …)` foreign keys, so no row can reference another tenant's row.

**Audit integrity:**

- Triggers block update, delete and truncate on audit events.
- Each event carries a SHA-256 hash of its content and the previous event's hash. There is one chain per tenant plus one for the platform, and both can be verified.

**Constraints and indexes:** check constraints, unique keys and indexes on every lookup path. Optimistic concurrency returns 409 on a stale write.

**Backup and recovery:** `scripts/db-backup.sh` and `scripts/db-restore-check.sh`, documented in [backup-and-recovery.md](../operations/backup-and-recovery.md). VERIFIED on the live stack, including detecting data that changed after the backup.

### 3.5 Phase 1 verification

- **VERIFIED by tests:** `IdentityAndAccessIT`, `ControlCenterIT`, `AuditAndConfigurationIT`, `TenantIsolationIT`, `ApiConventionsTests`, `ModularityTests` (32 backend tests at the end of Phase 1).
- **VERIFIED by the API smoke test:** `scripts/api-smoke-test.sh`, 20 checks (token audience, provisioning, permissions and so on).
- **VERIFIED in the browser on the live stack:**
  - Sign-in as the tenant admin, a developer and the platform admin.
  - A workspace-scoped developer sees only their workspace.
  - Created a tenant, a workspace, a project and an automation.
  - A secret-like configuration key was rejected.
  - Both audit chains verified intact.

---

## 4. Phase 2: Studio Workflow Designer

### 4.1 Canonical workflow definition (backend `workflow` module)

**Schema `1.0`.** A definition contains:

- metadata and description;
- arguments (IN / OUT / IN_OUT, with types, defaults, required flags and constraint expressions);
- variables, configuration parameters, and credentials (declared by name only);
- nodes, connections from named output ports, and per-activity error policies (retry with backoff, timeout);
- settings (workflow timeout, runner roles) and canvas layout.

**Canonical form and hash:** sorted, normalised JSON with a SHA-256 hash. The hash identifies the content. It is used to detect "nothing to publish", in version comparison, and (in Phase 3) to check that the engine runs exactly the published content.

**Graph model:**

- A flowchart in which loop bodies, Parallel branches and Try/Catch are **regions**, owned by their activity.
- The graph must be acyclic. Loops exist only as loop activities, which keeps execution deterministic.

**Data types:** STRING, INTEGER, NUMBER, BOOLEAN, LIST, OBJECT, ANY.

**Expressions:** CEL (Common Expression Language).

- Sandboxed, side-effect free and type-checked against the declared variables.
- Limited to 4,000 characters and 10,000 comprehension iterations.
- Configuration parameters are available as `params.<name>`.

**Limits:** 1 MB and 500 activities per definition, 50 Switch cases, 10 Parallel branches.

**Validation** runs on the server. It reports:

- graph errors: missing Start, cycles, unreachable activities, dangling or unconnected ports, region crossing;
- type errors and expression errors;
- unknown variables, configuration keys, credentials and roles;
- sub-workflow contract mismatches;
- conflicting writes inside Parallel branches;
- missing outputs.

Every issue has a code, a message and the node it belongs to.

**Version comparison:** a structural diff (added, removed and changed nodes, connections, arguments and settings) plus the hashes of both versions.

### 4.2 Activity catalog

| Category | Activities | Runs in Phase 2 debug? |
|---|---|---|
| Flow | Start, End (output mapping), Delay | Yes |
| Data | Assign (multiple assignments), Log | Yes |
| Control | If / else, Switch, Parallel | Yes |
| Loops | For each, While | Yes |
| Error handling | Try / catch, Throw | Yes |
| Reuse | Run sub-workflow (pinned to a published version, with contract-checked input and output mappings) | Yes |
| Integration | API request | **Design only**: runs in Phase 4 |
| People | Human approval | **Design only**: runs in Phase 3 |

Browser actions (Phase 4) and document processing (Phase 6) are not in the catalog yet. The spec says to add activities as they can really run, and a placeholder would suggest capability that doesn't exist.

### 4.3 Studio API

All under `/api/v1/tenants/{tenantId}`:

| Endpoint | Purpose |
|---|---|
| `GET /studio/catalog` | Activity catalog, data types and limits. The Studio renders its palette from this. |
| `GET` / `PUT /automations/{id}/workflow` | Load and save the draft. Saving uses optimistic concurrency, and an invalid draft can still be saved. |
| `POST …/workflow/validate` | Validate any definition |
| `POST …/workflow/debug-runs` | In-memory debug run: inputs, environment, breakpoints |
| `GET …/workflow/compare?from=&to=` | Compare draft and versions |
| `GET …/workflow/export?source=` | Download a definition as `<name>-<draft\|vN>.workflow.json` |
| `POST /automations/{id}/versions` | Publish the saved draft as a new immutable version |
| `GET /automations/{id}/versions/{versionId}` | A published version with its definition |

**Database changes (V2):**

- `automation_version` gains `schema_version`, `definition` (jsonb) and `definition_hash`.
- A trigger rejects any change to a published definition, any change to a version's identity, and reactivating a retired version.
- The application role cannot delete versions.
- New table `workflow_draft`, with row-level security and optimistic concurrency.

### 4.4 Studio user interface

- **Canvas:**
  - Add activities from the palette (drag and drop or double-click); new activities are placed clear of existing ones.
  - Move and delete activities, and connect named ports. Region edges are dashed and labelled.
  - Zoom, pan, minimap and fit-to-view.
- **Properties panels:**
  - A typed editor per activity, with expression inputs and variable pickers.
  - Sub-workflow mapping driven by the called workflow's contract.
  - Error policy editor.
- **Workflow properties:** Arguments, Variables (variables, parameters, credentials) and General (description, timeout, runner roles).
- **Validation:** live, debounced. Error and warning badges on nodes, a Problems panel, and a click on an issue jumps to its node.
- **Save and reload:** Save button and Cmd/Ctrl+S, status badges ("Unsaved changes", "Saved", "Same as v2", "Valid"), and a guard against leaving with unsaved changes.
- **Debug panel:**
  - Typed inputs, an environment choice, Run / Continue / Clear and breakpoints.
  - A step table with loop-iteration context.
  - Variable inspection at each step, outputs and logs.
  - Node-level status shown on the canvas.
- **Versions:**
  - Publish with change notes; the Publish button is disabled when nothing changed.
  - Read-only view of any published version, and "Copy into draft".
  - Compare dialog.
- **Import and export:** export a JSON file; import with format checks and readable errors.
- **Permissions:** only users with `automation:manage` on the workspace can edit. Everyone else sees the read-only Studio.

### 4.5 Phase 2 verification

- **VERIFIED by tests:**
  - `WorkflowValidatorTests`, `WorkflowInterpreterTests`, `DefinitionDiffTests`.
  - `StudioIT`, which covers: drafts and conflicts, publishing (422 / 201 / 409), immutability and delete denial in the database, compare, export, debug runs with configuration and environment overrides, breakpoints, sub-workflows, viewer 403s, cross-tenant 404 and audit entries.
  - 19 frontend unit tests.
- **VERIFIED in the browser on the live stack** (workflow "Vendor invoice matching"):
  - Built a For each over `invoices` with `sum = sum + double(invoice.amount)` and End output `total = sum`.
  - Validation went from errors to "Valid"; the workflow was saved and reloaded.
  - A debug run paused at the Assign breakpoint once per item and completed with `total = 30.5`.
  - A bad input failed cleanly with the expression error shown on the step.
  - Published v2; compared v2 with an edited draft.
  - Export and import worked, and a malformed import was rejected.
  - Read-only version view; "Copy into draft" produced the same canonical hash as v2.
- **VERIFIED in the live database:** v2 is stored with schema `1.0` and its hash, and a direct `UPDATE` of its definition was rejected by the trigger.
- **OBSERVED:** palette drag-and-drop, exercised with a scripted drop event because the browser tool can't perform a native drag.

**Bugs found during the walkthrough and fixed before approval:**

- Ports couldn't be connected while a neighbouring node was selected.
- Edges were nearly invisible in dark mode.
- New nodes could overlap tall nodes.
- A failed debug run crashed the page.
- An error in any page blanked the whole app; pages now show an error panel.

---

## 5. Phase 3: Orchestration Engine and Execution Management

Full detail, including the crash-recovery timeline, is in the [Phase 3 report](phase-3-report.md). The design is [ADR-0006](../adr/0006-orchestration-engine.md), whose implementation notes list where the build differs from the design.

### 5.1 Engine

- **Choice:** a PostgreSQL engine rather than Temporal. This was the client's decision, made because it adds no infrastructure and execution state stays under the same RLS, audit chain and backup.
- **Durable replay:**
  - Each advance replays the published definition through the same `WorkflowInterpreter` that Studio debug runs use, so the two cannot drift. A differential test checks this.
  - Timers (Delay, retry backoff), Human approvals and deadlines are persisted **waits** with structural keys.
  - One transaction holds the execution row lock and writes the steps, logs, waits, transition and audit record together.
- **Soundness rules:**
  - The definition hash is checked before each replay.
  - Configuration and sub-workflow versions are memoized in the execution's snapshot.
  - Waits the replay no longer asks for are cancelled.
  - If a replay asks for a wait that was already cancelled (non-determinism), the execution goes to `NEEDS_REVIEW`.
- **Limits per replay:** 50,000 steps, 30 seconds of CPU and 5 sub-workflow levels.
- **Engine nodes:**
  - Each node registers itself and sends heartbeats.
  - A virtual-thread loop claims due `engine_task` rows with `FOR UPDATE SKIP LOCKED` and time-limited leases. Task kinds: advance, timeout, dispatch queue, fire trigger.
  - Leases of dead nodes are released.
  - Failed advances are retried with backoff (capped at 5 minutes). After 8 failures the execution goes to `NEEDS_REVIEW`.
  - All engine time comes from an injected `Clock`.

### 5.2 Execution lifecycle and management

- **States:** `CREATED → VALIDATING → QUEUED → DISPATCHED → RUNNING`, then `WAITING_FOR_APPROVAL` / `RETRYING` while suspended, then a terminal state: `SUCCEEDED`, `FAILED`, `CANCELLED`, `TIMED_OUT` or `NEEDS_REVIEW`.
  - Every transition is checked against the transition table, stored in `execution_transition` and audited.
  - `COMPENSATING` and `UNKNOWN` are defined but not entered yet (see section 8).
- **Validation before queueing:** inputs, version and environment status, `execution:run`, runner roles, and activities that are design-only. A failure ends the execution as `FAILED` with `ValidationFailed`.
- **Actions:**
  - Start with an `Idempotency-Key`: the same key and body return the same execution; a different body gets 422.
  - Re-run, cancel, pause and resume.
  - Workflow time limit (`timeoutSeconds`), which ends the execution as `TIMED_OUT`.
- **Human approvals:** an inbox filtered by approver role, decisions with comments, audit `APPROVAL_DECIDED`, and notifications to role holders.
- **Notifications:** sent to the run-as member for `FAILED` and `TIMED_OUT` (warning) and for `NEEDS_REVIEW` and `UNKNOWN` (critical).

### 5.3 Work queues

- **Queues:** each belongs to a workspace, is bound to an automation version, and is ACTIVE, PAUSED or ARCHIVED.
- **Work items:** a JSON payload, a priority and an optional business reference. A reference is accepted once per queue; a duplicate gets 409.
- **Dispatch:** highest priority first, within the queue's concurrency limit.
- **Outcomes:**
  - Success stores the outputs on the item.
  - Failures retry with exponential backoff, then go to `DEAD_LETTER`.
  - `Business*` and `ValidationFailed` errors go straight to `FAILED`, with no retry.
  - `NEEDS_REVIEW` goes to `DEAD_LETTER` and is never retried automatically.
- **Management:** requeue and cancel. Every change is recorded in `work_item_event`.

### 5.4 Triggers

- **Schedules:**
  - Recurring cron (5 or 6 fields) in an IANA time zone, or one-time.
  - Optional start and end dates, and excluded calendar dates.
  - Misfire policy `SKIP` or `RUN_ONCE`, with a 60-second grace period.
  - Enable and disable, and a cron preview of upcoming fire times.
- **Completion triggers:** start an automation when another one ends in chosen statuses, optionally passing the upstream execution into an argument. Chains stop at depth 10.
- **Safety:**
  - Every fire has a unique trigger key, so it creates at most one execution.
  - Versions are pinned.
  - The owner's `execution:run` is re-checked at every fire.
  - Every fire is recorded as a `trigger_event`.

### 5.5 Data (V3)

13 tables:

- `engine_node`, `engine_task`
- `execution`, `execution_transition`, `execution_step`, `execution_log`, `execution_wait`
- `work_queue`, `work_item`, `work_item_event`
- `automation_trigger`, `trigger_event`, `idempotency_key`

All tenant-owned tables are under RLS and composite tenant foreign keys. `engine_node` and `engine_task` are platform tables with no business data, and the engine processes each task inside that task's tenant context.

### 5.6 User interface

- **Executions:** a list with status filters, and a detail page with steps, logs, lifecycle, waits and actions.
- **Run dialog:** version, environment, priority, and inputs prefilled from the IN arguments. It sends an idempotency key.
- **Approvals inbox:** with a count badge in the navigation.
- **Work queues:** a list and a detail page.
- **Triggers panel and Run button:** on the automation page.
- **Dashboard:** execution figures, which replace the Phase 1 placeholder.

### 5.7 Phase 3 verification

- **VERIFIED by tests:**
  - `DurableReplayTests` (10), covering replay semantics, parallel waits, loop keys, approvals, sub-workflow retries, deadlines, and a differential test against debug runs.
  - `OrchestrationIT` (10), covering:
    - the lifecycle with idempotency, re-runs and audit;
    - validation and viewer 403;
    - durable timers and approvals;
    - pause, resume and cancel;
    - time limits;
    - dead-node lease takeover;
    - work queues;
    - schedules;
    - completion chains;
    - tenant isolation with RLS.
  - Backend total: 79/79. Frontend: `tsc`, oxlint and vitest 19/19.
- **VERIFIED on the live stack:**
  - A "Vendor invoice matching" run completed with `total 200`.
  - **Crash recovery:** "Payment release" was RUNNING with a 20-second timer when the backend was killed with `taskkill /F`. After the restart, the new engine node resolved the overdue timer and moved the execution to `WAITING_FOR_APPROVAL`. The approval was made in the browser, and the execution SUCCEEDED with `released: true`. All 5 steps, 2 waits and 8 transitions were intact, with none lost or duplicated.
- **OBSERVED:** the queue and trigger screens render and work against the API. They were not clicked through in full.
- **INFERRED, built but not tested:**
  - the `RUN_ONCE` misfire policy;
  - an owner losing `execution:run` before a fire;
  - DST transitions;
  - the engine giving up after 8 failures;
  - the definition-hash check at replay.

---

## 6. Security posture so far

| Control | Status |
|---|---|
| Authentication via OIDC (PKCE); token issuer, signature and audience checked | VERIFIED |
| Permission checks on every endpoint; workspace-scoped roles | VERIFIED |
| Tenant isolation in four layers, including PostgreSQL row-level security that the app role cannot bypass | VERIFIED |
| Tamper-evident, append-only audit log with verification | VERIFIED |
| Published workflow versions immutable at the database level | VERIFIED |
| No secrets in the repository, in configuration entries (secret-like keys rejected) or in workflow definitions (credentials by name only) | VERIFIED |
| Sandboxed, bounded expressions (CEL); size limits on definitions | VERIFIED |
| Production identity provider, MFA, SSO federation, TLS, secret store | UNVERIFIED / UNKNOWN: depend on the deployment target |
| Idempotency keys when starting executions; deduplication of work items by business reference | VERIFIED (Phase 3) |
| Execution permissions (`execution:*`, `queue:*`, `trigger:manage`), approver roles, runner roles, trigger owner re-check | VERIFIED, except the trigger owner re-check (INFERRED) |
| Execution state under RLS; the engine works inside each task's tenant context | VERIFIED |
| Every execution transition and approval decision audited | VERIFIED |

---

## 7. Performance notes

- Debug runs of small workflows take about 5–11 ms on the server.
- Debug runs are limited to 2,000 steps, 10 seconds and 5 nested sub-workflow levels.
- Frontend: the main bundle is 845 kB minified (250 kB gzip). The Studio loads as a separate 346 kB chunk (116 kB gzip) only when it is opened.
- Executions: each advance replays the workflow from the start, which is O(steps). Replay cost has not been measured yet; the limits are 50,000 steps and 30 seconds per advance.
- The engine polls every 250 ms and claims up to 20 tasks per batch, processing them in parallel on virtual threads.
- No load testing has been done yet (Phase 9).

---

## 8. What is simulated or not built yet

| Item | Status | Planned |
|---|---|---|
| Workflow execution | Built in Phase 3: durable, stored, crash-safe. It runs inside the control plane; there are no remote workers yet. | Workers: Phase 4 |
| Human approval | Built in Phase 3 | Done |
| Runner roles | Enforced when an execution starts (Phase 3) | Done |
| Credential values | Declared by name only; no vault | Phases 4–5 |
| Compensation, `UNKNOWN` outcomes, external reconciliation | States and transitions exist; nothing enters them, because there are no external side effects yet | Phases 4–5 |
| Engine limitations (see ADR-0006 notes) | Pause defers due timers until resume; engine retries don't show `RETRYING`; no separate 1,000-wait limit | Not scheduled |
| API request activity | Design only | Phase 4 |
| Browser and desktop automation | Not in the palette | Phase 4 |
| Document processing, AI | Not in the palette | Phase 6 |
| Automated end-to-end UI tests (Playwright) | Not built; browser checks were manual | Later phases |
| Real-time collaboration on a draft | Not built; concurrent saves get a 409 conflict | Not scheduled |
| Deployment target, TLS, secret store, recovery objectives | UNKNOWN | To be decided with the client |

---

## 9. How to run it locally

See [local-development.md](../local-development.md). In short:

```bash
docker-compose up -d                    # PostgreSQL 18 + Keycloak (Colima on macOS, Docker Desktop on Windows)
cd backend && ./gradlew bootRun         # API on http://localhost:8080
cd frontend && npm ci && npm run dev    # UI on http://localhost:5173
```

Development users are defined in `infra/keycloak/realm-studio-automation.json`.

On Windows, also:

- set `JAVA_HOME` to JDK 25;
- set `JAVA_TOOL_OPTIONS=-Duser.timezone=Asia/Kolkata` for `bootRun` and Gradle tests. Without it, PostgreSQL rejects the JVM's legacy zone name `Asia/Calcutta`.

The orchestration engine starts with the backend. Set `STUDIO_ENGINE_ENABLED=false` to turn it off.

---

## 10. Next: Phase 4, Digital Workforce and Automation Runtime

Phase 4 adds real execution workers:

- **Worker management:** registration, authentication, identity, capabilities, health, heartbeats, assignment, versions, maintenance, quarantine and logs.
- **Automation types:**
  - Windows desktop automation, evaluating Windows UI Automation;
  - browser automation with Playwright;
  - the API request runtime.
- **Runtime engineering:** secure task delivery, isolation, resource limits, graceful shutdown, crash recovery, packages, logs, result reporting and evidence persistence.
- **Session models:** attended and unattended, implemented only as far as the real Windows session requirements are tested.

Exit criterion: *the platform can dispatch an authorized workflow to a real registered worker, perform a controlled desktop, browser or API operation, verify its outcome and persist execution evidence.*
