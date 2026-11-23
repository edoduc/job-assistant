"""Interface CLI : lots 0/1 rétrocompatibles et collecte réelle LOT 2."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from job_assistant import __version__
from job_assistant.connectors.demo import DemoConnector
from job_assistant.connectors.source_config import load_sources
from job_assistant.core.config import ConfigurationError, load_profile, load_searches
from job_assistant.domain.demo import normalize_demo_job
from job_assistant.ingestion.benchmark import benchmark_cases
from job_assistant.ingestion.llm import enrich_with_ollama, validate_ollama_url
from job_assistant.ingestion.pipeline import collect
from job_assistant.ingestion.report import as_row, export_csv, filter_and_assess
from job_assistant.persistence.health import check_database
from job_assistant.persistence.migrations import upgrade_database
from job_assistant.persistence.repository import list_jobs, list_runs, new_engine, save_collection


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


async def _domain_demo() -> None:
    """Démonstration sans réseau ni base de données (offre fictive)."""
    connector = DemoConnector()
    raw_jobs = await connector.fetch_jobs()
    offers = [normalize_demo_job(raw) for raw in raw_jobs]
    print("LOT 1 : démonstration avec offre fictive (aucune collecte réelle)")
    records = [offer.model_dump(mode="json") for offer in offers]
    print(json.dumps(records, ensure_ascii=False, indent=2))


async def _collect_command(
    source_ids: list[str],
    output: str | None,
    show_all: bool,
    diagnostics: bool = False,
    llm_model: str | None = None,
    llm_url: str = "http://host.docker.internal:11434",
    llm_max_jobs: int = 10,
    save: bool = False,
) -> int:
    sources = load_sources(Path(os.getenv("SOURCES_CONFIG_PATH", "config/sources.yaml")))
    searches = load_searches(Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml")))
    known = {source.id for source in sources.sources}
    unknown = set(source_ids) - known
    if unknown:
        raise ConfigurationError(f"Sources inconnues : {', '.join(sorted(unknown))}")
    result = await collect(sources, selected=set(source_ids) if source_ids else None)
    for source_id, count in result.counts.items():
        print(f"SOURCE {source_id}: {count} annonce(s), {result.skipped[source_id]} ignorée(s)")
    for source_id, message in result.errors.items():
        print(f"ERREUR SOURCE {source_id}: {message}", file=sys.stderr)
    if llm_model:
        import httpx

        validate_ollama_url(llm_url)
        # Uniquement les annonces portant un intitulé ciblé, sans séniorité
        # manifestement incompatible, et comportant des informations inconnues.
        preliminary = filter_and_assess(result.offers, searches)
        from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel

        candidates = [
            item.job
            for item in preliminary
            if item.job.seniority != SeniorityLevel.SENIOR
            and (
                item.job.remote_policy == RemotePolicy.UNKNOWN
                or item.job.contract_type == ContractType.UNKNOWN
                or item.job.seniority == SeniorityLevel.UNKNOWN
            )
        ][:llm_max_jobs]
        replacements = {}
        async with httpx.AsyncClient(timeout=75.0) as client:
            for candidate in candidates:
                try:
                    replacements[
                        (candidate.source_id, candidate.external_id)
                    ] = await enrich_with_ollama(
                        candidate, client, model=llm_model, base_url=llm_url
                    )
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    print(
                        f"LLM indisponible ({candidate.external_id}): {type(exc).__name__}",
                        file=sys.stderr,
                    )
        result.offers = [
            replacements.get((job.source_id, job.external_id), job) for job in result.offers
        ]
        print(f"LLM: {len(candidates)} annonce(s) soumise(s) au modèle local")
    if save:
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise ConfigurationError("DATABASE_URL est absent")
        engine = new_engine(database_url)
        try:
            summary = save_collection(engine, result)
        finally:
            engine.dispose()
        print(
            f"PERSISTENCE run={summary.id}: nouvelles={summary.created}, "
            f"modifiées={summary.updated}, inchangées={summary.unchanged}, "
            f"réapparues={summary.reopened}, "
            f"potentiellement fermées={summary.possibly_closed}, "
            f"sources en échec={summary.failed_sources}"
        )
    assessed = filter_and_assess(result.offers, searches)
    if diagnostics:
        from collections import Counter

        from job_assistant.ingestion.filtering import Compatibility

        statuses = Counter(item.compatibility.value for item in assessed)
        reasons = Counter(reason for item in assessed for reason in item.reasons)
        print(f"DIAGNOSTIC: {len(result.offers) - len(assessed)} hors intitulés cibles")
        print(
            "DIAGNOSTIC statuts: "
            + ", ".join(f"{status.value}={statuses[status.value]}" for status in Compatibility)
        )
        for reason, count in reasons.most_common():
            print(f"  - {reason}: {count}")
    if not show_all:
        from job_assistant.ingestion.filtering import Compatibility

        assessed = [a for a in assessed if a.compatibility != Compatibility.INCOMPATIBLE]
    print(f"TOTAL: {len(result.offers)} offres normalisées ; {len(assessed)} titres retenus")
    for item in assessed:
        row = as_row(item)
        print(
            f"[{row['compatibility']}] {row['title']} — {row['company']} "
            f"— {row['location']} — {row['url']}"
        )
        if row["reason"]:
            print(f"  À vérifier : {row['reason']}")
    if output:
        export_csv(assessed, Path(output))
        print(f"Export CSV : {output}")
    return 1 if result.errors and not result.counts else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-assistant", description="Job Assistant (LOT 3)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config", help="Valider les fichiers de configuration")
    config.add_argument("action", choices=["check"])
    database = sub.add_parser("db", help="Vérifier la connexion à PostgreSQL")
    database.add_argument("action", choices=["check", "upgrade"])
    jobs = sub.add_parser("jobs", help="Consulter les offres stockées")
    jobs.add_argument("action", choices=["list"])
    jobs.add_argument("--status", choices=["OPEN", "POSSIBLY_CLOSED", "CLOSED"])
    jobs.add_argument("--limit", type=int, default=30)
    runs = sub.add_parser("runs", help="Consulter les collectes enregistrées")
    runs.add_argument("action", choices=["list"])
    runs.add_argument("--limit", type=int, default=20)
    sub.add_parser("health", help="Valider la configuration et PostgreSQL")
    domain = sub.add_parser("domain", help="Démonstration du modèle métier LOT 1")
    domain.add_argument("action", choices=["demo"])
    collect_parser = sub.add_parser("collect", help="Collecter les offres d'ATS configurés")
    collect_parser.add_argument(
        "--source", action="append", default=[], help="ID de source (répétable)"
    )
    collect_parser.add_argument("--output", help="Fichier CSV de sortie (ex: /data/offres.csv)")
    collect_parser.add_argument("--show-incompatible", action="store_true")
    collect_parser.add_argument(
        "--save",
        action="store_true",
        help="Enregistrer la collecte en PostgreSQL (après db upgrade)",
    )
    collect_parser.add_argument(
        "--diagnostics", action="store_true", help="Afficher les causes agrégées de filtrage"
    )
    collect_parser.add_argument(
        "--llm-model", help="Activer explicitement Ollama avec ce modèle local"
    )
    collect_parser.add_argument(
        "--llm-url",
        default="http://host.docker.internal:11434",
        help="URL racine du serveur Ollama local (depuis Docker)",
    )
    collect_parser.add_argument(
        "--llm-max-jobs",
        type=int,
        default=10,
        help="Nombre maximum d'annonces analysées par Ollama (défaut : 10)",
    )
    evaluation = sub.add_parser("extraction", help="Évaluer les extracteurs sans réseau")
    evaluation.add_argument("action", choices=["benchmark"])
    evaluation.add_argument(
        "--input",
        default="tests/fixtures/experience_cases.json",
        help="Jeu de cas JSON annoté, chemin relatif au projet",
    )
    try:
        args = parser.parse_args(argv)
        if args.command in ("config", "health"):
            _config_check()
        if args.command == "health" or (args.command == "db" and args.action == "check"):
            _db_check()
        if args.command == "db" and args.action == "upgrade":
            database_url = os.getenv("DATABASE_URL")
            if not database_url:
                raise ConfigurationError("DATABASE_URL est absent")
            upgrade_database(database_url)
            print("Migrations PostgreSQL appliquées")
        if args.command in {"jobs", "runs"}:
            database_url = os.getenv("DATABASE_URL")
            if not database_url:
                raise ConfigurationError("DATABASE_URL est absent")
            engine = new_engine(database_url)
            try:
                if args.command == "jobs":
                    for job in list_jobs(engine, status=args.status, limit=args.limit):
                        print(
                            f"[{job.status}] {job.source_id}/{job.external_id} "
                            f"— {job.title} — {job.company} — {job.canonical_url or ''}"
                        )
                else:
                    for run in list_runs(engine, limit=args.limit):
                        print(
                            f"RUN {run.id} {run.finished_at}: "
                            f"new={run.created}, changed={run.updated}, "
                            f"unchanged={run.unchanged}, reopened={run.reopened}, "
                            f"possibly_closed={run.possibly_closed}"
                        )
            finally:
                engine.dispose()
        if args.command == "domain":
            asyncio.run(_domain_demo())
        if args.command == "extraction":
            metrics = benchmark_cases(Path(args.input))
            print(
                f"BENCHMARK: {metrics['cases']} cas, "
                f"LOT 2.1={metrics['baseline_correct']}, "
                f"LOT 2.2={metrics['contextual_correct']} réponses correctes"
            )
        if args.command == "collect":
            if not 1 <= args.llm_max_jobs <= 50:
                raise ConfigurationError("--llm-max-jobs doit être compris entre 1 et 50")
            return asyncio.run(
                _collect_command(
                    args.source,
                    args.output,
                    args.show_incompatible,
                    args.diagnostics,
                    args.llm_model,
                    args.llm_url,
                    args.llm_max_jobs,
                    args.save,
                )
            )
        return 0
    except Exception as exc:  # Point de sortie CLI : message court, code non nul.
        # Prévu pour une CLI locale : ne jamais imprimer DATABASE_URL ni des secrets.
        print(f"ERREUR : {type(exc).__name__} : {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
