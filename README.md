# STUDIO AUTOMATION

Enterprise automation and orchestration platform: **Build. Orchestrate. Execute. Govern. Improve.**

> **Status:** Phases 1 (Platform Foundation and Control Center), 2 (Studio Workflow Designer), 3 (Orchestration Engine and Execution Management) and 4 (Digital Workforce and Automation Runtime) are approved; see the [build report](docs/reports/build-report.md). See also the [Phase 4 report](docs/reports/phase-4-report.md). Phases 5 (Enterprise Connectors), 6 (AI and Documents), 7 (Migration from Automation Anywhere) and 8 (Governance, Monitoring and Insights) are built and wait for the client's review; see the [Phase 5](docs/reports/phase-5-report.md), [Phase 6](docs/reports/phase-6-report.md), [Phase 7](docs/reports/phase-7-report.md) and [Phase 8](docs/reports/phase-8-report.md) reports. Phase 9 (Marketplace and Production Readiness) is in progress.
> The backend and worker were migrated from Java to Python ([ADR-0009](docs/adr/0009-migration-to-python.md)); commit `86c87dc` is the last one with the Java code.
> See [docs/implementation-status.md](docs/implementation-status.md) for what is built and how each item was verified.

## Repository layout

| Path | Contents |
|---|---|
| `backend-py/` | Platform backend: Python 3.12, FastAPI, psycopg, modular monolith (import-linter) |
| `worker-py/` | Worker program: Python 3.12, Playwright, pywinauto |
| `frontend/` | Studio and Control Center web UI: React, TypeScript, Vite, Mantine |
| `infra/` | Local PostgreSQL init script and Keycloak development realm |
| `scripts/` | API smoke test, database backup and restore check |
| `docs/adr/` | Architecture decision records |
| `docs/operations/` | Backup and recovery, connecting Microsoft 365, connecting an AI model, moving bots from Automation Anywhere, monitoring |
| `docs/engineering/` | Coding standards, API conventions, writing a connector |
| `docs/reports/` | Phase build reports |
| `.github/workflows/` | Continuous integration |

## Prerequisites

- Python 3.12
- Google Chrome or Microsoft Edge on machines that run a worker
- Node.js 24 or newer
- A container runtime for PostgreSQL, Keycloak and database-backed tests (Colima locally; CI uses GitHub's Docker)

Step-by-step setup, development users and tests: [docs/local-development.md](docs/local-development.md).

## Common commands

```bash
# Local services: PostgreSQL, Keycloak and Vault (needs .env, see docs/local-development.md)
docker-compose up -d

# Backend: install (Windows paths; on Linux and macOS use .venv/bin/)
cd backend-py && py -3.12 -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"

# Backend: tests (PostgreSQL and Vault via Testcontainers) and static checks
cd backend-py && .venv/Scripts/python -m pytest -n 3 --dist loadfile
cd backend-py && .venv/Scripts/ruff check . && .venv/Scripts/mypy && .venv/Scripts/lint-imports

# Backend: run against the local services (bash; the local profile reads ../.env)
cd backend-py && STUDIO_PROFILE=local .venv/Scripts/python -m uvicorn --factory studio.app:create_app --port 8080

# Worker: install, register with a key from the Workers page, run
cd worker-py && py -3.12 -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"
cd worker-py && .venv/Scripts/studio-worker register --server http://localhost:8080 --key -
cd worker-py && .venv/Scripts/studio-worker run

# Worker: connector tests against real servers in Docker. "all" downloads MySQL and SQL Server (Developer
# edition, for development and tests only; using it accepts Microsoft's licence terms)
cd worker-py && STUDIO_CONNECTOR_TESTS=all .venv/Scripts/python -m pytest tests/test_connector_sql.py tests/test_connector_mail.py

# Worker: let workflows start a desktop application on this machine (ADR-0010)
cd worker-py && .venv/Scripts/studio-worker allow-app invoice-client "C:\Program Files\Invoices\client.exe"

# Worker: let workflows use a folder on this machine (ADR-0016); --read-only forbids changes
cd worker-py && .venv/Scripts/studio-worker allow-folder invoices "D:\Invoices"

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
| `STUDIO_DB_MIGRATION_USERNAME` | `studio` | Schema owner, used only by migrations |
| `STUDIO_DB_MIGRATION_PASSWORD` | *(empty)* | Its password |
| `STUDIO_OIDC_ISSUER_URI` | `http://localhost:8180/realms/studio-automation` | OIDC issuer used to validate access tokens |
| `STUDIO_OIDC_AUDIENCE` | `studio-api` | Required audience in access tokens |
| `STUDIO_VAULT_ADDRESS` | *(empty; local profile: `http://127.0.0.1:8200`)* | HashiCorp Vault for credential values (ADR-0008) |
| `STUDIO_VAULT_ROLE_ID` | `studio-platform` | Vault AppRole role |
| `STUDIO_VAULT_SECRET_ID` | *(empty)* | Vault AppRole secret |
| `STUDIO_BOOTSTRAP_PLATFORM_ADMIN_EMAIL` | *(empty)* | First platform administrator, provisioned at startup if set |

Frontend (build time): `VITE_OIDC_AUTHORITY` and `VITE_OIDC_CLIENT_ID` (defaults: the local Keycloak realm and `studio-web`).
