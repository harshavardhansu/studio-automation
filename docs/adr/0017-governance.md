# ADR-0017: Governance: releases, access reviews, retention

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0004](0004-data-access-and-tenant-isolation.md) (tenant isolation), [ADR-0006](0006-orchestration-engine.md) (engine)

## Context

Phase 8 asks for control over what runs in production, separation of duties, access reviews and data retention. Until now, whoever could run an automation could run every published version everywhere.

## Decision

### 1. Rules belong to the environment

An environment says:

- whether only **released** versions may run, and how many approvals a release needs,
- which roles may run automations there,
- whether new executions are **stopped**, with a reason.

New environments for production need releases by default. Existing ones stay as they are, so nothing stops after the update.

The engine checks the rules for every kind of start. An execution without an environment would escape them, so a tenant can demand an environment for every execution.

### 2. One released version per automation and environment

- Developers ask, others approve. **Neither whoever asked nor whoever published the version can approve it.** This holds for administrators too and cannot be switched off.
- A release can take the triggers and queues of the automation along. A rollback brings the earlier version and these triggers and queues back, without a new approval, because that version had one.
- The workflows that a released workflow calls have fixed versions. So its release covers them, and the approver sees them listed.
- Items of a work queue **wait** while a rule blocks them. Failing them would lose work.
- When releases become necessary in an environment that is already in use, the administrator can let the current versions count as released. The release then says that nobody approved it.

### 3. Access reviews

A review takes down all role assignments. For each, somebody with `governance:manage` decides to keep or remove it, never for their own access. Completing the review removes what was decided. The last administrator cannot be removed.

### 4. Retention is decided in the application and guarded by the database

- Administrators set days for evidence, execution details, documents and notifications. Without a rule, nothing is deleted.
- The application still has no right to delete evidence and history. It can only call functions of the database that never touch the last 30 days, other tenants, executions on hold, or the audit history.
- After clearing, an execution keeps what figures and audits need: version, environment, times, status, who started it.
- A **hold** keeps the details of an execution, for example for an investigation.

### 5. Audit history

Search over everything, a view of security events, export as CSV or with all fields that the checksums cover. The platform verifies the history bit by bit in the background and remembers its end, so that removing the newest entries shows as well.

## Alternatives

- **A policy language (such as OPA):** more flexible, but the rules needed today are few, and administrators can read these in a form. Can be added behind the same check in the engine.
- **Releases per workflow file in Git:** would move the approval out of the platform, where the engine could not check it.

## Consequences

- A tenant with a single person cannot approve releases. It has to leave them off or add a second person.
- Running executions continue when a release is withdrawn or an environment is stopped.
- A suspended tenant is like one whose environments are all stopped: nothing new starts, work items wait, and running executions come to their end. Its members have no access, so they could not stop anything themselves.
- Whoever owns the database can still change everything, including the remembered end of the audit history. Only copies outside the platform protect against that. The export with checksums is meant for them.
