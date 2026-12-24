# Administrator guide

For tenant administrators. For running the servers: [deployment](../operations/deployment.md) and [runbooks](../operations/runbooks.md).

## The first day

1. **Users & access:** add people, give them roles. Better: make groups and give roles to groups.
2. **Workspaces:** one per department. A role can be limited to one.
3. **Environments:** at least *Test* and *Production*. Production needs approved releases by default.
4. **Workers:** create one per machine, install the program there with the key shown.
5. **Credentials** and **Connections** for your systems. Press **Test**.
6. **Monitoring > Rules > Add the usual rules.**
7. **Governance > Retention:** decide how long evidence is kept.

## Roles

| Role | May |
|---|---|
| Tenant Administrator | everything in the tenant |
| Automation Developer | build and publish, run in tests, ask for releases. Not: approve, see credentials, manage people |
| Viewer | look |
| Auditor | look at the audit history, evidence and access |

**Roles** lets you make others. Give nobody more than the work needs.

## Bring an automation into production

1. The developer publishes a version and **asks for a release**.
2. Somebody else looks at the changes and **approves**. Whoever built it cannot.
3. Schedules and queues move to the new version.
4. Something is wrong? **Releases > Roll back.** Emergency: **Environments > Change > Stop new executions**.

## Credentials

- Enter the value once. **Nobody can read it afterwards**, you neither.
- Name the servers it may be sent to.
- Use an account for robots, not a person's, with few rights in the other system.
- Before a password ends, enter the new one. The old one goes on for running tasks.

## Every week

| Where | What |
|---|---|
| Monitoring | open alerts. "Unclear outcome" always needs a person |
| Insights | what fails most, and is it new? |
| Workers | offline, in quarantine, disk full? |

## Every quarter

- **Governance > Access review:** does everybody still need their roles?
- Restore a backup into a test installation. A backup that was never restored is only a hope.

## More

| Topic | Guide |
|---|---|
| Alerts, traces, service levels | [Monitoring](../operations/monitoring.md) |
| Microsoft 365 | [Connect Microsoft 365](../operations/microsoft-365.md) |
| AI models: rules, costs | [AI models](../operations/ai-models.md) |
| Templates and packages | [Marketplace](../operations/marketplace.md) |
| Bots from Automation Anywhere | [Migration](../operations/migration-automation-anywhere.md) |
