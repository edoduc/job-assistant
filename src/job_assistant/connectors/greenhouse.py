"""Connecteur Greenhouse Job Board API (lecture seule)."""

import httpx

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.http import SourceFetchError, get_json
from job_assistant.connectors.source_config import SourceDefinition


class GreenhouseConnector:
    def __init__(self, source: SourceDefinition, client: httpx.AsyncClient):
        if source.provider != "greenhouse":
            raise ValueError("Source non Greenhouse")
        self.source = source
        self.client = client

    async def fetch_jobs(self) -> list[RawJob]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{self.source.board_identifier}/jobs"
        payload = await get_json(self.client, url, params={"content": "true"})
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise SourceFetchError("Greenhouse : champ jobs absent ou invalide")
        jobs: list[RawJob] = []
        for item in payload["jobs"]:
            if not isinstance(item, dict) or item.get("id") is None:
                continue
            jobs.append(
                RawJob(
                    source_id=self.source.id,
                    external_id=str(item["id"]),
                    payload=item,
                    source_payload=item,
                    source_payload_kind="api-json",
                )
            )
        return jobs
