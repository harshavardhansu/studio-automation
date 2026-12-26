# STUDIO AUTOMATION: Phase 5 report

- **Phase:** 5, Enterprise Connectors and Integration Platform
- **Date:** 2026-12-23
- **Status:** built and verified against test servers. The Microsoft 365 connector is SIMULATED. Not every integration category of the specification is built; see [section 9](#9-incomplete).
- **Gate:** approved by the client on 2026-12-26 ("Yes I approve"), together with Phases 6 to 9. Until then, work had gone on without waiting for an approval, on the client's message of 2026-12-23: "Yes resume do whatever you want, but I want to finish the project sooner."
- **Design:** [ADR-0011](../adr/0011-connector-framework.md) (framework, SQL, email), [ADR-0012](../adr/0012-oauth2-and-microsoft-365.md) (OAuth2, Microsoft 365), [ADR-0013](../adr/0013-sftp-connector.md) (SFTP). **How to add a connector:** [connectors.md](../engineering/connectors.md)

Evidence classes are as in the [build report](build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

## 1. Exit criterion

> At least one complete, real enterprise connector workflow must work end to end. Additional connectors must follow the same documented and tested SDK contract.

| Part | Assessment |
|---|---|
| One complete workflow, end to end | **Met, VERIFIED** on the live stack on 2026-12-22, against test servers. A workflow read overdue invoices from PostgreSQL, sent one reminder each through an SMTP server, and marked them in the database. The database and mailboxes were checked directly: two reminders, two marked rows, the invoice that was not due untouched. A second run sent nothing. |
| Same documented, tested contract | **Met, VERIFIED.** All four connectors pass `test_connector_contract.py`, which compares each implementation with its manifest. |

The servers were set up for this check. **No system of the client has been connected.**

## 2. What was built and how it works

| Feature | How it works |
|---|---|
| Connector framework | A connector is a manifest (settings, sign-in, operations, inputs, outputs, errors) in the backend and a class on the worker. The Studio and the Connections page build their forms from the manifest |
| Connections | One configured use of a connector, with settings, a credential reference, an optional environment, worker pool and limit of operations per minute |
| Operations | Run on a worker with the matching connector version. A definite failure is FAILED; a change that may have happened without confirmation is UNKNOWN and is never repeated |
| Tests and monitoring | "Test" and optional regular checks run on a worker. A connection that stops working is audited and reported |
| SQL: PostgreSQL, MySQL, SQL Server | `query`, `execute`, `executeMany`. Data goes in as bound parameters, never as SQL text. An unexpected number of changed rows rolls the change back |
| Email | `send`, `search`, `markRead`, `move` over SMTP and IMAP, with an optional list of allowed recipient domains |
| SFTP | `listFiles`, `readFile`, `writeFile`, `moveFile`, `deleteFile`. The server's key is checked; files appear complete or not at all |
| Microsoft 365 | `sendMail`, `searchMail`, `markRead`, `moveMail`, `listFiles`, `readFile`, `writeFile` for Outlook and SharePoint through Microsoft Graph |
| Credentials | New types: OAuth2 client credentials with secret or certificate, and SSH keys. Values are stored in Vault only |

## 3. What was tested against what

| Connector | Tested against | Result |
|---|---|---|
| SQL, PostgreSQL | PostgreSQL 18.7 with TLS | VERIFIED |
| SQL, MySQL | MySQL 8.4, on GitHub only | VERIFIED. A connection cut during a statement was not tested |
| SQL, SQL Server | SQL Server 2022, Developer edition, with TLS, here and on GitHub | VERIFIED. SQL sign-in only |
| SQL, MariaDB | nothing | UNVERIFIED. **Since 2026-12-25 VERIFIED** with MariaDB 11.8, on GitHub only, by the same tests as MySQL |
| Email | GreenMail 2.1.3 without encryption; refused recipients and lost confirmations against a scripted server | VERIFIED |
| Email over TLS or STARTTLS | only that an untrusted certificate is refused | A successful encrypted sign-in is UNVERIFIED. **Since 2026-12-25 VERIFIED:** both ways, with the certificate of a private authority (`test_connector_mail.py`) |
| SFTP | OpenSSH 10.3, with password and Ed25519, ECDSA and RSA keys; an impostor server; connections cut during transfers; live | VERIFIED. Servers of other makes: UNVERIFIED |
| Microsoft 365, OAuth2 | a stand-in written from Microsoft's documentation, in tests and in one live workflow | **SIMULATED.** To finish: the checklist in the [setup guide](../operations/microsoft-365.md) with a real tenant |

## 4. Tests

[GitHub run 51312280460](https://github.com/harshavardhansu/studio-automation/actions/runs/51312280460), commit `3a70113`:

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend, with real PostgreSQL and Vault | 863 | 0 | 0 |
| Worker, on Windows | 91 | 0 | 42: need Docker and run in the next suite |
| Connectors, against real servers in containers | 79 | 0 | 1: the MySQL case named above |
| Frontend | 26 | 0 | 0 |

Static checks (ruff, mypy strict, module boundaries, TypeScript, oxlint) are clean.

**Found and fixed on the way:** two desktop tests failed on 2026-12-23 because a window was still closing when the automatic last screenshot was taken. A real task would have been reported as failed although all its steps were done. The missing picture is now only noted.

## 5. Changes to files, API, database and configuration

- **Files:** `backend-py/studio/connections/`, `backend-py/studio/connectors/`, `worker-py/studio_worker/connectors/`, `worker-py/studio_worker/oauth2.py`, `frontend/src/pages/ConnectionsPage.tsx` and their tests. All changes: `git diff b0394ba 3a70113`.
- **API:** `/connectors`, `/connections` (list, create, read, change, delete, test, checks); for workers `/connection-checks/{id}/credential` and `/result`; the heartbeat hands out connection tests.
- **Database:** V6 (connections, checks, rate limits), V7 (OAuth2 credentials), V8 (SSH keys).
- **Permissions:** `connection:read`, `connection:manage`.
- **Configuration:** `STUDIO_CONNECTOR_TESTS` selects the large test servers. No new setting for operation.

## 6. Security verification

VERIFIED by tests unless stated otherwise:

- A credential goes only to its allowed hosts; checked when saving, before dispatch and by the worker.
- A worker receives a credential only for its own running task or connection test; every use is audited.
- No password appeared in evidence, tasks, steps or audit entries (live check).
- Certificates and server names are checked. Unencrypted connections work only to the worker's own machine.
- Connections are isolated between tenants.
- **Accepted risk:** any workflow author can use any connection of the tenant. Permissions per connection do not exist.

## 7. Performance

Not measured: UNKNOWN. Connection tests start within about 10 seconds, because they travel with the worker's heartbeat.

## 8. Specification coverage

| Section | State |
|---|---|
| A. Framework | Built |
| B. Integrations | Built: REST (API request, Phase 4), SQL, SFTP, email; Microsoft 365, Outlook and SharePoint SIMULATED. Others: not built |
| C. Security | Built, except signing in on behalf of a person |
| D. Lifecycle | Configuration, versions, compatibility checks, diagnostics, monitoring: built. Connectors are installed with the product; there is no separate installation or update |

## 9. Incomplete

- **Not built:** SOAP, OpenAPI import, Active Directory, SAP, Oracle, Salesforce, ServiceNow, messaging systems, mainframe, Citrix. Services with a REST API can be called with the API request activity and an OAuth2 credential: INFERRED, not tested with any of them.
- The email connector does not support OAuth2, so it cannot be used with Microsoft 365 or Gmail.
- SQL Server: no Windows or Microsoft Entra sign-in.

## 10. Needed from the client

1. A Microsoft 365 administrator who follows the [setup guide](../operations/microsoft-365.md), a test mailbox and a test site.
2. Which business systems come first. That decides which connectors to build next.
3. A test account for each of those systems.

## 11. Remaining risks

| Risk | Effect |
|---|---|
| Microsoft may behave differently from the stand-in | The Microsoft 365 connector may need corrections |
| Real mail servers require encryption, which was not tested with a successful sign-in (it has been since 2026-12-25) | Possible corrections before first use |
| The SQL Server driver is adapted in four places | Its version is pinned; an update needs the full test run |

## 12. Assessment

The exit criterion is met against test servers. The phase is **complete for the exit criterion and partially complete against the full list of integration categories.**
