"""Migrations Alembic utilisables depuis le projet et dans Docker."""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config


def upgrade_database(database_url: str) -> None:
    scripts = Path(os.getenv("JOB_ASSISTANT_MIGRATIONS_DIR", "migrations")).resolve()
    if not scripts.is_dir():
        raise FileNotFoundError(f"Répertoire de migrations absent : {scripts}")
    config = Config()
    config.set_main_option("script_location", str(scripts))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "head")
