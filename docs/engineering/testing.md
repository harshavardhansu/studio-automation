# Testing strategy

What is tested, with what, and how to run it. The results of the last complete run are in the [newest phase report](../reports/).

## Principles

1. **Real parts instead of imitations.** Tests of the backend use a real PostgreSQL and a real Vault in containers. Connectors are tested against real servers. Browser and desktop tests use a real Chrome and a real Windows program.
2. Where that is impossible, a **stand-in** is used and named as such. Then the result is SIMULATED, not VERIFIED ([classes](conventions.md#evidence-classification)). At the moment: Microsoft 365 and Claude.
3. A test says in its name what must be true.
4. A fault that was found gets a test before it is corrected.

## The levels

| Level | What | Where |
|---|---|---|
| Calculation | expressions, schedules, rules, conversion of bots | `backend-py/tests`, `worker-py/tests` |
| Database and API | every function through the real HTTP interface, with signed tokens, restricted database login and row-level security | `backend-py/tests` |
| Rights | every endpoint: without sign-in, as a stranger, without a role, with ids of another tenant | `test_every_endpoint.py` |
| Contracts | API and workflow schema against the written ones; connectors of the worker against their descriptions; documents against the code | `test_descriptions.py`, `test_connector_contract.py` |
| Equivalence | schedules and expressions against recorded results of the earlier Java version; migrated bots against agreed results | `test_cron.py`, `test_expressions.py`, `test_migration.py` |
| Connectors | PostgreSQL, MySQL, MariaDB, SQL Server, mail, SFTP, an open AI model | `worker-py/tests/test_connector_*.py` |
| Pages | parts with rules of their own | `frontend/src/**/*.test.tsx` |
| Whole product | in the browser, through all parts, on the production composition | `e2e/` |
| Load and failure | see [benchmarks](benchmarks.md) | `backend-py/benchmarks` |
| Security | known weaknesses, secrets, images, code | GitHub, on every push |

## Run it

```bash
# Backend, about 3 minutes
cd backend-py
.venv/Scripts/ruff check . && .venv/Scripts/mypy && .venv/Scripts/lint-imports
.venv/Scripts/python -m pytest -n 3 --dist loadfile

# Worker. Desktop tests move the mouse and need an unlocked screen
cd worker-py
.venv/Scripts/ruff check . && .venv/Scripts/mypy && .venv/Scripts/python -m pytest

# Connectors against real servers; downloads images, and accepts Microsoft's terms for SQL Server Developer
STUDIO_CONNECTOR_TESTS=all .venv/Scripts/python -m pytest tests/test_connector_*.py tests/test_oauth2.py

# Pages
cd frontend && npm run typecheck && npm run lint && npm test && npm run build

# Whole product, about 10 minutes: installs deploy/ under names of its own, and removes it again (e2e/README.md)
cd worker-py && .venv/Scripts/python -m pytest -c /dev/null --rootdir ../e2e ../e2e/test_acceptance.py
```

GitHub runs all of this on every push to `main`, with the tests of the whole product and the security scans.

## When something changes

| Change | Also needed |
|---|---|
| Endpoint | its permission in `tests/data/permissions.json` (delete the file, run the test, **read the difference**), and `STUDIO_UPDATE_DOCS=1 pytest tests/test_descriptions.py` |
| Table | a line in the [database design](../architecture/database.md) |
| Connector | description, implementation, and a test against a real server |

## Dependencies

`requirements.lock` holds the exact version and checksum of every library in production. After a change of `pyproject.toml`:

```bash
# Backend: for Linux, therefore in a container
docker run --rm -v "$PWD/backend-py:/src" -w /src python:3.12-slim sh -c \
  "pip install -q pip-tools && pip-compile -q --generate-hashes --strip-extras -o requirements.lock pyproject.toml"
# Worker: on Windows
cd worker-py && .venv/Scripts/python -m piptools compile -q --generate-hashes --strip-extras -o requirements.lock pyproject.toml
```

## Not tested

- Firefox and Safari; screens of phones.
- Accessibility with real assistive technology.
- Attacks by a specialist.
- Weeks of continuous operation.
