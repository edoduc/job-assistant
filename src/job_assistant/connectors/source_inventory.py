"""État observable des sources configurées, sans changer leurs paramètres."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.connectors.catalog import CATALOG
from job_assistant.connectors.source_config import SourcesConfig
from job_assistant.persistence.models import SourceRun


@dataclass(frozen=True)
class SourceStatus:
    name: str
    source_id: str
    provider: str
    status: str
    note: str
    last_received: int | None = None
    last_error: str | None = None


def inventory(engine: Engine, sources: SourcesConfig) -> list[SourceStatus]:
    configured = {item.id: item for item in sources.sources}
    result: list[SourceStatus] = []
    known = set()
    with Session(engine) as session:

        def append(name: str, source_id: str, provider: str, status: str, note: str) -> None:
            last = session.scalar(
                select(SourceRun)
                .where(SourceRun.source_id == source_id)
                .order_by(SourceRun.id.desc())
                .limit(1)
            )
            if last is not None and not last.success and status == "ACTIVE":
                status = "ERROR"
            result.append(
                SourceStatus(
                    name,
                    source_id,
                    provider,
                    status,
                    note,
                    last.received if last is not None else None,
                    last.error if last is not None else None,
                )
            )

        for item in CATALOG:
            source = configured.get(item.id)
            known.add(item.id)
            if source is not None:
                append(
                    item.name,
                    item.id,
                    source.provider,
                    "ACTIVE" if source.enabled else "DISABLED",
                    item.note,
                )
            else:
                append(
                    item.name,
                    item.id,
                    item.provider or "—",
                    "READY" if item.identifier else "PENDING",
                    item.note,
                )
        for source in sources.sources:
            if source.id not in known:
                append(
                    source.organization,
                    source.id,
                    source.provider,
                    "ACTIVE" if source.enabled else "DISABLED",
                    "Source personnalisée",
                )
    return result
