#!/usr/bin/env bash
# Backs up both databases and Vault into one encrypted file. Meant for a daily timer:
#   0 2 * * *  /opt/studio-automation/deploy/backup/backup.sh /mnt/backups 30
# Arguments: folder (default: ./backups), days to keep (default: 30). The folder should lie on another machine.
set -euo pipefail
cd "$(dirname "$0")/.."
target=${1:-backups}; days=${2:-30}
umask 077
mkdir -p "$target"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
name="studio-$(date -u +%Y%m%dT%H%M%SZ)"

docker compose exec -T postgres pg_dump -U studio -d studio_automation --format=custom --compress=6 > "$work/platform.dump"
docker compose exec -T postgres pg_dump -U studio -d keycloak --format=custom --compress=6 > "$work/keycloak.dump"
for file in platform keycloak; do  # a file that cannot be read shows now, not when it is needed
  docker compose exec -T postgres pg_restore --list < "$work/$file.dump" > /dev/null
done
VAULT_TOKEN="$(cat secrets/vault_backup)" docker compose exec -T -e VAULT_TOKEN vault sh -c \
  'vault token renew >/dev/null; vault operator raft snapshot save /tmp/s >/dev/null && cat /tmp/s && rm /tmp/s' > "$work/vault.snapshot"
[ -s "$work/vault.snapshot" ] || { echo "Vault gave no snapshot" >&2; exit 1; }
cp .env "$work/settings.env"
(cd "$work" && sha256sum platform.dump keycloak.dump vault.snapshot settings.env > SHA256SUMS)

tar -C "$work" -c . | openssl cms -encrypt -binary -aes-256-cbc -outform DER -stream -out "$target/$name.part" backup-recipient.pem
mv "$target/$name.part" "$target/$name.tar.cms"
find "$target" -name 'studio-*.tar.cms' -mtime +"$days" -delete
echo "$target/$name.tar.cms ($(du -h "$target/$name.tar.cms" | cut -f1))"
