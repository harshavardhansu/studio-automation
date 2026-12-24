# Release notes

## 0.1.0 (not released yet)

The first version. Everything in the nine phases of the [specification](product/master-specification.md), with the limits named in the [Phase 9 report](reports/phase-9-report.md).

**For existing test installations:**

- The database changes to version 13 at the first start.
- In the production images, a job of its own changes the database (`studio.migrate`). The servers no longer need the owner's password; without it they only check the version.
- New: `STUDIO_MAX_OPEN_EXECUTIONS`, `STUDIO_EXTENSIONS_DIR`, `STUDIO_OIDC_DISCOVERY_URI`, and `..._FILE` for secrets.
- **Update the workers together with the platform.** The template "Report from a database by mail" needs a worker that knows the setting *Columns* of "Write a table".
- Start the server with `--timeout-keep-alive 75`. Otherwise a worker may now and then use a connection that is just being closed.
- **New workers also run on Linux**, for everything except Windows programs.
- After 5 failures in a row a connection rests, and its tasks wait instead of failing ([ADR-0020](adr/0020-resilience.md)).
- A tenant can have at most 10,000 open executions.
- Lists of executions count up to 10,000 entries. Use the filters to find older ones.
- A production installation uses Vault 2.2.3 and Keycloak 26.8.4.
- Update a production installation with `deploy/update.sh`, which starts the new servers beside the old ones.

**Going back to an earlier version** is possible as long as nothing uses packages.
