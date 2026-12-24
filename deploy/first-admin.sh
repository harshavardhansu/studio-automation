#!/usr/bin/env bash
# Creates the first person who may sign in, with a password that has to be changed. Everybody else is added in the
# administration of the identity provider, or comes from your own directory (docs/operations/deployment.md).
set -euo pipefail
cd "$(dirname "$0")"
email=$(sed -n 's/^FIRST_ADMIN_EMAIL=//p' .env)
password=$(openssl rand -base64 18)
# Passwords go through the environment or a pipe: others on this computer can see what stands on a command line.
kcadm() { docker compose exec -T -e KC_CLI_PASSWORD keycloak /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/kcadm.config; }
KC_CLI_PASSWORD="$(cat secrets/keycloak_admin)" kcadm config credentials --server http://localhost:8080 --realm master \
  --user admin >/dev/null
id=$(kcadm create users -r studio-automation -i -s username="$email" -s email="$email" -s emailVerified=true \
  -s enabled=true -s 'requiredActions=["UPDATE_PASSWORD","CONFIGURE_TOTP"]' | tr -d '\r\n')
printf '{"type": "password", "value": "%s", "temporary": true}' "$password" |
  kcadm update "users/$id/reset-password" -r studio-automation -f - >/dev/null
docker compose exec -T keycloak rm -f /tmp/kcadm.config
echo "User:     $email"
echo "Password: $password   (only for the first sign-in; it also asks for a second factor)"
