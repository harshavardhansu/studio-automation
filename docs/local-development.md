# Local development

## One-time setup

1. Install Python 3.12, Node.js 24+, and a program that runs containers:
   - **Windows:** Docker Desktop. Start it, and wait until it says that the engine is running.
   - **macOS:** Docker Desktop, or Colima, which needs no Docker Desktop licence:
     ```bash
     brew install colima docker docker-compose
     colima start --cpu 4 --memory 6 --disk 40
     ```
     With Colima, the database tests need its socket. Create `~/.testcontainers.properties` with `docker.host=unix:///Users/<you>/.colima/default/docker.sock`.
2. Create `.env` from `.env.example`, with a random value for every password. It is git-ignored; never commit it.
   ```powershell
   # Windows, in the folder of the repository
   (Get-Content .env.example) | ForEach-Object { if ($_ -match '^\w+=$') { $_ + [guid]::NewGuid().ToString('N') } else { $_ } } | Set-Content .env -Encoding ascii
   ```
   ```bash
   # macOS and Linux
   while IFS= read -r l; do case "$l" in [A-Z]*=) echo "$l$(openssl rand -hex 16)";; *) echo "$l";; esac; done < .env.example > .env && chmod 600 .env
   ```
3. Install the parts:
   ```powershell
   # Windows
   cd backend-py; py -3.12 -m venv .venv; .venv\Scripts\python -m pip install -e ".[dev]"; cd ..
   cd frontend; npm ci; cd ..
   ```
   ```bash
   # macOS and Linux
   (cd backend-py && python3.12 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]")
   (cd frontend && npm ci)
   ```

## Run the stack

Three windows, each starting in the folder of the repository:

```powershell
# Windows, 1: PostgreSQL on 127.0.0.1:5432, Keycloak on 127.0.0.1:8180, Vault on 127.0.0.1:8200
docker compose up -d
# Windows, 2: API on http://localhost:8080 (the local profile reads .env)
cd backend-py; $env:STUDIO_PROFILE = 'local'; .venv\Scripts\python -m uvicorn --factory studio.app:create_app --port 8080 --timeout-keep-alive 75
# Windows, 3: pages on http://localhost:5173
cd frontend; npm run dev
```

```bash
# macOS and Linux: the same
docker compose up -d        # or docker-compose, with Colima started before
cd backend-py && STUDIO_PROFILE=local .venv/bin/python -m uvicorn --factory studio.app:create_app --port 8080 --timeout-keep-alive 75
cd frontend && npm run dev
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
STUDIO_DEV_PASSWORD='<dev password from the realm file>' scripts/api-smoke-test.sh   # live stack, real tokens; on Windows in Git Bash
```

The smoke test signs in through Keycloak's `studio-dev-tester` client, which allows direct password grants for scripts and exists only in the dev realm. It creates its own organization and tenant on each run, then checks provisioning, RBAC, tenant isolation, audit and token validation. It runs 21 checks.

## Backups

See [operations/backup-and-recovery.md](operations/backup-and-recovery.md).

## Reset everything

```bash
docker compose down -v      # deletes the local database volume
```
