# ADR-0013: SFTP connector

- **Status:** Accepted
- **Date:** 2026-12-23
- **Builds on:** [ADR-0011](0011-connector-framework.md) (connectors), [ADR-0008](0008-credentials-and-api-runtime.md) (credentials)

## Decision

- **Library:** Paramiko (LGPL), used unmodified as a dependency.
- **Sign-in:** user name with a password, or with an SSH key (new credential type `SSH_KEY`). Ed25519, ECDSA and RSA keys in OpenSSH or PEM format. Keys with a passphrase are refused; the secret store protects them instead.
- **The server is checked first.** A connection needs the server's fingerprint (`SHA256:…`). It is compared before the user name, password or any file is sent. A connection without one cannot be used: its test shows the fingerprint the server presents, and a person compares it with what the server's owner says. There is no "trust on first use", because the first use may be the attack.
- **One folder per connection.** Paths outside it are refused, and links on the server are not followed.
- **Whole files only.** `writeFile` writes to a hidden temporary name, checks the size and then renames, so a partner who watches the folder never picks up half a file. If the server cannot replace a file in one step, the old file is removed first.
- **Outcomes:** a transfer that breaks off is `FAILED`, because the target is untouched. A lost answer to the final rename, a move or a delete is `UNKNOWN`.
- **Outdated encryption is not offered:** no SHA-1 or MD5, no CBC or 3DES.

## Consequences

- Files are limited to 1 MB, because their content passes through the workflow.
- Very old servers that only offer outdated encryption cannot be used.
- If the connection breaks during a transfer, a hidden file ending in `.part` can stay on the server.
- When a server's key changes, its connections stop until someone enters the new fingerprint. That is intended.
- FTP and FTPS are not supported.
- If two programs create the same file name at the same moment, servers that let a rename replace files can lose one of them. OpenSSH refuses such a rename.
