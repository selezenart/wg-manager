#!/bin/sh
# Update the running app to the latest main. Run on the server, in the repo folder:
#   ./deploy/deploy.sh
set -eu

cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"

git pull --ff-only
$COMPOSE build
$COMPOSE up -d --remove-orphans
# Migrations run when the web container starts (RUN_MIGRATIONS=1).

echo "Waiting for the app to report healthy..."
for _ in $(seq 1 30); do
    status=$($COMPOSE ps --format '{{.Service}} {{.Health}}' | awk '$1 == "web" {print $2}')
    if [ "$status" = "healthy" ]; then
        $COMPOSE exec -T web python manage.py check --deploy --fail-level WARNING
        docker image prune -f >/dev/null
        echo "Deployed $(git rev-parse --short HEAD)."
        exit 0
    fi
    sleep 5
done

echo "web did not become healthy; last logs:" >&2
$COMPOSE logs --tail=50 web >&2
exit 1
