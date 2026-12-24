# Local development

## One-time setup

1. Install Python 3.12, Node.js 24+, and a container runtime. This machine uses **Colima**: a lightweight Linux VM that runs Docker containers on macOS, with no Docker Desktop licence. You also need the `docker` and `docker-compose` command-line tools.
   ```bash
   brew install colima docker docker-compose
   colima start --cpu 4 --memory 6 --disk 40
   ```
2. Point Testcontainers at Colima's Docker socket, so database tests run. Create `~/.testcontainers.properties` with:
   ```
   docker.host=unix:///Users/<you>/.colima/default/docker.sock
   ```
3. Create `.env` from `.env.example` and fill in random values. It is git-ignored; never commit it.
   ```bash
   cp .env.example .env && chmod 600 .env
   ```

## Run the stack

```bash
colima start                 # if not already running
docker-compose up -d         # PostgreSQL 18 on 127.0.0.1:5432, Keycloak on 127.0.0.1:8180
# API on http://localhost:8080 (local profile reads ../.env). Install first: see the README.
cd backend-py && STUDIO_PROFILE=local .venv/Scripts/python -m uvicorn --factory studio.app:create_app --port 8080 --timeout-keep-alive 75
cd frontend && npm ci && npm run dev # UI on http://localhost:5173
```

On first start, the backend creates the schema. It then provisions the platform administrator named in `STUDIO_BOOTSTRAP_PLATFORM_ADMIN_EMAIL`. API documentation: http://localhost:8080/api/docs

## Development users

The Keycloak realm (`infra/keycloak/realm-studio-automation.json`) seeds five users, all `@studio.local`, with verified emails. They share one **development-only** password, stored in that file. The realm runs only on your machine; never reuse it anywhere else.

| User | Purpose |
|---|---|
| `platform.admin@studio.local` | Platform administrator: creates organizations and tenants. Sees no tenant data unless made a member. |
| `tenant.admin@studio.local` | Intended initial tenant administrator |
| `developer@studio.local` | Intended Automation Developer for a single workspace |
| `viewer@studio.local` | Intended read-only member |
| `outsider@studio.local` | Has an identity but is never provisioned; sign-in must be rejected (403) |

Signing in to Keycloak does not grant platform access by itself. A user gets access only after a platform administrator (for tenants) or a tenant administrator (for members) adds their email. Their first sign-in then links the identity.

Typical first run: sign in as `platform.admin` and create an organization, then a tenant with `tenant.admin@studio.local` as its initial administrator. Sign out, then sign in as `tenant.admin`.

## Tests

```bash
cd backend-py && .venv/Scripts/python -m pytest -n 3 --dist loadfile   # PostgreSQL and Vault via Testcontainers
cd worker-py && .venv/Scripts/python -m pytest                          # drives the installed Chrome
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
STUDIO_DEV_PASSWORD='<dev password from the realm file>' scripts/api-smoke-test.sh   # live stack, real tokens
```

The smoke test signs in through Keycloak's `studio-dev-tester` client, which allows direct password grants for scripts and exists only in the dev realm. It creates its own organization and tenant on each run, then checks provisioning, RBAC, tenant isolation, audit and token validation. It runs 21 checks.

## Backups

See [operations/backup-and-recovery.md](operations/backup-and-recovery.md).

## Reset everything

```bash
docker-compose down -v      # deletes the local database volume
```
