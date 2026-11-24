"""Planificateur local : intervalles par source, verrou PostgreSQL et alertes."""

import argparse
import asyncio
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.connectors.source_config import SourcesConfig, load_sources
from job_assistant.core.config import load_searches
from job_assistant.domain.candidate import ProfileConfig
from job_assistant.ingestion.pipeline import CollectionResult, collect
from job_assistant.persistence.collection_control import (
    active_task,
    automation_state,
    claim_pending,
    enqueue_task,
    finish_task,
    heartbeat,
    recover_abandoned_tasks,
    update_task,
)
from job_assistant.persistence.models import CollectionRun, CollectionTask, SourceRun
from job_assistant.persistence.notifications import notify_new_jobs
from job_assistant.persistence.profile_store import current_profile
from job_assistant.persistence.repository import new_engine, save_collection

LOG = logging.getLogger(__name__)
_LOCK_KEY = 742166071
_SQLITE_LOCK = threading.Lock()


def due_source_ids(
    engine: Engine, sources: SourcesConfig, *, at: datetime | None = None
) -> set[str]:
    """Une source est due si son dernier essai date d'au moins son intervalle.

    Les erreurs comptent comme essais pour éviter de marteler une API indisponible.
    L'historique en base conserve l'échéancier après redémarrage du conteneur.
    """
    now = at or datetime.now(UTC)
    due: set[str] = set()
    with Session(engine) as session:
        for source in sources.sources:
            if not source.enabled:
                continue
            last = session.scalar(
                select(func.max(CollectionRun.finished_at))
                .join(SourceRun, SourceRun.run_id == CollectionRun.id)
                .where(SourceRun.source_id == source.id)
            )
            if last is None:
                due.add(source.id)
                continue
            if last.tzinfo is None:  # SQLite does not retain timezone information.
                last = last.replace(tzinfo=UTC)
            if now >= last + timedelta(minutes=source.poll_interval_minutes):
                due.add(source.id)
    return due


@contextmanager
def collection_lock(engine: Engine) -> Iterator[bool]:
    """Verrou global inter-processus sous PostgreSQL, libéré même après erreur.

    SQLite n'est utilisé que pour les tests locaux. Sa protection est limitée au
    processus ; l'exploitation multi-processus exige PostgreSQL.
    """
    if engine.dialect.name != "postgresql":
        acquired = _SQLITE_LOCK.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                _SQLITE_LOCK.release()
        return
    with engine.connect() as conn:
        acquired = bool(
            conn.scalar(text("SELECT pg_try_advisory_lock(:lock_key)"), {"lock_key": _LOCK_KEY})
        )
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:lock_key)"), {"lock_key": _LOCK_KEY})


async def collect_due_once(
    engine: Engine,
    sources: SourcesConfig,
    *,
    search_path: Path,
    profile_path: Path,
    force: bool = False,
) -> tuple[int, int] | None:
    """Effectuer une passe planifiée ; renvoie (run_id, notifications) ou None.

    Une notification est calculée après la transaction de persistance. Si la
    configuration de recherche est erronée, le run reste historisé et la passe
    échoue explicitement (le scheduler réessaiera au prochain intervalle).
    """
    with collection_lock(engine) as acquired:
        if not acquired:
            LOG.info("Une collecte est déjà en cours ; passe ignorée")
            return None
        selected = (
            {source.id for source in sources.sources if source.enabled}
            if force
            else due_source_ids(engine, sources)
        )
        if not selected:
            LOG.debug("Aucune source arrivée à échéance")
            return None
        # Validation des configurations avant de solliciter les API externes.
        searches = load_searches(search_path)
        profile = ProfileConfig(candidate=current_profile(engine, profile_path))
        result = await collect(sources, selected=selected)
        summary = save_collection(engine, result, selected_sources=selected, searches=searches)
        alerts = notify_new_jobs(engine, summary.id, profile, searches)
        LOG.info(
            "RUN %s : %s source(s), %s nouvelle(s), %s échec(s), %s notification(s)",
            summary.id,
            len(selected),
            summary.created,
            summary.failed_sources,
            alerts.created,
        )
        return summary.id, alerts.created


