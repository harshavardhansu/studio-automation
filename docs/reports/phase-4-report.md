# STUDIO AUTOMATION: Phase 4 report

- **Date:** 2026-12-22
- **Covers:** Phase 4, Digital Workforce and Automation Runtime, and the migration of backend and worker to Python
- **Status:** built, verified and **approved by the client on 2026-12-22**
- **Design:** [ADR-0007](../adr/0007-workers-and-browser-runtime.md) (workers, browser), [ADR-0008](../adr/0008-credentials-and-api-runtime.md) (credentials, API requests), [ADR-0009](../adr/0009-migration-to-python.md) (Python), [ADR-0010](../adr/0010-windows-desktop-automation.md) (desktop)

Evidence classes are as in the [build report](build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

## 1. Exit criterion

> The platform can dispatch an authorized workflow to a real registered worker, perform a controlled desktop, browser or API operation, verify its outcome and persist execution evidence.

**Met, VERIFIED on the live stack on 2026-12-22.** One workflow, on one registered worker, in 6 seconds:

1. sent an API request with a stored token to a local test service and checked for HTTP 201;
2. signed in to a test page in Chrome with a stored user name and password and checked the greeting;
3. filled in a real Windows form with the id from step 1 and checked the saved text.

Each step left a log or screenshot as evidence, shown on the execution page. Neither secret appeared in the evidence, steps, tasks, logs or the latest audit entries.

The test service, page and form were made for this check. No customer system has been automated.

## 2. What was built

| Specification section | State |
|---|---|
| A. Worker management | Registration with one-time keys, identity, capabilities, heartbeats, pools, minimum version, maintenance, automatic quarantine, history. VERIFIED |
| B. Windows automation | Allowed applications, keyboard and mouse, windows, elements by id, name and type, text checks, screenshots, session check. VERIFIED on a Windows Forms application |
| C. Browser automation | Steps, forms, sign-in with stored credentials, uploads of generated files, screenshots, page checks. VERIFIED in Chrome. Downloads record name, size and SHA-256; the file itself is not kept |
| D. API runtime | Requests, authentication, headers, checks of status and type, timeouts, retries, rate limits, parsing, credential references. VERIFIED |
| E. Runtime engineering | Leases, cancellation, graceful stop, crash recovery, limits, logs, evidence. VERIFIED. An installer for the worker does not exist; it is installed with pip |
| F. Attended and unattended | Browser (headless) and API tasks need no session. Desktop tasks run attended only |

New in the web interface: the **Credentials** page and step editors for desktop, credential, upload and download steps.

## 3. Verification

| Suite | Result |
|---|---|
| Backend (real PostgreSQL 18.7 and Vault 2.2.2) | 820 passed |
| Worker (real Chrome, real Windows application) | 51 passed |
| Frontend: type check, lint, tests, build | clean, 22 passed |
| GitHub checks, including desktop tests on a Windows runner | [run 51117090457](https://github.com/harshavardhansu/studio-automation/actions/runs/51117090457): all jobs passed |
| Static checks for Python: ruff, mypy strict, module boundaries | clean |
| Backend killed during a timer; worker killed during a task | VERIFIED live: continued after the restart; ended as UNKNOWN after 59 s |

## 4. Known limits

- **Unattended desktop automation is not offered**; the Windows setup for it has not been tested.
- **A really locked screen** was not tried. The rule that a locked session takes no desktop tasks is tested with a simulated lock: SIMULATED.
- **Desktop:** tested with one Windows Forms application only. Programs running as administrator, some Store apps and programs that reuse an open window are not supported. Stored credentials cannot be typed into desktop programs.
- **Any workflow author can use any credential of the tenant**, limited to its allowed hosts. Permissions per credential do not exist.
- **HTTPS** requests to a real external service, company proxies and private certificate authorities: UNVERIFIED.
- **Performance** has not been measured: UNKNOWN.
- **Vault** runs in a development setup that is not suitable for production.

## 5. Before Phase 5

Done on 2026-12-22: the SQL migrations moved to `backend-py/studio/migrations/`, and the Java `backend/` and `worker/` were deleted.

## 6. Corrected after approval

**Desktop tasks could close the user's own programs** (found and fixed on 2026-12-22). A program that the user opened while a desktop task ran was taken for part of the task, and could be closed at the end. Tasks now touch only the started program and what it starts itself. VERIFIED by a test that fails on the earlier code.
