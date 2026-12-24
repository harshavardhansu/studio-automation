# Performance and recovery report

- **Version:** 0.1.0, measured on 2026-12-25
- **Tool and workload:** [benchmarks](../engineering/benchmarks.md). Anybody can repeat it.
- **Targets:** proposed by the developers, not yet agreed with the client ([requirements](../product/non-functional-requirements.md))

Everything here is VERIFIED by measurement on **one laptop**, and in section 6 on one small Linux machine. It says what this version can do there. It does not say how it behaves on the client's servers with the client's work.

## The machine

Intel Core i5-1135G7 (4 cores), 16 GB memory, NVMe disk, Windows 11, plugged in. The database runs in Docker Desktop. **Callers, two servers and the database share these four cores.**

One round trip to the database takes 0.4 ms (95 %: 0.5 ms). A normal request needs about ten of them.

**Data:** one tenant, 203 automations, 50 members, 50,001 executions with 600,012 steps.

## 1. Pages and API

Two servers. Mixture: lists, details, dashboard, 5 % checking a workflow.

**People at work** (each asks for something every two seconds):

| People | Requests per second | Half within | 95 % within | 99 % within | Failed |
|---|---|---|---|---|---|
| 50 | 25 | 16 ms | 32 ms | 43 ms | 0 |
| **200** | 101 | **17 ms** | **48 ms** | 88 ms | 0 |

Target (100 ms and 500 ms with 200 people): **met.**

**Stress** (callers without any pause):

| Callers | Requests per second | Half within | 95 % within | Failed | Processor: both servers | Processor: database |
|---|---|---|---|---|---|---|
| 1 | 68 | 14 ms | 22 ms | 0 | 48 % | 13 % |
| 5 | 170 | 29 ms | 45 ms | 0 | 175 % | 46 % |
| 10 | 185 | 53 ms | 78 ms | 0 | 215 % | 59 % |
| 50 | 184 | 267 ms | 370 ms | 0 | 215 % | 58 % |
| 100 | 182 | 545 ms | 729 ms | 0 | 211 % | 56 % |
| 200 | 186 | 1.1 s | 1.4 s | 0 | 220 % | 55 % |

100 % means one of the eight processor threads.

- **The limit of this machine is about 185 requests per second.** Beyond it, answers get slower in proportion, but none failed. Afterwards the platform was as fast as before (13 ms).
- **What limits it is the processor of the servers.** One server process uses little more than one thread. More processes on more cores answer more requests (`STUDIO_SERVERS`); the database still has room.
- Two servers together needed at most 231 MB of memory, the database 1.1 GB.
- The most frequent questions to the database take 0.1 to 0.7 ms. The slowest frequent one, counting the list of executions, takes 1.4 ms.

*An earlier measurement showed twice as many requests per second. That was a mistake of the tool: its callers did not all work at the same time. It is corrected.*

## 2. Executions

| Question | Result | Target |
|---|---|---|
| One execution of ten activities, from the click to the end | 0.25 s (95 %: 0.3 s) | |
| 2,000 executions as fast as possible | 36 per second, all succeeded; half started within 0.7 s, 95 % within 1.3 s | |
| 500 schedules in the same second: created | half within 2.1 s, 95 % within 3.6 s | |
| 500 schedules in the same second: **started** | half within 5.9 s, 95 % within **8.3 s** | 10 s: **met**, but not with the laptop on battery (13.5 s) |
| Work queue, 2,000 items filled one after the other | worked off as fast as it was filled (17 per second); 95 % started within 0.2 s | |

**What limits it:** the audit history is one chain per tenant, so its entries have to be written one after the other, about 70 per second here. Each execution writes two. Several tenants do not hinder each other. A faster disk raises this limit.

## 3. Workers

1,000 executions with one task each; 5 imitated workers with 4 slots that finish at once:

| | Half within | 95 % within | Target |
|---|---|---|---|
| Handing a waiting task to a free worker | 0.12 s | **0.24 s** | 2 s: **met** |
| What the platform adds to a task (taking, starting, reporting) | 0.39 s | 0.63 s | |

20 tasks per second, about 72,000 an hour. In practice the work itself takes seconds to minutes, so workers are the limit, not the platform.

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

