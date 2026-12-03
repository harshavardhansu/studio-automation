# Implementation status

Evidence classes follow [engineering conventions](engineering/conventions.md#evidence-classification). "Live stack" means the local deployment: PostgreSQL 18.7 and Keycloak 26.8.2 under Colima, the backend via `bootRun`, and the frontend via Vite.

## Phase 1 — Platform Foundation and Control Center: built, awaiting approval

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
- **Frontend bundle** is 841 kB minified (248 kB gzip) in one chunk. Route-level code splitting is a later optimization.
- **Identity provider** runs in Keycloak dev mode with seeded dev users. MFA, SSO federation and a production Keycloak deployment are UNVERIFIED and depend on the deployment target.
- **Deployment target, TLS, secret store, recovery objectives:** not decided; UNKNOWN.
- **Audit hash chains** detect tampering but cannot prevent a database owner from rewriting a whole chain. External anchoring is not built.
- **Idempotency keys** (listed in the API conventions) are not implemented yet. Duplicate submissions of creates are possible.

## Phases 2–9

Not started. Phase 2 starts only after explicit approval of Phase 1.
