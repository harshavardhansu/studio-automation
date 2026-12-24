# Pilot, rollout and training

A proposal for the client. Nothing of this has been carried out yet.

## Stage 1: pilot, about four weeks

**Goal:** find out whether the platform does real work in the client's network, with real people.

| Week | What |
|---|---|
| 1 | Installation in a test environment. Two workers. Sign-in with the client's accounts |
| 2 | Two or three automations: one with a database or files, one in a browser, one migrated from Automation Anywhere |
| 3 | They run with real data **beside** the old way. Results are compared every day |
| 4 | Evaluation and decision |

**Choose processes that** happen often, can be checked easily, and do no lasting harm when they fail. No payments in the pilot.

**People:** a responsible person from the business side, one or two developers, somebody for the servers, somebody for security.

### When the pilot has succeeded

- [ ] Each automation gave the right result in at least 20 runs in a row, compared with the old way.
- [ ] Every failure was noticed by an alert, not by a customer.
- [ ] A backup was restored in the client's own environment.
- [ ] The client's security department has looked at the [threat model](../security/threat-model.md), and a penetration test has no open serious finding.
- [ ] Two people of the client can run the platform without the developers.

**Stop the pilot** if data of one tenant or department becomes visible to another, if work is done twice, or if credentials show up in logs.

## Stage 2: first productive use

1. Production environment, with releases and approval.
2. The automations of the pilot replace the old way, one after the other. The old one stays ready for two weeks.
3. Daily look at alerts and insights.

## Stage 3: more

Batches of 5 to 10 automations, by department. After each batch: what went wrong, what do we change? Bots from Automation Anywhere in the order of their risk, low first ([migration guide](migration-automation-anywhere.md)).

## Training

| For | Length | Content | Exercise |
|---|---|---|---|
| Users | 1 hour | [User guide](../guides/user.md): start, decide, understand a status | approve a request, correct a document |
| Developers | 2 days | [Developer guide](../guides/developer.md): Studio, expressions, connectors, errors, releases | build a report by mail, make it fail, repair it |
| Administrators | half a day | [Administrator guide](../guides/administrator.md): people, credentials, releases, alerts | a release with approval and rollback, an access review |
| Operators | 1 day | [Deployment](deployment.md), [runbooks](runbooks.md), [recovery](backup-and-recovery.md) | install, update, restore a backup, open Vault |
