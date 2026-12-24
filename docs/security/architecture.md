# Security architecture

How STUDIO AUTOMATION protects tenants, credentials and the systems it works in. What could go wrong, and what stops it, is in the [threat model](threat-model.md).

## Who is who

| Caller | Proves itself with | Can reach |
|---|---|---|
| Person | Token of the identity provider (OpenID Connect, authorization code with PKCE). Valid for 5 minutes, renewed while the session lasts | the tenants it is a member of |
| Worker | Own secret, made at registration. The platform keeps only its hash; the machine keeps it encrypted for its Windows user. On Linux it lies in a file that only its user can read | tasks assigned to it, nothing else |
| Platform administrator | As a person, with a flag in the platform | organizations, tenants, state of the servers. **No tenant's content** |

- There is no self-registration. A person needs an account with the identity provider **and** has to be added by an administrator.
- Second factors, password rules and lockout are the identity provider's work. The production settings demand a second factor.

## What somebody may do

- Permissions belong to roles. Roles are given for the whole tenant or for one workspace, to people or groups.
- **The server decides every time.** The web pages only hide what is not allowed.
- Every endpoint is listed with the permission it needs in `backend-py/tests/data/permissions.json`. A test calls all of them without a sign-in, as a stranger, as a member without a role, and with ids of another tenant.

## Separation of tenants

Four layers, each of which holds alone:

1. The address contains the tenant. Whoever is no member gets "not found".
2. Every query names the tenant.
3. **PostgreSQL's row-level security** shows a transaction only the rows of its tenant. The platform refuses to start with a database login that could go around it.
4. Foreign keys contain the tenant, so a row cannot point to another tenant's row.

## Separation of duties

- Whoever asks for a release or published the version cannot approve it.
- Nobody decides about their own access in a review.
- Whoever converts a bot does not accept it.
- An AI model can propose an action. Only a person or a fixed rule allows it.

## Credentials

- Values are only in HashiCorp Vault. The database holds name, type and allowed servers.
- **Nobody can read a value back**, administrators included.
- A worker gets a value only while it runs a task that refers to it, and only for the allowed servers. Every use is in the audit history.
- Values are removed from logs and evidence. Screenshots cannot be cleaned; workflows should not show secrets on the screen.

## Traces and evidence

- The audit history is one chain of checksums per tenant. The platform checks it in the background, and the database refuses changes and deletions.
- Whoever owns the database could still rewrite a whole chain. Copies outside the platform protect against that; the export with checksums is meant for them.

## On the way and at rest

| Way | Protection |
|---|---|
| Browser and worker to the platform | TLS at the gateway (deploy/Caddyfile) |
| Worker to other systems | TLS with a check of the certificate; without only on the worker's own machine. **Databases** can also be set to encrypt without this check, because many have a certificate that they made themselves. Then nobody knows for certain which server answers; better give the connection the company's own authority |
| Between the containers on one host | not encrypted; the network has no way in or out except through the gateway |
| Database and Vault on the disk | Vault encrypts its data. **The database's disk has to be encrypted by whoever runs the host** |
| Backups | encrypted for one key, which does not lie on the host |

## The web pages

A strict content security policy (scripts only from the platform itself, no frames), no cookies for the API and therefore no cross-site requests in somebody's name, and no HTML from users, documents or mails anywhere.
