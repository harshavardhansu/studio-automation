# STUDIO AUTOMATION

Enterprise automation and orchestration platform: **Build. Orchestrate. Execute. Govern. Improve.**

> **Status:** Phases 1 (Platform Foundation and Control Center), 2 (Studio Workflow Designer) and 3 (Orchestration Engine and Execution Management) are approved; see the [build report](docs/reports/build-report.md). Phase 4 (Digital Workforce and Automation Runtime) is in progress.
> See [docs/implementation-status.md](docs/implementation-status.md) for what is built and how each item was verified.

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | Platform backend: Java 25, Spring Boot 4, modular monolith (Spring Modulith) |
| `frontend/` | Studio and Control Center web UI: React, TypeScript, Vite, Mantine |
| `infra/` | Local PostgreSQL init script and Keycloak development realm |
| `scripts/` | API smoke test, database backup and restore check |
| `docs/adr/` | Architecture decision records |
| `docs/operations/` | Backup and recovery |
| `docs/engineering/` | Coding standards and API conventions |
| `docs/reports/` | Phase build reports |
| `.github/workflows/` | Continuous integration |

## Prerequisites

- Java 25 (the Gradle wrapper downloads Gradle itself)
- Node.js 24 or newer
- A container runtime for PostgreSQL, Keycloak and database-backed tests (Colima locally; CI uses GitHub's Docker)

Step-by-step setup, development users and tests: [docs/local-development.md](docs/local-development.md).

## Common commands

```bash
# Local services: PostgreSQL and Keycloak (needs .env, see docs/local-development.md)
docker-compose up -d

# Backend: compile and run all tests (PostgreSQL via Testcontainers)
cd backend && ./gradlew build

# Backend: run against the local services
cd backend && ./gradlew bootRun

# Frontend: install, type-check, lint, test, build
cd frontend && npm ci && npm run typecheck && npm run lint && npm test && npm run build

# Frontend dev server (proxies /api and /actuator to http://localhost:8080)
cd frontend && npm run dev
```

## Configuration

The backend reads all environment-specific and sensitive values from environment variables. No secret is stored in the repository; the only credential in it is the shared password of the local development realm's test users (see docs/local-development.md).

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_DB_URL` | `jdbc:postgresql://localhost:5432/studio_automation` | PostgreSQL JDBC URL |
| `STUDIO_DB_APP_USERNAME` | `studio_app_user` | Restricted runtime role (row-level security applies) |
| `STUDIO_DB_APP_PASSWORD` | *(empty)* | Its password |
| `STUDIO_DB_MIGRATION_USERNAME` | `studio` | Schema owner, used only by Flyway migrations |
| `STUDIO_DB_MIGRATION_PASSWORD` | *(empty)* | Its password |
| `STUDIO_OIDC_ISSUER_URI` | `http://localhost:8180/realms/studio-automation` | OIDC issuer used to validate access tokens |
| `STUDIO_OIDC_AUDIENCE` | `studio-api` | Required audience in access tokens |
| `STUDIO_BOOTSTRAP_PLATFORM_ADMIN_EMAIL` | *(empty)* | First platform administrator, provisioned at startup if set |

Frontend (build time): `VITE_OIDC_AUTHORITY` and `VITE_OIDC_CLIENT_ID` (defaults: the local Keycloak realm and `studio-web`).
