# STUDIO AUTOMATION: summary of the project

- **Date:** 2026-12-25
- **For:** people who want to know in five minutes where the project stands. Everything here is explained and proven in the [reports](.) of the phases.

## What it is

A platform on which a company builds, runs and controls its automations: robots that work in websites, Windows programs, databases, mail, files and AI models. It is meant to replace Automation Anywhere.

People draw a workflow, publish it, and start it by hand, by a schedule or by an event. Workers on the company's computers do the work. The platform keeps every step as evidence.

## Where it stands

**All nine phases are built. The platform is ready for a pilot in a test environment. It is not ready for production.**

| Phase | Content | State |
|---|---|---|
| 1 | People, rights, tenants, inventory | approved |
| 2 | Studio: draw and check workflows | approved |
| 3 | Engine, schedules, approvals, work queues | approved |
| 4 | Workers, browser, Windows programs, credentials | approved |
| 5 | Connections: databases, mail, SFTP, Microsoft 365 | built, waits for review |
| 6 | AI models, agents, reading documents | built, waits for review |
| 7 | Moving bots from Automation Anywhere | built, waits for review |
| 8 | Releases, monitoring, alerts, figures | built, waits for review |
| 9 | Marketplace, speed, security, installation, recovery | built, waits for review |

## What has been proven

- An automatic test installs the whole product, signs in with a second factor, builds a workflow in the browser, lets a real worker order from a supplier, restores everything from a backup, and updates to another version and back.
- Moreover, about 1,650 automatic tests pass with every change, against real databases, mail servers and browsers.
- 200 people can work at the same time on one laptop or on a small Linux machine. 95 % of the answers come within 0.05 seconds.
- When a server dies in the middle of 1,000 executions, all of them are finished, and none is done twice.
- Every one of the 219 functions of a tenant refuses strangers.

## What has not been proven

| Open | Why |
|---|---|
| Work with your systems, your network and your sign-in | needs access |
| Your own bots from Automation Anywhere | only public examples were available |
| Microsoft 365 and Claude | tested against stand-ins only; needs an administrator and a key |
| Protection against real attackers | needs an independent penetration test |
| Several servers in different places | not built: if the one host is lost, it has to be restored |

SAP, Oracle, Salesforce, ServiceNow, mainframe and Citrix have no connectors of their own yet.

## What is needed next

1. A look at the reports of Phases 5 to 9, and an approval or corrections.
2. A Linux server for the pilot, and somebody who looks after it.
3. Two or three real processes that are easy to check, with access for tests.
4. One of your own bots, exported from Automation Anywhere.
5. Decisions: How long may an outage last? How long is data kept? Who approves releases?

The proposal for the next weeks: [pilot, rollout, training](../operations/pilot-and-rollout.md).

## How to see it

On the development computer, see [local development](../local-development.md). On a server, see [deployment](../operations/deployment.md): five commands.

## In numbers

| | |
|---|---|
| Server and worker | Python 3.12, about 32,000 lines |
| Pages | React and TypeScript, about 18,000 lines |
| Automated tests | 1,270 for the server, about 330 for the worker and its connections, 50 for the pages, and the test of the whole product in Chrome, Edge and Firefox |
| Database | PostgreSQL, 73 tables, each tenant separated by the database itself |
| Decisions on the design | 20, each [written down](../adr/) |
