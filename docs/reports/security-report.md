# Security report

- **Version:** 0.1.0, checked from 2026-12-24 to 2026-12-25
- **Checked by:** the developers. **No independent person has looked at it, and nobody has tried to break in.**
- **Belongs to it:** [security architecture](../security/architecture.md), [threat model](../security/threat-model.md)

Evidence classes are as in the [build report](build-report.md).

## 1. In short

| Question | Answer |
|---|---|
| Are known weaknesses in our libraries and images? | None of the levels high or critical, with one exception that does not concern us (section 2) |
| Are passwords or keys in the repository? | No, in none of its commits |
| Does every endpoint check who asks? | Yes, all of them were called without the right to |
| Can one tenant see another? | No way was found |
| **Is that enough for production?** | **No.** A penetration test by a specialist is missing |

## 2. Scans on every push

They run on GitHub. If one of them finds something, the build is red.

| What | Tool | Result |
|---|---|---|
| Libraries of the platform, exact versions of the image | pip-audit | nothing known. VERIFIED |
| Libraries of the worker | pip-audit | nothing known, with one exception, see below. VERIFIED |
| Libraries of the web pages | npm audit | 0. VERIFIED |
| Passwords and keys in the whole history | gitleaks 8.30 | nothing found. Values that exist only in tests are allowed by name (`.gitleaks.toml`). VERIFIED |
| Images of the platform and the gateway | Trivy 0.77 | 0 of the levels high and critical that can be corrected. VERIFIED |
| Program code of platform, worker, pages and builds; not the tests | CodeQL, extended rules for security | nothing open. The first run had 8 findings: 4 in tests, one false alarm, and 3 with two causes that were worth a correction (section 5). VERIFIED |

**The exception:** CVE-2026-137940 is in a part of the picture library Pillow (`ImageMath`) that the worker does not use. There was no corrected version on 2026-12-25. The exception stands in `ci.yml` with its reason and has to be removed when there is one.

**Images of others.** The installation also uses PostgreSQL, Keycloak and Vault as their makers publish them. We cannot correct those, only take newer ones:

| Image | Known weaknesses of the levels high and critical that can be corrected, on 2026-12-25 |
|---|---|
| Vault 2.2.3 | none |
| Keycloak 26.8.4 | none |
| PostgreSQL 18.7 | none in PostgreSQL itself. 30 in `gosu`, a small helper in the image that changes the user at the start. The installation starts the database directly with the right user, so this helper never runs |

The scan lists them on every push. That is how you see when a newer version is worth taking.

## 3. Rights

`backend-py/tests/test_every_endpoint.py` takes the list of endpoints from the program itself, so none can be forgotten. A new endpoint fails until its permission is written down.

| Who asks | Result for the 219 endpoints of a tenant |
|---|---|
| Nobody (no sign-in) | 401 everywhere |
| Somebody from outside the tenant | "not found" everywhere |
| Platform administrator without membership | "not found" everywhere |
| Member without a role | refused, or shown nothing |
| Member of another tenant, with ids of this one | nothing found, nothing changed |
| A worker at endpoints for people, and the other way round | refused |

All VERIFIED. 27 endpoints answer every member, for example the list of executions. They show only what this member may see; the test checks that no foreign object appears in their answers. One thing is visible to every member on purpose: the kinds of documents, which describe forms and not contents.

**Separation of tenants** also holds when the program makes a mistake: tests ask the database directly, without naming the tenant, and get nothing (`test_tenant_isolation.py`). VERIFIED.

## 4. The installed product

Checked on the production installation, which the acceptance test sets up from nothing (`e2e/test_acceptance.py`). All VERIFIED:

- Signing in needs a **second factor**. The first password has to be changed.
- The values of credentials and all secrets of the installation are **nowhere** in the database, in the logs, or in the settings of the containers.
- **No container runs as administrator**, none has special rights, and none can get them. The servers cannot write to their disk and do not know the password of the database's owner.
- Only the gateway can be reached from outside. The network of the other containers has no way out.
- The pages allow scripts only from the platform itself, and no other page can show them in a frame. The browser reported no violation during the whole test.
- The worker checks the certificate of the platform.
- The backup is encrypted, and it can be restored.

## 5. Found and corrected in this phase

| Found | By | Correction |
|---|---|---|
| The ready-made gateway image had 21 weaknesses of the level high | Trivy | The gateway is built from corrected parts |
| Installation scripts passed keys on command lines, where other users of the host can see them for a moment | review | They go through a pipe or the environment |
| Gateway and database started as administrator inside their containers | review | They have users of their own |
| Vault 2.2.2 and Keycloak 26.8.2 had 15 known weaknesses of the level high | Trivy | Versions 2.2.3 and 26.8.4, which have none |
| After a restore, Vault closed itself some seconds later, although the script had said "open" | acceptance test | The restore ends with a closed Vault, and it says so |
| A damaged package led to an internal error instead of a refusal | test with changed bytes at every place | It is refused with a reason, on the platform and on the worker |
| Asking for the tasks of a worker that does not exist gave an empty list instead of "not found" | endpoint test | "not found" |
| On Linux the worker could not protect its secret | first run on Linux | It lies in a file that only its user can read. The worker refuses to start if others can |
| An SQL statement with specially made comments could keep a worker busy for ever. Only people who build workflows can write one | CodeQL | The search no longer tries the same text in many ways, and a statement has at most 50,000 characters |
| The part that checks certificates had a way around the check that every connector could have used, not only databases | CodeQL | Only databases have it, and there it must be chosen |

## 6. Review of the threat model

Done on 2026-12-24 for all borders that data crosses: [threat model](../security/threat-model.md). These risks **cannot be removed by the program**. The client has to accept them or lower them:

| Risk | What lowers it |
|---|---|
| Whoever controls a worker's machine controls its results | access to these machines; checks in the target system |
| Whoever owns the database can change everything, the audit history included | few owners; regular exports to a place they cannot reach |
| Extensions of a connector run with all rights of the worker's user | trust only keys of people you know |
| A stolen token works for up to 5 minutes | short enough for most; shorter in the identity provider |
| Everything runs on one host | updates, few people with access, monitoring |

## 7. Not checked

- **Penetration test:** needs a specialist who did not build the platform.
- Attacks that overload the platform from outside. Limits per caller exist; protection against many machines belongs in front of the gateway.
- Signing in through the client's directory, such as Entra ID.
- The client's servers and network. Encryption of their disks is the operator's task.
- Traffic between the containers of the host is not encrypted.

## 8. What the operator has to do

1. **Weekly:** look at the scans on GitHub. New weaknesses appear in old versions, too.
2. When a scan is red: take a corrected version, run the tests, [update](../operations/deployment.md#update). *Proposal, not agreed yet:* critical within 2 working days, high within 10.
3. Report weaknesses in confidence to the responsible person, not in public. **The client has to name that person.**
4. Repeat the review of the threat model once a year, and with every new kind of connector.
