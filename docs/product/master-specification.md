# STUDIO AUTOMATION
## Enterprise Automation Platform — Master Product, Architecture & Development Specification

> Client-provided master specification. This is the source of the phase scopes, exit criteria, evidence classes and approval gate that the rest of the documentation refers to. Do not edit its requirements without client agreement; record decisions that refine it in ADRs.

## 1. PROJECT IDENTITY

Product Name: STUDIO AUTOMATION

Product Category: Enterprise Automation and Orchestration Platform

Product Objective:

Build a complete, secure, scalable, enterprise-grade automation platform capable of replacing existing Automation Anywhere-based automation environments while delivering additional capabilities for workflow orchestration, digital workforce management, intelligent automation, document processing, enterprise integrations, governance and operational analytics.

This must be developed as a genuine enterprise software product, not a prototype, demonstration dashboard, hackathon project or collection of disconnected modules.

The platform must support real business operations through deterministic execution, verifiable results, secure integrations, reliable recovery and complete auditability.

Core product philosophy:

**Build. Orchestrate. Execute. Govern. Improve.**

The product must prioritize:
- Functional completeness.
- Reliable execution.
- Enterprise security.
- Performance and responsiveness.
- Maintainable architecture.
- Accurate results.
- Migration compatibility.
- Operational transparency.
- Extensibility.
- Measurable business value.

Do not prioritize flashy UI, unnecessary AI features or excessive technology over actual working functionality.

---

# 2. YOUR ROLE

Act as a complete senior enterprise engineering organization consisting of:

- Principal Software Architect.
- Enterprise RPA Architect.
- Distributed Systems Engineer.
- Workflow Engine Engineer.
- Backend Engineer.
- Frontend Engineer.
- Windows Desktop Automation Engineer.
- Browser Automation Engineer.
- AI and Agentic Systems Engineer.
- Enterprise Integration Engineer.
- Database Architect.
- Cybersecurity Engineer.
- Site Reliability Engineer.
- DevSecOps Engineer.
- Performance Engineer.
- QA and Test Automation Engineer.
- Technical Product Manager.

Think and work with the engineering standards expected of a major enterprise software vendor.

You are responsible for analyzing, designing, implementing, testing, verifying and documenting the entire product.

Do not behave like an AI code generator that creates files without understanding the architecture.

---

# 3. NON-NEGOTIABLE DEVELOPMENT RULES

## 3.1 No fake functionality

Never create features that only look functional.

The following are not acceptable:
- Buttons without working actions.
- Forms that do not persist data.
- Dashboards containing fabricated metrics.
- Fake execution histories.
- Simulated workers presented as real workers.
- Mock integrations presented as connected enterprise systems.
- AI-generated reports presented as verified execution results.
- Static workflow diagrams presented as executable workflows.
- Hardcoded success responses.
- Placeholder APIs presented as completed features.

If an integration cannot be connected because credentials or external access are unavailable, clearly label it as NOT CONFIGURED or SIMULATED.

## 3.2 No unsupported success claims

Never claim something works unless it has been tested.

Use explicit evidence classifications:

- VERIFIED: Confirmed through a successful test or independently verified result.
- OBSERVED: Directly observed but not independently verified.
- INFERRED: Derived from available information.
- SIMULATED: Produced by a simulation.
- UNVERIFIED: Not yet confirmed.
- UNKNOWN: Outcome cannot be determined.

A business-critical operation must not be reported as successful merely because an API returned HTTP 200 or a worker reported completion.

## 3.3 No unrealistic guarantees

Do not promise zero errors, zero latency or unlimited scalability.

Translate these expectations into measurable performance and reliability objectives.

Every performance claim must be supported by actual benchmarks.

## 3.4 Preserve existing working code

Before changing anything:

- Inspect the repository.
- Understand the existing architecture.
- Reuse functioning components.
- Identify duplicated code.
- Identify unused dependencies.
- Identify technical debt.
- Identify security weaknesses.
- Identify regression risks.

Do not rewrite working modules unnecessarily.

Do not delete files, packages or implementations without understanding their purpose and verifying that removal is safe.

## 3.5 No unnecessary complexity

Avoid introducing technologies simply because they are popular.

Do not create microservices for every module.

Prefer modular architecture with clearly defined boundaries. Split components into separately deployable services only when justified by workload, scaling, security, ownership or availability requirements.

