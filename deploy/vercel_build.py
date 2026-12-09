"""Vercel build step (pyproject.toml: [tool.vercel.scripts] build).

Runs database migrations for production builds. Preview builds skip them by
default so a preview branch can never change the production schema; set
MIGRATE_ON_PREVIEW=1 for Preview when previews have their own database
(e.g. a Neon branch per preview). collectstatic is run by Vercel itself.
"""

import os
import subprocess
import sys
from urllib.parse import urlsplit


def endpoint(url):
    """First label of the database host (a Neon endpoint id such as ep-cool-123),
    so the build log shows which database was migrated. Never the password."""
    host = urlsplit(url).hostname or ""
    return host.split(".")[0] or "unknown"


def main():
    env = os.environ.get("VERCEL_ENV", "")
    if not os.environ.get("DATABASE_URL"):
        print("vercel_build: no DATABASE_URL, skipping migrations")
        return
    # The app talks to Neon through its connection pooler (PgBouncer, transaction
    # mode); schema changes need a direct connection, so use the unpooled URL.
    run_env = dict(os.environ)
    if os.environ.get("DATABASE_URL_UNPOOLED"):
        run_env["DATABASE_URL"] = os.environ["DATABASE_URL_UNPOOLED"]
    target = endpoint(run_env["DATABASE_URL"])
    if env != "production" and os.environ.get("MIGRATE_ON_PREVIEW") != "1":
        print(
            f"vercel_build: VERCEL_ENV={env or 'unset'}, database endpoint: {target}, "
            "skipping migrations"
        )
        return
    print(f"vercel_build: running migrations, database endpoint: {target}")
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"], check=True, env=run_env
    )

if __name__ == "__main__":
    main()
