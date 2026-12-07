# ADR-0002: Technology stack

- **Status:** Accepted (items marked Provisional are confirmed in the phase named)
- **Date:** 2026-12-04

## Context

The platform must integrate with enterprise systems (SAP, Oracle, SOAP services, mainframes, databases), execute automations reliably, enforce security and tenant isolation, and provide a visual workflow designer. It also needs AI and document-processing capabilities from Phase 6. The deployment target is not yet decided, so the stack must run on-premises, in any major cloud, or as SaaS. There was no existing code base to preserve.

## Decision

| Concern | Choice | Reason |
|---|---|---|
| Primary backend | Java 25 (LTS), Spring Boot 4 | Strongest ecosystem for enterprise integration (SAP JCo is Java, mature SOAP/JDBC/mainframe libraries), mature security (Spring Security, OIDC, SAML), first-class Temporal SDK, virtual threads for high-concurrency I/O. |
| Backend structure | One deployable modular monolith; boundaries enforced by Spring Modulith (see ADR-0003) | Meets the requirement to avoid unnecessary microservices while keeping modules separable later. |
| AI and document intelligence (Phase 6) | Python service (FastAPI, Pydantic) | Best OCR, ML and LLM tooling. This is the only additional backend language. |
| Frontend | React, TypeScript, Vite, Mantine, TanStack Query; React Flow (`@xyflow/react`) for the Studio canvas in Phase 2 | Widely supported; React Flow is the standard for node-based editors. |
| Database | PostgreSQL 18; Flyway migrations; Spring `JdbcClient` with explicit SQL (no ORM); row-level security as an additional tenant-isolation layer (see ADR-0004) | Reliable transactional store that also covers work queues (`SKIP LOCKED`) and an outbox. |
| Identity | Keycloak as the OIDC/SAML identity provider (login, SSO, MFA); authorization (roles, permissions, tenant scope) is enforced inside the platform | Avoids building login, MFA and federation ourselves. Swappable for any OIDC provider. |
| API | REST under `/api/v1`, OpenAPI 3 contract (springdoc), RFC 9457 Problem Details for errors | Single contract shared by the frontend and future SDKs. |
| Observability | Spring Boot Actuator, structured logs (ECS JSON); OpenTelemetry added in Phase 8 | Standards-based and vendor-neutral. |
| Testing | JUnit 5, Testcontainers (real PostgreSQL), Spring Modulith tests; Vitest + Testing Library; Playwright for end-to-end | Database tests run against a real database, not mocks. |
| Build and CI | Gradle (Kotlin DSL, wrapper), npm, GitHub Actions | Reproducible builds without local tool installs. |
| Orchestration (Phase 3) | **Decided (ADR-0006):** PostgreSQL-backed durable engine (deterministic replay of the shared interpreter, leases, `SKIP LOCKED` task and work queues) | Chosen by the client on 2026-12-07 over Temporal: no new stateful infrastructure while the deployment target is unknown, and execution state stays under the same row-level security, audit chain and backups. |
| Windows worker (Phase 4) | **Provisional:** .NET (C#) agent using Windows UI Automation (FlaUI) and Playwright for .NET | Native access to Windows UI Automation. Decided by spike on a real Windows machine in Phase 4. |
| Messaging | None initially; transactional outbox in PostgreSQL | Kafka/NATS only when measured load requires it. |
| Secrets | **Provisional:** HashiCorp Vault / OpenBao or a cloud key vault behind a `SecretReference` abstraction | Choice depends on the deployment target. |

## Consequences

- Up to four languages over the life of the product (Java, TypeScript, Python, C#); each beyond Java and TypeScript is confined to one clearly bounded component.
- Local development needs a container runtime for PostgreSQL and Keycloak.
- Provisional items must not be built upon until their phase confirms them with a new or updated ADR.
