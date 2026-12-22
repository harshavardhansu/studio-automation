# ADR-0009: Migrate the backend and worker from Java to Python

- **Status:** Accepted (client decision, 2026-12-22: "Full migration")
- **Date:** 2026-12-22
- **Supersedes in part:** [ADR-0002](0002-technology-stack.md) (backend and worker language), [ADR-0005](0005-workflow-definition-and-expressions.md) (CEL implementation), [ADR-0007](0007-workers-and-browser-runtime.md) (worker program). The designs in those records still apply; only their implementation changes.

## Context

The client's management decided to move the platform from Java to Python. At that point Phases 1–3 were approved, and Phase 4 was partly built in Java (commit `066436a`). The decision is a technology change, not a change of product scope.

What does **not** change:

- the React frontend;
- PostgreSQL 18.7 with row-level security, and the SQL schema (migrations V1–V5);
- Keycloak and HashiCorp Vault;
- the REST API contract;
- the workflow definition format;
- the ADR designs: the durable replay engine, worker tasks and leases, `UNKNOWN` outcomes, Vault references.

## Decision

### 1. Method: same contracts, same tests

- **Side by side.** The Python backend is built in `backend-py/`, next to the Java `backend/`. The Java version is the reference until the Python version passes all ported tests; then `backend/` and the Java `worker/` are deleted.
- **Same REST API.** Paths, request and response fields, status codes and Problem Details errors stay identical, so the frontend runs unchanged against either backend.
- **Same database.** The Python backend applies the existing SQL migration files and reads and writes Flyway's own history table. An existing database moves over without a rebuild.
- **Tests as the acceptance criterion.** Every backend test (83 at the time of the decision) is ported to Python, including tenant isolation, crash recovery of the engine and worker leases. A phase counts as re-verified only when its ported tests pass **and** its exit criterion has been demonstrated again.
- **Order:**
  1. foundation (configuration, database, tenant context, authentication, errors);
  2. identity and Control Center;
  3. audit, configuration and notifications;
  4. workflow definition, expressions, validation and interpreter;
  5. orchestration engine;
  6. workforce, evidence and secrets;
  7. the worker program;
  8. then the rest of Phase 4 (API runtime, desktop automation), in Python only.

### 2. Stack

| Concern | Java | Python |
|---|---|---|
| Language | Java 25 | **Python 3.12** (installed on the development machine; 3.13+ is a later, small change) |
| Web and API | Spring Boot 4.2 | **FastAPI** with Pydantic 2, on Uvicorn |
| Database | `JdbcClient` | **psycopg 3** with plain SQL and a connection pool |
| Migrations | Flyway | The same SQL files, applied by a small runner that is compatible with Flyway's history table |
| Tokens | Spring Security resource server | **PyJWT** with Keycloak's published keys |
| Expressions | `dev.cel` | Our own CEL parser, type checker and evaluator (section 3); **Google RE2** for `matches()` |
| Module rules | Spring Modulith | Python packages with the same boundaries, enforced by **import-linter** |
| Tests | JUnit 5, Testcontainers | **pytest**, Testcontainers for Python |
| Quality | — | **ruff** (lint and format), **mypy** |
| Worker | Java 25, Playwright for Java | Python, **Playwright for Python**; the Windows UI automation library is chosen when that part is built |

Endpoints are ordinary synchronous functions. FastAPI runs them in a thread pool, and the engine runs in background threads. This matches the Java design's blocking database access and keeps transactions simple. Async database access can be considered later if measurements justify it.

### 3. Expressions: our own CEL implementation

The first plan was to evaluate with the `common-expression-language` library and add only a type checker of our own. An early, small test suggested the library matched Java. A wider comparison showed that it does not, so **the library is not used**:

- **Replays could differ.** The library's map order is random in every process. The same expression over a map can give a different result when an execution is replayed, which breaks ADR-0006.
- **Different results:** for example `size('héé')` is 5 (Java: 3) and `string(2.0)` is `"2"` (Java: `"2.0"`).
- **Missing parts** that Java accepts: `string(bool)`, `bool()`, `matches(s, r)`, `timestamp(int)`, time zones, and `duration + timestamp`.
- It has **no type checker and no iteration limit**.

`cel-python` 0.5 was rejected earlier: it fails comparisons between integers and decimals.

`studio/workflow/cel/` therefore holds a parser, type checker and evaluator for the CEL standard operators, functions and macros:

- **Type checking on save** stays as strong as in Java: `'abc' + 1`, unknown variables, or text in a number field are refused.
- **Limits:** 4,000 characters, 250 levels of nesting and 10,000 iterations per evaluation.
- **Patterns** in `matches()` run on Google RE2, which cannot be made to hang by a hostile pattern.

**Evidence.** The Java engine's answers to 538 chosen expressions are recorded in `backend-py/tests/data/` and compared in every test run. A one-off comparison of 6,764 random expressions found no case where one engine accepts an expression and the other refuses it, and no difference in result types. The remaining differences are listed below.

The cost is that we maintain this code ourselves.

### 4. Known differences

- **Error wording:** syntax errors have their own wording. Type errors read as in Java, apart from follow-on messages and the display of already faulty sub-expressions. Error codes stay the same.
- **Results that were wrong or unreadable in Java:** `type(x)` gives the plain type name; unsigned integers give an integer, not a decimal; bytes give Base64 text.
- **Refused in Python:** protocol buffer message types such as `google.protobuf.Timestamp{}`, and lists, maps or null as map keys.
- **Division of decimals by zero** gives infinity, as in Java. JSON cannot hold it, so results show it as text (`"Infinity"`).
- **Performance** will differ. The engine's poll intervals and batch sizes stay the same; throughput has not been measured yet.
- **Outdated workers:** the Python worker reports version 0.2.0 and uses the registration file of the Java worker unchanged.

Defects of the Java version that were corrected, not copied:

- **Requeued work items got stuck.** A requeued item produced the same trigger key as before, so no new execution started.
- **A lost worker could not end an execution that also waited for an approval or a retry.** The status table did not allow `UNKNOWN` from those states.
- **Schedules (Spring cron):** the same time was repeated for `L-30`, `L-31` and hourly schedules at a 30-minute clock change; some `31W` days were skipped; malformed fields such as `d#6` were accepted.

### 5. Result (2026-12-22)

Every Java backend and worker test has a Python counterpart, and all of them pass. The live checks are listed in the [implementation status](../implementation-status.md#migration-to-python-parity-reached). The Python jobs pass in CI. The Java `backend/` and `worker/` were then deleted; commit `86c87dc` is the last one that contains them. The SQL migrations moved unchanged to `backend-py/studio/migrations/`.

## Consequences

- No new features until parity. Phase 4's open items continue in Python after it.
- **Phase approvals are re-earned.** Phases 1–3 were approved on evidence from the Java version; the build report will record the Python re-verification separately.
- During the migration two backends exist. Only one runs at a time against the same database.
