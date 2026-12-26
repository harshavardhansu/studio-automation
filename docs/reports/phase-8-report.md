# STUDIO AUTOMATION: Phase 8 report

- **Phase:** 8, Governance, Observability and Business Insights
- **Date:** 2026-12-24
- **Status:** built and verified in tests and on the live stack. Security scans and the threat model are not part of it; they come with the security tests of Phase 9.
- **Gate:** approved by the client on 2026-12-26 ("Yes I approve"), together with Phases 5 to 7 and 9. Until then, work had gone on without waiting for an approval, on the client's message of 2026-12-23: "Yes resume do whatever you want, but I want to finish the project sooner."
- **Design:** [ADR-0017](../adr/0017-governance.md) (releases, access reviews, retention), [ADR-0018](../adr/0018-monitoring-insights-telemetry.md) (monitoring, insights, telemetry). **For administrators:** [guide](../operations/monitoring.md)

Evidence classes are as in the [build report](build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

## 1. Exit criterion

> Administrators can govern access, inspect real execution evidence, investigate failures, monitor workers and view accurate operational metrics with appropriate tenant restrictions.

**Met.** Checked on the live stack on 2026-12-24:

| Part | What was done | Evidence |
|---|---|---|
| Govern access | An execution in production was refused without a release. The developer who asked for the release could not approve it; the administrator approved it in the browser. A wrong version was rolled back, and its schedule moved back with it | VERIFIED, approval OBSERVED in the browser |
| Inspect real evidence | The evidence package of an execution: 8 files, all checksums right | VERIFIED |
| Investigate failures | A real failure: a page on the internet had changed. The screenshot in the evidence showed it. One trace held the request, the engine and the worker's task | VERIFIED |
| Monitor workers | A worker that was switched off raised an alert after 5 minutes | VERIFIED |
| Accurate figures | The Insights page and direct queries to the database gave the same numbers: 47 executions, 31 succeeded, 14 failed, 2 unclear, median 4.4 seconds | VERIFIED |
| Tenant restrictions | Members see figures of their workspaces only, other tenants see nothing | VERIFIED by tests |

## 2. What was built and how it works

| Feature | How it works |
|---|---|
| Rules of an environment | Only released versions, number of approvals, allowed roles, emergency stop with a reason. The engine checks them for every kind of start |
| Releases | Developers ask, others approve. Neither the one who asked nor the one who published can approve; this cannot be switched off. Triggers and queues move with a release and back with a rollback |
| Access reviews | A list of all role assignments; somebody decides for each. Nobody decides about their own, and the last administrator stays |
| Audit history | Search, security events, export with checksums, verification in the background |
| Retention | Days per kind of data. Without a rule, nothing is deleted. The database protects the last 30 days, the audit history and executions on hold |
| Alerts | 17 kinds, checked every minute. One lasting problem is one alert. A rule can start an automation, for example to send a mail |
| Service levels | At most so many minutes for so many percent of the executions, optionally done by a time of day |
| Insights | Executions, times, failures with causes, queues, workers, service levels, cost, savings, migration progress |
| Evidence package | Everything about one execution as a zip file with checksums |
| Telemetry | Traces and metrics in the format of OpenTelemetry, logs as JSON. Off until an address is set |
| Limits | Requests per minute per caller, and largest size of a request |

**Measured, calculated and estimated figures are kept apart.** Cost needs rates and savings need assumptions; somebody has to enter both, with a source. Without them the page says "unknown". Estimates carry a mark.

## 3. Coverage of the specification

| Point | State |
|---|---|
| Access by attributes ("ABAC where required") | Environment, workspace, criticality and origin are used in fixed rules. A free language for rules was not built; no need for one is known |
| Encryption in transit | Between browser and server it needs the deployment (Phase 9). Connections to other systems check certificates |
| Encryption at rest | Credentials are encrypted in Vault. The database's disk has to be encrypted by whoever runs it |
| Threat model, dependency scans, handling of vulnerabilities | **Not built in this phase.** Planned with the security tests of Phase 9 |
| Everything else in the list for Phase 8 | Built |

## 4. Tests

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend, with real PostgreSQL and Vault | 1192 | 0 | 0 |
| Worker, on Windows | 187 | 0 | 48: 45 need Docker and run in the next suite; 3 belong to Phase 9 and needed the backend's program (corrected since) |
| Connectors, against real servers in containers | 113 | 0 | 2: one test is for Windows only, one is not possible with MySQL |
| Frontend | 43 | 0 | 0 |

These are the numbers of [GitHub run 51535055757](https://github.com/harshavardhansu/studio-automation/actions/runs/51535055757), commit `c6eaf54`, which also holds the first part of Phase 9.

**The run before it failed.** For the last commit of Phase 8 alone (`6f83342`), 1126 backend tests passed and one failed: Linux does not know the time zone name "Asia/Calcutta", which browsers in India still send. On Linux the Insights page would have refused that name. The platform now brings its own time zone data, and four such names are tested.

## 5. Found and fixed during the live check

| Problem | Correction |
|---|---|
| Insights failed with the time zone name "Asia/Calcutta" | See above |
| When the keys of the identity provider were renewed during a request, that request could fail | Each request now works on one set of keys; found by a test |
| A worker could use a connection that the server was just closing | The worker gives up unused connections after 2 seconds |
| The test page example.com had changed | The check now uses its own page |

## 6. Not checked, or only partly

- **Not clicked through in the browser:** the forms for rules, service levels, rates, assumptions, holds and retention; completing an access review. All are covered by tests through the API.
- **The page System status** was checked through the API only.
- **Retention on the live stack:** the data there is younger than 30 days, so nothing could be deleted. VERIFIED by tests only.
- **Savings on real processes:** nobody has entered real rates or assumptions. No business result is claimed.
- **Alerts by mail:** a rule started an automation on the live stack. Sending a mail from it is checked with the templates of Phase 9.

## 7. Changes to files, API, database and configuration

- **Files:** `backend-py/studio/{operations,insights}/`, `backend-py/studio/controlcenter/internal/{environments,releases}.py`, `backend-py/studio/identity/internal/reviews.py`, `backend-py/studio/shared/{telemetry,limits,security}.py`; the pages Releases, Monitoring, Insights and Governance. All changes: `git diff 9a442a5 6f83342`.
- **API:** `/releases`, `/environments/{id}/rules`, `/environments/{id}/stop`, `/execution-policy`, `/access-reviews`, `/audit-events/export`, `/alert-rules`, `/alerts`, `/service-levels`, `/retention`, `/insights`, `/executions/{id}/hold`, `/executions/{id}/evidence-package`, `/platform/status`.
- **Database:** V11, 14 new tables, and three functions that are the only way for the application to delete old data.
- **Permissions:** `release:request`, `release:approve`, `monitor:read`, `monitor:manage`, `insight:read`, `insight:manage`, `governance:read`, `governance:manage`.
- **Configuration:** `OTEL_EXPORTER_OTLP_ENDPOINT`, `STUDIO_LOG_FORMAT`, `STUDIO_REQUESTS_PER_MINUTE`, `STUDIO_REQUEST_BURST`.
- **New dependencies:** backend `fastapi[opentelemetry]`, `tzdata`; worker `psutil`.

## 8. Security verification

VERIFIED by tests:

- Neither the requester nor the publisher of a version can approve its release.
- The application cannot delete evidence or history that the database protects, not even with its own database login.
- Changed or missing entries of the audit history are noticed and raise an alert.
- Forged tokens, wrong claims and withdrawn keys are refused.
- Traces and metrics hold no inputs, results or search texts.
- Too many or too large requests are refused.

## 9. Performance

On this PC with one caller, common requests took 14 to 43 milliseconds in the median. This is one measurement without load. Load is measured in Phase 9.

## 10. Remaining risks

| Risk | Effect |
|---|---|
| A tenant with a single person | Cannot approve releases. It has to leave them off or add a second person |
| Whoever owns the database | Can change everything, including the audit history. Only copies outside the platform protect against that; the export is meant for them |
| The platform itself is down | It cannot report that. Something outside has to check it |

## 11. Needed from the client

1. Who may approve releases, and how many approvals production needs.
2. How long evidence and execution details have to be kept.
3. Real rates and assumptions, if cost and savings are to be shown.

## 12. Assessment

The exit criterion is met. The phase is **complete, except for the threat model and the scans, which follow in Phase 9.**
