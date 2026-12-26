# STUDIO AUTOMATION: Phase 9 report

- **Phase:** 9, Enterprise Hardening, Marketplace and Production Readiness
- **Date:** 2026-12-25
- **Gate:** approved by the client on 2026-12-26 ("Yes I approve"), together with Phases 5 to 8. Until then, work had gone on without waiting for an approval, on the client's message of 2026-12-23: "Yes resume do whatever you want, but I want to finish the project sooner."
- **Design:** [ADR-0019](../adr/0019-packages-and-extensions.md) (packages), [ADR-0020](../adr/0020-resilience.md) (resilience), [architecture](../architecture/overview.md), [security](../security/architecture.md)

Evidence classes are as in the [build report](build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

## 1. Assessment in short

**The platform is ready for a pilot in a test environment of the client. It is not ready for production.**

What is missing for production cannot be done by the developers alone:

1. an independent penetration test,
2. a run on the client's servers, with the client's sign-in and network,
3. real processes of the client, with results that the client has agreed to,
4. decisions about availability, retention and support.

Section 9 lists everything that stands between a pilot and production.

## 2. The twelve points of the final acceptance

An automatic test installs the product from nothing, in the form that is meant for production, and goes through the points: in a real browser, with a second factor, with the real worker program ([`e2e/test_acceptance.py`](../../e2e/test_acceptance.py)). On Linux machines of GitHub it passes in **Chrome, Edge and Firefox** ([run](https://github.com/harshavardhansu/studio-automation/actions/runs/51672806160)). On the Windows computer of the developers every step has passed too, but not all of them in one run.

The example: somebody orders from a new supplier. A robot registers the supplier on a website and writes the order into the database of the company. Website and database belong to the test.

| # | Point | What was shown | Evidence |
|---|---|---|---|
| 1 | Create and publish a workflow | A developer adds an activity by hand. As long as something is missing, "Publish" is off. Then the workflow is imported, saved and published | VERIFIED in the browser |
| 2 | Durable orchestration | One of two servers was killed in the middle of 1,000 executions: all succeeded, none twice | VERIFIED ([measurement](performance-report.md#recovery)) |
| 3 | An authenticated worker executes it | The worker signs in with its own secret and checks the platform's certificate | VERIFIED |
| 4 | The result can be verified | The order is looked up in the company's database, not in the platform | VERIFIED |
| 5 | State is persisted | Every step is still there after restarts, and after the restore of point 12 | VERIFIED |
| 6 | Errors are handled safely | A negative amount is refused before the start. A duplicate reference is refused by the database; nothing changes, and the reason is shown | VERIFIED |
| 7 | No duplicate business operations | The same request twice starts once. A worker killed in the middle of a change: the execution ends as "unclear" and nobody repeats it | VERIFIED |
| 8 | Access controls | Production wants a release. The developer cannot approve the own one, the administrator can. A viewer sees no "Run", and the server refuses it. A stranger with an account finds nothing | VERIFIED in the browser |
| 9 | Audit and evidence | Screenshots of the execution, the evidence package with matching checksums, and the check of the audit history | VERIFIED in the browser |
| 10 | A legacy automation is migrated | A public example bot of Automation Anywhere: imported, converted, run, and compared with an agreed result. **None of the client's own bots yet** | VERIFIED for this bot |
| 11 | Claims have evidence | [Performance and recovery](performance-report.md), [security](security-report.md) | VERIFIED on a laptop and on a small Linux machine |
| 12 | Deployment and recovery are documented | The test uses the scripts of the guide. It destroys the installation and builds a new one from the encrypted backup: people, history, credentials and the worker's identity are back, and work goes on. Then it updates to a next version while an execution runs, and goes back | VERIFIED |

## 3. What was built and how it works

| Feature | How it works |
|---|---|
| Marketplace | A page with templates, own packages, all connectors, and publishers |
| Templates | Five that were tried against real servers: report by mail, documents from a folder, files from SFTP, approval by amount, alert by mail |
| Signed packages | Every file has a checksum, and one signature covers all. An administrator decides once whether to trust a key. The page shows what a package can do before it is installed |
| Versions and updates | An update goes into the draft. If somebody changed the workflow, the platform asks whether to keep or replace it |
| Extensions | Connectors from others, for platform and worker. The operator installs them, never a tenant, because they are programs |
| Resting connections | After 5 failures in a row a connection rests. Its tasks wait instead of failing, and go on when the system is back |
| Limit for open executions | 10,000 per tenant. After that, starts are refused or wait |
| Production installation | One Linux host: gateway with TLS, two servers, PostgreSQL, sign-in with a second factor, Vault with five keys |
| Backup and restore | One encrypted file with both databases and Vault. The host itself cannot read it |
| Updates and the way back | New servers start beside the old ones, and only when they answer do the old ones leave. If they do not start, nothing changes |
| Measuring tool | Load, bursts, killed servers, database outages, endurance ([how](../engineering/benchmarks.md)) |
| Security scans | Libraries, images, secrets and program code, on every push |
| Documents | Guides for users, administrators and developers, runbooks, plan for pilot and training ([all](../README.md)) |

## 4. Coverage of the specification

| Part | State |
|---|---|
| A. Marketplace | Built. "Activity packages" are connectors with their operations; other kinds of new activities need a change of the platform |
| B. Performance | Measured and improved |
| C. Reliability | Built, **except high availability**: database, sign-in and Vault exist once. If the host is lost, it has to be restored |
| D. Security validation | Done, **except the penetration test**, which needs an independent specialist |
| E. Testing | All kinds of the list exist, see section 5 |
| F. Production operations | Built for one host with Docker Compose. Training is planned and has material, but nobody has been trained |
| G. Final acceptance | Section 2 |

## 5. Tests

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Server, with real PostgreSQL and Vault | 1270 | 0 | 0 |
| Worker, on Windows | 200 | 0 | 55: 54 need Docker and run in the next suite, one is for Linux |
| Connectors, on Linux against real servers | 132 | 0 | 3: one is for Windows, two are not possible with MySQL and MariaDB |
| Pages | 50 | 0 | 0 |
| Whole product, in three browsers | 15 steps each | 0 | 0 |
| Scans of libraries, images, secrets and program code | nothing open | | |

These are the numbers of [GitHub run 51672806160](https://github.com/harshavardhansu/studio-automation/actions/runs/51672806160), commit `20f8a20`.

**Earlier runs failed.** Among the reasons were faults of the product; they are in section 6. Others were mistakes in the tests themselves.

**Templates and resilience on the live stack** (2026-12-24, VERIFIED unless marked):

- *Report by mail:* 8 rows, the same as a direct query; the Excel file arrived with the mail.
- *SFTP:* 2 files fetched; the second run fetched none.
- *Approval:* 999.50 passed the limit of 1,000; 2,500 asked a person, who refused.
- *Documents:* a clear invoice went through, a doubtful one asked a person.
- *Alert:* opened 38 seconds after the failures, and the mail arrived.
- *Database stopped:* after 5 failures the connection rested, 4 waiting executions succeeded after its return, 3 that were already running failed.
- *Extension:* a connector of our own ran on a real worker, and was refused before its key was trusted.
- The pages of the marketplace: OBSERVED in the browser. Uploading, trusting and installing a package from another company is part of the test of the whole product.

## 6. Found and corrected

Most of these showed only when the whole product ran together:

| Problem | Correction |
|---|---|
| After a new sign-in, people landed on the start page instead of where they had been | They return to their page |
| Messages covered the buttons "Save" and "Publish" | They appear at the bottom right |
| A workflow with 500 activities took 13 seconds to open | About 1 second |
| After a restore, Vault closed itself again although the script had said "open" | The restore ends with a closed Vault and says so |
| Specially made comments in an SQL statement could block a worker | Such a statement is read in no time, and its length is limited |
| The production servers did not start on Linux: they could not read the folder for extensions | Rights corrected; an unreadable folder no longer stops the platform |
| Excel reports had their columns in a changed order | Queries now also give the order |
| A damaged package caused an internal error | It is refused with a reason |
| Every request wrote to the database without need; long lists were counted completely | 40 % more requests per second, and twice as many starts, see the [performance report](performance-report.md#what-the-measurements-improved) |
| The gateway image had known weaknesses | Built from corrected parts |
| An update made the platform unreachable for 35 seconds, and longer if the new version did not start | See section 3 |
| The installation scripts were not marked as executable, and one command of the recovery guide failed | Corrected; the test uses them as the guide says |

## 7. Not checked, or only partly

- **On the client's side:** servers, network, sign-in through a directory, business systems, own bots.
- **Certificates from Let's Encrypt:** need a public name. The test uses certificates that the gateway makes itself.
- **Microsoft 365 and Claude:** SIMULATED, only tested against stand-ins (Phases 5 and 6).
- **Connectors that do not exist:** SAP, Oracle, Salesforce, ServiceNow, mainframe, Citrix and others. Systems with a web interface or a REST interface can be used through the browser or the activity "API request".
- **Side-by-side run with a real Control Room:** no access to one.
- **Open points of earlier phases** are in their reports. Closed in this phase: mail over encrypted connections, and MariaDB.
- **Several hosts, hundreds of real workers, weeks of operation.**
- **Safari, telephones, aids for people with disabilities.**

## 8. Changes to files, API, database and configuration

- **Files:** `backend-py/studio/packages/`, `backend-py/studio/{extensions,migrate}.py`, `backend-py/benchmarks/`, `worker-py/studio_worker/extensions.py`, `frontend/src/pages/MarketplacePage.tsx`, `deploy/`, `e2e/`, `examples/`, and the documents. All changes: `git diff 6f83342`.
- **API:** `/packages`, `/packages/create`, `/packages/own-key`, `/trusted-publishers`, `/package-installations`; the state of a resting connection in `/connections`. The [complete description](../api/openapi.json) is compared with the program in every build.
- **Database:** V12 (packages, publishers, installations, resting connections), V13 (servers may read the version of the database).
- **Permissions:** `package:read`, `package:manage`.
- **Configuration:** `STUDIO_MAX_OPEN_EXECUTIONS`, `STUDIO_EXTENSIONS_DIR`, `STUDIO_OIDC_DISCOVERY_URI`, and `..._FILE` for every secret.
- **Worker:** `studio-worker add-extension`, `remove-extension`, `extensions`. It also runs on Linux now, without Windows programs.
- **New libraries:** `cryptography` in the platform and the worker, for signatures. The gateway is Caddy.

## 9. Between a pilot and production

| What | Who |
|---|---|
| Penetration test, and correcting what it finds | client, with a specialist |
| Installation on the client's host, with its names and certificates; measuring again there | together |
| Sign-in through the client's directory | together |
| Decide how long an outage may last. If minutes are too long: a second host, a standby database, continuous archiving | client decides, then developers build |
| How long data is kept; who approves releases; who holds the keys of Vault | client |
| First processes with agreed results, side by side with the old ones | together ([plan](../operations/pilot-and-rollout.md)) |
| Who runs the platform, takes calls and reacts to weaknesses | client |
| Look at the licence of Vault (Business Source License) | client's legal department |

## 10. Performance and security

- **Performance:** with 200 people at work, half of the answers came within 17 ms and 95 % within 48 ms. Of 500 schedules due in the same second, 95 % had started after 8.3 seconds. On a small Linux machine it is faster still: 95 % of the answers within 10 ms. The proposed targets are met on both. [Report](performance-report.md)
- **Security:** no known weakness of the levels high or critical in our images and libraries, with one documented exception that does not concern us. All 219 endpoints of a tenant refuse strangers. [Report](security-report.md)

## 11. Remaining risks

| Risk | Effect |
|---|---|
| Only the developers have tested | Others will find what they did not think of. That is what the pilot is for |
| Everything on one host | Its loss means hours without the platform, and up to a day of lost data with daily backups |
| Real processes differ from examples | Converted bots need work by hand. How much is UNKNOWN until some have been tried |
| The audit history is written one entry after the other | About 35 starts per second and tenant on this laptop, so about 100,000 an hour (calculated). Larger bursts wait |
| Whoever owns the database or a worker's machine | can change what is stored or reported there ([threat model](../security/threat-model.md)) |

## 12. Needed from the client

1. ~~Review of Phases 5 to 9~~: approved on 2026-12-26.
2. A host, names and certificates for the pilot, and somebody who looks after it.
3. One to three real processes with test access and agreed results; one or more own bots of Automation Anywhere.
4. Microsoft 365: an administrator who follows the [guide](../operations/microsoft-365.md), with a test mailbox.
5. A key for an AI model, if AI is wanted, and some documents without confidential content.
6. A specialist for the penetration test, before the first productive use.
7. The decisions of section 9.

## 13. Exit criterion

> All agreed release acceptance criteria are satisfied, outstanding risks are documented and the release has been assessed for production readiness.

- **Acceptance criteria:** the twelve points are shown, with the limits named in section 2. The client has not agreed on further criteria yet.
- **Risks:** documented here, in the security report and in the threat model.
- **Assessment:** ready for a pilot, not for production.

The work of the developers for this phase is complete. **The client approved the phase on 2026-12-26.** That does not change the assessment: what stands between a pilot and production is in section 9.