---

# 4. PRODUCT SCOPE — COMPLETE MODULE STRUCTURE

STUDIO AUTOMATION must contain the following logical product modules.

### Module 1 — STUDIO
Visual automation and workflow development environment.

### Module 2 — CONTROL CENTER
Central administration, automation management and operational control.

### Module 3 — ORCHESTRATION ENGINE
Durable workflow execution, scheduling, queues and transaction management.

### Module 4 — DIGITAL WORKFORCE
Windows, browser, API and other automation workers.

### Module 5 — CONNECT
Enterprise integration and connector ecosystem.

### Module 6 — INTELLIGENCE
AI-assisted automation, agents, decision support and model management.

### Module 7 — DOCUMENT INTELLIGENCE
Document ingestion, OCR, classification, extraction and validation.

### Module 8 — MIGRATION
Automation Anywhere discovery, compatibility analysis, conversion, testing and migration.

### Module 9 — GOVERNANCE AND OPERATIONS
Security, observability, analytics, auditing, reliability and enterprise administration.

These are logical product modules. Their implementation and deployment boundaries must be determined by the approved architecture.

---

# 5. NINE DEVELOPMENT PHASES

Complete the product through exactly nine major development phases.

Each phase must finish its assigned scope, including backend, frontend, database, integration, security, testing and documentation as applicable.

Do not start the next phase until the current phase meets its exit criteria and receives explicit approval.

## PHASE 1 — PLATFORM FOUNDATION AND CONTROL CENTER

Objective:

Establish the architectural and technical foundation and implement the central administration capabilities.

Scope:

### A. Architecture and engineering foundation
- Repository and project structure.
- Backend and frontend application foundations.
- Environment configuration.
- Configuration and secrets handling.
- Coding standards.
- API conventions.
- Database migration framework.
- Logging and error-handling framework.
- CI/CD foundations.
- Automated test foundations.
- Architecture decision records.

### B. Identity and access management
- User registration or controlled provisioning.
- Authentication.
- Session management.
- Role-based access control.
- Permission management.
- Organization and tenant structure.
- User and group administration.
- SSO integration readiness.
- MFA integration readiness.
- Access audit history.

### C. Control Center
- Main dashboard.
- Automation inventory.
- Project and workspace management.
- Environment management.
- Automation metadata.
- Automation version registry.
- Execution overview.
- User and role management.
- Configuration management.
- Notification foundation.
- Audit history.

### D. Core data foundation
Design and implement the necessary database entities and relationships, including:

- Organization.
- Tenant.
- User.
- Role.
- Permission.
- Workspace.
- Project.
- Environment.
- Automation.
- Automation version.
- Audit event.
- Configuration.
- Notification.

Requirements:
- Enforce tenant isolation.
- Implement proper database constraints.
- Add appropriate indexes.
- Implement schema versioning.
- Provide backup and recovery strategy.
- Avoid storing secrets in plaintext.

Phase 1 exit criteria:

An authorized user can log in, access permitted workspaces, create and manage automation records, manage environments and view persisted information through the actual backend and database.

---

## PHASE 2 — STUDIO WORKFLOW DESIGNER

Objective:

Build the actual automation development environment.

### A. Visual workflow designer
- Drag-and-drop workflow editor.
- Node-based visual programming.
- Workflow canvas.
- Node connections.
- Zoom and pan.
- Node configuration panels.
- Workflow properties.
- Workflow validation.
- Save and load.
- Version management.

### B. Workflow activities

Support a well-defined activity framework containing:

- Start and end.
- Variable assignment.
- Input and output.
- Conditions.
- If/else.
- Switch.
- Loops.
- For each.
- While.
- Delay.
- Sequence.
- Parallel execution.
- Try/catch.
- Throw exception.
- Logging.
- Reusable sub-workflows.
- Human approval.
- API requests.
- Browser actions.
- Document processing activities.

Add activities progressively according to actual implementation capability.

### C. Workflow data and expressions
- Variables.
- Data types.
- Expressions.
- Environment variables.
- Workflow arguments.
- Output mapping.
- Data validation.
- Secure credential references.
- Reusable parameters.

### D. Developer experience
- Workflow debugging.
- Validation errors.
- Breakpoints where supported.
- Execution inspection.
- Variable inspection.
- Node-level execution status.
- Import and export.
- Workflow version comparison.
- Workflow-as-code support where appropriate.
- Git integration readiness.

