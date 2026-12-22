# ADR-0008: Credentials in HashiCorp Vault and the API request runtime

- **Status:** Accepted (client decision, 2026-12-07: "HashiCorp Vault")
- **Date:** 2026-12-07
- **Builds on:** [ADR-0006](0006-orchestration-engine.md) (memoized tenant data), [ADR-0007](0007-workers-and-browser-runtime.md) (workers, worker tasks, evidence)

## Context

Phase 4 section D asks for an API automation runtime: REST requests, authentication, headers, request and response validation, timeouts, retries, rate-limit handling, response parsing and **secure credential references**. The specification also says secrets must not be stored in ordinary database fields, and it names Vault or Azure Key Vault.

The `httpRequest` activity has existed since Phase 2 as *design only*. Earlier documents planned it for Phase 5; the specification places the runtime in Phase 4, so it is built now. Phase 5 adds the connector framework on top of it.

## Decision

### 1. Secret store: HashiCorp Vault

- **Values live only in Vault.** Each credential is stored in a KV version 2 engine (mount `studio`) at `tenants/<tenantId>/credentials/<credentialId>`. PostgreSQL stores only metadata and the reference.
- **The platform logs in with AppRole.** It gets a 1-hour token whose policy allows reading, writing and deleting under `studio/data/tenants/*` and `studio/metadata/tenants/*`, and nothing else. It logs in again when the token is close to expiry or Vault refuses it.
- **Behind an interface.** A `SecretStore` interface hides Vault, so an Azure Key Vault implementation can be added later without changing callers.
- **No Vault, no secrets.** If Vault is not configured, credential operations fail with a clear *Secret store not configured* error. Nothing falls back to the database.
- **Local setup:** Vault 2.2.2 runs in Docker with file storage. The container initializes and unseals itself, and keeps its one unseal key **inside its own data volume**. That is acceptable for a developer machine only; production needs auto-unseal (cloud KMS or HSM), TLS and audit devices, which depend on the deployment target, which is still UNKNOWN.

### 2. Credentials

A credential is a tenant resource with:

- a **name** (the same naming rules as workflow names);
- a **type:**
  - `BEARER_TOKEN`, sent as `Authorization: Bearer …`;
  - `API_KEY`, sent in a named header such as `X-Api-Key`;
  - `BASIC`, a username and password;
- an optional **environment**: a credential bound to an environment takes precedence over the tenant-wide one with the same name, so development and production can use different keys;
- **allowed hosts** (required): the credential is only ever sent to these host names. A workflow cannot send it anywhere else, even by mistake or through an expression built from untrusted input.

Values can be written (on create, and on rotate, which creates a new Vault version) but **never read back** through the user API. Permissions:

- `credential:read` lets a user see metadata. It is given to administrators, developers and auditors.
- `credential:manage` lets a user create, rotate and delete credentials. It is given to administrators only.

Every create, rotate, delete and use is audited.

### 3. Using a credential in a workflow

- A workflow declares a credential **name**, as it has since Phase 2, and the API request activity refers to it.
- At run time the engine resolves the name, in the execution's environment, to a credential **id**, type and allowed hosts. The engine memoizes this in the execution snapshot (ADR-0006), so replays stay deterministic.
- The worker task payload contains **only that reference**, never the value. Worker task rows are therefore free of secrets.
- **How the worker gets the value:** after it has started the task, the worker asks for the value at `POST /api/v1/worker/tasks/{id}/credential`. The platform answers only if:
  - the task is `RUNNING`;
  - the task is assigned to the calling worker;
  - the task's payload refers to that credential.

  The response is marked `no-store`. The worker keeps the value in memory for the request only.
- **Allowed hosts are checked twice:** once by the engine before dispatch, and again by the worker before it sends anything.

### 4. The API request activity (`httpRequest`)

It runs **on a worker** with the `http` capability, not in the control plane. Requests therefore leave from the customer's network, which is where the target systems usually are, and the control plane never makes outbound calls to workflow-chosen URLs.

**Request**
- Method `GET`, `POST`, `PUT`, `PATCH` or `DELETE`.
- URL:
  - `https`, or `http` only for the worker's own machine (`localhost`, `127.0.0.1`, `[::1]`);
  - no user information in the URL.
- Headers are expressions. `Authorization`, `Cookie` and `Proxy-Authorization` are refused: authentication comes from a credential.
- The body is JSON, built from an expression.
- A request timeout (1 to 300 s, default 30).
- Redirects are not followed.

**Response validation**
- Expected status codes (default `2xx`) and an expected response type (`json`, `text` or any).
- Responses larger than 1 MB are refused.
- JSON bodies are parsed, and the response variable receives `{status, headers, body, durationMs}`.

**Outcomes**

| What happened | Result |
|---|---|
| Expected status | `SUCCEEDED` |
| Unexpected status | `FAILED` `HttpStatusError`. Catchable; retry policies apply. |
| Rate limited: `429` with `Retry-After` of at most 60 s | Waited and retried up to 3 times by the worker, then `FAILED` `RateLimited`. |
| Connection refused or DNS failure (nothing was sent) | `FAILED` `ApiRequestFailed`; safe to retry. |
| Timeout or lost connection after sending, for `GET`, `PUT` or `DELETE` | `FAILED` `ApiRequestFailed`. These methods are idempotent by definition. |
| Timeout or lost connection after sending, for `POST` or `PATCH` | **`UNKNOWN`**: the server may have processed it. Never retried automatically. |

**Evidence:** a text summary of the request and response: method, URL, header names (values of credential headers are never written), status, size, SHA-256 of the body and timing.

## Consequences

- Vault is now required for credentials. Local development needs `docker compose up` to include it, and `.env` gains the AppRole secret.
- Credentials can be rotated in Vault without changing workflows.
- The local Vault setup is explicitly **not production-ready**; production hardening is a deployment task.
- Workflow authors can use every credential of the tenant by name, but only towards its allowed hosts.

## Implementation notes (2026-12-22, Python)

- **Browser sign-in was added:** a browser activity may name a credential, and the step `fillSecret` types its user name, password, token or key. The worker types it only on pages of the allowed hosts, and covers the field in screenshots.
- **Values are removed from responses.** If a service repeats the credential in its answer, the worker replaces it before anything is stored. Values shorter than 6 characters are not searched for, because they would match ordinary text. `Set-Cookie` headers are dropped.
- **Missing credentials** fail the execution before it starts.
- **Responses** reach the workflow up to 1 MB; other worker results stay limited to 64 KB.
- **A `429` without a usable `Retry-After`** is reported as `RateLimited` at once.
