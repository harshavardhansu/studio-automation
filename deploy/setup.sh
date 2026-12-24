#!/usr/bin/env bash
# Prepares an installation: settings, secrets, and a key pair for backups. Run it once, in this folder.
# Running it again changes nothing that exists.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
command -v openssl >/dev/null || { echo "openssl is needed" >&2; exit 1; }

[ -f .env ] || cp .env.example .env
ask() {  # name, question
  if ! grep -q "^$1=." .env; then
    read -r -p "$2: " value
    [ -n "$value" ] || { echo "A value is needed." >&2; exit 1; }
    sed -i "s|^$1=.*|$1=$value|" .env
  fi
}
ask STUDIO_HOST "Name of the platform, for example studio.example.com"
ask AUTH_HOST "Name of the sign-in, for example auth.example.com"
ask STUDIO_TLS "E-mail address for Let's Encrypt, or: /certs/tls.crt /certs/tls.key"
ask FIRST_ADMIN_EMAIL "E-mail address of the first platform administrator"

mkdir -p secrets certs extensions backups
# The containers run as different users, so they have to be allowed to read these. The folder around them is closed to
# everybody else on this host (below). Files that you put into certs and extensions need: chmod 644
chmod 711 secrets
chmod 755 certs extensions
for name in db_owner db_app db_keycloak keycloak_admin vault_approle; do
  if [ ! -s "secrets/$name" ]; then
    printf '%s' "$(openssl rand -hex 32)" > "secrets/$name"
    echo "Created secrets/$name"
  fi
  chmod 444 "secrets/$name"
done
chmod 700 .

if [ ! -f backup-recipient.pem ]; then
  openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -subj "/CN=Backups of STUDIO AUTOMATION" \
    -keyout backup-private-key.pem -out backup-recipient.pem 2>/dev/null
  echo
  echo "Move backup-private-key.pem to a safe place away from this host NOW, and delete it here."
  echo "Without it nobody can read the backups. With it, everybody can."
fi
echo
echo "Next: docker compose up -d, then ./vault-setup.sh, then ./first-admin.sh. Guide: docs/operations/deployment.md"
