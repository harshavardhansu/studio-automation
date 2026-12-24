# Writing a connector

The design is in [ADR-0011](../adr/0011-connector-framework.md). A connector is a manifest and a class.

## 1. The manifest: `backend-py/studio/connectors/<key>.json`

It holds the name, the version (`major.minor`), the accepted `credentialTypes`, the `config` settings, the `operations` with inputs and outputs, and the error codes. Look at `sql.json` for a complete example.

- Settings of type `HOST` are checked against the credential's allowed hosts. Never add a setting for a secret.
- `localOnly` lists values, such as `"tls": ["off"]`, that are accepted only for the worker's own machine.
- Set `changes` on every operation: whether it may change something in the other system. AI agents need a person's approval for those.
- Mark an input `literal` if data must never change its meaning, such as an SQL statement.
- Set `repeatable` only if running the operation twice has the same effect as once.
- **Error codes with a meaning for the platform:** `ConnectionFailed`, `SignInFailed`, `ModelUnavailable` and `RateLimited` say that the other system is not there. After five of them in a row the connection rests, and waiting tasks wait instead of failing ([ADR-0020](../adr/0020-resilience.md)). Do not use them for wrong inputs.
- A list of rows does not keep the order of its columns: the database stores them without one. If the order matters, give the names in an output of its own, as `query` of `sql.json` does with `columns`.
- Raise the **major** version when an existing workflow could behave differently. Workflows, connections and workers are matched by it.

## 2. The class: `worker-py/studio_worker/connectors/<key>.py`

Subclass `Connector` from `sdk.py`, write one method per operation and a `test` method, and add it to `connectors/__init__.py`. Parameters have the names of the manifest's inputs; optional inputs have defaults.

| Situation | What to do |
|---|---|
| The operation failed and nothing changed | `raise ConnectorError(code, message)` |
| A change may have happened, but no confirmation arrived | `raise ConnectorError(code, message, unknown=True)` |
| Signing in | `session.secret("username")`; never log or return it |
| OAuth2 | `TokenSource().token(session.credential)`; see `microsoft365.py` |
| TLS | `session.tls(setting, host_setting)` |
| Evidence | `session.note(text)`: what was done, not the data |
| Long work | stop when `session.cancelled()` is true; respect `session.timeout` |

An unexpected exception counts as unknown for operations that are not repeatable.

## 3. Tests

`test_connector_contract.py` compares every class with its manifest; it needs no change. Add `test_connector_<key>.py` that runs against the real system or an identified test server (`tests/containers.py` helps). Cover the refused sign-in, an untrusted certificate, a failed change that leaves nothing behind, and a lost confirmation. A connector is not complete before these pass, and its documentation says what it was tested against.
