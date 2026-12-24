# Threat model

Method: STRIDE (pretending to be somebody, changing data, denying an action, reading secrets, stopping the service, gaining rights) for every border that data crosses. Reviewed on 2026-12-24 for version 0.1.0. **Review it again** when a new kind of caller, connector or storage is added.

How evidence is named: see [conventions](../engineering/conventions.md#evidence-classification).

## What is worth protecting

1. **Credentials** for other systems. Whoever has them can act in the client's name.
2. **The right to start automations.** They can pay, delete and send.
3. Business data in executions, documents and evidence.
4. The audit history, as proof.

## Borders

```mermaid
flowchart LR
  person[Person] -->|1 TLS, token| gate[Gateway]
  worker[Worker in the client's network] -->|2 TLS, worker secret| gate
  gate --> server[Platform]
  server -->|3 restricted login| db[(PostgreSQL)]
  server -->|4 AppRole| vault[(Vault)]
  gate --> idp[Identity provider]
  worker -->|5 credential| systems[Other systems, websites, AI models]
  packages[Packages, exports, documents, mails] -.->|6 untrusted content| server
  packages -.-> worker
```

## Threats and answers

### 1. People and the platform

| Threat | Answer | Evidence |
|---|---|---|
| Forged, expired or foreign token | Signature, issuer, audience and time are checked; withdrawn keys are refused after 15 minutes at the latest | VERIFIED: `test_security.py` |
| Somebody uses an endpoint without the right | Every endpoint asks for a permission | VERIFIED: `test_every_endpoint.py` |
| Reading another tenant by guessing ids | Four layers; answers do not say that something exists | VERIFIED: `test_every_endpoint.py`, `test_tenant_isolation.py` |
| Stolen session | Tokens live 5 minutes and only in the browser tab. A stolen token works until then | accepted risk |
| Script in a page (XSS) | No HTML from data; strict content security policy | VERIFIED for guides of packages; policy checked in the deployment test |
| Flooding with requests | Limits per caller and for sizes | VERIFIED: `test_telemetry.py`. **Attacks with very many machines need protection in front of the gateway** |
| A disabled person goes on | Every request looks up person and membership | VERIFIED: `test_identity_and_access.py` |

### 2. Workers

| Threat | Answer | Evidence |
|---|---|---|
| A stranger pretends to be a worker | The registration key works once; later an own secret | VERIFIED: `test_workforce.py` |
| A stolen worker machine | An administrator revokes it; its secret and its tasks end at once | VERIFIED: `test_workforce.py` |
| A worker asks for credentials it does not need | Only for a running task of its own that refers to the credential | VERIFIED: `test_credentials.py` |
| A worker reports false results | **Not prevented.** Whoever controls the machine controls the results. Evidence and the target system's own records allow a check | accepted risk |
| A manipulated workflow opens any program or folder | The worker's owner allows programs and folders on the machine itself | VERIFIED: `test_desktop.py`, `test_connector_files.py` |

### 3. Database

| Threat | Answer | Evidence |
|---|---|---|
| Injected SQL | Values are always bound parameters. Statements in workflows are fixed text | VERIFIED for workflows: `test_connections.py`. For the platform itself: reviewed, every statement is built from constants |
| The application deletes traces | Its login may not change or delete the audit history and evidence | VERIFIED: `test_operations.py` |
| The owner of the database changes everything | **Not prevented.** Only this person's trustworthiness and copies outside help | accepted risk |

### 4. Vault

| Threat | Answer | Evidence |
|---|---|---|
| The platform's access is stolen | It allows only reading, writing and deleting of tenants' values; no listing | VERIFIED: `test_credentials.py` |
| Vault is closed or unreachable | Tasks with credentials fail with a clear reason; nothing falls back to an unsafe place | VERIFIED: `test_credentials.py` |

### 5. Other systems

| Threat | Answer | Evidence |
|---|---|---|
| A credential is sent to a wrong server | Allowed servers per credential; redirects are not followed | VERIFIED: `test_api_request.py`, `test_credentials.py` |
| A payment runs twice | Changes are never repeated without knowing the outcome; the execution ends as "unclear" and a person looks | VERIFIED: `test_api_request.py`, `test_connector_sql.py`, load test with a killed server |
| A website changes, and the bot clicks something else | Fixed selectors and checks in the workflow, screenshots, alerts for failures | partly: depends on how the workflow is built |

### 6. Untrusted content

| Threat | Answer | Evidence |
|---|---|---|
| Text in a mail or document gives orders to an AI model | The model has no rights of its own: only tools that the workflow offers, with limits and approvals | VERIFIED: `test_agents.py`: a change waits for a person, whatever the model asks for |
| A harmful document, archive or export | Sizes, number and depth are limited; nothing in it is executed; paths outside are refused | VERIFIED: `test_documents.py`, `test_migration_conversion.py`, `test_connector_files.py` |
| A manipulated package | Signature and checksums, trust in a key by a person | VERIFIED: `test_packages.py`, `test_extensions.py` |
| An extension with harmful code | **Not prevented by technology.** Its code has all rights of the worker's user. The owner of the worker decides whom to trust | accepted risk |

### 7. The supply chain

| Threat | Answer | Evidence |
|---|---|---|
| A library with a known weakness | Every build compares all libraries with public lists | see the [security report](../reports/security-report.md) |
| A library is replaced by a false one | Production images install fixed versions with checksums | VERIFIED: the build fails without them |
| A secret in the repository | Every build searches the whole history | see the [security report](../reports/security-report.md) |

## Risks that stay

| Risk | Who can lower it |
|---|---|
| No independent penetration test has been done | the client, with a specialist |
| Everything runs on one host; whoever takes it over has everything | the operator: updates, access, monitoring of the host |
| A person with `automation:manage` can build a harmful workflow | releases with approval for production; allowed programs and folders on workers |
| Two people who work together can go around the separation of duties | access reviews, audit history |
