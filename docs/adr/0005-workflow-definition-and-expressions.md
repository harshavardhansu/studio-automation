# ADR-0005: Workflow definition, expressions and versioning

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

Phase 2 must let a user visually build a workflow, validate it, save it, reload it and publish a version that the backend can interpret. The Studio and the future execution engine (Phase 3) must share one consistent, versioned definition. If the designer and the runtime each had their own idea of what a workflow is, a workflow could look valid in the Studio and then fail, or behave differently, when executed.

We needed to decide:

- the shape of a workflow;
- the expression language for conditions and values;
- how drafts and published versions are stored;
- what "debug" means before an execution engine exists.

## Decision

1. **One definition model, owned by the backend.** The `platform.workflow` module holds the definition records, activity catalog, validator, expression engine, interpreter and diff. It has no database or web layer. The Control Center's Studio API uses it today, and the Phase 3 orchestration engine will use the same classes. The Studio's TypeScript types mirror it. The Studio reads the activity catalog from the API (`GET /studio/catalog`) instead of hard-coding activities, and every validation result shown in the Studio comes from the server.

2. **A flowchart graph with regions, not free cycles.**
   - A workflow is a set of nodes, plus connections from a node's named output port to another node.
   - Control structures own their bodies through **REGION ports**:
     - For each and While have a `body`;
     - Parallel has `branch-N`;
     - Try/catch has `try` and `catch`.
   - A region runs until it reaches a node with no outgoing connection, then control returns to the owning node's `done` / `next` port.
   - The graph must be acyclic, so loops exist only as loop activities. The validator rejects cycles, unreachable nodes, dangling ports, and nodes that sit in two regions.
   - This keeps execution deterministic and easy to show, and it maps directly onto durable orchestration in Phase 3.

3. **Schema version `1.0`, canonical JSON and a SHA-256 hash.**
   - A definition contains: `schemaVersion`, nodes, connections, arguments (IN / OUT / IN_OUT with types, defaults and constraints), variables, parameters, credentials, error policies, settings (timeout, runner roles) and layout.
   - The backend serialises definitions canonically (sorted keys, nodes and connections in a stable order) and hashes that form.
   - The hash identifies content. It decides "nothing to publish" (409 when the draft equals the latest version), it labels comparisons, and it lets Phase 3 check that it runs exactly the published content.
   - Unknown schema versions are rejected.
   - Size limits: 1 MB and 500 activities per definition, 4,000 characters per expression, 50 Switch cases, 10 Parallel branches.

4. **CEL for expressions** (`dev.cel:cel`).
   - Conditions, assignments, mappings and constraints are Common Expression Language. CEL is side-effect free, cannot loop without bound (comprehensions are capped at 10,000 iterations), is type-checked against declared variables at validation time, and has implementations for Java and Go if a runner ever needs one.
   - Expressions see the workflow's arguments, variables and loop items, plus `params.<name>` for configuration parameters.
   - We did not use JavaScript or a template language, because they need sandboxing and cannot be checked statically.

5. **Drafts are mutable; published versions are immutable.**
   - Each automation has one draft (`workflow_draft`), saved with optimistic concurrency. A draft may be saved while invalid, so work is never lost, and it is stored with its validation issues.
   - Publishing validates the draft, locks the automation row, and inserts an `automation_version` row with status PUBLISHED, the definition and its hash.
   - A database trigger rejects any change to a published definition and any change to a version's identity. It also rejects reactivating a retired version.
   - The application role cannot delete versions.
   - Every save, publish and debug run is audited.

6. **Debug runs are in-memory interpretations, not executions.**
   - `POST …/workflow/debug-runs` interprets the current editor contents (or a published version) on the server.
   - It uses real configuration values for the selected environment and resolves sub-workflows to their **published** versions.
   - It returns a step trace with variables, logs, outputs and errors.
   - Runs are limited to 2,000 steps, 10 seconds and 5 nested sub-workflow levels.
   - Breakpoints work by replay: the run stops before the N-th hit of a breakpoint, and "Continue" re-runs with that hit skipped. This keeps the server stateless.
   - Runs are audited but not stored as executions. Durable, resumable execution is Phase 3.

7. **Activities that need later phases are design-only.**
   - API request (Phase 5) and Human approval (Phase 3) can be placed, configured and validated. They are marked "design only", and a debug run stops with a clear error if it reaches one.
   - Browser automation (Phase 4) and document processing (Phase 6) are not in the catalog yet. A placeholder would suggest capability that does not exist.

8. **Secrets are never part of a definition.**
   - A workflow declares the credentials it needs by name only. Values will come from the credential vault (Phase 3/5).
   - Configuration parameters must name existing configuration keys.
   - Runner roles are validated against the tenant's roles now, and enforced when execution exists (Phase 3).

## Consequences

- The Phase 3 engine starts from a validated, hashed, immutable definition and a reference interpreter whose semantics it must match. Divergence is testable by replaying the same definition through both.
- Loops must use loop activities. Arbitrary back-edges (a "go to" style retry) are not possible. Retry is expressed through error policies or a While loop.
- Because breakpoints use replay, activities before the breakpoint run again on Continue. This is harmless for the in-memory interpreter, because design-only activities have no side effects. It must not be reused for real executions.
- Changing the definition format means a new `schemaVersion` and a migration path for stored drafts and versions. Published versions keep the version they were written with.
