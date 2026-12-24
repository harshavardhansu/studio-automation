#!/usr/bin/env bash
# Changes to another version while people go on working: new servers start beside the old ones. Only when they answer
# do the old ones leave. If they do not, everything stays as it was.
#   ./update.sh 0.2.0        also for going back to an earlier version
# Read the release notes and take a backup first. Guide: docs/operations/deployment.md#update
set -euo pipefail
cd "$(dirname "$0")"
version=${1:?"Which version? For example: ./update.sh 0.2.0"}
before=$(sed -n 's/^STUDIO_VERSION=//p' .env)
use() { sed -i "s|^STUDIO_VERSION=.*|STUDIO_VERSION=$1|" .env; }
old=$(docker compose ps -q backend)
[ -n "$old" ] || { echo "No server runs. Start the platform first: docker compose up -d" >&2; exit 1; }
new=""
give_up() {
  # shellcheck disable=SC2086  # several names
  [ -z "$new" ] || docker rm -f $new >/dev/null
  use "$before"
  echo "$1 Version $before goes on." >&2
  exit 1
}

use "$version"
for image in $(docker compose config --images | grep -E '/(backend|gateway):' | sort -u); do
  docker image inspect "$image" >/dev/null 2>&1 || docker pull --quiet "$image" ||
    give_up "There is no image $image. To make it: STUDIO_VERSION=$version docker compose build."
done
docker compose run --rm -T migrate </dev/null || give_up "The database could not be changed."

count=$(echo "$old" | wc -l)
docker compose up -d --no-deps --no-recreate --no-build --scale backend=$((count * 2)) backend
new=$(docker compose ps -q backend | grep -vxF "$old" || true)
[ -n "$new" ] || give_up "No new server was started."
answers() {  # waits for a server, but not when it is ill or starts again and again
  local state restarts
  for _ in $(seq 1 120); do
    read -r state restarts <<< "$(docker inspect --format '{{.State.Health.Status}} {{.RestartCount}}' "$1")"
    if [ "$state" = healthy ]; then return 0; fi
    if [ "$state" = unhealthy ] || [ "$restarts" -ge 3 ]; then return 1; fi
    sleep 1
  done
  return 1
}
for server in $new; do
  answers "$server" || { docker logs --tail 20 "$server" >&2; give_up "A new server does not answer."; }
done
sleep 12  # until the gateway knows the new ones, too
# The old ones finish what they are doing. Whatever waits is taken over by the new ones.
# shellcheck disable=SC2086
docker stop -t 40 $old >/dev/null
# shellcheck disable=SC2086
docker rm $old >/dev/null
docker compose up -d --no-build  # the gateway, which takes a moment
echo "Version $version runs."
