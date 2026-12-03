# ADR-0004: Data access and tenant isolation

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

Every tenant's data lives in one shared PostgreSQL database, so a single missed `where tenant_id = ?` would expose one customer's data to another. Application-level checks alone are a single point of failure. Phase 1 needs layered isolation that keeps holding even when application code has a bug.

ADR-0002 assumed JPA/Hibernate. In practice, the queries Phase 1 needs are permission-scoped searches, row locks, advisory locks and `jsonb`/array columns. Explicit SQL expresses these more clearly than an ORM, and it makes every tenant filter visible in code review.

## Decision

1. **Data access uses Spring's `JdbcClient` with explicit SQL**, not JPA. Each module owns its tables and queries (ADR-0003). Optimistic concurrency uses a `version` column checked in the `UPDATE` statement. A stale version returns HTTP 409.

2. **Four isolation layers.** Each one fails safe on its own:
   - **Request:** for `/api/v1/tenants/{tenantId}/**`, an interceptor checks that the tenant exists and is active, and that the caller has an active membership in it. Only then does it bind the tenant to the request. Non-members get 404, so a tenant's existence is not revealed; that denial is audited on the platform chain.
   - **Query:** every tenant-owned query filters by `tenant_id` explicitly.
   - **Database:** row-level security on every tenant-owned table compares `tenant_id` with the session setting `app.tenant_id`. On each connection checkout, `TenantAwareDataSource` sets that value from the bound tenant. With no tenant bound, no tenant rows are visible.
   - **Schema:** foreign keys between tenant-owned tables are composite (`tenant_id, …`), so no row can reference another tenant's row.

3. **The application connects with a restricted role.** The application role (`studio_app_user`, a member of `studio_app`) is neither superuser nor `BYPASSRLS`. It cannot read Flyway history, cannot change the permission catalog, and cannot update, delete or truncate audit records. Migrations run as the schema owner. The backend refuses to start if its role could bypass row-level security. `TenantIsolationIT` proves the database rejects cross-tenant reads and writes even when the query omits the tenant filter.

4. **Audit records are tamper-evident.**
   - Triggers block updates, deletes and truncates.
   - Each record carries the SHA-256 hash of its content plus the previous record's hash, on one chain per tenant and one for the platform. Writes to a chain are serialized with an advisory lock.
   - A verification endpoint recomputes the whole chain.
   - Audit records are written in the same transaction as the change they describe, so a rolled-back change leaves no record. Access denials are the exception: they are recorded in their own transaction so they survive the rejected request.

## Consequences

- More SQL to write and review than with an ORM. In exchange, no lazy-loading surprises, and every tenant filter is visible in the code.
- Platform-level operations (creating tenants, resolving users at sign-in) run with no tenant bound. They touch only platform tables, plus tenant tables after explicitly binding the new tenant.
- Hash chaining makes tampering detectable, not impossible: someone with database-owner access could rewrite a whole chain. External anchoring (periodically exporting chain heads to write-once storage) is planned with the governance and observability work; it is not built yet.
