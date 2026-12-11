"""Connecteur Lever Postings API (global/EU, pagination, lecture seule)."""

import httpx

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.http import SourceFetchError, get_json
from job_assistant.connectors.source_config import SourceDefinition


class LeverConnector:
    PAGE_SIZE = 100
    MAX_PAGES = 20  # Borne de sécurité : ne pas lancer une pagination sans fin.

    def __init__(self, source: SourceDefinition, client: httpx.AsyncClient):
        if source.provider != "lever":
            raise ValueError("Source non Lever")
        self.source = source
        self.client = client

    async def fetch_jobs(self) -> list[RawJob]:
        host = "api.eu.lever.co" if self.source.region == "eu" else "api.lever.co"
        url = f"https://{host}/v0/postings/{self.source.board_identifier}"
        collected: list[RawJob] = []
        seen_ids: set[str] = set()
        for page in range(self.MAX_PAGES):
            payload = await get_json(
                self.client,
                url,
                params={"mode": "json", "skip": page * self.PAGE_SIZE, "limit": self.PAGE_SIZE},
            )
            if not isinstance(payload, list):
                raise SourceFetchError("Lever : la réponse doit être un tableau JSON")
            for item in payload:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                identifier = str(item["id"])
                if identifier in seen_ids:
                    continue
                seen_ids.add(identifier)
                collected.append(
                    RawJob(
                        source_id=self.source.id,
                        external_id=identifier,
                        payload=item,
                        source_payload=item,
                        source_payload_kind="api-json",
                    )
                )
            if len(payload) < self.PAGE_SIZE:
                return collected
        raise SourceFetchError("Lever : limite de pagination atteinte ; résultats incomplets")
