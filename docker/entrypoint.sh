#!/bin/sh
set -e

# Only the web container migrates and collects static files, so the worker
# and beat containers don't race it on startup.
if [ "$RUN_MIGRATIONS" = "1" ]; then
    python manage.py migrate --noinput
    python manage.py collectstatic --noinput >/dev/null
fi

exec "$@"