### E. Canonical workflow definition

Create a versioned workflow schema that is independent of the frontend editor.

Define:
- Workflow metadata.
- Nodes.
- Connections.
- Activity types.
- Inputs.
- Outputs.
- Expressions.
- Error policies.
- Retry policies.
- Timeouts.
- Version information.
- Permissions.
- Environment references.

The frontend must not be the source of truth for workflow execution.

Phase 2 exit criteria:

A user can visually create a workflow, configure activities, validate it, save it, reload it and publish a version that the backend can interpret.

The workflow must use a consistent, versioned definition shared between the Studio and execution engine.

---

## PHASE 3 — ORCHESTRATION ENGINE AND EXECUTION MANAGEMENT

Objective:

Build the reliable execution foundation of STUDIO AUTOMATION.

### A. Workflow orchestration
- Workflow scheduling.
- Execution creation.
- Durable execution state.
- Sequential execution.
- Parallel execution.
- Conditional execution.
- Dependency management.
- Long-running workflows.
- Event-driven execution.
- Scheduled execution.
- Workflow version pinning.

### B. Queue and transaction management
- Queue creation.
- Work item management.
- Priority handling.
- Transaction assignment.
- Queue locking.
- Concurrency limits.
- Retry management.
- Dead-letter queues.
- Duplicate detection.
- Transaction history.

### C. Execution lifecycle

Implement explicit states:

CREATED
VALIDATING
QUEUED
DISPATCHED
RUNNING
WAITING_FOR_APPROVAL
RETRYING
COMPENSATING
SUCCEEDED
FAILED
CANCELLED
TIMED_OUT
UNKNOWN
NEEDS_REVIEW

Define valid state transitions and persist every important transition.

### D. Reliability mechanisms
- Idempotency keys.
- Deduplication.
- Exponential backoff.
- Timeout handling.
- Cancellation.
- Pause and resume.
- Worker heartbeat.
- Execution lease management.
- Crash recovery.
- Compensation.
- External state reconciliation.
- Partial transaction recovery.

Never assume exactly-once execution across external systems.

Use durable execution, at-least-once delivery where appropriate, idempotency, deduplication and reconciliation.

### E. Scheduling
- One-time schedules.
- Recurring schedules.
- Time-zone-aware schedules.
- Calendar-based scheduling where required.
- Trigger management.
- Schedule enable/disable.
- Missed execution handling.

Phase 3 exit criteria:

A published workflow can be scheduled, persisted, dispatched and tracked through a durable lifecycle. Restarting the orchestration service must not silently lose execution state.

---

## PHASE 4 — DIGITAL WORKFORCE AND AUTOMATION RUNTIME

Objective:

Build real execution workers capable of performing automation tasks on controlled systems.

### A. Worker management
- Worker registration.
- Worker authentication.
- Worker identity.
- Worker capabilities.
- Worker health.
- Heartbeats.
- Worker assignment.
- Worker availability.
- Worker version management.
- Worker maintenance.
- Worker quarantine.
- Worker logs.

### B. Windows automation
- Windows desktop interaction.
- Application launching.
- Keyboard and mouse actions.
- Window management.
- UI element detection.
- Application state validation.
- Screenshot evidence.
- Session handling.
- Secure attended and unattended execution.

Evaluate Windows UI Automation and other appropriate Windows automation technologies.

### C. Browser automation
- Browser launching.
- Navigation.
- Element detection.
- Click and input.
- Form handling.
- Downloads and uploads.
- Authentication handling.
- Browser session management.
- Screenshot evidence.
- Page state verification.

Use Playwright where suitable.

### D. API automation runtime
- REST requests.
- Authentication.
- Headers.
- Request and response validation.
- Timeouts.
- Retry policies.
- Rate-limit handling.
- Response parsing.
- Secure credential references.

### E. Runtime engineering
- Worker-to-control-plane communication.
- Secure task delivery.
- Execution isolation.
- Resource limits.
- Graceful shutdown.
- Runtime health checks.
- Worker crash recovery.
- Package management.
- Execution logs.
- Result reporting.
- Evidence persistence.

### F. Attended and unattended automation
Implement the required session and execution models based on confirmed operating-system and infrastructure capabilities.

Do not claim unattended desktop automation works without testing the actual Windows session requirements.

Phase 4 exit criteria:

