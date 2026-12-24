#!/usr/bin/env bash
# Opens Vault after a restart. Asks for three of the five keys, without showing them.
set -euo pipefail
cd "$(dirname "$0")"
state() { docker compose exec -T vault vault status -format=json 2>/dev/null </dev/null || true; }
until state | grep -q '"sealed": '; do echo "Waiting for Vault ..."; sleep 2; done
until state | grep -q '"sealed": false'; do
  read -r -s -p "Key: " key; echo
  [ -n "$key" ] || exit 1
  # Through a pipe: what stands on a command line can be seen by others on this computer.
  printf '%s' "$key" | docker compose exec -T vault vault write sys/unseal key=- >/dev/null || echo "This key was not accepted."
done
echo "Vault is open."
