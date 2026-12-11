"""Persistance transactionnelle, historisation et déduplication des annonces."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchConfig
from job_assistant.ingestion.filtering import assess
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.job_metadata import field_metadata_for_offer, preserve_manual_fields
from job_assistant.persistence.models import (
    CollectionRun,
    JobEvent,
    SourceRun,
    SourceSnapshot,
    StoredJob,
)

# Ces champs évoluent au fil des collectes sans que l'annonce ait changé.
_VOLATILE = {"id", "first_seen_at", "last_seen_at", "status"}
_SECRET_FIELD = re.compile(
    r"(?:authorization|cookie|set_cookie|api_key|apikey|access_token|refresh_token|"
    r"client_secret|password|secret|token)",
    re.IGNORECASE,
)
_SECRET_TEXT = re.compile(
    r"(?i)((?:authorization|cookie|set-cookie|api[_-]?key|access[_-]?token|"
    r"refresh[_-]?token|client[_-]?secret)\s*[\"']?\s*[:=]\s*[\"']?)"
    r"[^\"'\s,;&}<>]+|\bBearer\s+[A-Za-z0-9._~+/-]+=*"
)
_SECRET_META_CONTENT = re.compile(
    r"(?i)(name=[\"'](?:api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|authorization|cookie)[\"']\s+content=[\"'])"
    r"[^\"']+"
)


def sanitize_source_payload(value):
    """Retirer secrets et en-têtes éventuels sans modifier les autres champs source."""
    if isinstance(value, dict):
        return {
            str(key): "[masqué]"
            if _SECRET_FIELD.search(str(key))
            else sanitize_source_payload(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize_source_payload(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [masqué]", value)
        value = _SECRET_TEXT.sub(lambda match: match.group(1) + "[masqué]", value)
        return _SECRET_META_CONTENT.sub(r"\1[masqué]", value)
    return value


def _source_snapshot(
    result: CollectionResult, offer: JobOffer
) -> tuple[str | None, object | None, bool]:
    snapshot = result.source_payloads.get((offer.source_id, offer.external_id))
    if not isinstance(snapshot, dict):
        return None, None, False
    kind, content = snapshot.get("kind"), snapshot.get("content")
    if kind == "unavailable":
        return "unavailable", None, False
    if not isinstance(kind, str) or content is None:
        return None, None, False
    return kind, sanitize_source_payload(content), bool(snapshot.get("shared"))


def _shared_snapshot_id(session: Session, kind: str, payload: object) -> int:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    stored = session.scalar(
        select(SourceSnapshot).where(SourceSnapshot.kind == kind, SourceSnapshot.sha256 == digest)
    )
    if stored is None:
        stored = SourceSnapshot(
            kind=kind,
            sha256=digest,
            payload=payload,
            created_at=datetime.now(UTC),
        )
        session.add(stored)
        session.flush()
    return stored.id


def initial_job_fields(offer: JobOffer) -> dict:
    """Valeurs structurées connues sans LLM ; aucune inférence sur la ville."""
    from job_assistant.domain.enums import ContractType, RemotePolicy
    from job_assistant.ingestion.field_values import (
        city_name,
        experience_minimum,
        weekly_days_for_offer,
    )

    return {
        "city": city_name(offer.location_text),
        "contract_label": (
            offer.contract_type.value if offer.contract_type != ContractType.UNKNOWN else None
        ),
        "remote_label": (
            offer.remote_policy.value if offer.remote_policy != RemotePolicy.UNKNOWN else None
        ),
        "experience_years": experience_minimum(offer.experience_requirements),
        "remote_days": weekly_days_for_offer(offer),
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
                stored = session.scalar(
                    select(StoredJob).where(
                        StoredJob.source_id == source_id,
                        StoredJob.external_id == offer.external_id,
                    )
                )
                source_kind, source_payload, source_shared = _source_snapshot(result, offer)
                source_snapshot_id = (
                    _shared_snapshot_id(session, source_kind, source_payload)
                    if source_shared and source_kind and source_payload is not None
                    else None
                )
                if stored is None:
                    digest = fingerprint(offer)
                    metadata = field_metadata_for_offer(offer)
                    stored = StoredJob(
                        source_id=source_id,
                        external_id=offer.external_id,
                        title=offer.title,
                        company=offer.company,
                        canonical_url=offer.canonical_url,
                        status="OPEN",
                        fingerprint=digest,
                        payload=offer.model_dump(mode="json"),
                        source_payload=None if source_snapshot_id else source_payload,
                        source_payload_kind=source_kind,
                        source_snapshot_id=source_snapshot_id,
                        field_metadata=metadata,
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
                effective_offer = preserve_manual_fields(
                    offer, stored.payload, stored.field_metadata
                )
                digest = fingerprint(effective_offer)
                stored.field_metadata = field_metadata_for_offer(
                    effective_offer, stored.field_metadata
                )
                if source_kind is not None:
                    stored.source_payload_kind = source_kind
                    stored.source_payload = None if source_snapshot_id else source_payload
                    stored.source_snapshot_id = source_snapshot_id
                if stored.status == "REJECTED":
                    # Rejet explicite : ne jamais réactiver, même si l'ATS republie.
                    continue
                for field, value in initial_job_fields(effective_offer).items():
                    metadata_field = {
                        "city": "location",
                        "experience_years": "experience",
                        "contract_label": "contract",
                        "remote_label": "telework",
                        "remote_days": "telework",
                    }[field]
                    if stored.field_metadata.get(metadata_field, {}).get("manual_override"):
                        continue
                    if value is not None or digest != stored.fingerprint:
                        setattr(stored, field, value)
                previous = stored.fingerprint
                was_missing = stored.status != "OPEN"
                stored.last_seen_at = timestamp
                stored.missing_successful_runs = 0
                stored.status = "OPEN"
                if digest != previous:
                    stored.title = effective_offer.title
                    stored.company = effective_offer.company
                    stored.canonical_url = offer.canonical_url
                    stored.payload = effective_offer.model_dump(mode="json")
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


def save_manual_job(
    engine: Engine,
    offer: JobOffer,
    *,
    source_payload: object | None = None,
    source_payload_kind: str | None = None,
    manual_fields: dict[str, object] | None = None,
) -> tuple[int, bool]:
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
        field_metadata = field_metadata_for_offer(offer)
        field_names = {"title", "company", "location", "experience", "contract", "telework"}
        for field, value in (manual_fields or {}).items():
            if field not in field_names:
                raise ValueError(f"Champ métier inconnu : {field}")
            if value is not None and value != "":
                field_metadata[field] = {
                    "provenance": "manual",
                    "status": "known",
                    "evidence": None,
                    "manual_override": True,
                }
        stored = StoredJob(
            source_id="manual",
            external_id=offer.external_id,
            title=offer.title,
            company=offer.company,
            canonical_url=offer.canonical_url,
            status="OPEN",
            fingerprint=fingerprint(offer),
            payload=offer.model_dump(mode="json"),
            source_payload=sanitize_source_payload(source_payload)
            if source_payload is not None
            else None,
            source_payload_kind=source_payload_kind,
            field_metadata=field_metadata,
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


def delete_job_permanently(engine: Engine, job_id: int) -> None:
    """Supprimer l'annonce et ses dépendances, sans toucher aux collectes partagées."""
    from sqlalchemy import delete

    from job_assistant.persistence.models import JobNotification, JobReview, LlmJobAnalysis

    with Session(engine) as session, session.begin():
        job = session.scalar(select(StoredJob).where(StoredJob.id == job_id).with_for_update())
        if job is None:
            raise LookupError("Annonce introuvable")
        # Ne pas attendre un worker en cours en tenant le verrou de l'annonce.
        if (
            session.scalar(
                select(LlmJobAnalysis.id)
                .where(LlmJobAnalysis.job_id == job_id, LlmJobAnalysis.status == "RUNNING")
                .limit(1)
            )
            is not None
        ):
            raise RuntimeError("Une analyse est en cours : réessayer après sa fin.")
        analyses = session.scalars(
            select(LlmJobAnalysis).where(LlmJobAnalysis.job_id == job_id).with_for_update()
        ).all()
        if any(row.status == "RUNNING" for row in analyses):
            raise RuntimeError("Une analyse est en cours : réessayer après sa fin.")
        snapshot_id = job.source_snapshot_id
        for table in (LlmJobAnalysis, JobNotification, JobReview, JobEvent):
            session.execute(delete(table).where(table.job_id == job_id))
        session.delete(job)
        session.flush()
        if snapshot_id is not None:
            session.execute(
                delete(SourceSnapshot).where(
                    SourceSnapshot.id == snapshot_id,
                    ~select(StoredJob.id)
                    .where(StoredJob.source_snapshot_id == snapshot_id)
                    .exists(),
                )
            )