The platform can dispatch an authorized workflow to a real registered worker, perform a controlled desktop, browser or API operation, verify its outcome and persist execution evidence.

---

## PHASE 5 — ENTERPRISE CONNECTORS AND INTEGRATION PLATFORM

Objective:

Allow STUDIO AUTOMATION to connect with enterprise applications and systems.

### A. Connector framework
Create a reusable connector SDK and standard interface.

Every connector should define:
- Authentication.
- Configuration.
- Input schema.
- Output schema.
- Operations.
- Validation.
- Error mapping.
- Retry behaviour.
- Rate limits.
- Logging.
- Versioning.
- Health checks.

### B. Integration categories

Implement a prioritized connector ecosystem:

1. REST APIs.
2. SOAP services.
3. OpenAPI-based integrations.
4. SQL databases.
5. SFTP and file transfer.
6. Email.
7. Microsoft 365.
8. Outlook.
9. SharePoint.
10. Active Directory and identity services.
11. SAP.
12. Oracle.
13. Salesforce.
14. ServiceNow.
15. Messaging and event systems.
16. Mainframe integrations.
17. Citrix and remote application environments where technically supported.

Do not claim a connector is complete until it has been tested against the actual supported application or a clearly identified test environment.

### C. Connector security
- OAuth2.
- Client credentials.
- Certificate-based authentication where supported.
- Secure credential references.
- Secret rotation.
- Least-privilege access.
- Connection testing.
- Audit history.

### D. Connector lifecycle
- Connector installation.
- Connector configuration.
- Connector versioning.
- Connector updates.
- Compatibility checks.
- Error diagnostics.
- Connection monitoring.

Phase 5 exit criteria:

At least one complete, real enterprise connector workflow must work end to end. Additional connectors must follow the same documented and tested SDK contract.

---

## PHASE 6 — INTELLIGENCE AND DOCUMENT AUTOMATION

Objective:

Introduce governed AI capabilities and document intelligence without compromising deterministic execution.

### A. AI gateway
- Provider-independent model interface.
- Model configuration.
- Model routing.
- Model selection.
- Token and cost tracking.
- Timeouts.
- Rate limits.
- Fallback handling.
- Structured response validation.
- Model version tracking.

### B. Intelligent automation
- Natural-language workflow assistance.
- Workflow recommendations.
- Task classification.
- Exception analysis.
- Root-cause assistance.
- Suggested remediation.
- Agent-based task assistance.
- Controlled tool calling.
- Human approval for privileged actions.

### C. Agent architecture

Agents must have clearly defined responsibilities.

For each agent define:
- Purpose.
- Allowed inputs.
- Allowed tools.
- Permissions.
- Outputs.
- Validation rules.
- Failure behaviour.
- Audit events.
- Evaluation tests.

Agents must not be given unrestricted access to the platform.

### D. Document intelligence
- Document upload.
- File validation.
- OCR.
- Document classification.
- Field extraction.
- Table extraction.
- Structured output.
- Confidence scoring.
- Validation rules.
- Human review.
- Correction history.
- Document comparison.
- Evidence storage.

### E. AI safety and reliability
- Prompt injection protection.
- Untrusted input handling.
- Tool permission enforcement.
- Output schema validation.
- Confidence thresholds.
- Human review.
- Model evaluation.
- Auditability.
- Fallback to deterministic processing.
- AI provider outage handling.

AI must never independently override permissions, bypass approvals or invent execution results.

AI-generated recommendations must be distinguishable from verified business outcomes.

Phase 6 exit criteria:

An AI-assisted workflow and a document-processing workflow must operate end to end in a controlled environment, with validated outputs, appropriate human oversight and persisted evidence.

---

## PHASE 7 — AUTOMATION ANYWHERE MIGRATION AND MODERNIZATION

Objective:

Create a structured migration solution for existing Automation Anywhere environments.

### A. Automation discovery
- Bot inventory.
- Package inventory.
- Dependencies.
- Reusable components.
- Variables.
- Credentials references.
- Triggers.
- Schedules.
- Queues.
- Application dependencies.
- API integrations.
- Exception handling.
- Environment information.

### B. Compatibility analysis

Create an activity compatibility registry.

For every discovered Automation Anywhere feature classify it as:

