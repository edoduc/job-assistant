"""Flux RSS publics Talentsoft : liste incrémentale, jamais un inventaire exhaustif.

URLs figées et documentées : aucune URL arbitraire fournie par la configuration.
"""

import re
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, urlunparse
from xml.etree import ElementTree

import httpx

from job_assistant.connectors.base import RawJob
from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.source_config import SourceDefinition

FEEDS = {
    "akkodis": (
        "https://talentsoft.akka-technologies.com/handlers/offerRss.ashx?Rss_Country=79&lcid=1036"
    ),
    "dassault_aviation": (
        "https://dassault-aviation-cand.talent-soft.com/handlers/offerRss.ashx?LCID=1036"
    ),
    "naval_group": ("https://dcns-recrute.talent-soft.com/handlers/offerRss.ashx?LCID=1036"),
}


# Les liens Naval Group présents dans son RSS Talentsoft pointent vers
# www.naval-group.com, pas vers le serveur qui publie le flux.
_NAVAL_OFFER_PATH = re.compile(r"/fr/talents/offer/(P[0-9]{4}-[0-9]{6}-[0-9]+)", re.I)


def _safe_job_url(link: str, feed: str, *, naval_group: bool = False) -> str | None:
    """Valide les destinations de fiches, sans accepter de domaine arbitraire.

    Talentsoft : uniquement le domaine du flux et les chemins de fiches connus.
    Naval Group : également www.naval-group.com/fr/talents/offer/PYYYY-NNNNNN-N.
    """
    if not link.strip():
        return None
    url = urljoin(feed, link.strip())
    parsed = urlparse(url)
    host = urlparse(feed).hostname
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
    ):
        return None
    if parsed.hostname == host:
        if not parsed.path.lower().startswith("/offre-de-emploi/"):
            return None
    elif naval_group and parsed.hostname == "www.naval-group.com":
        if not _NAVAL_OFFER_PATH.fullmatch(parsed.path):
            return None
    else:
        return None
    return urlunparse(parsed._replace(scheme="https", fragment=""))


def _external_id(item: ElementTree.Element, url: str, *, naval_group: bool) -> str:
    """L'ID de fiche Naval Group reste stable même sans GUID RSS."""
    if naval_group:
        match = _NAVAL_OFFER_PATH.fullmatch(urlparse(url).path)
        if match:
            return match.group(1).upper()
    return (item.findtext("guid") or url).strip()


class TalentsoftRSSConnector:
    def __init__(self, source: SourceDefinition, client: httpx.AsyncClient):
        if source.provider != "talentsoft_rss" or source.board_identifier not in FEEDS:
            raise ValueError("Flux Talentsoft inconnu ou non autorisé")
        self.source = source
        self.client = client

    async def fetch_jobs(self) -> list[RawJob]:
        feed = FEEDS[self.source.board_identifier]
        naval_group = self.source.board_identifier == "naval_group"
        try:
            response = await self.client.get(feed)
            response.raise_for_status()
            if len(response.content) > 5_000_000:
                raise SourceFetchError("Flux RSS trop volumineux")
            root = ElementTree.fromstring(response.content)
        except (httpx.HTTPError, ElementTree.ParseError) as exc:
            raise SourceFetchError("Flux Talentsoft inaccessible ou XML invalide") from exc
        if root.tag != "rss" or root.find("channel") is None:
            raise SourceFetchError("Réponse Talentsoft inattendue (RSS requis)")
        items = root.findall("./channel/item")
        jobs: list[RawJob] = []
        seen: set[str] = set()
        invalid_count = 0
        for item in items:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            url = _safe_job_url(link, feed, naval_group=naval_group)
            guid = _external_id(item, url, naval_group=naval_group) if url else ""
            if not title or not guid or url is None:
                invalid_count += 1
                continue
            dedupe_key = guid if naval_group else url
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            description = (item.findtext("description") or title).strip()
            published = item.findtext("pubDate")
            published_iso = None
            if published:
                try:
                    published_iso = parsedate_to_datetime(published).isoformat()
                except (ValueError, TypeError, IndexError):
                    pass
            jobs.append(
                RawJob(
                    source_id=self.source.id,
                    external_id=guid,
                    payload={
                        "title": title,
                        "description": description,
                        "url": url,
                        "published": published_iso,
                    },
                    source_payload=response.content.decode("utf-8", errors="replace"),
                    source_payload_kind="rss-xml-feed",
                    source_payload_shared=True,
                )
            )
        if items and not jobs:
            raise SourceFetchError(
                f"Flux Talentsoft : aucune annonce valide sur {len(items)} entrée(s) "
                f"({invalid_count} lien(s) ou titre(s) invalides)"
            )
        return jobs
