"""API publique SmartRecruiters : pagination exhaustive et détails ciblés."""

import re

import httpx

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.http import SourceFetchError, get_json
from job_assistant.connectors.source_config import SourceDefinition

# Les annonces hors périmètre sont conservées, sans requête de détail supplémentaire.
_RELEVANT = re.compile(
    r"\b(?:ai|ia|mlops|machine learning|deep learning|data scien(?:ce|tist)|"
    r"ml engineer|computer vision|vision par ordinateur|intelligence artificielle)\b",
    re.IGNORECASE,
)


class SmartRecruitersConnector:
    PAGE_SIZE = 100
    MAX_PAGES = 40

    def __init__(self, source: SourceDefinition, client: httpx.AsyncClient):
        if source.provider != "smartrecruiters":
            raise ValueError("Source non SmartRecruiters")
        self.source = source
        self.client = client

    async def fetch_jobs(self) -> list[RawJob]:
        base = (
            f"https://api.smartrecruiters.com/v1/companies/{self.source.board_identifier}/postings"
        )
        jobs: list[RawJob] = []
        seen: set[str] = set()
        for page in range(self.MAX_PAGES):
            params: dict[str, str | int] = {
                "limit": self.PAGE_SIZE,
                "offset": page * self.PAGE_SIZE,
                "destination": "PUBLIC",
            }
            if self.source.country:
                params["country"] = self.source.country.lower()
            response = await get_json(self.client, base, params=params)
            if not isinstance(response, dict) or not isinstance(response.get("content"), list):
                raise SourceFetchError("SmartRecruiters : contenu de liste invalide")
            total = response.get("totalFound")
            if not isinstance(total, int) or total < 0:
                raise SourceFetchError("SmartRecruiters : totalFound manquant")
            items = response["content"]
            for posting in items:
                if not isinstance(posting, dict) or not posting.get("id"):
                    continue
                identity = str(posting["id"])
                if identity in seen:
                    continue
                seen.add(identity)
                source_payload = {"listing": posting}
                if _RELEVANT.search(str(posting.get("name", ""))):
                    # La liste ne donne pas toujours la description du poste.
                    # Un échec de détail doit échouer la source entière pour éviter
                    # de persister une version appauvrie de l'offre.
                    detail = await get_json(self.client, f"{base}/{identity}")
                    if not isinstance(detail, dict):
                        raise SourceFetchError("SmartRecruiters : détail invalide")
                    source_payload["detail"] = detail
                    posting = {**posting, **detail}
                jobs.append(
                    RawJob(
                        source_id=self.source.id,
                        external_id=identity,
                        payload=posting,
                        source_payload=source_payload,
                        source_payload_kind="api-json",
                    )
                )
            if (page + 1) * self.PAGE_SIZE >= total:
                return jobs
            if not items:
                raise SourceFetchError("SmartRecruiters : page vide avant la fin")
        raise SourceFetchError("SmartRecruiters : pagination incomplète (limite de sécurité)")