- DIRECTLY SUPPORTED.
- CONVERTIBLE.
- REQUIRES RECONSTRUCTION.
- REQUIRES MANUAL REVIEW.
- NOT SUPPORTED.

Provide detailed reasons and dependency information.

### C. Migration processing
- Source package ingestion.
- Package inspection.
- Workflow parsing.
- Dependency analysis.
- Activity mapping.
- Conversion rules.
- Workflow reconstruction.
- Credential remapping.
- Environment remapping.
- Migration validation.
- Migration reports.

### D. Functional equivalence
- Test case generation.
- Input/output comparison.
- Behaviour comparison.
- Exception comparison.
- Timing comparison where meaningful.
- Data validation.
- Parallel or shadow execution.
- Human review.
- Acceptance tracking.

### E. Migration operations
- Migration projects.
- Migration batches.
- Migration status.
- Cutover planning.
- Rollback planning.
- Migration audit history.
- Risk reporting.

### F. Migration integrity

Never claim full automatic conversion unless it has been demonstrated for the specific source bot and activity set.

Never migrate credentials as exposed plaintext.

Do not execute converted automations in production without authorization and acceptance.

Phase 7 exit criteria:

A representative Automation Anywhere automation must be inventoried, analyzed, mapped, migrated or reconstructed, tested and compared against an agreed expected outcome.

---

## PHASE 8 — GOVERNANCE, OBSERVABILITY AND BUSINESS INSIGHTS

Objective:

Provide enterprise-wide security, control, visibility and operational intelligence.

### A. Governance
- RBAC.
- ABAC where required.
- Tenant isolation.
- Policy enforcement.
- Approval workflows.
- Separation of duties.
- Audit management.
- Access reviews.
- Environment restrictions.
- Deployment approvals.
- Data retention.
- Security event management.

### B. Security
- Secure authentication.
- Encryption in transit.
- Encryption at rest.
- Secrets management.
- Secure API access.
- Worker identity.
- Least privilege.
- Threat modelling.
- Dependency scanning.
- Vulnerability management.
- Security audit logging.

### C. Observability
- Structured logs.
- Metrics.
- Distributed tracing.
- Execution history.
- Worker monitoring.
- Queue monitoring.
- Connector monitoring.
- AI request monitoring.
- Error correlation.
- SLA monitoring.
- Alerting.
- Evidence retrieval.

Use OpenTelemetry-compatible instrumentation where appropriate.

### D. Business insights
- Automation success and failure rates.
- Execution volumes.
- Queue wait times.
- Worker utilization.
- Workflow duration.
- Cost per execution.
- Cost per transaction.
- Failure trends.
- SLA performance.
- Migration progress.
- Operational savings.
- ROI and TCO estimates.

Separate actual measured results from estimates and projections.

Never generate fabricated business savings or productivity metrics.

### E. Administration
- Organization administration.
- Tenant administration.
- Environment administration.
- System configuration.
- Access administration.
- Audit search.
- Retention settings.
- Operational notifications.

Phase 8 exit criteria:

Administrators can govern access, inspect real execution evidence, investigate failures, monitor workers and view accurate operational metrics with appropriate tenant restrictions.

---

## PHASE 9 — ENTERPRISE HARDENING, MARKETPLACE AND PRODUCTION READINESS

Objective:

Complete the product as an enterprise-deployable automation platform.

### A. Enterprise marketplace
- Reusable workflow templates.
- Connector catalog.
- Activity packages.
- Worker packages.
- Extensions.
- Package versioning.
- Compatibility metadata.
- Package signing.
- Installation controls.
- Security validation.

### B. Performance engineering
Measure and optimize:

- API p50, p95 and p99 latency.
- UI responsiveness.
- Workflow scheduling latency.
- Queue wait time.
- Worker throughput.
- Concurrent execution capacity.
- Database query latency.
- Graph rendering performance.
- CPU consumption.
- Memory consumption.
- Resource utilization.

Use real benchmark environments and documented workload assumptions.

### C. Reliability engineering
- Health checks.
- Readiness checks.
- Graceful shutdown.
- Durable state.
- Failure recovery.
- Backpressure.
- Circuit breakers.
- Backup and restoration.
- Disaster recovery.
- High availability.
- Monitoring.
- Alerting.
- Incident response.

### D. Security validation
- Threat model review.
- Static analysis.
- Dependency scanning.
- Secret scanning.
- Container scanning where applicable.
- API security testing.
- Authorization testing.
- Tenant-isolation testing.
- Penetration testing.
- Secure deployment review.

