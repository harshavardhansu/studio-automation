# Backup and recovery

Scope: the platform database (PostgreSQL). It holds every Phase 1 record: organizations, tenants, users, memberships, roles, workspaces, projects, environments, automations, versions, configuration, notifications and the audit log.

Not covered here:

- **Identity provider.** Locally, Keycloak runs in dev mode and re-imports the realm file whenever its container is recreated, so there is nothing to back up. A production deployment needs Keycloak on its own persistent database with its own backups. The platform stores only the link (issuer and subject) to each identity.
- **Production storage.** The deployment target is not decided. Point-in-time recovery (continuous WAL archiving), off-site copies, encryption at rest and retention are decided with it. Until then this procedure is VERIFIED only on the local stack.

## Take a backup

```bash
scripts/db-backup.sh
```

Writes `backups/studio_automation-<UTC timestamp>.dump` (PostgreSQL custom format, compressed) and confirms that `pg_restore` can read it. The file is readable only by your user, and `backups/` is git-ignored. A backup contains tenant data, so treat it like the database itself.

Database roles are not part of the dump. The init script `infra/postgres/init/01-create-app-role.sh` creates them in every new database cluster.

## Prove a backup restores

```bash
scripts/db-restore-check.sh backups/studio_automation-<timestamp>.dump
```

The script restores the dump into a temporary database next to the live one. It then compares the row count of every table and the latest audit hash of every audit chain against the live database, and finally drops the temporary database. The live database is only read. Run it straight after a backup: any write in between, including a sign-in (which is audited), makes the comparison fail, as intended.

It was last run on 2026-12-04 against the local stack and passed: 18 tables, 3 audit chains. It also failed correctly when an audit event was written after the backup was taken.

## Restore (replace the live database)

This discards everything written after the backup was taken.

1. Stop the backend, so nothing writes during the restore.
2. Recreate the database and restore into it (as the schema owner):
   ```bash
   docker-compose exec -T postgres psql -U studio -d postgres -c "drop database studio_automation with (force)"
   docker-compose exec -T postgres psql -U studio -d postgres -c "create database studio_automation"
   docker-compose exec -T postgres pg_restore -U studio -d studio_automation --exit-on-error < backups/<file>.dump
   ```
   (Use `docker compose` instead of `docker-compose` if that is how Compose is installed.)
3. Start the backend. Flyway validates that the restored schema history matches the code. The startup guard checks that the application role still cannot bypass row-level security.
4. Check integrity: sign in as a platform administrator and choose **Verify integrity** under Platform administration → Platform audit. Then do the same as an auditor or administrator of each tenant, under Audit history. Each audit chain must report "Chain intact".

## Recovery objectives

Not yet defined. They depend on the deployment target and on business requirements. With manual backups as above, the recovery point is the time of the last backup.
