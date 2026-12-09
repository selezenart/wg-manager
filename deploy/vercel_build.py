"""Vercel build step (pyproject.toml: [tool.vercel.scripts] build).

Runs database migrations for production builds. Preview builds migrate only
when all of these hold, so a preview can never change the production schema:

- MIGRATE_ON_PREVIEW=1 (previews get their own Neon branch per git branch),
- the deploy comes from a git branch other than the production branch
  (Neon makes no database branch for previews of main),
- PRODUCTION_DB_ENDPOINT names the production endpoint and the preview's
  database is a different one.

collectstatic is run by Vercel itself.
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


PRODUCTION_BRANCH = "main"


def preview_block_reason(target):
    """Why a preview build must not migrate, or None when it is safe."""
    if os.environ.get("MIGRATE_ON_PREVIEW") != "1":
        return "MIGRATE_ON_PREVIEW is not 1"
    ref = os.environ.get("VERCEL_GIT_COMMIT_REF", "")
    if not ref:
        return "no git branch"
    if ref == PRODUCTION_BRANCH:
        return "preview of the production branch shares the production database"
    production = os.environ.get("PRODUCTION_DB_ENDPOINT", "").removesuffix("-pooler")
    if not production:
        return "PRODUCTION_DB_ENDPOINT is not set"
    if target.removesuffix("-pooler") == production:
        return "database is the production database"
    return None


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
    if env != "production":
        reason = preview_block_reason(target)
        if reason:
            print(
                f"vercel_build: VERCEL_ENV={env or 'unset'}, database endpoint: {target}, "
                f"skipping migrations ({reason})"
            )
            return
    print(f"vercel_build: running migrations, database endpoint: {target}")
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"], check=True, env=run_env
    )

if __name__ == "__main__":
    main()
