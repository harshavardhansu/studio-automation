# Backup and recovery

For whoever runs the platform. How it was tested: [performance and recovery report](../reports/performance-report.md#recovery).

## What has to be saved

| What | Why | Saved by |
|---|---|---|
| Database of the platform | everything except credentials | `backup.sh` |
| Database of the identity provider | people, passwords, second factors | `backup.sh` |
| Vault | values of credentials | `backup.sh` |
| `.env` | settings | `backup.sh` |
| `secrets/vault_approle` | the platform's access to Vault | **by hand, once** |
| Private key for backups | without it, no backup can be read | **by hand, once** |
| Three of the five Vault keys | without them, Vault stays closed | their holders |

**Keep the last three apart from the backups.** Whoever has the backup and all of them has everything.

## Production

### Every day

```bash
0 2 * * *  /opt/studio-automation/deploy/backup/backup.sh /mnt/backups 30
```

The script writes one encrypted file, checks that both databases can be read again, and deletes files older than 30 days. The folder should lie on another machine. Let your monitoring raise an alarm when no new file has arrived for 26 hours.

Its access to Vault ends after 32 days without a backup. Then make a new one: `vault token create -policy=backup -period=768h -orphan` as an administrator of Vault, into `secrets/vault_backup`.

### Every quarter: try it

Restore the newest file on another machine, as below, sign in, and look at yesterday's executions. Then remove that installation.

### The host is lost

On a new host with the same names:

```bash
./setup.sh                                                  # creates new secrets
docker compose up -d --wait postgres && docker compose up -d vault
./backup/restore.sh /mnt/backups/studio-<time>.tar.cms /media/key/backup-private-key.pem
install -m 444 /media/key/vault_approle secrets/            # the old access to Vault
./vault-unseal.sh                                           # three of the OLD five keys
docker compose up -d
```

Then:

1. Sign in, and check **Audit history > Verify integrity** in each tenant.
2. Look at executions that ran after the backup: they are missing here, but the work in the other systems was done. **Compare with those systems before anything is started again.** To be safe, stop new executions first: **Environments > Change**.
3. Workers go on by themselves when the name leads to the new host. With certificates of your own authority nothing changes for them.

`restore.sh` refuses a database that is not empty. It never overwrites anything.

### One tenant or one automation by mistake

Not possible from a backup without restoring everything beside it. An older version of a workflow is in **Studio > More**; archived things can be made active again.

## How much can be lost, and how long does it take?

| | With daily backups | To make it better |
|---|---|---|
| Lost data | up to 24 hours | more frequent backups; continuous archiving of PostgreSQL (WAL), which is not set up here |
| Time | minutes for the restore itself, plus the time for a new host and for finding three key holders | a second host that is ready; a standby database |

The client has to decide what is acceptable: [non-functional requirements](../product/non-functional-requirements.md).

## Local development

```bash
scripts/db-backup.sh                                        # writes backups/studio_automation-<time>.dump
scripts/db-restore-check.sh backups/studio_automation-<time>.dump
```

The second script restores the file into a temporary database, compares every table and every audit chain with the running one, and removes it again. Run it straight after a backup: any write in between makes the comparison fail.

To replace the local database:

1. Stop the backend.
2. ```bash
   docker compose exec -T postgres psql -U studio -d postgres -c "drop database studio_automation with (force)"
   docker compose exec -T postgres psql -U studio -d postgres -c "create database studio_automation"
   docker compose exec -T postgres pg_restore -U studio -d studio_automation --exit-on-error < backups/<file>.dump
   ```
3. Start the backend. It checks the schema and that its login cannot go around the separation of tenants.
