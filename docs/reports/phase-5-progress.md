# STUDIO AUTOMATION: Phase 5 progress

- **Date:** 2026-12-23
- **Status:** in progress. The connector framework, the SQL, email and SFTP connectors and OAuth2 are built. The Microsoft 365 connector is built but not yet tested with Microsoft.
- **Design:** [ADR-0011](../adr/0011-connector-framework.md). **How to add a connector:** [connectors.md](../engineering/connectors.md)

Evidence classes are as in the [build report](build-report.md).

## Exit criterion

> At least one complete, real enterprise connector workflow must work end to end. Additional connectors must follow the same documented and tested SDK contract.

**Shown on the live stack on 2026-12-22, VERIFIED against test servers.** A workflow read overdue invoices from PostgreSQL, sent one reminder each through an SMTP server, and marked them in the database. The database and the mailboxes were checked directly: two reminders, two marked rows, the invoice that was not due untouched. A second run sent nothing. With the database stopped, the run failed with the reason, the connection turned to FAILED and a notification was sent. No password appeared in evidence, tasks, steps or audit entries.

The database and mail server were set up for this check. No system of the client has been connected.

## What was tested against what

| Connector | Tested against | Result |
|---|---|---|
| SQL, PostgreSQL | PostgreSQL 18.7 with TLS | VERIFIED |
| SQL, MySQL | MySQL 8.4, in the CI job "Connectors" only (disk space on the development machine) | VERIFIED: [run 51125723052](https://github.com/harshavardhansu/studio-automation/actions/runs/51125723052). A connection cut during a statement was tested on PostgreSQL only |
| SQL, MariaDB | nothing | UNVERIFIED |
| Email | GreenMail 2.1.3 (SMTP and IMAP test server) without encryption; refused recipients and lost confirmations against a scripted server | VERIFIED |
| Email over TLS or STARTTLS | only that an untrusted certificate is refused | A successful encrypted sign-in is UNVERIFIED |
| SFTP | OpenSSH 10.3, with password and Ed25519, ECDSA and RSA keys; an impostor server; connections cut during transfers. Live: files listed, read, answered and archived; a changed server key was refused | VERIFIED. Servers of other makes: UNVERIFIED |
| Microsoft 365 | a stand-in written from Microsoft's documentation, in tests and in one live workflow (find, save, reply, file) | **SIMULATED.** To finish: the checklist in the [setup guide](../operations/microsoft-365.md) with a real tenant |
| OAuth2 with secret and certificate | the same stand-in, which checks signatures and claims | SIMULATED for Microsoft |

## Specification coverage

| Section | State |
|---|---|
| A. Framework | Manifests, SDK, contract test, sign-in, settings, inputs and outputs, validation, error codes, retries, rate limits across workers, evidence, versions, health checks: built |
| B. Integrations | REST (API request, Phase 4), SQL databases (PostgreSQL, MySQL), email and SFTP: built. Microsoft 365, Outlook and SharePoint: built, SIMULATED. The others: not started |
| C. Security | Credential references, rotation, allowed hosts, permissions, connection tests, audit, OAuth2 client credentials with secret or certificate: built. Signing in on behalf of a person: not built |
| D. Lifecycle | Configuration, versions, compatibility checks, diagnostics, monitoring: built. Connectors are installed with the product; there is no separate installation or update |

## Known limits

- The email connector does not support OAuth2. For Microsoft 365, use its own connector. Gmail is not supported.
- SQL Server and Oracle are not supported.
- Any workflow author can use any connection of the tenant.
- Connection tests travel with the worker's heartbeat and start within about 10 seconds.