async def process_manual_request(
    engine: Engine,
    sources: SourcesConfig,
    *,
    search_path: Path,
    profile_path: Path,
) -> int | None:
    """Consommer la demande web, sous le même verrou que les collectes CLI."""
    with collection_lock(engine) as acquired:
        if not acquired:
            return None
        task_id = claim_pending(engine)
        if task_id is None:
            return None
        try:
            with Session(engine) as session:
                task = session.get(CollectionTask, task_id)
                is_automatic = task is not None and task.kind == "AUTO"
            selected_ids = (
                due_source_ids(engine, sources)
                if is_automatic
                else {source.id for source in sources.sources if source.enabled}
            )
            selected = sorted(selected_ids)
            if not selected:
                if is_automatic:
                    finish_task(engine, task_id, status="SUCCESS")
                    return task_id
                raise ValueError("Aucune source activée")
            searches = load_searches(search_path)
            profile = ProfileConfig(candidate=current_profile(engine, profile_path))
            update_task(engine, task_id, source_total=len(selected))
            merged = CollectionResult()
            for index, source_id in enumerate(selected):
                update_task(engine, task_id, current_source=source_id)
                partial = await collect(sources, selected={source_id})
                merged.offers.extend(partial.offers)
                merged.errors.update(partial.errors)
                merged.counts.update(partial.counts)
                merged.skipped.update(partial.skipped)
                merged.partial_sources.update(partial.partial_sources)
                update_task(engine, task_id, source_done=index + 1)
                heartbeat(engine)
            summary = save_collection(
                engine, merged, selected_sources=set(selected), searches=searches
            )
            alerts = notify_new_jobs(engine, summary.id, profile, searches)
            failures = len(merged.errors)
            finish_task(
                engine,
                task_id,
                status="PARTIAL" if failures else "SUCCESS",
                run_id=summary.id,
                notification_count=alerts.created,
                error=f"{failures} source(s) en échec" if failures else None,
            )
            LOG.info("Collecte web %s terminée : run=%s", task_id, summary.id)
        except Exception as exc:
            LOG.exception("Échec de la collecte manuelle %s", task_id)
            finish_task(engine, task_id, status="FAILED", error=f"{type(exc).__name__}: {exc}")
        return task_id


async def serve(
    engine: Engine,
    *,
    poll_seconds: int = 60,
    once: bool = False,
    force: bool = False,
) -> None:
    if not 10 <= poll_seconds <= 3600:
        raise ValueError("poll_seconds doit être compris entre 10 et 3600")
    source_path = Path(os.getenv("SOURCES_CONFIG_PATH", "config/sources.yaml"))
    search_path = Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml"))
    profile_path = Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
    if not once:
        # Sur un redémarrage, libérer les demandes interrompues uniquement si
        # aucun autre processus n'exécute actuellement une collecte.
        with collection_lock(engine) as acquired:
            if acquired:
                recover_abandoned_tasks(engine)
    while True:
        try:
            sources = load_sources(source_path)
            if once:
                # La commande CLI explicite reste disponible indépendamment
                # de l'interrupteur web (utilisation/diagnostic ponctuel).
                await collect_due_once(
                    engine,
                    sources,
                    search_path=search_path,
                    profile_path=profile_path,
                    force=force,
                )
                return
            heartbeat(engine)
            handled = await process_manual_request(
                engine,
                sources,
                search_path=search_path,
                profile_path=profile_path,
            )
            if handled is None and automation_state(engine).enabled:
                if due_source_ids(engine, sources):
                    enqueued = enqueue_task(engine, kind="AUTO")
                    if enqueued is not None:
                        await process_manual_request(
                            engine,
                            sources,
                            search_path=search_path,
                            profile_path=profile_path,
                        )
        except Exception as exc:
            LOG.exception("Échec de la passe de planification")
            # Une configuration illisible ne doit pas laisser une demande web
            # bloquée indéfiniment en PENDING.
            try:
                with collection_lock(engine) as acquired:
                    if acquired:
                        task = active_task(engine)
                        if task is not None and task.status == "PENDING":
                            finish_task(
                                engine,
                                task.id,
                                status="FAILED",
                                error=f"{type(exc).__name__}: {exc}",
                            )
            except Exception:
                LOG.exception("Échec de la clôture de la tâche en attente")
        await asyncio.sleep(poll_seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-assistant-scheduler")
    parser.add_argument("--once", action="store_true", help="Une seule passe puis sortie")
    parser.add_argument(
        "--force", action="store_true", help="Ignorer l'échéancier pour cette passe"
    )
    parser.add_argument("--poll-seconds", type=int, default=60)
    args = parser.parse_args(argv)
    if args.force and not args.once:
        parser.error("--force nécessite --once")
    url = os.getenv("DATABASE_URL")
    if not url:
        parser.error("DATABASE_URL est requis")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    engine = new_engine(url)
    try:
        asyncio.run(serve(engine, poll_seconds=args.poll_seconds, once=args.once, force=args.force))
    except Exception:
        LOG.exception("Arrêt du planificateur")
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
