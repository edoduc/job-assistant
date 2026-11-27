"""Persistance transactionnelle, historisation et déduplication des annonces."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchConfig
from job_assistant.ingestion.filtering import assess
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.models import CollectionRun, JobEvent, SourceRun, StoredJob

# Ces champs évoluent au fil des collectes sans que l'annonce ait changé.
_VOLATILE = {"id", "first_seen_at", "last_seen_at", "status"}


def initial_job_fields(offer: JobOffer) -> dict:
    """Valeurs structurées connues sans LLM ; aucune inférence sur la ville."""
    from job_assistant.domain.enums import ContractType, RemotePolicy

    known_years = [
        item.get("min_years")
        for item in offer.experience_requirements
        if item.get("mandatory") is True
        and isinstance(item.get("min_years"), int)
        and 0 <= item["min_years"] <= 60
    ]
    return {
        "contract_label": (
            offer.contract_type.value if offer.contract_type != ContractType.UNKNOWN else None
        ),
        "remote_label": (
            offer.remote_policy.value if offer.remote_policy != RemotePolicy.UNKNOWN else None
        ),
        "experience_years": max(known_years) if known_years else None,
    }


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
    searches: SearchConfig | None = None,
    at: datetime | None = None,
) -> RunSummary:
    """Enregistrer une collecte ; une source en échec ne fait jamais expirer ses offres.

    Les annonces absentes deviennent POSSIBLY_CLOSED après N collectes réussies,
    entièrement normalisées, de leur source. Aucune suppression physique.
    """
    if missing_threshold < 1:
        raise ValueError("missing_threshold doit être >= 1")
    if searches is not None and not any(search.enabled for search in searches.searches):
        raise ValueError("Aucune recherche active : stockage ciblé impossible")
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
                # Préserver l'historique des collectes tout en excluant du stockage
                # les métiers hors cible. Un import manuel ne passe pas ici.
                if searches is not None and not any(
                    assess(offer, search).title_match
                    for search in searches.searches
                    if search.enabled
                ):
                    continue
                # Même URL publiée sous un autre identifiant : préserver un rejet.
                if (
                    offer.canonical_url
                    and session.scalar(
                        select(StoredJob.id)
                        .where(
                            StoredJob.status == "REJECTED",
                            StoredJob.canonical_url == offer.canonical_url,
                        )
                        .limit(1)
                    )
                    is not None
                ):
                    continue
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
                        **initial_job_fields(offer),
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
                if stored.status == "REJECTED":
                    # Rejet explicite : ne jamais réactiver, même si l'ATS republie.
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
                    for field, value in initial_job_fields(offer).items():
                        if value is not None and getattr(stored, field) is None:
                            setattr(stored, field, value)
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
            if skipped or source_id in result.partial_sources:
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


def save_manual_job(engine: Engine, offer: JobOffer) -> tuple[int, bool]:
    """Enregistrer une offre volontaire, sans exiger un run de collecte ATS.

    L'identité est l'URL normalisée (hachée dans external_id). Les imports manuels
    ne sont jamais considérés fermés par l'absence dans un flux automatique.
    """
    if offer.source_id != "manual" or not offer.canonical_url:
        raise ValueError("Une offre manuelle doit porter une URL d'origine")
    timestamp = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        stored = session.scalar(
            select(StoredJob).where(
                StoredJob.source_id == "manual",
                StoredJob.external_id == offer.external_id,
            )
        )
        if stored is not None:
            # Ne pas écraser les modifications utilisateur à l'import répété.
            return stored.id, False
        rejected = session.scalar(
            select(StoredJob)
            .where(
                StoredJob.status == "REJECTED",
                StoredJob.canonical_url == offer.canonical_url,
            )
            .limit(1)
        )
        if rejected is not None:
            return rejected.id, False
        stored = StoredJob(
            source_id="manual",
            external_id=offer.external_id,
            title=offer.title,
            company=offer.company,
            canonical_url=offer.canonical_url,
            status="OPEN",
            fingerprint=fingerprint(offer),
            payload=offer.model_dump(mode="json"),
            first_seen_at=timestamp,
            last_seen_at=timestamp,
            missing_successful_runs=0,
            **initial_job_fields(offer),
        )
        session.add(stored)
        session.flush()
        return stored.id, True


def prune_out_of_scope(
    engine: Engine,
    searches: SearchConfig,
    *,
    apply: bool = False,
) -> list[tuple[int, str, str]]:
    """Lister ou supprimer explicitement les anciennes offres automatiques hors cible.

    Les offres ajoutées manuellement sont toujours protégées. La suppression
    retire les dépendances FK ; l'historique agrégé des collectes est conservé.
    """
    from sqlalchemy import delete

    from job_assistant.persistence.models import (
        JobEvent,
        JobNotification,
        JobReview,
        LlmJobAnalysis,
    )

    with Session(engine) as session, session.begin():
        candidates = session.scalars(
            select(StoredJob).where(StoredJob.source_id != "manual", StoredJob.status != "REJECTED")
        ).all()
        unwanted = [
            job
            for job in candidates
            if not any(
                assess(JobOffer.model_validate(job.payload), search).title_match
                for search in searches.searches
                if search.enabled
            )
        ]
        result = [(job.id, job.source_id, job.title) for job in unwanted]
        if apply and unwanted:
            ids = [job.id for job in unwanted]
            session.execute(delete(LlmJobAnalysis).where(LlmJobAnalysis.job_id.in_(ids)))
            session.execute(delete(JobNotification).where(JobNotification.job_id.in_(ids)))
            session.execute(delete(JobReview).where(JobReview.job_id.in_(ids)))
            session.execute(delete(JobEvent).where(JobEvent.job_id.in_(ids)))
            session.execute(delete(StoredJob).where(StoredJob.id.in_(ids)))
        return result
