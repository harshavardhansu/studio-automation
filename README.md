# STUDIO AUTOMATION

Enterprise automation and orchestration platform: **Build. Orchestrate. Execute. Govern. Improve.**

> **Status:** Phase 1 (Platform Foundation and Control Center) is in progress.
> See [docs/implementation-status.md](docs/implementation-status.md) for what is built and verified so far.

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | Platform backend: Java 25, Spring Boot 4, modular monolith (Spring Modulith) |
| `frontend/` | Studio and Control Center web UI: React, TypeScript, Vite, Mantine |
| `docs/adr/` | Architecture decision records |
| `docs/engineering/` | Coding standards and API conventions |
| `.github/workflows/` | Continuous integration |

## Prerequisites

- Java 25 (the Gradle wrapper downloads Gradle itself)
- Node.js 24 or newer
- A container runtime for PostgreSQL, Keycloak and database-backed tests (not yet selected for local development; CI uses GitHub's Docker)

## Common commands

```bash
# Backend: compile and run all tests (database tests are skipped without Docker)
cd backend && ./gradlew build

# Frontend: install, type-check, lint, test, build
cd frontend && npm ci && npm run typecheck && npm run lint && npm test && npm run build

# Frontend dev server (proxies /api and /actuator to http://localhost:8080)
cd frontend && npm run dev
```

## Configuration

The backend reads all environment-specific and sensitive values from environment variables. No secret is stored in the repository.

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_DB_URL` | `jdbc:postgresql://localhost:5432/studio_automation` | PostgreSQL JDBC URL |
| `STUDIO_DB_USERNAME` | `studio` | Database user |
| `STUDIO_DB_PASSWORD` | *(empty)* | Database password |
| `STUDIO_OIDC_ISSUER_URI` | `http://localhost:8180/realms/studio-automation` | OIDC issuer used to validate access tokens |
