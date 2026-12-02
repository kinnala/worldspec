#!/usr/bin/env bash
# Waits until the server container reports healthy (all startup commands succeeded).
# Fails if it stops or is still not healthy after 10 minutes.
set -euo pipefail
compose="${COMPOSE:-docker compose -f example/compose.yaml}"
id=$($compose ps -q mc)
for _ in $(seq 120); do
  status=$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id")
  case "$status" in
    "running healthy") echo "server is healthy"; exit 0 ;;
    running*) sleep 5 ;;
    *) echo "server container is $status"; $compose logs --tail 200 mc; exit 1 ;;
  esac
done
echo "server not healthy after 10 minutes"
$compose logs --tail 200 mc
exit 1
