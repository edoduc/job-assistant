"""Persistance transactionnelle, historisation et déduplication des annonces."""

import hashlib
import json
import re
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.persistence.job_metadata import field_metadata_for_offer
from job_assistant.persistence.models import (
    SourceSnapshot,
    StoredJob,
)

# Ces champs évoluent avec le suivi sans que l'annonce ait changé.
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


def save_manual_job(
    engine: Engine,
    offer: JobOffer,
    *,
    source_payload: object | None = None,
    source_payload_kind: str | None = None,
    manual_fields: dict[str, object] | None = None,
) -> tuple[int, bool]:
    """Enregistrer une offre volontaire.

    L'identité est l'URL normalisée, ou le contenu saisi sans URL (haché dans external_id).
    """
    if offer.source_id != "manual":
        raise ValueError("Une offre manuelle est requise")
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
        existing_url = session.scalar(
            select(StoredJob)
            .where(
                StoredJob.canonical_url.is_not(None),
                StoredJob.canonical_url == offer.canonical_url,
            )
            .limit(1)
        )
        if existing_url is not None:
            return existing_url.id, False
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
            **initial_job_fields(offer),
        )
        session.add(stored)
        session.flush()
        return stored.id, True


def delete_job_permanently(engine: Engine, job_id: int) -> None:
    """Supprimer l'annonce et ses dépendances, sans toucher aux instantanés sources partagés."""
    from sqlalchemy import delete

    from job_assistant.persistence.models import LlmJobAnalysis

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
        for table in (LlmJobAnalysis,):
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
