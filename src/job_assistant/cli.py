"""Interface en ligne de commande du socle LOT 0."""

import argparse
import os
import sys
from pathlib import Path

from job_assistant import __version__
from job_assistant.core.config import ConfigurationError, load_profile, load_searches
from job_assistant.persistence.health import check_database


def _config_check() -> None:
    search_path = Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml"))
    profile_path = Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
    searches = load_searches(search_path)
    profile = load_profile(profile_path)
    enabled = [search for search in searches.searches if search.enabled]
    print(f"Configuration OK : {len(enabled)} recherche(s) active(s)")
    for search in enabled:
        print(
            f"  - {search.name} : {len(search.target_roles)} métiers, "
            f"{', '.join(search.country_codes)}, "
            f"contrats {', '.join(search.contract_types)}"
        )
    print(f"Profil OK : {len(profile.candidate.skills)} compétence(s) renseignée(s)")


def _db_check() -> None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise ConfigurationError("DATABASE_URL est absent")
    check_database(database_url)
    print("PostgreSQL OK : SELECT 1")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-assistant", description="Job Assistant (LOT 0)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config", help="Valider les fichiers de configuration")
    config.add_argument("action", choices=["check"])
    database = sub.add_parser("db", help="Vérifier la connexion à PostgreSQL")
    database.add_argument("action", choices=["check"])
    sub.add_parser("health", help="Valider la configuration et PostgreSQL")
    try:
        args = parser.parse_args(argv)
        if args.command in ("config", "health"):
            _config_check()
        if args.command in ("db", "health"):
            _db_check()
        return 0
    except Exception as exc:  # Point de sortie CLI : message court, code non nul.
        # Prévu pour une CLI locale : ne jamais imprimer DATABASE_URL ni des secrets.
        print(f"ERREUR : {type(exc).__name__} : {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
