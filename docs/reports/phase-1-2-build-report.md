# STUDIO AUTOMATION: build report for Phases 1 and 2

- **Date:** 2026-12-04
- **Covers:** Phase 1 (Platform Foundation and Control Center) and Phase 2 (Studio Workflow Designer)
- **Status:** both phases built, verified and approved by the client on 2026-12-04
- **Repository:** `studio-automation` (branch `main`); CI is green on every commit listed below

This report summarises everything built so far, how it was verified, and what is deliberately not built yet. The item-by-item evidence log is in [implementation-status.md](../implementation-status.md). Design decisions are in the [ADRs](../adr/).

Evidence classes follow the [engineering conventions](../engineering/conventions.md#evidence-classification):

| Class | Meaning |
|---|---|
| **VERIFIED** | Proven by an automated test against real infrastructure, or exercised end to end on the live stack and checked. |
| **OBSERVED** | Seen working, but not through the normal user path or not checked in full. |
| **SIMULATED** | Behaviour imitated rather than real; always stated as such. |
| **UNVERIFIED / UNKNOWN** | Not yet proven, or not decided. |

---

## 1. Summary

| | Phase 1 | Phase 2 |
|---|---|---|
| **Goal** | Platform foundation, identity and access, Control Center | Visual workflow designer and a canonical workflow definition |
| **Exit criterion** | An authorized user can log in, access permitted workspaces, create and manage automation records, manage environments and view persisted information through the real backend and database. | A user can visually create a workflow, configure activities, validate it, save it, reload it and publish a version that the backend can interpret, using one versioned definition shared by the Studio and the execution engine. |
| **Result** | Met: all criteria VERIFIED | Met: all criteria VERIFIED |
| **Approval** | 2026-12-04 | 2026-12-04 |
| **Commits** | `0d2cc36` → `153314d` | `b0f0a6a`, `0b395a2`, `a473ee3`, `babb1eb` |

**Scale at the end of Phase 2:**

- **Backend:** 8 modules, 19 database tables, 2 migrations, 64 REST endpoints.
- **Tests:** 60 backend tests against real PostgreSQL 18.7, 19 frontend tests and a 20-check API smoke test.

---

## 2. Architecture

```
Browser (React SPA: Control Center + Studio)
        │  OIDC Authorization Code + PKCE (Keycloak)
        │  REST /api/v1, bearer access token
        ▼
Spring Boot 4 modular monolith (Java 25)
  identity · tenancy/access · controlcenter · configuration
  notification · audit · workflow · shared
        │  JdbcClient, explicit SQL, restricted DB role
        ▼
PostgreSQL 18 (Flyway migrations, row-level security, append-only hash-chained audit)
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
| API | REST `/api/v1`, OpenAPI at `/api/docs`, RFC 9457 Problem Details | [conventions](../engineering/conventions.md) |
| CI | GitHub Actions: backend build with Testcontainers; frontend typecheck, lint, tests, build | `.github/workflows/ci.yml` |

**Backend modules** (`com.studioautomation.platform.*`):

| Module | Responsibility |
|---|---|
| `identity` | Users, organizations, tenants, membership, groups, roles, permissions, role assignments, platform administration |
| `controlcenter` | Workspaces, projects, environments, automations, version registry, dashboard, and the Studio API (drafts, validation, debug runs, publishing) |
| `workflow` | The canonical workflow definition shared by the Studio and the future engine: model, activity catalog, validator, CEL expression engine, interpreter, diff. It has no database and no web layer. |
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
| Integration | API request | **Design only**: runs in Phase 5 |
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

## 5. Security posture so far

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
| Idempotency keys on create requests | Not built: Phase 3 |

---

## 6. Performance notes

- Debug runs of small workflows take about 5–11 ms on the server.
- Debug runs are limited to 2,000 steps, 10 seconds and 5 nested sub-workflow levels.
- Frontend: the main bundle is 845 kB minified (250 kB gzip). The Studio loads as a separate 346 kB chunk (116 kB gzip) only when it is opened.
- No load testing has been done yet (Phase 9).

---

## 7. What is simulated or not built yet

| Item | Status | Planned |
|---|---|---|
| Workflow execution | Debug runs only: in memory, not stored, no runners. Breakpoint Continue replays the run. | Phase 3 (durable orchestration) |
| Human approval | Design only | Phase 3 |
| Runner roles, credential values | Validated, not enforced or resolved | Phases 3–5 |
| API request activity | Design only | Phase 5 |
| Browser and desktop automation | Not in the palette | Phase 4 |
| Document processing, AI | Not in the palette | Phase 6 |
| Automated end-to-end UI tests (Playwright) | Not built; browser checks were manual | Later phases |
| Real-time collaboration on a draft | Not built; concurrent saves get a 409 conflict | Not scheduled |
| Deployment target, TLS, secret store, recovery objectives | UNKNOWN | To be decided with the client |

---

## 8. How to run it locally

See [local-development.md](../local-development.md). In short:

```bash
docker-compose up -d                    # PostgreSQL 18 + Keycloak (Colima must be running)
cd backend && ./gradlew bootRun         # API on http://localhost:8080
cd frontend && npm ci && npm run dev    # UI on http://localhost:5173
```

Development users are defined in `infra/keycloak/realm-studio-automation.json`.

---

## 9. Next: Phase 3, Orchestration Engine and Execution Management

Phase 3 turns published workflow versions into durable executions:

- execution creation with version pinning;
- the explicit execution lifecycle (CREATED … NEEDS_REVIEW), with every important transition persisted;
- work queues with priorities, locking, retries, dead-lettering and duplicate detection;
- idempotency keys, leases, heartbeats, cancellation, pause/resume, timeouts and crash recovery;
- one-time and recurring, time-zone-aware schedules with missed-run handling.

Exit criterion: *a published workflow can be scheduled, persisted, dispatched and tracked through a durable lifecycle, and restarting the orchestration service must not silently lose execution state.*