One hour on the laptop with two servers: 25 people at work, and two new executions every second, half of them with a task for a worker.

| | First 5 minutes | In the middle | Last 5 minutes |
|---|---|---|---|
| Half of the answers within | 17 ms | 17 ms | 17 ms |
| 95 % of the answers within | 31 ms | 29 ms | 29 ms |
| Memory of both servers | 209 MB | 212 MB | 213 MB |
| Connections to the database | 18 | 18 | 18 |

- **44,245 requests, none failed.** 7,080 executions, all succeeded, none was done twice.
- Nothing got slower, and no work piled up.
- One hour shows only fast growth. How the platform behaves over weeks is UNKNOWN.

## 6. On Linux

The whole measurement again on a virtual machine of GitHub: 4 processor threads, 16 GB memory, Ubuntu ([run](https://github.com/harshavardhansu/studio-automation/actions/runs/51667959445)). The client's server will run Linux, too, so this says more than the laptop.

| Question | Result | Target |
|---|---|---|
| 200 people at work | half within **5 ms**, 95 % within **10 ms**, none failed | 100 and 500 ms: **met** |
| Most requests per second | about 470; with 200 callers without a pause 95 % within 0.7 s, none failed | |
| 2,000 executions as fast as possible | 69 per second, all succeeded | |
| 500 schedules in the same second: started | 95 % within **4.9 s** | 10 s: **met** |
| Work queue, 2,000 items | 48 per second | |
| Handing a waiting task to a free worker | 95 % within **0.6 s** | 2 s: **met** |
| 1,000 executions with one task each | 33 per second | |
| One of two servers killed in the middle of 1,000 executions | all succeeded, none done twice. Everything was finished 47 s later; the server was back in 1 s | |
| Database stopped for 10.8 s during 1,000 executions | 10 page requests failed, none after its return. The first good answer came 3 s after it. All executions succeeded, none done twice | |

## Recovery

| What was done | Result |
|---|---|
| **One of two servers killed** in the middle of 1,000 executions, without warning. It held 7 pieces of work | all 1,000 succeeded, **no task was done twice**. Everything was finished 43.5 s later: the other server takes over abandoned work after 45 s at most. The killed one was back in 3.8 s |
| **Database stopped** for 11.3 s during 1,000 executions | 8 page requests failed while it was away, none afterwards. The first good answer came 0.2 s after its return. All 1,000 executions succeeded, none was done twice |
| **Worker killed** in the middle of a change to a database | the execution ends as "unclear" and nobody repeats it ([test](../../e2e/test_acceptance.py)) |
| **System behind a connection down** | after 5 failures the connection rests, waiting tasks do not fail, and go on when it is back ([Phase 9 report](phase-9-report.md)) |
| **Update to another version**, while an execution ran | the platform did not answer for 2 to 4 s, and the same on the way back. The execution went on. A version that did not start changed nothing |
| **Host lost:** new installation from an encrypted backup, on the same machine | the platform answers after 79 s, with everything from the backup. On Linux machines of GitHub: 37 to 67 s. In reality, a new host and three holders of keys have to be found first |

## What the measurements improved

| Found | Changed | Effect |
|---|---|---|
| Every request wrote to the user's record, although nothing had changed | only at a new sign-in | together: one caller 20 → 13 ms; 10 callers 134 → 190 requests per second, 95 % within 114 → 75 ms |
| Every transaction needed four trips to the database before its first question | one | |
| User and membership were looked up separately | together | |
| The audit history was locked during the whole start of an execution | only at its end | 23 → 51 executions per second (300 at once) |
| Counting a long list took longer than reading it, and grew with the history | counts up to 10,000 | |
| Checking the audit history loaded all of it into memory | in parts | |
| Every activity on the screen made the whole drawing be calculated again | only once | opening 500 activities: 13 → 1 s |

Before and after were measured with smaller amounts (2,000 executions in the history), on the same machine.

## What was not measured

- The client's servers, network and work. **Repeat this there before targets are agreed.**
- Large files, many documents, hundreds of real workers.
- Several hosts. A database on a machine of its own.
- Attempts to overload it from outside.