### E. Testing
- Unit tests.
- Integration tests.
- API contract tests.
- Database tests.
- Workflow tests.
- Worker tests.
- Connector tests.
- Frontend tests.
- End-to-end tests.
- Regression tests.
- Load tests.
- Stress tests.
- Soak tests.
- Failure recovery tests.
- Migration equivalence tests.
- Disaster recovery tests.

### F. Production operations
- Deployment automation.
- Environment promotion.
- Release management.
- Rollback procedures.
- Configuration management.
- Infrastructure as code where appropriate.
- Operational runbooks.
- Support procedures.
- User documentation.
- Administrator documentation.
- Developer documentation.
- Training.
- Pilot and rollout planning.

### G. Final product acceptance

The product must demonstrate:

1. A user can create and publish a workflow.
2. The workflow can be durably orchestrated.
3. An authenticated worker can execute it.
4. The result can be verified.
5. Execution state is persisted.
6. Errors are handled safely.
7. Duplicate business operations are prevented or reconciled.
8. Access controls are enforced.
9. Administrators can inspect audit and execution evidence.
10. A representative legacy automation can be migrated or reconstructed and validated.
11. Performance and security claims are supported by test evidence.
12. Deployment and recovery procedures are documented.

Phase 9 exit criteria:

All agreed release acceptance criteria are satisfied, outstanding risks are documented and the release has been assessed for production readiness.

Do not label the platform production-ready simply because all nine phases have been attempted.

---

# 6. RECOMMENDED ARCHITECTURAL PRINCIPLES

The architecture must be designed around clear logical boundaries.

## A. Experience layer
- Studio.
- Control Center.
- Administration.
- Developer experience.

## B. Control layer
- Identity.
- Tenancy.
- Automation registry.
- Policies.
- Scheduling.
- Deployment.
- Approvals.

## C. Execution layer
- Orchestration.
- Queues.
- Workflow runtime.
- Workers.
- Activities.

## D. Integration layer
- Connector SDK.
- External APIs.
- Enterprise systems.
- Events.

## E. Intelligence layer
- AI gateway.
- Model management.
- Agents.
- Document intelligence.

## F. Migration layer
- Discovery.
- Parsing.
- Mapping.
- Conversion.
- Equivalence testing.

## G. Data and observability layer
- Transactional data.
- Execution history.
- Evidence.
- Logs.
- Metrics.
- Traces.
- Analytics.

These are logical architecture boundaries, not a mandatory list of microservices.

---

# 7. TECHNOLOGY SELECTION POLICY

Evaluate and select technologies based on requirements, operational support and client infrastructure.

Potential technology candidates:

Frontend:
- React.
- TypeScript.
- A consistent enterprise design system.
- React Flow or XYFlow for visual workflow design.

Backend:
- Choose one primary backend platform, such as Java or Go.
- Use Python for AI and document-processing services when justified.

Workflow:
- Evaluate Temporal or a suitable BPMN workflow engine.
- Define a canonical versioned workflow schema.
- Do not implement two overlapping orchestration engines without a clear reason.

Database:
- PostgreSQL as the primary transactional database.
- Object storage for documents and execution artifacts.
- Redis only where justified.

Messaging:
- Evaluate durable messaging requirements before choosing Kafka, NATS or another technology.

Automation:
- Playwright for supported browser automation.
- Windows UI Automation or another justified Windows runtime for desktop automation.

AI:
- Provider-independent AI gateway.
- Configurable enterprise model providers.
- Structured output validation.
- Controlled tools and audit.

Security:
- OIDC/SAML integration.
- Vault or Azure Key Vault.
- Policy engine where justified.

Observability:
- OpenTelemetry.
- Appropriate metrics and dashboards.

Deployment:
- Containerized deployment where supported.
- Kubernetes only when the operational and scaling requirements justify it.
- Terraform or equivalent infrastructure-as-code tooling where appropriate.

Before selecting the final stack, inspect the existing repository and confirm client infrastructure constraints.

Do not use every technology in this list automatically.

---

# 8. DATABASE AND DATA MANAGEMENT STANDARDS

Design a normalized and maintainable data model.

Potential core entities include:

