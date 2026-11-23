"""Persistance transactionnelle, historisation et déduplication des annonces."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.models import CollectionRun, JobEvent, SourceRun, StoredJob

# Ces champs évoluent au fil des collectes sans que l'annonce ait changé.
_VOLATILE = {"id", "first_seen_at", "last_seen_at", "status"}


def fingerprint(offer: JobOffer) -> str:
    record = offer.model_dump(mode="json", exclude=_VOLATILE)
    canonical = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def new_engine(database_url: str) -> Engine:
    return create_engine(database_url, pool_pre_ping=True)


@dataclass(frozen=True)
class RunSummary:
    id: int
    created: int
    updated: int
    unchanged: int
    reopened: int
    possibly_closed: int
    successful_sources: int
    failed_sources: int


def save_collection(
    engine: Engine,
    result: CollectionResult,
    *,
    selected_sources: set[str] | None = None,
    missing_threshold: int = 2,
    at: datetime | None = None,
) -> RunSummary:
    """Enregistrer une collecte ; une source en échec ne fait jamais expirer ses offres.

    Les annonces absentes deviennent POSSIBLY_CLOSED après N collectes réussies,
    entièrement normalisées, de leur source. Aucune suppression physique.
    """
    if missing_threshold < 1:
        raise ValueError("missing_threshold doit être >= 1")
    timestamp = at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("at doit porter un fuseau horaire")
    offers_by_source: dict[str, list[JobOffer]] = {}
    for offer in result.offers:
        offers_by_source.setdefault(offer.source_id, []).append(offer)
    processed = set(result.counts) | set(result.errors)
    if selected_sources is not None:
        processed &= selected_sources
    if not processed:
        raise ValueError("Aucune source à enregistrer")
    if any(offer.source_id not in processed for offer in result.offers):
        raise ValueError("Annonce issue d'une source non collectée")

    with Session(engine) as session, session.begin():
        run = CollectionRun(started_at=timestamp, finished_at=timestamp)
        session.add(run)
        session.flush()
        successful = 0
        failed = 0
        for source_id in sorted(processed):
            if source_id in result.errors:
                failed += 1
                session.add(
                    SourceRun(
                        run_id=run.id,
                        source_id=source_id,
                        success=False,
                        received=0,
                        skipped=0,
                        error=result.errors[source_id],
                    )
                )
                continue
            successful += 1
            skipped = result.skipped.get(source_id, 0)
            session.add(
                SourceRun(
                    run_id=run.id,
                    source_id=source_id,
                    success=True,
                    received=result.counts[source_id],
                    skipped=skipped,
                )
            )
            seen: set[str] = set()
            for offer in offers_by_source.get(source_id, []):
                if offer.external_id in seen:
                    continue
                seen.add(offer.external_id)
                digest = fingerprint(offer)
                stored = session.scalar(
                    select(StoredJob).where(
                        StoredJob.source_id == source_id,
                        StoredJob.external_id == offer.external_id,
                    )
                )
                if stored is None:
                    stored = StoredJob(
                        source_id=source_id,
                        external_id=offer.external_id,
                        title=offer.title,
                        company=offer.company,
                        canonical_url=offer.canonical_url,
                        status="OPEN",
                        fingerprint=digest,
                        payload=offer.model_dump(mode="json"),
                        first_seen_at=timestamp,
                        last_seen_at=timestamp,
                        missing_successful_runs=0,
                    )
                    session.add(stored)
                    session.flush()
                    run.created += 1
                    session.add(
                        JobEvent(
                            run_id=run.id,
                            job_id=stored.id,
                            kind="CREATED",
                            occurred_at=timestamp,
                            new_fingerprint=digest,
                        )
                    )
                    continue
                previous = stored.fingerprint
                was_missing = stored.status != "OPEN"
                stored.last_seen_at = timestamp
                stored.missing_successful_runs = 0
                stored.status = "OPEN"
                if digest != previous:
                    stored.title = offer.title
                    stored.company = offer.company
                    stored.canonical_url = offer.canonical_url
                    stored.payload = offer.model_dump(mode="json")
                    stored.fingerprint = digest
                    run.updated += 1
                    kind = "UPDATED"
                else:
                    run.unchanged += 1
                    kind = "UNCHANGED"
                if was_missing:
                    run.reopened += 1
                    kind = "REOPENED" if digest == previous else "REOPENED_UPDATED"
                if kind != "UNCHANGED":
                    session.add(
                        JobEvent(
                            run_id=run.id,
                            job_id=stored.id,
                            kind=kind,
                            occurred_at=timestamp,
                            previous_fingerprint=previous,
                            new_fingerprint=digest,
                        )
                    )
            # Une annonce mal normalisée peut être absente à tort : ne pas conclure.
            if skipped:
                continue
            existing = session.scalars(
                select(StoredJob).where(StoredJob.source_id == source_id)
            ).all()
            for stored in existing:
                if stored.external_id in seen or stored.status != "OPEN":
                    continue
                stored.missing_successful_runs += 1
                if stored.missing_successful_runs >= missing_threshold:
                    stored.status = "POSSIBLY_CLOSED"
                    run.possibly_closed += 1
                    session.add(
                        JobEvent(
                            run_id=run.id,
                            job_id=stored.id,
                            kind="POSSIBLY_CLOSED",
                            occurred_at=timestamp,
                            previous_fingerprint=stored.fingerprint,
                            new_fingerprint=stored.fingerprint,
                        )
                    )
        session.flush()
        summary = RunSummary(
            id=run.id,
            created=run.created,
            updated=run.updated,
            unchanged=run.unchanged,
            reopened=run.reopened,
            possibly_closed=run.possibly_closed,
            successful_sources=successful,
            failed_sources=failed,
        )
    return summary


def list_jobs(engine: Engine, *, status: str | None = None, limit: int = 30) -> list[StoredJob]:
    if not 1 <= limit <= 500:
        raise ValueError("limit doit être compris entre 1 et 500")
    with Session(engine) as session:
        statement = select(StoredJob)
        if status is not None:
            statement = statement.where(StoredJob.status == status)
        records = session.scalars(
            statement.order_by(StoredJob.last_seen_at.desc(), StoredJob.id.desc()).limit(limit)
        ).all()
        session.expunge_all()
        return records


def list_runs(engine: Engine, *, limit: int = 20) -> list[CollectionRun]:
    if not 1 <= limit <= 100:
        raise ValueError("limit doit être compris entre 1 et 100")
    with Session(engine) as session:
        records = session.scalars(
            select(CollectionRun).order_by(CollectionRun.id.desc()).limit(limit)
        ).all()
        session.expunge_all()
        return records


def load_open_offers(engine: Engine) -> list[tuple[int, JobOffer]]:
    """Recréer les offres canoniques ; seuls les postes encore publiés sont classés."""
    with Session(engine) as session:
        jobs = session.scalars(
            select(StoredJob).where(StoredJob.status == "OPEN").order_by(StoredJob.id)
        ).all()
        return [(job.id, JobOffer.model_validate(job.payload)) for job in jobs]
