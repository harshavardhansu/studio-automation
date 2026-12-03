#!/usr/bin/env bash
# Takes a consistent backup of the local platform database (custom format, compressed).
#
#   scripts/db-backup.sh [output-directory]      default: ./backups
#
# The dump includes the audit log with its hash chain, so a restored database can be checked
# with the audit verification endpoint. Backups contain tenant data: store them encrypted and
# access-controlled. The backups/ directory is git-ignored.
set -euo pipefail

cd "$(dirname "$0")/.."
# "docker compose" (plugin) or the standalone "docker-compose", whichever is installed.
if docker compose version >/dev/null 2>&1; then compose() { docker compose "$@"; }; else compose() { docker-compose "$@"; }; fi
out_dir="${1:-backups}"
mkdir -p "$out_dir"
chmod 700 "$out_dir"
file="$out_dir/studio_automation-$(date -u +%Y%m%dT%H%M%SZ).dump"

# pg_dump runs inside the database container as the schema owner; nothing leaves this machine.
compose exec -T postgres pg_dump --username=studio --dbname=studio_automation \
  --format=custom --compress=9 --no-password >"$file"
chmod 600 "$file"

# A dump that pg_restore cannot list is unusable: fail now rather than at restore time.
compose exec -T postgres pg_restore --list >/dev/null <"$file"
echo "Backup written: $file ($(du -h "$file" | cut -f1))"