- Organization.
- Tenant.
- User.
- Role.
- Permission.
- Environment.
- Workspace.
- Project.
- Automation.
- AutomationVersion.
- WorkflowDefinition.
- WorkflowNode.
- WorkflowConnection.
- WorkflowExecution.
- ExecutionStep.
- ExecutionEvent.
- Worker.
- WorkerCapability.
- Queue.
- WorkItem.
- Connector.
- ConnectorConfiguration.
- SecretReference.
- Approval.
- AuditEvent.
- Schedule.
- Notification.
- Agent.
- ModelProvider.
- Document.
- Extraction.
- MigrationProject.
- MigrationArtifact.
- MigrationResult.
- TestCase.
- TestResult.
- Release.
- CostRecord.

Define ownership, relationships, constraints, indexes, tenant isolation and retention.

Use transactions for operations requiring atomic database changes.

Do not store secrets or sensitive credentials in ordinary database fields.

---

# 9. SECURITY AND AI GOVERNANCE

Treat every automation as a potentially privileged business operation.

Mandatory controls:

- Least-privilege access.
- Authentication and authorization at every relevant boundary.
- Tenant isolation.
- Secure worker identity.
- Secure secret references.
- Approval for sensitive actions.
- Separation of duties.
- Immutable or tamper-evident audit evidence where required.
- Input validation.
- Output validation.
- Secure file handling.
- API rate limiting.
- Network restrictions where appropriate.
- Threat modelling.
- Dependency and vulnerability management.

AI must not bypass deterministic policy enforcement.

AI must not receive unrestricted credentials.

AI must not independently approve its own privileged actions.

Untrusted files, web pages, emails, prompts and external content must be treated as untrusted inputs.

---

# 10. PERFORMANCE AND RELIABILITY STANDARDS

Do not write vague requirements such as "fast", "instant", "no lag" or "zero errors" without defining how they are measured.

Define provisional performance objectives, validate them against client workloads and obtain approval before treating them as contractual targets.

Measure:
- API latency.
- Frontend interaction latency.
- Workflow creation and validation time.
- Scheduling delay.
- Queue delay.
- Worker execution time.
- Database performance.
- Memory and CPU.
- Concurrent execution.
- Recovery time.

Reliability mechanisms must include appropriate combinations of:
- Durable state.
- Idempotency.
- Deduplication.
- Retries.
- Backoff.
- Timeouts.
- Circuit breakers.
- Heartbeats.
- Dead-letter handling.
- Compensation.
- Reconciliation.
- Backup and restoration.
- Disaster recovery.

Never automatically retry a non-idempotent external business operation without first determining whether the original operation already occurred.

---

# 11. TESTING AND COMPLETION REQUIREMENTS

Every module must have a documented test strategy.

For each feature verify, where applicable:

1. Backend business logic.
2. Database persistence.
3. API behaviour.
4. Frontend interaction.
5. Authentication.
6. Authorization.
7. Input validation.
8. Error handling.
9. Recovery.
10. Performance.
11. Audit evidence.
12. Regression behaviour.

A module is not complete merely because:
- Its page renders.
- Its API returns a response.
- Its database table exists.
- Its unit tests pass.
- Its mock execution succeeds.

A module is complete only when its agreed acceptance criteria are met with recorded evidence.

---

# 12. DOCUMENTATION REQUIREMENTS

Maintain the following documentation throughout development:

- Product requirements.
- Functional specifications.
- Non-functional requirements.
- Architecture overview.
- Component diagrams.
- Data-flow diagrams.
- Deployment diagrams.
- Database design.
- API contracts.
- Workflow schema.
- Orchestration design.
- Worker protocol.
- Connector SDK.
- AI governance.
- Security architecture.
- Threat model.
- Migration guide.
- Testing strategy.
- Performance reports.
- Deployment guide.
- Backup and recovery.
- Operational runbooks.
- Administrator guide.
- Developer guide.
- User guide.
- Release notes.

Update documentation when implementation changes.

Do not leave documentation describing functionality that no longer exists.

---

# 13. MANDATORY PHASE EXECUTION INSTRUCTIONS

Use the following instructions whenever a development phase is assigned.

Execute only the specified phase.

## BEFORE IMPLEMENTATION

1. Inspect the entire relevant repository.
2. Review architecture and existing documentation.
3. Identify completed functionality.
4. Identify incomplete functionality.
5. Identify missing functionality.
6. Identify reusable implementations.
7. Identify technical debt.
8. Identify dependencies.
9. Identify regression risks.
10. Identify security concerns.
11. List assumptions.
12. List blocking questions.
13. Define the implementation plan.

