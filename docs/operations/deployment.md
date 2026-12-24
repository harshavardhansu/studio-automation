# Deployment

For whoever runs the platform. What runs where: [architecture](../architecture/overview.md#deployment-on-one-host). This guide sets up **one Linux host** with Docker. What was tested, and what not: [at the end](#what-was-tested).

## What you need

| | Amount |
|---|---|
| Host | Linux with Docker 26 or newer; 4 processors, 8 GB memory, 100 GB of fast disk, **encrypted** |
| Two names | for example `studio.example.com` and `auth.example.com`, both leading to the host |
| Certificate | from Let's Encrypt (the host must be reachable from the internet on port 80), or your own |
| Ports | 443 from browsers and workers. Nothing else from outside |
| Five people | who each keep a key of Vault. Three are needed after a restart |
| Another machine | for the backups |

## First installation

In the folder `deploy/`:

```bash
./setup.sh                 # asks for the names, creates secrets and a key pair for backups
docker compose build       # or: set STUDIO_REGISTRY and pull
docker compose up -d
./vault-setup.sh           # shows five keys, once
./first-admin.sh           # shows the first password
```

1. **Move `backup-private-key.pem` away from the host.** Without it nobody can read a backup.
2. Give the five keys to five people.
3. Open `https://studio.example.com`, sign in as the first administrator, set a password and a second factor.
4. **Platform administration:** create an organization and a tenant, with its first administrator.
5. Set up the daily backup: [backup and recovery](backup-and-recovery.md).
6. Set up monitoring from outside: [monitoring](monitoring.md#watching-the-servers-from-outside).

## People

Add people in the administration of the identity provider (`https://auth.example.com/admin`, only from the networks in `ADMIN_NETWORK`), realm *studio-automation*, and then in the platform under **Users & access**. E-mail addresses have to be the same and verified.

To use your own directory, connect it there: Entra ID, Google or another provider with OpenID Connect or SAML, or an LDAP directory. **This has not been tested.** For that, Keycloak needs a way out of its network: add a second network to the service `keycloak` in `compose.yaml`.

## Workers

Make the program file once, on any machine with the source code: `py -3.12 -m pip wheel --no-deps -w dist ./worker-py`. Copy it and `worker-py/requirements.lock` to the machines of the workers.

On each Windows machine: Python 3.12, Chrome or Edge, and the worker.

```powershell
py -3.12 -m venv C:\StudioWorker\venv
C:\StudioWorker\venv\Scripts\pip install --require-hashes -r requirements.lock
C:\StudioWorker\venv\Scripts\pip install --no-deps studio_automation_worker-0.11.0-py3-none-any.whl
C:\StudioWorker\venv\Scripts\studio-worker register --server https://studio.example.com --key -
C:\StudioWorker\venv\Scripts\studio-worker run
```

- The key comes from the page **Workers**. It works once.
- Use a Windows user of its own, without administrator rights.
- **Browser, API and connector tasks** run without anybody signed in. **Windows programs need a signed-in, unlocked session.**
- To start it with Windows, make a task in the Task Scheduler: *at log on* for Windows programs, *at startup* for everything else.
- With your own certificate authority, set `SSL_CERT_FILE` to its certificate.
- **On Linux** the worker does everything except Windows programs. `requirements.lock` is made for Windows; on Linux install with `pip install studio_automation_worker-0.11.0-py3-none-any.whl`. Its secret lies in a file that only its user can read, not encrypted: use a user of its own.

## Settings

| Variable | Meaning |
|---|---|
| `STUDIO_VERSION` | the version that runs |
| `STUDIO_SERVERS` | processes beside each other (2) |
| `STUDIO_REQUESTS_PER_MINUTE`, `STUDIO_REQUEST_BURST` | limit per person or worker (1200, 300) |
| `STUDIO_MAX_OPEN_EXECUTIONS` | per tenant (10000) |
| `STUDIO_DB_POOL_SIZE` | connections per server (10, and half as many again) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | collector for traces and metrics |
| `STUDIO_LOG_FORMAT` | `json` in the images, otherwise `text` |

Secrets lie as files in `deploy/secrets/`. A new password for `db_app`: write it into the file, then `docker compose exec postgres psql -U studio -d studio_automation -c "\password studio_app_user"`, then `docker compose up -d --force-recreate backend`.

## Update

1. Read the [release notes](../release-notes.md).
2. **Take a backup** (`backup/backup.sh`).
3. Try the new version in a test environment, with a copy of the settings.
4. Take over the new files of `deploy/`. Your own settings are in `.env`, `secrets/`, `certs/`, `extensions/` and `compose.override.yaml`; keep those.
5. Then:

```bash
STUDIO_VERSION=0.2.0 docker compose build    # not needed if your registry has the images
./update.sh 0.2.0
```

The script changes the database, starts new servers **beside** the old ones, and waits until they answer. Only then do the old ones leave. **If the new servers do not answer, they are removed, and the version before goes on.**

Running executions go on: their state is in the database. At the end the gateway is replaced; for a moment the pages do not answer.

**Then the workers**, one after the other: stop it with Ctrl+C and wait until it has ended. It takes no new tasks then, and the running ones have 60 seconds to finish. Install the new files with the two `pip install` commands from above and start it again. The page **Workers** shows its version.

## Back to the version before

```bash
./update.sh 0.1.0                            # the version before
```

This works if the release notes do not say otherwise, because changes to the database are made so that the version before can still run. The database itself does not go back. If its content was damaged, restore the backup.

## Several environments

Use one installation for tests and one for production, with separate databases, Vaults and names. Inside one installation, environments of a tenant (test, production) separate settings, credentials and [releases](../adr/0017-governance.md).

Workflows travel as [signed packages](marketplace.md#pass-on-your-own-work), the platform itself as images with a version. The same images run everywhere; only settings differ.

## Licences to know about

- **HashiCorp Vault** is under the Business Source License. Using it for your own company is allowed; offering it as a competing service is not. Ask your legal department.
- PostgreSQL, Keycloak and Caddy are open source under permissive licences.
- **Microsoft SQL Server Developer edition** is used only in automated tests.

## What was tested

Installation, backup, recovery, an update, the way back, and an update to a version that does not start are tested with every change, on Linux and with these scripts ([`e2e/`](../../e2e/README.md)). Results: [performance and recovery report](../reports/performance-report.md), [Phase 9 report](../reports/phase-9-report.md).

**Not tested:** a public certificate from Let's Encrypt, a real company network, several hosts, a directory such as Entra ID, and an automatic key service for Vault.
