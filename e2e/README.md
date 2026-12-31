# Tests of the whole product

They install the **production composition** of `deploy/` on this machine with the scripts of the guide, sign people in with a real browser (with a second factor), let a real worker do the work, and restore a backup into a second installation. So they show the twelve points of the final acceptance ([specification](../docs/product/master-specification.md), Phase 9, G).

```bash
# With the worker's environment (Windows paths; on Linux .venv/bin/python). Needs Docker, Chrome and bash.
(cd frontend && npm ci)   # once: the rules for screen readers
cd worker-py && .venv/Scripts/python -m pytest -s ../e2e
```

- About 8 minutes, and some more at the first time, when the images are built. Every run has a name and ports of its own.
- `E2E_KEEP=1` leaves the installation running. `docker compose ls` shows its name (`studio-e2e-…`) and folder.
- `E2E_ATTACH=<that folder>` goes on with it, for example with one step: `-k test_9`.
- `E2E_HEADED=1` shows the browser. `E2E_BROWSER=msedge` or `firefox` takes another one than Chrome; Firefox needs `playwright install firefox` before.
- The certificates are made on the spot by the gateway. The browser accepts them; the worker checks them against that authority.
