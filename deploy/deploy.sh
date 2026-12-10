#!/usr/bin/env bash
# Pull the latest code and images, migrate, restart. Run from the repo on the server.
#   deploy/deploy.sh            # images from GHCR (built by GitHub Actions)
#   deploy/deploy.sh --build    # build the images on this server instead
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.prod.yml)

[[ -f .env ]] || { echo "No .env: run sudo deploy/setup-server.sh first" >&2; exit 1; }

git pull --ff-only
if [[ "${1:-}" == "--build" ]]; then
  "${COMPOSE[@]}" build
else
  "${COMPOSE[@]}" pull
fi
# `migrate` runs to completion before api/worker start (depends_on in the compose file).
"${COMPOSE[@]}" up -d --remove-orphans
docker image prune -f >/dev/null

echo "Waiting for the API to report healthy…"
for _ in $(seq 1 40); do
  state=$("${COMPOSE[@]}" ps --format '{{.Health}}' api 2>/dev/null || true)
  if [[ "$state" == "healthy" ]]; then
    "${COMPOSE[@]}" ps
    source .env
    echo "Live at https://$DOMAIN"
    exit 0
  fi
  sleep 3
done
echo "API didn't become healthy. Recent logs:" >&2
"${COMPOSE[@]}" logs --tail 50 migrate api >&2
exit 1
