#!/usr/bin/env bash
# Restores a backup into a NEW installation: the containers postgres and vault run, the databases are empty.
#   ./restore.sh <file.tar.cms> <backup-private-key.pem>
# Vault is opened afterwards with the keys of the OLD installation. Guide: docs/operations/backup-and-recovery.md
set -euo pipefail
file=$(realpath "$1"); key=$(realpath "$2")
cd "$(dirname "$0")/.."
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
umask 077
openssl cms -decrypt -binary -inform DER -in "$file" -inkey "$key" | tar -C "$work" -x
(cd "$work" && sha256sum --check --quiet SHA256SUMS)

tables=$(docker compose exec -T postgres psql -U studio -d studio_automation -Atc \
  "select count(*) from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r'")
[ "$tables" = 0 ] || { echo "The database is not empty. This script never overwrites one." >&2; exit 1; }
docker compose stop backend keycloak >/dev/null 2>&1 || true
docker compose exec -T postgres pg_restore -U studio -d studio_automation --exit-on-error < "$work/platform.dump"
docker compose exec -T postgres pg_restore -U studio -d keycloak --exit-on-error < "$work/keycloak.dump"

# A new Vault needs to be opened once before it takes a snapshot; its keys are thrown away with its content.
# Secrets go through the environment or a pipe: others on this computer can see what stands on a command line.
vault() { VAULT_TOKEN="${TOKEN:-}" docker compose exec -T -e VAULT_TOKEN vault vault "$@"; }
made=$(vault operator init -key-shares=1 -key-threshold=1 -format=json | tr -d '\n ')
printf '%s' "$made" | sed 's/.*"unseal_keys_b64":\["\([^"]*\)".*/\1/' | vault write sys/unseal key=- >/dev/null
TOKEN=$(printf '%s' "$made" | sed 's/.*"root_token":"\([^"]*\)".*/\1/')
until vault secrets list >/dev/null 2>&1; do sleep 1; done
docker compose exec -T vault sh -c 'cat > /tmp/s' < "$work/vault.snapshot"
vault operator raft snapshot restore -force /tmp/s >/dev/null
docker compose exec -T vault rm -f /tmp/s
# From now on only the old keys open it. Vault notices that a moment later; a restart makes sure that it is closed.
docker compose restart vault >/dev/null 2>&1
for _ in $(seq 1 60); do  # "vault status" ends with an error as long as Vault is closed, so only its words count
  state=$(vault status -format=json 2>/dev/null || true)
  case "$state" in *'"sealed": true'*) closed=yes; break ;; esac
  sleep 1
done
[ "${closed:-}" ] || { echo "Vault does not answer after the restart. Look at: docker compose logs vault" >&2; exit 1; }
echo "Both databases and Vault are restored. Now: ./vault-unseal.sh with three of the OLD keys, then docker compose up -d"
