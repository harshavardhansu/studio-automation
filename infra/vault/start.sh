#!/bin/sh
# Starts Vault for LOCAL DEVELOPMENT and prepares it for the platform (ADR-0008):
#   - initializes it once, with a single unseal key, and unseals it on every start;
#   - enables the KV v2 engine "studio", the "studio-platform" policy and the AppRole login.
#
# NOT FOR PRODUCTION: the unseal key and root token are kept in this container's own data volume
# (/vault/file/.local-init.json). Production uses auto-unseal (KMS/HSM), TLS and audit devices.
set -eu

: "${STUDIO_VAULT_SECRET_ID:?Set STUDIO_VAULT_SECRET_ID in .env}"
INIT=/vault/file/.local-init.json
export VAULT_ADDR=http://127.0.0.1:8200

vault server -config=/vault/config/vault.hcl &
SERVER=$!
trap 'kill -TERM $SERVER 2>/dev/null' TERM INT

until vault status -format=json >/dev/null 2>&1 || [ $? -eq 2 ]; do sleep 1; done

if ! vault status -format=json | grep -q '"initialized": true'; then
  echo "Initializing Vault (local development: 1 unseal key, kept in the data volume)"
  vault operator init -key-shares=1 -key-threshold=1 -format=json > "$INIT"
  chmod 600 "$INIT"
fi

KEY=$(sed -n 's/.*"unseal_keys_b64": *\[ *"\([^"]*\)".*/\1/p' "$INIT" | head -n 1)
[ -n "$KEY" ] || KEY=$(tr -d '\n ' < "$INIT" | sed -n 's/.*"unseal_keys_b64":\["\([^"]*\)".*/\1/p')
vault operator unseal "$KEY" >/dev/null
VAULT_TOKEN=$(tr -d '\n ' < "$INIT" | sed -n 's/.*"root_token":"\([^"]*\)".*/\1/p')
export VAULT_TOKEN

vault secrets list -format=json | grep -q '"studio/"' || vault secrets enable -path=studio -version=2 kv
vault policy write studio-platform /vault/config/policy-studio-platform.hcl >/dev/null
vault auth list -format=json | grep -q '"approle/"' || vault auth enable approle
vault write auth/approle/role/studio-platform token_policies=studio-platform token_ttl=1h token_max_ttl=4h \
  secret_id_num_uses=0 >/dev/null
vault write auth/approle/role/studio-platform/role-id role_id=studio-platform >/dev/null
# The platform's AppRole secret comes from .env. Replace any earlier one so a changed .env takes effect.
for accessor in $(vault list -format=json auth/approle/role/studio-platform/secret-id 2>/dev/null     | grep -o '[0-9a-f]\{8\}-[0-9a-f-]\{27\}' || true); do
  vault write auth/approle/role/studio-platform/secret-id-accessor/destroy secret_id_accessor="$accessor" >/dev/null
done
vault write auth/approle/role/studio-platform/custom-secret-id secret_id="$STUDIO_VAULT_SECRET_ID" >/dev/null
unset VAULT_TOKEN
echo "Vault is ready: KV engine 'studio', AppRole 'studio-platform'"

wait $SERVER
