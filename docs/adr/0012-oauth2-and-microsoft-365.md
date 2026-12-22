# ADR-0012: OAuth2 credentials and the Microsoft 365 connector

- **Status:** Accepted
- **Date:** 2026-12-22
- **Builds on:** [ADR-0008](0008-credentials-and-api-runtime.md) (credentials), [ADR-0011](0011-connector-framework.md) (connectors)

## Decision

### 1. OAuth2 client credentials

- Two new credential types: `OAUTH2_SECRET` (client id and secret) and `OAUTH2_CERTIFICATE` (client id, certificate and private key). The **token address** and **scope** are settings, not secrets.
- The **worker** exchanges the credential for an access token. The platform never sees tokens. The token address must be `https` and among the credential's allowed hosts.
- Tokens are kept in the worker's memory until 5 minutes before they expire. Replacing the credential's value also stops the use of its old tokens.
- Certificates sign a short-lived statement (PS256, `x5t#S256`) as Microsoft documents it.
- These credentials work for every connector that accepts them and for API requests.
- **Not chosen:** signing in as a person. It needs a browser, breaks with MFA, and gives the robot that person's rights.

### 2. Microsoft 365 through Microsoft Graph

- **One connection, one mailbox, one site.** Both are fixed on the connection. Workflows cannot choose others, even if the app could reach them.
- **Operations:** `sendMail`, `searchMail`, `markRead`, `moveMail`, `listFiles`, `readFile`, `writeFile`.
- **Busy service:** 429 and 503 answers are repeated after the time Microsoft names, at most three times and 60 seconds each.
- **Unknown outcomes:** any other server error, or a missing answer, after a change was sent ends as `UNKNOWN`. Graph is known to report errors for mail it has sent.
- **Searching:** Graph refuses combined filters on text as too complex. It filters by date and read state; the worker compares sender and subject, for at most 1,000 messages.
- **Downloads** come from a second address that Graph names. It gets no token.

## Consequences

- **SIMULATED until tested with Microsoft.** The connector was built from Microsoft's documentation and tested against a stand-in in this repository (`worker-py/tests/graph_stand_in.py`). The product says so in the connector's description. It becomes complete only after the checklist in the [setup guide](../operations/microsoft-365.md) has passed with a real tenant.
- Files are limited to 1 MB and attachments to 2 MB. Larger ones need upload sessions, which are not built.
- Calendars, Teams, Excel cells and personal OneDrive are not covered.
