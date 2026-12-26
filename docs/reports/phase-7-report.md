# STUDIO AUTOMATION: Phase 7 report

- **Phase:** 7, Automation Anywhere Migration Platform
- **Date:** 2026-12-24
- **Status:** built and verified with bots the vendor publishes as examples. **None of your own bots has been migrated yet.**
- **Gate:** approved by the client on 2026-12-26 ("Yes I approve"), together with Phases 5, 6, 8 and 9. Until then, work had gone on without waiting for an approval, on the client's message of 2026-12-23: "Yes resume do whatever you want, but I want to finish the project sooner."
- **Design:** [ADR-0016](../adr/0016-automation-anywhere-migration.md). **How to migrate a bot:** [guide](../operations/migration-automation-anywhere.md)

Evidence classes are as in the [build report](build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

## 1. Exit criterion

> A representative Automation Anywhere automation must be inventoried, analyzed, mapped, migrated or reconstructed, tested and compared against an agreed expected outcome.

**Met with two public example bots, VERIFIED** on the live stack on 2026-12-24:

| Bot | What it does | Expected outcome | Result here |
|---|---|---|---|
| RPAChallenge_Recorder | Downloads an Excel file and fills in a web form ten times. The form's fields move every time | The page counts the fields itself: "100% ( 70 out of 70 fields)" | **70 of 70** in 11.5 seconds of page time; again 70 of 70 in production after acceptance |
| ExcelDownloadLoop_macOS | Downloads an Excel file, reads every row, adds up a column | The authors document their run: 390 rows | **390 rows** |

Both went the whole way: import, inventory, conversion, one open point filled in by hand, publishing, test on a real worker, comparison. For the form bot also acceptance, a run in production, cutover and rollback.

**Open for the client:** the expected outcomes come from the page and from the authors. A result agreed for one of *your* bots needs an export and a person who knows what the bot has to do.

A third bot, DateResolver, gives the date text that follows from Java's rules for this format. The original was not run, so this is INFERRED. The first run showed that my conversion ignored the time zone of the bot's machine; this was fixed.

## 2. What was built and how it works

| Feature | How it works |
|---|---|
| Import | Export of the Control Room (zip) or the content of one bot. Nothing in it is executed. Passwords and keys typed into a bot are removed and reported |
| Inventory and risk | Variables, inputs, outputs, packages, applications, servers, files, databases, called bots; risk low, medium or high by rules, with the reasons |
| Compatibility registry | 270 features with their class: directly supported, convertible, requires reconstruction, requires manual review, not supported |
| Conversion | By fixed rules, without AI. Every line ends as converted, to check, not needed, or to be built. What is to be built becomes an open point that blocks publishing |
| Mapping | Names of connections and credentials per project |
| Tests | Cases by hand, suggested inputs, or recorded runs from a CSV file. Results count after somebody responsible has agreed |
| Acceptance, cutover, rollback, batches, history, report | A migrated automation runs in production only in the accepted version |
| Browsers that stay open; Files and Excel | New for all workflows, because bots need them |

## 3. How much is converted

26 real bots from public sources, 1,233 lines:

| Result | Lines | Share |
|---|---|---|
| Converted | 710 | 58 % |
| Not needed (comments, steps, closing a file) | 346 | 28 % |
| Converted, to check by a person | 63 | 5 % |
| To be built by a person | 114 | 9 % |

**These are example bots.** Your bots can differ; the import shows the figures for them before any work starts. Not converted at all: work in Windows applications by the recorder, scripts (Python, VBScript, DLL), Word, SAP, pictures on the screen, Excel macros.

## 4. What was tested against what

| Part | Tested against | Result |
|---|---|---|
| Reading exports | the vendor's own export of two bots, unchanged, and single bots from 2020 to 2026 | VERIFIED |
| Conversion rules | the bots above, and 89 automated tests | VERIFIED for the rules tested. The meaning of some settings is INFERRED, because the vendor does not document the format |
| Production lock | the engine: refused before acceptance, allowed after, refused after rollback; also through a calling workflow | VERIFIED |
| Files and Excel, open browser | real files and Chrome, on Windows and Linux | VERIFIED |
| Pages | the browser | OBSERVED. Batches and the import dialog were not clicked through; the export was imported through the API |
| Side-by-side run with the original | nothing: there is no Control Room here | **UNVERIFIED** |

## 5. Tests

[GitHub run 51523413945](https://github.com/harshavardhansu/studio-automation/actions/runs/51523413945), commit `9a442a5`:

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend, with real PostgreSQL and Vault | 1083 | 0 | 0 |
| Worker, on Windows | 185 | 0 | 45: need Docker and run in the next suite |
| Connectors, against real servers in containers | 113 | 0 | 2: one test is for Windows only, one is not possible with MySQL |
| Frontend | 36 | 0 | 0 |

Static checks (ruff, mypy strict, module boundaries, TypeScript, oxlint) are clean.

**Earlier runs failed:** on Linux the files connector returned a wrong file name for a Windows path and told upper from lower case in file patterns (real errors, fixed), and one desktop test did not wait long enough for the first start of PowerShell (the test was fixed).

## 6. Changes to files, API, database and configuration

- **Files:** `backend-py/studio/migration/`, `backend-py/studio/workflow/cel/library.py`; on the worker `connectors/files.py`, `folders.py`, `browser.py`; the Migration pages. All changes: `git diff 7d303a4 9a442a5`.
- **API:** `/migration-projects`, `/migration-bots`, `/migration-tests`, `/migration-compatibility`.
- **Database:** V10 (migration projects, bots, tests, runs, history; accepted version of an automation; browser sessions).
- **Permissions:** `migration:read`, `migration:manage`, `migration:accept`. Developers do not get the last one.
- **Configuration:** on the worker `studio-worker allow-folder`.
- **New dependencies of the worker:** `openpyxl`, `defusedxml`.

## 7. Security verification

VERIFIED by tests:

- Passwords, keys and tokens in a bot never reach the database, also when they are hidden in embedded tasks. Several public example bots did contain some.
- SQL statements with variables get parameters.
- Archives with too much data, too deep nesting or paths outside are refused.
- A workflow reaches only folders the worker's owner allowed, also through links and `..`.
- Whoever converts a bot cannot agree to its results or accept it, unless an administrator gives both permissions to one person.

## 8. Performance

Measured once, on this PC: the form bot 23 seconds in all, the Excel bot 12 seconds. Import and conversion of the examples took under a second per bot. Not measured with large inventories: UNKNOWN.

## 9. Incomplete

- Bots of Enterprise 10 and 11: the vendor's own tool has to bring them to Automation 360 first.
- Schedules, queues, user rights: not part of an export.
- Pages have English texts only.

## 10. Needed from the client

1. The export of one or more of your bots, without packages.
2. For each, what it has to do: inputs, results, and somebody who agrees to them.
3. Test access to the systems the bot uses.

## 11. Remaining risks

| Risk | Effect |
|---|---|
| Bots with much work in Windows applications | High share of manual work; visible after the import |
| The vendor changes its export format | Import refuses or rules need an update |
| A setting means something else than inferred | A test with agreed results shows it, therefore no production without one |

## 12. Assessment

The exit criterion is met with public bots. The phase is **complete for the exit criterion; its proof on the client's own bots is open.**
