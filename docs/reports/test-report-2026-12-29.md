# Test report, 2026-12-29

Every kind of test the project has, and some it did not have before, on one Windows laptop. Each fault got a test before it was corrected.

## In short

- **11 groups of faults were found and corrected** by the automatic tests. None lost data or let a stranger in.
- **Then every page was used by hand**, with mouse and keyboard, as administrator, developer, viewer and operator. That found **46 more flaws**, now corrected as well ([below](#by-hand)). Seven were serious. The worst: automations went on in a suspended tenant and in an archived workspace.
- After the corrections all tests that ran here passed.
- At the end, the test of the whole product ran here until all of it passed, in Chrome and in Edge. It found two more things:
  - One of these corrections was itself wrong: somebody without access saw an endless circle instead of the reason.
  - **Unsaved work in the Studio was lost** when the connection was away for a moment, just when the page renewed its sign-in. Now the page stays, and signs in again by itself. The product test has this situation too.
- Afterwards, two more things were improved: unsaved work in the Studio also survives a new sign-in, and the page of an execution no longer shows a step as waiting when all is done.
- Before the upload on 2026-12-31, all changes were read once more for weaknesses and searched for passwords. One small flaw was found and corrected: somebody who knew the id of an automation in another workspace could learn the names of its inputs by trying to make a queue for it. It was new in these changes, so no earlier version has it.
- The whole product in Firefox, the databases MySQL, MariaDB and SQL Server, the images and the search for weaknesses run on GitHub, with the push of these corrections.

## What was tested

| Kind | How much | Result |
|---|---|---|
| Code and types | server, worker, pages, tests of the product | no findings |
| Server | 1,298 tests, against a real PostgreSQL and Vault. Before the work by hand they ran 94.8 % of 16,575 lines | passed |
| Worker | 117 tests | passed |
| Connections | 101 tests against real servers; 29 more only on GitHub | passed |
| Pages | 172 tests | passed |
| Whole product | 18 steps on a production installation, in Chrome and in Edge: from the first sign-in to a backup, its restore, and an update during which the platform always answered | passed |
| Random requests | 11,649 for 217 functions | 1 fault |
| Damaged requests | about 22,000 copies of the requests of the other tests ([how](../engineering/testing.md)) | 1 fault |
| Random formulas | 278,939 | none failed, none was slow |
| Damaged files | 14,504 tables, 247 documents | several kinds of faults, now none |
| At the same moment | 12 people decide, save, publish or start the same thing at once | what may happen once, happened once |
| Pages as a person sees them | 36 pages as administrator, developer, viewer and operator; screen, phone, dark; Chrome, and the engine of Safari | faults below |
| Without a mouse | register, draw, publish | impossible before, works now |
| Libraries and passwords | all libraries; 68 commits | one known weakness, in a part of Pillow that is not used; no correction exists yet |
| Backup | taken in 3.6 s; restored and compared in 6.8 s | the same |
| Instructions | 289 links; the start on Windows | the start was described for macOS only |

## What was corrected

| Fault | Effect |
|---|---|
| "Run", "Add item" and "Add trigger" rewrote the inputs when the field was left | The window grew, and the click on the button missed |
| Time zones such as "Europe" or "America" | Internal error in Insights and service levels |
| A workflow with an activity without an id | Internal error instead of an explanation |
| An identity provider that answers with an error page or other keys | Internal error instead of "try again shortly" |
| An item was put back into an archived queue | It waited for ever |
| A damaged Excel file | Names of internal errors; writing could count as an unclear outcome |
| The description of the API | The tenant was missing in 219 functions, and refusals were described wrongly in all |
| `scripts/api-smoke-test.sh` | Did not run on Windows |
| The Studio without a mouse | Nobody could add, open or connect an activity |
| Pale texts on every page; buttons, fields and tables without names | Hard to read, and unclear for screen readers |
| 18 views wider than a phone; short labels cut off ("WA...") | Hard to use on a phone |

## By hand

An example company was set up, and everything a person does was done once: people, workspaces, drawing, running, deciding, schedules, queues, credentials, connections, a real robot in a real browser, documents, the marketplace, a bot of Automation Anywhere, releases, the emergency stop, alerts, figures, the audit history. Also what people do wrong: wrong passwords, empty fields, double clicks, damaged files, odd names.

**Serious: something happened that nobody expected**

| Flaw | Now |
|---|---|
| Suspending a tenant only locked its people out. Its schedules, queues and workers went on, and nobody could stop them | Nothing new starts; what runs is finished |
| A workspace or project could be archived with active automations. Their schedules went on unseen | It has to be empty of active things first |
| "Run" accepted an empty required text and ignored default values | Missing and wrong inputs are marked before anything starts |
| Schedules and queues could be saved although every run had to fail | They are checked when they are saved |
| Somebody with two devices was recorded as signing in with nearly every request | Each session is recorded once |
| The Studio showed the default value of an argument that had been removed at the next one | Every argument shows its own |
| "The approvers were notified" appeared even if there was no approver | It says only what is certain |

**In the way: people could not know what to do**

| Flaw | Now |
|---|---|
| Inputs, items and settings had to be written as JSON | A field for each, made for its type |
| Schedules had to be written as cron and could not be changed | "Monday to Friday at 09:00", and a pencil |
| Nothing could be taken back in the Studio | Undo and redo |
| A text without quotation marks in a formula gave an unclear message | It says that a text needs them |
| A robot that waited in vain only said "Timeout 15000ms" | "The list has no entry 'Atlantis'. Its entries: ..." |
| "Re-run" could only repeat a mistake | "Run with other inputs" |
| A document that was only added could never be processed | "Process" |
| "Waiting for your decision" stayed unread after the decision | It ends for everybody with the decision |
| A double click sent an action twice and showed an error after the success | Once |
| Messages covered the buttons of a window; typing in a new window went nowhere, and Enter closed it | Messages stay beside it; every window starts in its first field |

**Smaller:** names that had to be chosen although there was only one, technical names that had to be invented, tags in capitals, "1 approval(s)", texts cut off on a phone, internal names in messages.

What worked without a flaw: signing in, connecting steps with the mouse, trying out, publishing, approving, credentials that nobody can read again, the connection test, evidence of the robot, refused files, the rules for documents, the comparison of migrated bots, the emergency stop, the protection of the last administrator, and the audit history.

## Not tested here

| What | Why |
|---|---|
| Work in Windows programs (12 tests) | They use the real mouse and keyboard; the laptop was in use. Nothing was changed there |
| Speed | Nothing was changed that should matter. Last measured on 2026-12-25 ([report](performance-report.md)) |
| Real screen readers, a real iPhone, attacks by a specialist | Need people or devices |
