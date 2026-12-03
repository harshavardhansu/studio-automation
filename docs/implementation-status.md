# Implementation status

Evidence classes follow [engineering conventions](engineering/conventions.md#evidence-classification).

## Phase 1 — Platform Foundation and Control Center (in progress)

| Item | Status | Evidence |
|---|---|---|
| Repository structure, build, ADRs | Done | VERIFIED: `./gradlew build` and frontend build succeed locally |
| API error conventions (Problem Details, errorId, validation errors) | Done | VERIFIED: `ApiConventionsTests` |
| Bearer-token authentication required by default | Done (token validation against a real Keycloak not yet tested) | VERIFIED with mock JWTs in `ApiConventionsTests`; UNVERIFIED against a live identity provider |
| Module boundary enforcement | Done | VERIFIED: `ModularityTests` |
| Application boots against PostgreSQL | Done | VERIFIED in CI (`PlatformApplicationTests` against PostgreSQL 18 via Testcontainers); skipped locally (no container runtime) |
| Frontend shell with live backend status | Done | VERIFIED: Vitest (`App.test.tsx`, `health.test.ts`) |
| CI pipeline | Done | VERIFIED: first GitHub Actions run passed (backend 7/7 tests, frontend 5/5 tests) |
| Identity, tenancy, RBAC, Control Center data model and screens | Not started | — |

## Phases 2–9

Not started.
