# ADR-0016: Migration from Automation Anywhere

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0005](0005-workflow-definition-and-expressions.md) (workflow definitions), [ADR-0007](0007-workers-and-browser-runtime.md) (workers), [ADR-0011](0011-connector-framework.md) (connectors)

## Context

Phase 7 asks for moving existing bots to this platform: inventory, compatibility, conversion, proof that the result is the same, and a controlled change. Three rules of the client shape it: no claim of full automatic conversion, no credentials in plain text, and no converted automation in production without acceptance.

The vendor does not document the format of exported bots. It was derived from bots the vendor publishes as examples.

## Decision

### 1. Import

- Input is an export of the Control Room of Automation 360 (zip) or the content of one bot (JSON). Bots of Enterprise 10 and 11 have to be migrated to Automation 360 first.
- The uploaded file is not kept, only its SHA-256. Passwords, keys and tokens that people typed into a bot are removed before anything is stored, and reported with the place where they stood.
- Sizes, nesting and unpacked data are limited. Nothing in a bot is executed.

### 2. Conversion by rules, never by guessing

Every line of a bot gets one of four results:

| Result | Meaning |
|---|---|
| Converted | A rule rebuilt it |
| Check | A rule rebuilt it, but a person should look at the point named in the note |
| Not needed | It has no counterpart, with the reason (comments, closing a file) |
| To be built | An **open point** in the workflow, with the reason and the original settings |

- A workflow with an open point cannot be published. So nothing is lost silently.
- The compatibility registry (`compatibility.json`) says for each feature whether and how it exists here. Unknown packages need a manual review.
- SQL statements with variables get parameters, so data never becomes part of a statement.
- No AI is involved. The same bot always gives the same workflow.

### 3. Proof by tests

- A test has inputs and the result of the original bot. Results come from people or from recorded runs, never from the platform.
- A result counts once somebody with the permission `migration:accept` has agreed to it. Developers do not have this permission by default.
- The platform can suggest inputs (defaults, empty and border values, both sides of conditions).

### 4. Acceptance per version

- A migrated automation runs in an environment for production only in the version that was accepted. This also holds when another workflow calls it. The check stands in the engine, for every kind of start.
- Acceptance needs at least one agreed test, and all of them passed with exactly this version.
- Cutover needs the confirmation that the original has stopped. A rollback withdraws the acceptance at once.

### 5. What the platform lacked

Bots keep one browser open, loop over Excel rows and read files of their machine. So these were added for all workflows:

- **Browser sessions:** Browser activities with the same name for "Keep open as" work in one browser. All its tasks go to one worker. It closes with the execution, or after 10 minutes without use.
- **Files and Excel:** a connector for a folder of the worker's machine. The machine's owner decides which folders are open to workflows (`studio-worker allow-folder`). Excel itself is not started, so macros do not run.
- **Exit loop, Next item, Open point,** and functions for text, JSON, numbers and dates in expressions.

## Alternatives

- **Conversion with a language model:** would cover more, but nobody could say why a workflow looks the way it does. The assistants of [ADR-0014](0014-ai-models-agents-assistants.md) can help with open points.
- **Running the original bots:** would keep the dependency the client wants to end.

## Consequences

- The vendor can change its format. The rules follow bots with versions from 2020 to 2026.
- An action that continues inside a Try block after an error, work on the desktop, scripts, pictures and positions on the screen have to be rebuilt by a person.
- If a worker restarts, its open browsers are gone. The next activity then fails with `SessionLost`, which a workflow can catch.
- An export contains no schedules, queues or user rights. They have to be looked up in the Control Room.
