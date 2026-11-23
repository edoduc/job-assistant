"""Migrations Alembic intégrées aux commandes CLI."""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config


def upgrade_database(database_url: str) -> None:
    """Appliquer les migrations sur la base configurée."""
    migrations_dir = Path(os.getenv("JOB_ASSISTANT_MIGRATIONS_DIR", "migrations")).resolve()

    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"Répertoire de migrations absent : {migrations_dir}")

    config = Config()
    config.set_main_option("script_location", str(migrations_dir))
    config.set_main_option(
        "sqlalchemy.url",
        database_url.replace("%", "%%"),
    )

    command.upgrade(config, "head")
