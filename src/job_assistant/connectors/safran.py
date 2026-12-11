"""Extraction prudente des annonces publiques de Safran (aperçu, non exhaustif).

Ce connecteur ne requiert aucun cookie, authentification ni JavaScript. Son résultat
est partiel ; l'absence d'une offre n'implique jamais sa fermeture.
"""

from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.source_config import SourceDefinition

SAFRAN_URL = "https://www.safran-group.com/fr/offres?countries%5B0%5D=1002-france"


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            title = " ".join(" ".join(self._text).split())
            self.links.append((self._href, title))
            self._href = None
            self._text = []


def extract_safran_links(html: str) -> dict[str, tuple[str, str]]:
    parser = _Links()
    parser.feed(html)
    offers = {}
    for href, title in parser.links:
        url = urljoin("https://www.safran-group.com", href)
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "www.safran-group.com":
            continue
        # Les pages d'annonces contiennent un code numérique stable en dernier segment.
        parts = parsed.path.rstrip("/").split("/")
        if len(parts) < 6 or parts[:3] != ["", "fr", "offres"]:
            continue
        if not parts[-1].rsplit("-", 1)[-1].isdigit() or not title:
            continue
        offer_id = parts[-1].rsplit("-", 1)[-1]
        offers[offer_id] = (title, f"https://www.safran-group.com{parsed.path}")
    return offers


class SafranConnector:
    def __init__(self, source: SourceDefinition, client: httpx.AsyncClient):
        if source.provider != "safran_public" or source.board_identifier != "safran":
            raise ValueError("Source Safran invalide")
        self.source = source
        self.client = client

    async def fetch_jobs(self) -> list[RawJob]:
        try:
            response = await self.client.get(SAFRAN_URL)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SourceFetchError("Portail Safran indisponible") from exc
        if len(response.content) > 10_000_000:
            raise SourceFetchError("Réponse Safran trop volumineuse")
        source_html = response.content.decode("utf-8", errors="replace")
        links = extract_safran_links(source_html)
        if not links:
            raise SourceFetchError("Aucune annonce Safran reconnue : structure HTML modifiée ?")
        return [
            RawJob(
                source_id=self.source.id,
                external_id=job_id,
                payload={"title": title, "description": title, "url": url},
                source_payload=source_html,
                source_payload_kind="listing-html",
                source_payload_shared=True,
            )
            for job_id, (title, url) in links.items()
        ]
