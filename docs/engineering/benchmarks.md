# Measuring the platform

The tool lies in `backend-py/benchmarks`. It starts **its own** database in a container, its own servers and a small identity provider that only signs tokens. It never touches the development stack. Results: [performance report](../reports/performance-report.md).

```bash
cd backend-py
.venv/Scripts/python -m benchmarks --quick              # small amounts, some minutes: does it work?
.venv/Scripts/python -m benchmarks --servers 2 --out result.json
.venv/Scripts/python -m benchmarks api --servers 1      # one scenario
.venv/Scripts/python -m benchmarks soak --minutes 60    # endurance
```

On a Linux machine with four processors: on GitHub, **Actions > Measure > Run workflow**, or push a branch whose name begins with `measure`.

| Scenario | Question |
|---|---|
| `api` | How fast are the pages, with 1 to 200 callers at the same time? |
| `engine` | How many executions can start and run per second? |
| `schedule` | How late are many schedules that are due in the same second? |
| `queue` | How fast is a full work queue worked off? |
| `workers` | What does the platform add to the time of a task? |
| `kill` | What happens when one of two servers dies in the middle? |
| `outage` | What happens when the database is away for ten seconds? |
| `soak` | Does anything grow or get slower over a long time? |

## What the data stands for

One tenant with 200 automations, 50 members and 50,000 executions over 180 days: about 280 a day. The history consists of copies of one real execution. Workers are imitated by programs that finish every task at once, so that only the platform is measured.

## Rules for a fair measurement

- Nothing else runs on the machine. A laptop is plugged in.
- Callers, servers and database share one machine here. On separate machines the numbers are better, on slower disks worse.
- Compare only results from the same machine.
- Write down the round trip to the database; the tool measures it. Every request asks it several questions.
