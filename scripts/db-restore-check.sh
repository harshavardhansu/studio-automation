#!/usr/bin/env bash
# Proves a backup can be restored: restores it into a scratch database next to the live one,
# compares row counts of every platform table and the last audit hash of each chain with the
# live database, then drops the scratch database. The live database is only read.
#
#   scripts/db-restore-check.sh backups/studio_automation-<timestamp>.dump
#
# Run it right after scripts/db-backup.sh with no writes in between, otherwise counts differ
# for legitimate reasons. To restore for real, see docs/operations/backup-and-recovery.md.
set -euo pipefail

cd "$(dirname "$0")/.."
# "docker compose" (plugin) or the standalone "docker-compose", whichever is installed.
if docker compose version >/dev/null 2>&1; then compose() { docker compose "$@"; }; else compose() { docker-compose "$@"; }; fi
dump="${1:?Usage: scripts/db-restore-check.sh <backup.dump>}"
[[ -f "$dump" ]] || { echo "No such file: $dump" >&2; exit 1; }
scratch="studio_restore_check_$$"
psql_as_owner() { compose exec -T postgres psql --username=studio --no-password -v ON_ERROR_STOP=1 -qAt "$@"; }

cleanup() { psql_as_owner --dbname=postgres -c "drop database if exists $scratch" >/dev/null; }
trap cleanup EXIT

psql_as_owner --dbname=postgres -c "create database $scratch"
compose exec -T postgres pg_restore --username=studio --no-password --dbname="$scratch" --exit-on-error <"$dump"

# Bypass row-level security for this read-only comparison (the owner role is used, and
# row_security=off makes PostgreSQL fail rather than silently filter if RLS would apply).
summary_sql="
set row_security = off;
select string_agg(t, ' ' order by t) from (
  select format('%s=%s', c.relname,
         (xpath('/table/row/n/text()', query_to_xml(format('select count(*) as n from %I', c.relname), false, false, '')))[1]::text) as t
    from pg_class c join pg_namespace n on n.oid = c.relnamespace
   where n.nspname = 'public' and c.relkind = 'r' and c.relname <> 'flyway_schema_history'
) s;
select coalesce(string_agg(format('%s:%s:%s', chain_key, chain_seq, hash), ' ' order by chain_key), 'none')
  from (select distinct on (chain_key) chain_key, chain_seq, hash from audit_event order by chain_key, chain_seq desc) last;"

live=$(psql_as_owner --dbname=studio_automation -c "$summary_sql")
restored=$(psql_as_owner --dbname="$scratch" -c "$summary_sql")

# Guard against a vacuous pass: every table must have produced a number.
if ! grep -qE '^[a-z_]+=[0-9]+( [a-z_]+=[0-9]+)*$' <<<"$(head -1 <<<"$live")"; then
  echo "Restore check FAILED: could not count rows in the live database: $(head -1 <<<"$live")" >&2
  exit 1
fi

if [[ "$live" == "$restored" ]]; then
  echo "Restore check passed: every table's row count and every audit chain head match the live database."
  echo "$restored" | head -1 | tr ' ' '\n' | sed 's/^/  rows /'
  echo "$restored" | tail -1 | tr ' ' '\n' | cut -d: -f1,2 | sed 's/^/  audit chain head /'
else
  echo "Restore check FAILED: restored database differs from the live database." >&2
  diff <(echo "$live" | tr ' ' '\n') <(echo "$restored" | tr ' ' '\n') >&2 || true
  exit 1
fi
