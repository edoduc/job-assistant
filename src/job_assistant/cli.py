"""Interface CLI : lots 0/1 rétrocompatibles et collecte réelle LOT 2."""

import argparse
import asyncio
import json
import os
import sys
import tempfile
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
from job_assistant.matching import rank_job
from job_assistant.persistence.health import check_database
from job_assistant.persistence.migrations import upgrade_database
from job_assistant.persistence.profile_store import current_profile
from job_assistant.persistence.repository import (
    list_jobs,
    list_runs,
    load_open_offers,
    new_engine,
    prune_out_of_scope,
    save_collection,
)
from job_assistant.persistence.reviews import ReviewStatus, list_reviews, set_review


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


def _llm_compare_command(args) -> int:
    from job_assistant.cv.personal import PersonalError, load_personal
    from job_assistant.persistence.llm_analysis import latest_for_job
    from job_assistant.semantic.comparison import run_model_comparison, validate_models
    from job_assistant.semantic.settings import load_settings, provider_of

    settings = load_settings()
    models = validate_models(args.models, settings)
    tasks = args.tasks or ["analysis"]
    online_models = [model for model in models if provider_of(model) != "ollama"]
    if online_models and not args.confirm_online:
        raise ConfigurationError(
            "Ajouter --confirm-online pour autoriser les appels aux fournisseurs en ligne."
        )
    for model in online_models:
        provider = provider_of(model)
        required_key = "OPENAI_API_KEY" if provider == "openai" else "HF_TOKEN"
        if not os.getenv(required_key):
            raise ConfigurationError(f"{required_key} est absent")
    if args.search and "analysis" not in tasks:
        raise ConfigurationError("--search ne s'applique qu'à la tâche analysis")

    personal = None
    if "cv" in tasks or online_models:
        try:
            personal = load_personal(include_photo=False)
        except PersonalError as error:
            raise ConfigurationError(str(error)) from error
    else:
        try:
            personal = load_personal(include_photo=False)
        except PersonalError:
            pass

    output_path = Path(args.output).expanduser()
    if output_path.suffix.lower() != ".json":
        raise ConfigurationError("Le rapport doit utiliser l'extension .json")
    protected_paths = {
        Path(os.getenv(variable, default)).resolve()
        for variable, default in (
            ("PROFILE_CONFIG_PATH", "config/profile.yaml"),
            ("PERSONAL_CONFIG_PATH", "config/personal.yaml"),
            ("LLM_CONFIG_PATH", "config/llm.yaml"),
            ("SEARCH_CONFIG_PATH", "config/searches.yaml"),
        )
    }
    if output_path.resolve() in protected_paths:
        raise ConfigurationError("Le rapport ne peut pas remplacer un fichier de configuration.")
    if output_path.exists() and not args.overwrite:
        raise ConfigurationError("Le fichier de sortie existe déjà ; ajouter --overwrite.")
    if output_path.exists() and not output_path.is_file():
        raise ConfigurationError("Le chemin de sortie doit désigner un fichier.")

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise ConfigurationError("DATABASE_URL est absent")
    engine = new_engine(database_url)
    try:
        matches = [
            (job_id, offer)
            for job_id, offer in load_open_offers(engine)
            if offer.source_id == args.source_id and offer.external_id == args.external_id
        ]
        if len(matches) != 1:
            raise ConfigurationError("Offre ouverte introuvable pour ces identifiants.")
        job_id, offer = matches[0]
        candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )

        search = None
        if "analysis" in tasks:
            search_config = load_searches(
                Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml"))
            )
            enabled = [item for item in search_config.searches if item.enabled]
            if args.search:
                enabled = [item for item in enabled if item.id == args.search]
            if not enabled:
                raise ConfigurationError("Recherche active introuvable")
            if len(enabled) != 1:
                raise ConfigurationError("Plusieurs recherches actives : préciser --search")
            search = enabled[0]

        analysis_reference = None
        if "cv" in tasks:
            success, _ = latest_for_job(engine, job_id)
            analysis_reference = success.result if success else None
            if not analysis_reference or not analysis_reference.get("technical_fit"):
                raise ConfigurationError(
                    "Une analyse réussie est requise pour comparer la génération de CV."
                )
    finally:
        engine.dispose()

    report = asyncio.run(
        run_model_comparison(
            offer=offer,
            candidate=candidate,
            models=models,
            tasks=tasks,
            settings=settings,
            base_url=os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"),
            search=search,
            analysis_reference=analysis_reference,
            personal=personal,
            language=args.language,
        )
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            prefix=".llm-comparison-",
            suffix=".json.tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(report, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, output_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    failures = 0
    for task, runs in report["runs"].items():
        failed = sum(run["status"] != "passed" for run in runs)
        failures += failed
        print(f"COMPARAISON {task}: {len(runs) - failed}/{len(runs)} modèles validés")
    print(f"Rapport JSON : {output_path}")
    return 1 if failures else 0


async def _domain_demo() -> None:
    """Démonstration sans réseau ni base de données (offre fictive)."""
    connector = DemoConnector()
    raw_jobs = await connector.fetch_jobs()
    offers = [normalize_demo_job(raw) for raw in raw_jobs]
    print("LOT 1 : démonstration avec offre fictive (aucune collecte réelle)")
    records = [offer.model_dump(mode="json") for offer in offers]
    print(json.dumps(records, ensure_ascii=False, indent=2))


async def _collect_command_inner(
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
            summary = save_collection(engine, result, searches=searches)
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
    """Empêcher les collectes manuelles persistées de concurrencer le scheduler."""
    from job_assistant.automation.scheduler import collection_lock

    args = (source_ids, output, show_all, diagnostics, llm_model, llm_url, llm_max_jobs, save)
    if not save:
        return await _collect_command_inner(*args)
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise ConfigurationError("DATABASE_URL est absent")
    engine = new_engine(database_url)
    try:
        with collection_lock(engine) as acquired:
            if not acquired:
                raise ConfigurationError("Une collecte persistée est déjà en cours")
            return await _collect_command_inner(*args)
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-assistant", description="Job Assistant (LOT 4)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config", help="Valider les fichiers de configuration")
    config.add_argument("action", choices=["check"])
    database = sub.add_parser("db", help="Vérifier la connexion à PostgreSQL")
    database.add_argument("action", choices=["check", "upgrade"])
    jobs = sub.add_parser("jobs", help="Consulter les offres stockées")
    jobs.add_argument("action", choices=["list", "rank", "review", "reviews", "prune-off-target"])
    jobs.add_argument(
        "--apply", action="store_true", help="Supprimer après sauvegarde (prune-off-target)"
    )
    jobs.add_argument("source_id", nargs="?")
    jobs.add_argument("external_id", nargs="?")
    jobs.add_argument("--search", help="Identifiant de la recherche configurée (rank)")
    jobs.add_argument("--min-score", type=int, help="Seuil de classement 0 à 100 (rank)")
    jobs.add_argument("--include-incompatible", action="store_true")
    jobs.add_argument("--review-status", choices=[status.value for status in ReviewStatus])
    jobs.add_argument("--note", help="Note personnelle de 2000 caractères maximum")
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
    llm = sub.add_parser("llm", help="Évaluer explicitement des modèles LLM")
    llm_actions = llm.add_subparsers(dest="action", required=True)
    comparison = llm_actions.add_parser(
        "compare", help="Comparer plusieurs modèles sur une offre et un profil identiques"
    )
    comparison.add_argument("source_id", help="Identifiant de source de l'offre ouverte")
    comparison.add_argument("external_id", help="Identifiant externe de l'offre ouverte")
    comparison.add_argument(
        "--model",
        dest="models",
        action="append",
        required=True,
        help="Modèle à comparer (répétable)",
    )
    comparison.add_argument(
        "--task",
        dest="tasks",
        action="append",
        choices=["analysis", "cv"],
        help="Tâche à comparer (répétable, défaut : analysis)",
    )
    comparison.add_argument("--search", help="Identifiant de recherche pour la tâche analysis")
    comparison.add_argument("--language", choices=["fr", "en"], default="fr")
    comparison.add_argument("--output", required=True, help="Chemin du rapport JSON")
    comparison.add_argument(
        "--confirm-online",
        action="store_true",
        help=(
            "Autoriser explicitement les appels aux fournisseurs en ligne, potentiellement payants"
        ),
    )
    comparison.add_argument(
        "--overwrite", action="store_true", help="Remplacer un rapport existant"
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
                if args.command == "jobs" and args.action == "prune-off-target":
                    config = load_searches(
                        Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml"))
                    )
                    if not any(search.enabled for search in config.searches):
                        raise ConfigurationError("Aucune recherche active : nettoyage impossible")
                    unwanted = prune_out_of_scope(engine, config, apply=args.apply)
                    print(
                        f"ANCIENNES OFFRES HORS CIBLE : {len(unwanted)} "
                        f"({'SUPPRIMÉES' if args.apply else 'aperçu, aucune suppression'})"
                    )
                    for _id, source_id, title in unwanted[:30]:
                        print(f"  #{_id} [{source_id}] {title}")
                elif args.command == "jobs" and args.action == "rank":
                    if not 1 <= args.limit <= 500:
                        raise ConfigurationError("--limit doit être compris entre 1 et 500")
                    if args.source_id or args.external_id:
                        raise ConfigurationError("jobs rank n'accepte pas d'identifiant d'offre")
                    search_config = load_searches(
                        Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml"))
                    )
                    profile = current_profile(
                        engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
                    )
                    enabled = [search for search in search_config.searches if search.enabled]
                    if args.search:
                        enabled = [search for search in enabled if search.id == args.search]
                    if not enabled:
                        raise ConfigurationError("Recherche active introuvable")
                    if len(enabled) != 1:
                        raise ConfigurationError("Plusieurs recherches actives : préciser --search")
                    search = enabled[0]
                    threshold = search.minimum_score if args.min_score is None else args.min_score
                    if not 0 <= threshold <= 100:
                        raise ConfigurationError("--min-score doit être compris entre 0 et 100")
                    from job_assistant.ingestion.filtering import Compatibility

                    ranked = [
                        rank_job(offer, profile, search) for _, offer in load_open_offers(engine)
                    ]
                    ranked = [
                        entry
                        for entry in ranked
                        if entry.score >= threshold
                        and (
                            args.include_incompatible
                            or entry.compatibility != Compatibility.INCOMPATIBLE
                        )
                    ]
                    ranked.sort(
                        key=lambda entry: (-entry.score, entry.job.source_id, entry.job.external_id)
                    )
                    print(f"CLASSEMENT {search.id}: {len(ranked)} offre(s) au seuil {threshold}")
                    for entry in ranked[: args.limit]:
                        job = entry.job
                        print(
                            f"[{entry.score}/100 {entry.compatibility.value}] "
                            f"{job.source_id}/{job.external_id} — {job.title} — {job.company}"
                        )
                        print(f"  URL: {job.canonical_url or 'non précisée'}")
                        print(
                            "  Compétences trouvées: "
                            + (", ".join(entry.matched_skills) or "aucune")
                        )
                        print("  Indices: " + "; ".join(entry.reasons))
                elif args.command == "jobs" and args.action == "review":
                    if not args.source_id or not args.external_id or not args.review_status:
                        raise ConfigurationError(
                            "Usage : jobs review SOURCE_ID EXTERNAL_ID "
                            "--review-status SAVED|APPLIED|REJECTED"
                        )
                    review = set_review(
                        engine,
                        args.source_id,
                        args.external_id,
                        ReviewStatus(args.review_status),
                        note=args.note,
                    )
                    print(f"SUIVI {args.source_id}/{args.external_id}: {review.status}")
                elif args.command == "jobs" and args.action == "reviews":
                    if args.source_id or args.external_id:
                        raise ConfigurationError("jobs reviews n'accepte pas d'identifiant d'offre")
                    status = ReviewStatus(args.review_status) if args.review_status else None
                    for review, job in list_reviews(engine, status=status, limit=args.limit):
                        print(
                            f"[{review.status}] {job.source_id}/{job.external_id} "
                            f"— {job.title} — {review.note or ''}"
                        )
                elif args.command == "jobs":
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
        if args.command == "llm" and args.action == "compare":
            return _llm_compare_command(args)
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
