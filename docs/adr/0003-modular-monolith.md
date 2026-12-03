# ADR-0003: Modular monolith with enforced module boundaries

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

The product has nine logical modules (Studio, Control Center, Orchestration, Digital Workforce, Connect, Intelligence, Document Intelligence, Migration, Governance). Deploying each as a microservice would add network failure modes, distributed transactions and operational cost before any workload justifies it. A single code base without boundaries, however, decays into a tangle that cannot later be split.

## Decision

- The control plane is one Spring Boot application.
- Each logical module is a top-level package under `com.studioautomation.platform` (for example `identity`, `tenancy`, `controlcenter`). Only a module's top-level package is its public API; sub-packages are internal.
- Modules communicate through public APIs or application events, never through each other's internals or tables.
- `shared` holds cross-cutting foundations (error handling, HTTP security) and must not depend on any other module.
- `ModularityTests` runs on every build and fails if a boundary is violated or a dependency cycle appears.
- A module is extracted into a separate service only when workload, scaling, security, ownership or availability justify it, recorded in a new ADR. Workers (Phase 4) and the Python intelligence service (Phase 6) are separate processes from the start because they run in different environments and languages.

## Consequences

- Simple deployment and local development; transactions within the control plane are ordinary database transactions.
- Boundary violations are caught by the build, not code review alone.
