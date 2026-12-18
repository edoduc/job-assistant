"""Commandes locales de maintenance, sans collecte ni classement."""

import argparse
import os

from job_assistant import __version__
from job_assistant.persistence.health import check_database
from job_assistant.persistence.migrations import upgrade_database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Job Assistant — maintenance")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("health", help="Vérifier la connexion PostgreSQL")
    db = commands.add_parser("db", help="Maintenance de la base")
    db.add_subparsers(dest="db_command", required=True).add_parser("upgrade")
    args = parser.parse_args(argv)
    url = os.getenv("DATABASE_URL")
    if not url:
        parser.error("DATABASE_URL manquant")
    if args.command == "health":
        check_database(url)
        print("PostgreSQL accessible")
    else:
        upgrade_database(url)
        print("Schéma PostgreSQL à jour")
    return 0
