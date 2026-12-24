# Runbooks

What to do when something is wrong. For whoever runs the platform. Commands run in `deploy/`.

**First, always:** note the time, look at `docker compose ps`, and do not restart everything at once. Restarting removes traces.

## How urgent is it?

| Level | Example | Reaction |
|---|---|---|
| 1 | nobody can sign in; wrong payments; stolen credentials | at once |
| 2 | one kind of automation fails; no worker is online | same day |
| 3 | one execution failed; a page is slow | planned |

## The platform does not answer

1. `docker compose ps`: which service is not healthy?
2. `docker compose logs --tail 100 backend` (or `gateway`, `postgres`, `keycloak`).

| You see | Do |
|---|---|
| `backend` restarts, "schema ... that this program needs" | `docker compose run --rm migrate`, then `docker compose up -d` |
| `backend`: "The database is unreachable" | next section |
| `gateway`: certificate errors | is the name right, is port 80 reachable, has your own certificate ended? |
| Sign-in fails, everything else is healthy | `docker compose logs keycloak`; is the time of the host right? |

## The database is away or full

- `docker compose logs postgres`. **Disk full:** make room on the host first (old logs, old images: `docker image prune`), never by deleting files of the database.
- When it is back, the servers go on by themselves. Nothing has to be repeated.
- Many open connections: `docker compose exec postgres psql -U studio -d studio_automation -c "select state, count(*) from pg_stat_activity group by 1"`.

## Credentials do not work: "The secret store is closed or not ready"

Vault is closed after a restart. Three key holders: `./vault-unseal.sh`. Failed executions can then be run again if their work was not done.

## No worker takes tasks

1. **Workers:** online? Right pool? Paused, or in quarantine after failures? The reason is on its page.
2. On the machine: is the program running? `%LOCALAPPDATA%\StudioAutomation\worker\logs\worker.log`, on Linux `~/.studio-worker/logs/worker.log`.
3. Tasks with a connection: does the connection rest? **Connections** says why.

## An execution ended as "unclear"

The platform does not know whether the work was done, so it does not repeat it.

1. Look in the **other system** whether it was done.
2. Done: close the alert and note it. Not done: run it again.

## An automation does damage

1. **Environments > Change > Stop new executions.** Or disable the trigger or queue.
2. Cancel what is running.
3. **Releases > Roll back** to the version before.
4. *More > Keep the details* and *Download everything as evidence* for the affected executions, before the retention deletes them.

## A credential may be stolen

1. **Change it in the other system first.** Then enter the new value under **Credentials**.
2. **Audit history**, search for the name of the credential: which worker used it, when?
3. If a worker machine is affected: **Workers > Revoke**. Install it anew.

## A person leaves or an account is stolen

1. Disable the account in the identity provider, and end its sessions there.
2. **Users & access > Disable.** Works with the next request.
3. Triggers and queues of this person stop, with a reason. Somebody else saves them to take them over.

## The audit history does not match

An alert "Audit history was changed" means that somebody changed the database directly.

1. Change nothing. Take a backup.
2. **Audit history > Verify integrity** names the first wrong entry.
3. Compare with the last export or backup. Inform whoever is responsible for security.

## After every incident

Write down: what happened when, what it affected, what helped, what will prevent it. Without blame.

## Support

A message with a reference: search for it in the logs, `docker compose logs backend | grep <reference>`. For a question to the developers, send: version, time, reference, evidence package. **Never send passwords or `.env`.**
