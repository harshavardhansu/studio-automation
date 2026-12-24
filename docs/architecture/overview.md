# Architecture overview

For developers and operators. Why it is built this way: [decision records](../adr/). Security: [security architecture](../security/architecture.md). Tables: [database design](database.md).

## The parts

```mermaid
flowchart TB
  subgraph people[People]
    studio["Web pages: Studio, Control Center, administration<br/>React, TypeScript"]
  end
  subgraph platform["Platform (one program, several processes)"]
    api["REST API<br/>FastAPI"]
    engine["Engine: executions, queues, schedules, alerts"]
    modules["Modules: identity, control center, workflow, secrets,<br/>connections, documents, assistants, migration,<br/>operations, insights, packages"]
  end
  subgraph client["Client's network"]
    worker["Workers<br/>Python, Playwright, pywinauto"]
    systems["Databases, mail, SFTP, web pages,<br/>Windows programs, AI models"]
  end
  db[("PostgreSQL")]
  vault[("HashiCorp Vault")]
  idp["Identity provider<br/>Keycloak"]

  studio -->|HTTPS| api
  studio -->|sign-in| idp
  worker -->|HTTPS, asks for work| api
  worker --> systems
  api --- modules
  engine --- modules
  modules --> db
  modules --> vault
  api -->|public keys| idp
```

- **One program, clear modules.** Each module owns its tables and shows others a small interface. A test in every build forbids shortcuts ([ADR-0003](../adr/0003-modular-monolith.md)).
- **PostgreSQL is also the queue.** There is no message broker. Every server runs an engine; they share the work through the database ([ADR-0006](../adr/0006-orchestration-engine.md)).
- **Workers ask, nobody calls them.** So a worker needs no open port in the client's network ([ADR-0007](../adr/0007-workers-and-browser-runtime.md)).

## How the layers of the specification map to the code

| Layer | Code in `backend-py/studio` unless noted |
|---|---|
| Experience | `frontend/src` |
| Control | `identity`, `controlcenter`, `configuration`, `orchestration` (schedules, approvals), `packages` |
| Execution | `workflow` (definition, interpreter), `orchestration`, `workforce`, `worker-py` |
| Integration | `connectors` (descriptions), `connections`, `worker-py/studio_worker/connectors` |
| Intelligence | `assistants`, `documents`, AI connector on the worker |
| Migration | `migration` |
| Data and observability | `audit`, `operations`, `insights`, `shared/telemetry` |

## What happens when somebody starts an automation

```mermaid
sequenceDiagram
  participant P as Person or trigger
  participant A as API
  participant D as PostgreSQL
  participant E as Engine (any server)
  participant W as Worker
  participant S as Other system
  P->>A: start with inputs
  A->>D: execution, checked and queued; audit entry (one transaction)
  A-->>P: id
  E->>D: takes the due work (lease)
  E->>E: runs the workflow up to the next wait
  E->>D: steps, worker task, "waits" (one transaction)
  W->>A: asks for a task
  A->>D: assigns it to this worker (lease)
  W->>A: "I start now", asks for the credential
  W->>S: does the work
  W->>A: evidence and result
  A->>D: result; the execution is due again
  E->>D: goes on from there, until the end
```

The engine keeps no state in memory. After every wait it reads the definition and the results so far, and calculates the state anew. So any server can go on where another one died.

## What is guaranteed

| Case | What happens |
|---|---|
| A server dies | Another one takes over after at most 45 seconds |
| A worker dies before it started a task | Another worker gets the task |
| A worker dies during a task | The outcome is unknown. The execution ends as "unclear"; a person looks. **The task is never repeated by itself** |
| The database is away | Nothing is lost that was confirmed. Work goes on when it is back |
| The same start is sent twice with the same `Idempotency-Key` | One execution |
| The same business object is put into a queue twice | The second one is refused (reference) |

## Where data goes

```mermaid
flowchart LR
  input[Inputs, items, documents] --> db[(PostgreSQL)]
  db --> task[Task for a worker]
  task --> worker[Worker]
  worker -->|only for running tasks| cred[(Credential from Vault)]
  worker --> target[Other system]
  worker -->|screenshots, logs, results| db
  db --> pages[Pages, by permission]
  db --> export[Exports: audit history, evidence, figures]
  db -->|ids, times, outcomes only| telemetry[Collector for traces and metrics]
```

## Deployment on one host

```mermaid
flowchart TB
  internet((Browsers and workers)) -->|443| gateway[Gateway: Caddy, TLS, web pages]
  subgraph inside["Network without a way out"]
    b1[Server 1]
    b2[Server 2]
    kc[Keycloak]
    pg[(PostgreSQL)]
    va[(Vault)]
  end
  gateway --> b1 & b2 & kc
  b1 & b2 --> pg & va
  kc --> pg
  pg & va -.->|daily, encrypted| backup[(Backups on another machine)]
```

Files: `deploy/`. Guide: [deployment](../operations/deployment.md).

**Limits of this form:** the servers may fail one at a time, the host may not. PostgreSQL, Vault and Keycloak run once. For more, use a managed PostgreSQL with a standby, a Vault cluster and several hosts behind a load balancer; the platform itself needs no change for that. This larger form has not been tested.

## Choices that were made

| Need | Chosen | Not chosen, and why |
|---|---|---|
| Orchestration | own engine on PostgreSQL | Temporal: a second system to operate, and its workflows are code, not drawings |
| Messages | PostgreSQL | Kafka, NATS: no need at this size |
| Cache | none | Redis: no need shown by measurements |
| Expressions | CEL | JavaScript or Python: could do anything |
| Containers | Docker Compose | Kubernetes: worth it from several hosts on |