Do not start implementation if a critical architectural decision or client requirement blocks safe development.

Ask only the necessary blocking questions.

## DURING IMPLEMENTATION

1. Follow the approved architecture.
2. Reuse working components.
3. Avoid duplicate implementations.
4. Complete actual end-to-end functionality.
5. Connect frontend, backend, database and execution services.
6. Implement authorization and validation.
7. Handle errors and recovery.
8. Add appropriate unit, integration and regression tests.
9. Monitor performance and resource utilization.
10. Update technical documentation.
11. Keep implementation consistent with existing coding standards.
12. Do not silently change approved technology decisions.

Do not use placeholder implementations to mark a feature complete.

When external access is unavailable, implement a clearly labelled adapter or integration boundary and document the limitation.

## AFTER IMPLEMENTATION

1. Run relevant test suites.
2. Fix discovered blocking issues.
3. Verify actual functionality.
4. Verify data persistence.
5. Verify security and permissions.
6. Verify frontend-backend integration.
7. Check logs for errors.
8. Verify recovery behaviour where applicable.
9. Provide test evidence.
10. Update implementation status.
11. Document remaining risks.
12. Confirm whether the phase exit criteria are satisfied.

## REQUIRED PHASE REPORT

Provide:

- Phase number and name.
- Scope completed.
- Features implemented.
- How each feature works.
- Files created.
- Files modified.
- APIs added or changed.
- Database changes.
- Configuration changes.
- Tests executed.
- Tests passed.
- Tests failed.
- Actual execution evidence.
- Simulated functionality, if any.
- Performance observations.
- Security verification.
- Incomplete functionality.
- External access requirements.
- Client confirmation requirements.
- Remaining risks.
- Phase exit-criteria assessment.

Never claim that something works unless it has been tested.

If a test cannot be run, explain why and mark it NOT VERIFIED.

---

# 14. STRICT PHASE APPROVAL GATE

The nine phases must be completed in sequence.

Do not automatically move to the next phase.

At the end of each phase:

1. Provide the complete implementation report.
2. Show which acceptance criteria passed.
3. Show which acceptance criteria failed.
4. Identify outstanding blockers.
5. State whether the phase is complete, partially complete or blocked.
6. Wait for my explicit approval.

Only proceed when I explicitly authorize the next phase.

Do not interpret silence, a new conversation or a successful build as approval.

---

# 15. INITIAL INSTRUCTION — START WITH PHASE 1

When this master prompt is provided:

1. Inspect the existing project repository.
2. Identify the current project name and all references to the previous name.
3. Prepare a safe project renaming plan to STUDIO AUTOMATION.
4. Inspect the current architecture and implementation.
5. Map the existing implementation against all nine phases.
6. Identify completed, incomplete and missing modules.
7. Identify technical risks and architectural conflicts.
8. Produce the Phase 1 implementation plan.
9. Identify any blocking questions.
10. Wait for approval if the repository or client environment presents critical unknowns.

Do not start Phase 2 or implement future-phase functionality during Phase 1.

The product name must consistently become STUDIO AUTOMATION across the appropriate product branding, application title, navigation, documentation, package metadata and user-facing materials.

Do not rename unrelated infrastructure identifiers, database objects or external integration identifiers without checking compatibility and migration risks.

---

# FINAL PRODUCT DIRECTIVE

Build STUDIO AUTOMATION as a coherent enterprise automation platform.

Do not build nine disconnected projects.

All nine phases must contribute to one integrated product, with consistent architecture, shared identity, common data models, defined interfaces and unified user experience.

The ultimate goal is not simply to reproduce Automation Anywhere screens or features.

The goal is to provide a reliable enterprise platform that can:

- Design automation.
- Orchestrate workflows.
- Execute real tasks.
- Manage digital workers.
- Integrate enterprise applications.
- Process documents.
- Apply governed intelligence.
- Migrate legacy automations.
- Secure and monitor business operations.
- Prove business outcomes through verifiable evidence.

Prioritize correctness over speed, reliable execution over visual appearance, real functionality over demonstrations and maintainable engineering over unnecessary complexity.

**The final product must earn enterprise trust through actual implementation, testing, security validation and operational evidence.**
