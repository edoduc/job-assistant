"""Collecte interactive des boards configurés, sans persistence LOT 2."""

import logging
from dataclasses import dataclass, field

import httpx

from job_assistant.connectors.greenhouse import GreenhouseConnector
from job_assistant.connectors.lever import LeverConnector
from job_assistant.connectors.public_portals import PublicPortalConnector
from job_assistant.connectors.safran import SafranConnector
from job_assistant.connectors.smartrecruiters import SmartRecruitersConnector
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig
from job_assistant.connectors.talentsoft_rss import TalentsoftRSSConnector
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.normalize import normalize_job

LOG = logging.getLogger(__name__)


@dataclass
class CollectionResult:
    offers: list[JobOffer] = field(default_factory=list)
    source_payloads: dict[tuple[str, str], dict[str, object]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    partial_sources: set[str] = field(default_factory=set)


async def collect(sources: SourcesConfig, *, selected: set[str] | None = None) -> CollectionResult:
    """Exécuter les sources séquentiellement (pas de rafale simultanée)."""
    enabled = [s for s in sources.sources if s.enabled and (selected is None or s.id in selected)]
    if not enabled:
        raise ValueError("Aucune source activée. Configurer config/sources.yaml avant collect.")
    result = CollectionResult()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0),
        headers={"User-Agent": "JobAssistantPersonal/0.3 (personal job search; read-only)"},
        follow_redirects=False,
    ) as client:
        for source in enabled:
            await _collect_source(source, client, result)
    return result


async def _collect_source(
    source: SourceDefinition,
    client: httpx.AsyncClient,
    result: CollectionResult,
) -> None:
    try:
        connectors = {
            "greenhouse": GreenhouseConnector,
            "lever": LeverConnector,
            "smartrecruiters": SmartRecruitersConnector,
            "talentsoft_rss": TalentsoftRSSConnector,
            "safran_public": SafranConnector,
            "public_portal": PublicPortalConnector,
        }
        connector = connectors[source.provider](source, client)
        raw_jobs = await connector.fetch_jobs()
        result.counts[source.id] = len(raw_jobs)
        if source.provider in {"talentsoft_rss", "safran_public", "public_portal"}:
            result.partial_sources.add(source.id)
        result.skipped[source.id] = 0
        for raw in raw_jobs:
            try:
                offer = normalize_job(raw, source)
                result.offers.append(offer)
                kind = raw.source_payload_kind
                source_payload = raw.source_payload
                if kind is None:
                    kind = (
                        "api-json"
                        if source.provider in {"greenhouse", "lever", "smartrecruiters"}
                        else "unavailable"
                    )
                    source_payload = raw.payload if kind != "unavailable" else None
                result.source_payloads[(raw.source_id, raw.external_id)] = {
                    "kind": kind,
                    "content": source_payload,
                    "shared": raw.source_payload_shared,
                }
            except (ValueError, TypeError, AttributeError, OverflowError) as exc:
                result.skipped[source.id] += 1
                LOG.warning(
                    "Annonce ignorée (%s/%s) : %s", source.id, raw.external_id, type(exc).__name__
                )
    except Exception as exc:  # Frontière de résilience par source, journalisée.
        # Par source : ne pas empêcher les autres sources d'être parcourues.
        result.errors[source.id] = f"{type(exc).__name__}: {exc}"
