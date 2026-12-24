# Writing a connector as an extension

For developers. Design: [ADR-0019](../adr/0019-packages-and-extensions.md). How connectors work in general: [connectors](connectors.md). A complete example: `examples/extensions/format-checks`.

## Folder

```
my-connector/
  package.json                    id, version, publisher, licence, what it requires
  README.md
  connector/manifest.json         as for the connectors of the platform
  connector/worker/connector.py   a class that extends studio_worker.connectors.sdk.Connector,
                                  and CONNECTOR = MyConnector()
```

More Python files may lie beside `connector.py`. Only the libraries that the worker has can be used.

The manifest and the code have to agree on key, version, operations, inputs, repeatable operations and server settings. Otherwise neither the platform nor a worker loads it.

**`repeatable` matters:** set it only for operations that may run twice with the same effect as once. The platform repeats them after a failure.

## Build and sign

In the folder `backend-py`:

```bash
STUDIO_SIGNING_PASSWORD=... .venv/Scripts/python -m studio.extensions keygen my-key.pem
STUDIO_SIGNING_PASSWORD=... .venv/Scripts/python -m studio.extensions build ../my-connector --key my-key.pem
.venv/Scripts/python -m studio.extensions inspect my-connector-1.0.0.studiopkg
```

Keep the key out of the repository. Whoever has it can publish in your name.

## Install

Give your fingerprint to the others in a way that is independent of the package.

| Where | How |
|---|---|
| Platform (operator) | set `STUDIO_EXTENSIONS_DIR` to a folder, then `python -m studio.extensions add <file> --trust <fingerprint>`, then restart |
| Each worker (its owner) | `studio-worker add-extension <file> --trust <fingerprint>`, then restart |

The connector then appears on the page **Marketplace > Connectors** with its origin, in **Connections**, and in the Studio. A package that cannot be used is skipped; the reason is in the log.

## Remove

Delete the file from the folder on the platform; on a worker `studio-worker remove-extension <id>`. Restart both. Workflows that use the connector then fail with an explanation.
