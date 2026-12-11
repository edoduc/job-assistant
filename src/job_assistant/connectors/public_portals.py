"""Prévisualisation prudente des pages publiques SII et GE Vernova.

Aucune API privée, cookie ou contournement anti-bot. Les pages HTML ne sont
pas exhaustives : leurs résultats ne déclenchent jamais de fermeture d'offre.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.source_config import SourceDefinition

PORTALS = {
    "groupe_sii": ("sii-group.com", "https://sii-group.com/fr-FR/join-us"),
    "ge_vernova": ("careers.gevernova.com", "https://careers.gevernova.com/fr/postes"),
}

_TARGET = re.compile(
    r"\b(?:AI|IA|ML|MLOps|Data Scien\w*|Machine Learning|Deep Learning|"
    r"Computer Vision|Vision par ordinateur|Intelligence artificielle)\b",
    re.IGNORECASE,
)
_SII_PATH = re.compile(r"^/fr-FR/offers/(?:[a-zA-Z0-9%_-]+/)?[a-zA-Z0-9%_-]+/?$")
_VERNOVA_PATH = re.compile(r"^/(?:fr/)?[^/?#]+/job/(R\d+)/?$")


class _Anchors(HTMLParser):
    """Extrait les ancres et leur texte, y compris les titres imbriqués."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and self._href is None:
            self._href = dict(attrs).get("href")
            self._parts = []

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_data(self, data):
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if self._href is None:
            return
        if tag == "a":
            self.links.append((self._href, " ".join(" ".join(self._parts).split())))
            self._href = None
            self._parts = []


def extract_portal_links(html: str, identifier: str) -> dict[str, tuple[str, str]]:
    if identifier not in PORTALS:
        raise ValueError("Portail non autorisé")
    hostname, root = PORTALS[identifier]
    parser = _Anchors()
    parser.feed(html)
    jobs: dict[str, tuple[str, str]] = {}
    for href, title in parser.links:
        url = urljoin(root, href)
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != hostname:
            continue
        if parsed.username or parsed.password or parsed.port:
            continue
        if identifier == "groupe_sii":
            if not _SII_PATH.fullmatch(parsed.path):
                continue
            identity = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        else:
            match = _VERNOVA_PATH.fullmatch(parsed.path)
            if match is None:
                continue
            identity = match.group(1)
        if not title or len(title) > 300:
            continue
        jobs[identity] = (title, f"https://{hostname}{parsed.path}")
    return jobs


class PublicPortalConnector:
    """Deux pages maximum par portail, détails uniquement pour titres IA/Data."""

    MAX_PAGES = 2

    def __init__(self, source: SourceDefinition, client: httpx.AsyncClient):
        if source.provider != "public_portal" or source.board_identifier not in PORTALS:
            raise ValueError("Portail public non autorisé")
        if source.id != source.board_identifier:
            raise ValueError("Identifiant de source incohérent")
        self.source = source
        self.client = client

    async def _get_html(self, url: str) -> str:
        hostname = PORTALS[self.source.board_identifier][0]
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != hostname:
            raise SourceFetchError("Hôte de fiche d'emploi inattendu")
        try:
            response = await self.client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SourceFetchError(
                f"{self.source.id} : portail inaccessible ({type(exc).__name__})"
            ) from exc
        if len(response.content) > 5_000_000:
            raise SourceFetchError("Page HTML trop volumineuse")
        if "html" not in response.headers.get("content-type", "text/html").lower():
            raise SourceFetchError("Réponse non HTML")
        return response.text

    async def fetch_jobs(self) -> list[RawJob]:
        _, root = PORTALS[self.source.board_identifier]
        links: dict[str, tuple[str, str, str]] = {}
        for page in range(self.MAX_PAGES):
            if self.source.board_identifier == "groupe_sii":
                url = root if page == 0 else f"{root}?page={page}"
            else:
                url = root if page == 0 else f"{root}/page/{page + 1}"
            body = await self._get_html(url)
            found = extract_portal_links(body, self.source.board_identifier)
            if page == 0 and not found:
                raise SourceFetchError(
                    f"{self.source.id} : aucune fiche reconnue ; structure ou accès à vérifier"
                )
            links.update(
                {
                    identity: (title, offer_url, body)
                    for identity, (title, offer_url) in found.items()
                }
            )
            if not found:
                break
        jobs: list[RawJob] = []
        for external_id, (title, url, listing_html) in links.items():
            description = title
            source_payload = listing_html
            source_payload_kind = "listing-html"
            source_payload_shared = True
            if _TARGET.search(title):
                # La fiche elle-même est récupérée pour améliorer le matching.
                # L'échec d'un détail met la source en erreur, jamais en succès partiel.
                from job_assistant.ingestion.normalize import clean_text

                source_payload = await self._get_html(url)
                description = clean_text(source_payload) or title
                source_payload_kind = "html"
                source_payload_shared = False
            jobs.append(
                RawJob(
                    source_id=self.source.id,
                    external_id=external_id,
                    payload={"title": title, "description": description, "url": url},
                    source_payload=source_payload,
                    source_payload_kind=source_payload_kind,
                    source_payload_shared=source_payload_shared,
                )
            )
        return jobs
