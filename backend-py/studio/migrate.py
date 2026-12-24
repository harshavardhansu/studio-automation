"""``python -m studio.migrate``: brings the database to the schema of this version, as the owner of the tables.

In production this is a job of its own before the servers start, so that they never know the owner's password.
"""

import logging
import sys

import psycopg

from studio.shared import telemetry
from studio.shared.db import conninfo
from studio.shared.migrations import MigrationError, migrate
from studio.shared.settings import Settings


def main() -> None:
    telemetry.configure_logs("text")
    s = Settings.from_env()
    if not s.db_migration_password:
        sys.exit("STUDIO_DB_MIGRATION_PASSWORD (or STUDIO_DB_MIGRATION_PASSWORD_FILE) is missing")
    try:
        applied = migrate(conninfo(s.db_url, s.db_migration_username, s.db_migration_password), s.migrations_dir)
    except (MigrationError, psycopg.Error) as e:
        sys.exit(f"The database was not changed completely: {e}")
    logging.getLogger("studio.migrate").info("The schema is current; %d migration(s) applied now", applied)


if __name__ == "__main__":
    main()
