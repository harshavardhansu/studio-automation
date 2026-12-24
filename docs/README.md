# Documentation

| I want to | Read |
|---|---|
| start automations and decide | [User guide](guides/user.md) |
| look after a tenant | [Administrator guide](guides/administrator.md) |
| build workflows, or change the platform | [Developer guide](guides/developer.md) |
| install and run it | [Deployment](operations/deployment.md), [Runbooks](operations/runbooks.md), [Backup and recovery](operations/backup-and-recovery.md), [Monitoring](operations/monitoring.md) |
| introduce it in a company | [Pilot, rollout, training](operations/pilot-and-rollout.md) |
| know what works, and how that was checked | [Implementation status](implementation-status.md), [Reports](reports/), [Release notes](release-notes.md) |

## Special topics for administrators

[Microsoft 365](operations/microsoft-365.md) · [AI models](operations/ai-models.md) · [Marketplace](operations/marketplace.md) · [Moving bots from Automation Anywhere](operations/migration-automation-anywhere.md)

## How it is built

[Architecture](architecture/overview.md) · [Database](architecture/database.md) · [Decisions](adr/) · [API contract](api/openapi.json) · [Schema of workflows](api/workflow.schema.json) · [Worker protocol](engineering/worker-protocol.md) · [Connectors](engineering/connectors.md) · [Extensions](engineering/extensions.md)

## What the specification asks for

Its list of documents ([section 12](product/master-specification.md)) and where each one is:

| Asked for | Here |
|---|---|
| Product requirements, functional specifications | [Specification](product/master-specification.md), and the guides for what was built |
| Non-functional requirements | [Requirements](product/non-functional-requirements.md) |
| Architecture, diagrams of parts, data flow and deployment | [Architecture](architecture/overview.md) |
| Database design | [Database](architecture/database.md) |
| API contracts, workflow schema | [API](api/openapi.json), [workflows](api/workflow.schema.json) |
| Orchestration design | [ADR-0006](adr/0006-orchestration-engine.md), [ADR-0020](adr/0020-resilience.md) |
| Worker protocol, connector SDK | [Protocol](engineering/worker-protocol.md), [connectors](engineering/connectors.md), [extensions](engineering/extensions.md) |
| AI governance | [ADR-0014](adr/0014-ai-models-agents-assistants.md) (what an AI model may do), [AI models](operations/ai-models.md) |
| Security architecture, threat model | [Architecture](security/architecture.md), [threat model](security/threat-model.md) |
| Migration guide | [Automation Anywhere](operations/migration-automation-anywhere.md) |
| Testing strategy, performance reports | [Testing](engineering/testing.md), [performance](reports/performance-report.md) |
| Deployment, backup and recovery, runbooks | [Deployment](operations/deployment.md), [backup](operations/backup-and-recovery.md), [runbooks](operations/runbooks.md) |
| Guides for administrators, developers and users | [Administrators](guides/administrator.md), [developers](guides/developer.md), [users](guides/user.md) |
| Release notes | [Release notes](release-notes.md) |

## Quality

[Requirements](product/master-specification.md) · [Non-functional requirements](product/non-functional-requirements.md) · [Conventions](engineering/conventions.md) · [Testing](engineering/testing.md) · [Benchmarks](engineering/benchmarks.md) · [Security architecture](security/architecture.md) · [Threat model](security/threat-model.md) · [Performance and recovery report](reports/performance-report.md) · [Security report](reports/security-report.md)
