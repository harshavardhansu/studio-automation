#!/usr/bin/env bash
# Prepares a new Vault: five keys, of which three open it; the store for credentials; the platform's access; a log of
# every access. Run it once after the first "docker compose up -d".
# After every restart of Vault: ./vault-unseal.sh, with three of the keys.
set -euo pipefail
cd "$(dirname "$0")"
# Secrets go through the environment or a pipe: others on this computer can see what stands on a command line.
vault() { VAULT_TOKEN="${TOKEN:-}" docker compose exec -T -e VAULT_TOKEN vault vault "$@"; }

if vault status -format=json 2>/dev/null | grep -q '"initialized": true'; then
  echo "Vault is prepared already. To open it: ./vault-unseal.sh"; exit 0
fi
made=$(vault operator init -key-shares=5 -key-threshold=3 -format=json)
one_line=$(printf '%s' "$made" | tr -d '\n ')
mapfile -t keys < <(printf '%s' "$one_line" | sed 's/.*"unseal_keys_b64":\[\([^]]*\)\].*/\1/' | tr -d '"' | tr ',' '\n')
TOKEN=$(printf '%s' "$one_line" | sed 's/.*"root_token":"\([^"]*\)".*/\1/')

for n in 0 1 2; do printf '%s' "${keys[$n]}" | vault write sys/unseal key=- >/dev/null; done
for _ in $(seq 1 30); do vault status -format=json 2>/dev/null | grep -q '"is_self": true\|"ha_mode": "active"\|"active_time"' && break; sleep 1; done
until vault secrets list >/dev/null 2>&1; do sleep 1; done
vault audit enable file file_path=stdout >/dev/null
vault secrets enable -path=studio -version=2 kv >/dev/null
vault policy write studio-platform /vault/config/policy-studio-platform.hcl >/dev/null
vault policy write backup /vault/config/policy-backup.hcl >/dev/null
vault auth enable approle >/dev/null
vault write auth/approle/role/studio-platform token_policies=studio-platform token_ttl=1h token_max_ttl=4h \
  secret_id_num_uses=0 >/dev/null
vault write auth/approle/role/studio-platform/role-id role_id=studio-platform >/dev/null
printf '%s' "$(cat secrets/vault_approle)" | vault write auth/approle/role/studio-platform/custom-secret-id secret_id=- >/dev/null
umask 077
vault token create -policy=backup -period=768h -orphan -field=token > secrets/vault_backup
vault token revoke -self >/dev/null

echo "Vault is ready. These five keys are shown only now. Give them to five people; three are needed after a restart:"
printf '  %s\n' "${keys[@]}"
echo "The first token was withdrawn. To change Vault later, three key holders make a new one: vault operator generate-root"
