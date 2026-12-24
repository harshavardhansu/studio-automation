# Tests of the whole product

They install the **production composition** of `deploy/` on this machine with the scripts of the guide, sign people in with a real browser (with a second factor), let a real worker do the work, and restore a backup into a second installation. So they show the twelve points of the final acceptance ([specification](../docs/product/master-specification.md), Phase 9, G).

```bash
# With the worker's environment (Windows paths; on Linux .venv/bin/python). Needs Docker, Chrome and bash.
cd worker-py && .venv/Scripts/python -m pytest -s ../e2e
```

- About 5 minutes, and 10 at the first time, when the images are built. Ports 8443 and 9443 have to be free.
- `E2E_KEEP=1` leaves the installation running: <https://localhost:8443>. Remove it with `docker compose -p studio-e2e down --volumes`.
- `E2E_HEADED=1` shows the browser.
- The certificates are made on the spot by the gateway. The browser accepts them; the worker checks them against that authority.
