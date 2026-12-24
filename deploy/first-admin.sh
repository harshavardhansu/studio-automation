#!/usr/bin/env bash
# Creates the first person who may sign in, with a password that has to be changed. Everybody else is added in the
# administration of the identity provider, or comes from your own directory (docs/operations/deployment.md).
set -euo pipefail
cd "$(dirname "$0")"
email=$(sed -n 's/^FIRST_ADMIN_EMAIL=//p' .env)
password=$(openssl rand -base64 18)
kcadm() { docker compose exec -T keycloak /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/kcadm.config; }
kcadm config credentials --server http://localhost:8080 --realm master --user admin --password "$(cat secrets/keycloak_admin)" >/dev/null
kcadm create users -r studio-automation -s username="$email" -s email="$email" -s emailVerified=true -s enabled=true \
  -s 'requiredActions=["UPDATE_PASSWORD","CONFIGURE_TOTP"]' >/dev/null
kcadm set-password -r studio-automation --username "$email" --new-password "$password" --temporary
docker compose exec -T keycloak rm -f /tmp/kcadm.config
echo "User:     $email"
echo "Password: $password   (only for the first sign-in; it also asks for a second factor)"
