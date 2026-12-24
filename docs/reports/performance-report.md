# Performance and recovery report

- **Version:** 0.1.0, measured on 2026-12-24 and 2026-12-25
- **Tool and workload:** [benchmarks](../engineering/benchmarks.md). Anybody can repeat it.
- **Targets:** proposed by the developers, not yet agreed with the client ([requirements](../product/non-functional-requirements.md))

Everything here is VERIFIED by measurement on **one laptop**. It says what this version can do there. It does not say how it behaves on the client's servers with the client's work.

## The machine

Intel Core i5-1135G7 (4 cores), 16 GB memory, NVMe disk, Windows 11, **running on battery**. The database runs in Docker Desktop. Callers, two servers and the database share these four cores.

One round trip to the database takes 0.7 ms (95 %: 1.5 ms). A normal request needs about ten of them.

**Data:** one tenant, 203 automations, 50 members, 50,001 executions with 600,012 steps.

## 1. Pages and API

Two servers. Mixture: lists, details, dashboard, 5 % checking a workflow.

**People at work** (each asks for something every two seconds):

| People | Requests per second | Half within | 95 % within | 99 % within | Failed |
|---|---|---|---|---|---|
| 50 | 26 | 36 ms | 72 ms | 93 ms | 0 |
| **200** | 102 | **41 ms** | **293 ms** | 501 ms | 0 |

Target (100 ms and 500 ms with 200 people): **met.**

**Stress** (callers without any pause):

| Callers | Requests per second | Half within | 95 % within | Failed |
|---|---|---|---|---|
| 1 | 38 | 25 ms | 48 ms | 0 |
| 10 | 271 | 34 ms | 67 ms | 0 |
| 25 | 375 | 63 ms | 119 ms | 0 |
| 50 | 391 | 121 ms | 232 ms | 0 |
| 100 | 404 | 256 ms | 409 ms | 0 |
| 200 | 406 | 542 ms | 778 ms | 0 |

- **The limit of this machine is about 400 requests per second.** Beyond it, answers get slower in proportion, but none failed. Afterwards the platform was as fast as before (25 ms).
- Two servers together needed at most 223 MB of memory.

## 2. Executions

| Question | Result | Target |
|---|---|---|
| One execution of ten activities, from the click to the end | 0.2 s (95 %: 0.3 s) | |
| 2,000 executions as fast as possible | 34 per second, all succeeded; half started within 0.7 s | |
| 500 schedules in the same second: created | half within 3.4 s, 95 % within 6.2 s | |
| 500 schedules in the same second: **started** | half within 10.1 s, 95 % within **13.5 s** | 10 s: **not met on this machine** |
| Work queue, 2,000 items filled one after the other | worked off as fast as it was filled (11 per second); 95 % started within 0.2 s | |

**What limits it:** the audit history is one chain per tenant, so its entries have to be written one after the other, about 70 per second here. Each execution writes two. Several tenants do not hinder each other. A faster disk raises this limit.

## 3. Workers

1,000 executions with one task each; 5 imitated workers with 4 slots that finish at once:

| | Half within | 95 % within | Target |
|---|---|---|---|
| Handing a waiting task to a free worker | 0.15 s | **0.32 s** | 2 s: **met** |
| What the platform adds to a task (taking, starting, reporting) | 0.45 s | 0.75 s | |

16 tasks per second, about 57,000 an hour. In practice the work itself takes seconds to minutes, so workers are the limit, not the platform.

## 4. The Studio with large workflows

Measured by the [acceptance test](../../e2e/test_acceptance.py) in Chrome, without a graphics card, through the gateway of the production installation:

| Activities | Save, with all checks | Open, until every activity is drawn | Moving the drawing, time per picture |
|---|---|---|---|
| 100 | 0.06 s | 1.2 s | 18 ms (95 %: 18 ms) |
| 300 | 0.09 s | 1.4 s | 18 ms (95 %: 18 ms) |
| 500, the most that a workflow may have | 0.17 s | 1.0 s | 18 ms (95 %: 36 ms) |

- Target (opening in under 3 seconds with 300 activities): **met.** Before the correction of this phase, 300 activities took 5 seconds and 500 took 13.
- A screen shows a new picture about every 17 ms, so moving looks smooth.
- On Linux machines of GitHub, opening took 0.2 to 0.9 seconds, in Chrome, Edge and Firefox.

## 5. Endurance

<!-- soak -->

## Recovery

| What was done | Result |
|---|---|
| **One of two servers killed** in the middle of 1,000 executions, without warning. It held 23 pieces of work | all 1,000 succeeded, **no task was done twice**. Everything was finished 42.5 s later: the other server takes over abandoned work after 45 s at most. The killed one was back in 5.4 s |
| **Database stopped** for 11.5 s during 1,000 executions | 6 page requests failed while it was away, none afterwards. The first good answer came 0.4 s after its return. All 1,000 executions succeeded, none was done twice |
| **Worker killed** in the middle of a change to a database | the execution ends as "unclear" and nobody repeats it ([test](../../e2e/test_acceptance.py)) |
| **System behind a connection down** | after 5 failures the connection rests, waiting tasks do not fail, and go on when it is back ([Phase 9 report](phase-9-report.md)) |
| **Host lost:** new installation from an encrypted backup, on the same machine | the platform answers after 79 s, with everything from the backup. On Linux machines of GitHub: 41 to 67 s. In reality, a new host and three holders of keys have to be found first |

## What the measurements improved

| Found | Changed | Effect |
|---|---|---|
| Every request wrote to the user's record, although nothing had changed | only at a new sign-in | together: 10 callers 173 → 337 requests per second, 95 % within 133 → 49 ms |
| Every transaction needed four trips to the database before its first question | one | |
| User and membership were looked up separately | together | |
| The audit history was locked during the whole start of an execution | only at its end | 18 → 33 executions per second |
| Counting a long list took longer than reading it, and grew with the history | counts up to 10,000 | |
| Checking the audit history loaded all of it into memory | in parts | |
| Every activity on the screen made the whole drawing be calculated again | only once | opening 500 activities: 13 → 1 s |

Before and after were measured with smaller amounts (2,000 executions in the history), on the same machine.

## What was not measured

- The client's servers, network and work. **Repeat this there before targets are agreed.**
- Large files, many documents, hundreds of real workers.
- Several hosts. A database on a machine of its own.
- Attempts to overload it from outside.
