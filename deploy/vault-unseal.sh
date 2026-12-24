#!/usr/bin/env bash
# Opens Vault after a restart. Asks for three of the five keys, without showing them.
set -euo pipefail
cd "$(dirname "$0")"
until docker compose exec -T vault vault status -format=json 2>/dev/null | grep -q '"sealed": false'; do
  read -r -s -p "Key: " key; echo
  [ -n "$key" ] || exit 1
  docker compose exec -T vault vault operator unseal "$key" >/dev/null || echo "This key was not accepted."
done
echo "Vault is open."
