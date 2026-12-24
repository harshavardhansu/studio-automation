# Non-functional requirements

**Provisional.** The numbers were proposed by the developers and measured on a laptop and on a small Linux machine. They become binding only when the client has checked them against its own work and agreed ([master specification](master-specification.md), section 10). Measurements: [performance report](../reports/performance-report.md).

## Speed

| What | Proposed target | Condition |
|---|---|---|
| Answer of the API | half within 100 ms, 95 % within 500 ms | 200 people at work, 50,000 executions in the history |
| Start of a scheduled execution | 95 % within 10 seconds of the planned time | up to 500 schedules in the same second |
| Handing a task to a free worker | 95 % within 2 seconds | |
| Opening a workflow in the Studio | under 3 seconds | up to 300 activities |

## Size

| What | Proposed limit |
|---|---|
| Open executions per tenant | 10,000 (setting) |
| Workflow | 500 activities, 1 MB as a definition |
| Request | 25 MB; exports of bots 110 MB |
| Evidence | 5 MB per file, 40 files per task |

## Availability and recovery

| What | Proposed target |
|---|---|
| Loss of one server process | no confirmed work is lost; others go on within 45 seconds |
| Loss of the database for a short time | work goes on by itself |
| Loss of the host | restored within 4 hours from the last backup |
| Lost data after a loss of the host | at most 24 hours with daily backups. Less needs continuous archiving of the database |
| Planned downtime for an update | seconds |

## Security

- No known critical weakness in libraries or images at the time of a release.
- Every endpoint has a permission and a test.
- Tenants are separated by the database, not only by the program.
- An independent penetration test before the first productive use.

## Operation

- Every error that a person sees has a reference that is in the log.
- Every execution can be followed from the click to the worker with one trace.
- Supported: the current versions of Chrome, Edge and Firefox. All three are tested with every change.

## Not decided

Languages other than English, accessibility targets (WCAG), number of tenants per installation, retention periods, working hours of the support.
