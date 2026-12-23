# ADR-0011: Connector framework

- **Status:** Accepted
- **Date:** 2026-12-22
- **Builds on:** [ADR-0007](0007-workers-and-browser-runtime.md) (workers), [ADR-0008](0008-credentials-and-api-runtime.md) (credentials, outcomes)

## Context

Phase 5 asks for a reusable connector SDK, a prioritized list of connectors, connector security and a connector lifecycle. A connector may only be called complete after a test against the real application or a clearly identified test environment.

## Decision

### 1. A connector has two halves

| Half | Where | What |
|---|---|---|
| **Manifest** | `backend-py/studio/connectors/<key>.json` | Name, version, sign-in types, settings, operations with inputs and outputs, error codes, whether each operation may be repeated |
| **Implementation** | `worker-py/studio_worker/connectors/<key>.py` | The operations and a connection test |

The backend validates connections and workflows against the manifest, the Studio builds its forms from it, and a contract test checks that the worker implements exactly what the manifest promises. Adding a connector needs no change to the engine, the API or the web interface.

### 2. Connections

A **connection** is a tenant resource: one configured use of a connector, for example "the ERP database in production". It has settings, a credential from the secret store, an optional environment (the same precedence as credentials), an optional worker pool that can reach the system, and an optional limit of operations per minute.

- Settings are not secret. The credential's allowed hosts must include the connection's hosts; this is checked when saving, before dispatch, and by the worker.
- A workflow names a connection. The engine remembers the resolved connection in the execution (ADR-0006), so replays agree. Disabling a connection stops the worker from receiving its credential.
- Permissions: `connection:read` and `connection:manage`.

### 3. Operations run on workers

- The activity `connectorOperation` becomes a worker task with the capability `connector:<key>:<major version>`. A worker with an older, incompatible connector never receives it.
- **Outcomes** follow ADR-0008: a definite failure is `FAILED` and may be retried by the workflow's error policy; if a change may have taken effect without confirmation, the result is `UNKNOWN` and is never repeated.
- **Rate limits** are enforced when tasks are handed out, so they hold across all workers.
- **Evidence:** a summary of what was done. Values of inputs, results and credentials are not written to it.

### 4. Connection tests and monitoring

"Test" and the optional regular check run on a worker, because only workers can reach the customer's systems. Checks travel with the worker's heartbeat (every 10 seconds) and do not use task slots. The connection shows its last result; a change from working to failing is audited and reported to the member who last edited the connection.

### 5. First connectors

- **SQL database** (PostgreSQL, MySQL, MariaDB and Microsoft SQL Server):
  - `query` runs in a read-only transaction. SQL Server has none: there, words that change data are refused and nothing is ever committed. The database user's rights are the real protection.
  - `execute` and `executeMany` run in one transaction. With an expected number of rows, a different number rolls the change back.
  - The statement is fixed text in the workflow. Data goes in as bound parameters (`:name`), so it can never become SQL.
- **Email** (SMTP and IMAP with user name and password): `send`, `search`, `markRead` and `move`. An optional list of recipient domains limits where mail may go. If one recipient is refused, nothing is sent.
- TLS with certificate checks is the default. Unencrypted connections are possible only to the worker's own machine.

## Consequences

- Connectors are installed with the platform and the worker program. There is no store, and tenants cannot upload their own.
- Not covered yet: OAuth2 and certificate sign-in. Microsoft 365 and Gmail generally require OAuth2 for mail, so they are not supported by the email connector.
- **SQL Server** (added on 2026-12-23) uses python-tds, because Microsoft's own driver must be installed separately on every worker. Four parts of it are replaced: TLS, waiting without a limit, repeated connection attempts and redirects to other servers. Its version is therefore pinned. Only SQL sign-in is supported.
- Oracle needs its own driver and test database and is not included.
