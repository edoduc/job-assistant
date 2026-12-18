"""Import volontaire d'une annonce depuis une URL HTTPS publique.

Aucun contournement anti-bot : si le site refuse l'accès ou ne fournit pas une
fiche identifiable, l'import échoue clairement. Ce module n'enregistre rien.
"""

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit

import httpx

from job_assistant.domain.enums import SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.experience import extract_experience, seniority_from_experience
from job_assistant.ingestion.extraction import (
    contract_from_text,
    remote_from_text,
    seniority_from_title,
)
from job_assistant.ingestion.normalize import clean_text
from job_assistant.ingestion.salary import salary_fields

_MAX_HTML_BYTES = 1_000_000
_MAX_DESCRIPTION = 30_000


class ImportError(Exception):
    """Une URL ne permet pas d'extraire une offre d'emploi fiable."""


@dataclass(frozen=True)
class ImportedOffer:
    offer: JobOffer
    source_payload_kind: str
    source_payload: object


def _public_addresses(host: str) -> list[str]:
    """Reject every non-public DNS answer, including IPv4-mapped IPv6 addresses."""
    try:
        answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = []
        for answer in answers:
            address = ipaddress.ip_address(answer[4][0])
            checked = address
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
                checked = address.ipv4_mapped
            if (
                not checked.is_global or checked.is_multicast or checked.is_reserved
                or checked.is_loopback or checked.is_link_local or checked.is_unspecified
            ):
                raise ImportError("L'adresse doit pointer uniquement vers des IP publiques")
            addresses.append(str(address))
        if not addresses:
            raise ImportError("Aucune adresse publique trouvée")
        return list(dict.fromkeys(addresses))
    except (ValueError, socket.gaierror, UnicodeError, OverflowError) as exc:
        raise ImportError("Domaine ou adresse non valide") from exc


class _PublicOnlyTransport(httpx.AsyncHTTPTransport):
    """Connect to the checked IP, preserving the original HTTPS identity (Host/SNI)."""

    def __init__(self) -> None:
        # Never reuse a TLS connection established for a different hostname on the same IP.
        super().__init__(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.raw_host.decode("ascii")
        addresses = await asyncio.to_thread(_public_addresses, host)
        last_error: httpx.ConnectError | httpx.ConnectTimeout | None = None
        for address in addresses:
            pinned = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=request.headers,
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                return await super().handle_async_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise ImportError("Aucune adresse publique trouvée")


def validate_public_url(url: str) -> str:
    """N'autoriser que HTTPS/443 sur des hôtes DNS publics, sans identifiants."""
    if len(url) > 2048 or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ImportError("URL invalide ou trop longue")
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.port not in (None, 443)
            or parts.fragment
        ):
            raise ImportError("Utiliser une URL HTTPS publique sans identifiants ni fragment")
        host = parts.hostname.rstrip(".")
        if not host or "." not in host or host.endswith((".local", ".internal", ".localhost")):
            raise ImportError("Hôte non public")
        _public_addresses(host)
        return urlunsplit(("https", parts.netloc.lower(), parts.path or "/", parts.query, ""))
    except (ValueError, socket.gaierror, UnicodeError, OverflowError) as exc:
        raise ImportError("Domaine ou adresse non valide") from exc


class _JobPage(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.headings: list[str] = []
        self.body_text: list[str] = []
        self._script = False
        self.structured_scripts: list[str] = []
        self._structured_parts: list[str] = []
        self._skip = 0
        self._heading = False
        self._heading_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta":
            name = (values.get("property") or values.get("name") or "").lower()
            content = values.get("content") or ""
            if name and content:
                self.meta.setdefault(name, content)
        elif tag == "script":
            self._script = (values.get("type") or "").lower().strip() == "application/ld+json"
            if self._script:
                self._structured_parts = []
            if not self._script:
                self._skip += 1
        elif tag in {"style", "nav", "footer", "header"}:
            self._skip += 1
        elif tag == "h1" and not self._skip:
            self._heading = True
            self._heading_parts = []
        elif tag in {"p", "li", "h2", "h3"} and not self._skip:
            self.body_text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            if self._script:
                self.structured_scripts.append("".join(self._structured_parts))
                self._script = False
            elif self._skip:
                self._skip -= 1
        elif tag in {"style", "nav", "footer", "header"} and self._skip:
            self._skip -= 1
        elif tag == "h1" and self._heading:
            self.headings.append(clean_text(" ".join(self._heading_parts)))
            self._heading = False

    def handle_data(self, data: str) -> None:
        if self._script:
            self._structured_parts.append(data)
            return
        if not self._skip:
            if self._heading:
                self._heading_parts.append(data)
            self.body_text.append(data)


def _jobposting(data: object) -> dict | None:
    if isinstance(data, list):
        for item in data:
            found = _jobposting(item)
            if found:
                return found
    if isinstance(data, dict):
        kind = data.get("@type", "")
        types = kind if isinstance(kind, list) else [kind]
        if any(isinstance(t, str) and t.lower() == "jobposting" for t in types):
            return data
        for key in ("@graph", "mainEntity", "itemListElement"):
            found = _jobposting(data.get(key))
            if found:
                return found
    return None


def extract_html_offer(html: str, url: str) -> JobOffer:
    """Priorité aux données structurées JobPosting, puis aux métadonnées HTML."""
    parser = _JobPage()
    parser.feed(html)
    structured = None
    # HTMLParser gère les attributs quel que soit leur ordre ou leurs guillemets.
    for script in parser.structured_scripts:
        try:
            structured = _jobposting(json.loads(script.strip()))
        except (ValueError, TypeError):
            continue
        if structured:
            break
    structured = structured or {}
    title = (
        clean_text(structured.get("title") or structured.get("name") or "")
        or clean_text(parser.meta.get("og:title", "") or parser.meta.get("twitter:title", ""))
        or next((s for s in parser.headings if s), "")
    )
    employer = structured.get("hiringOrganization") or {}
    if isinstance(employer, list):
        employer = employer[0] if employer else {}
    if not isinstance(employer, dict):
        employer = {}
    company = clean_text(employer.get("name") or "") or clean_text(
        parser.meta.get("og:site_name", "")
    )
    description = clean_text(structured.get("description") or "")
    if not description:
        # Meta description seule est souvent un texte SEO : exiger du contenu de page.
        description = clean_text(" ".join(parser.body_text))[:_MAX_DESCRIPTION]
    if len(description) < 80 and structured:
        # Une description courte dans les données structurées n'est pas forcément
        # complète ; tenter également le texte affiché dans la page.
        body = clean_text(" ".join(parser.body_text))
        if len(body) > len(description):
            description = body[:_MAX_DESCRIPTION]
    if len(title) < 5 or len(description) < 80:
        raise ImportError("Cette page ne fournit pas une fiche d'offre suffisamment détaillée")
    if not company:
        company = "Entreprise à vérifier"
    location = structured.get("jobLocation") or {}
    if isinstance(location, list):
        location = location[0] if location else {}
    address = location.get("address") or {} if isinstance(location, dict) else {}
    if isinstance(address, str):
        location_text = address
    elif isinstance(address, dict):
        location_text = ", ".join(
            str(address.get(k) or "")
            for k in ("addressLocality", "addressRegion", "addressCountry")
        ).strip(", ")
    else:
        location_text = ""
    country = None
    if isinstance(address, dict):
        code = str(address.get("addressCountry") or "").upper()
        if code in {"FR", "FRANCE"}:
            country = "FR"
    employment = structured.get("employmentType") or ""
    if isinstance(employment, list):
        employment = " ".join(str(v) for v in employment)
    contract = contract_from_text(f"{title} {employment} {description}")
    remote = remote_from_text(f"{location_text} {description}")
    seniority = seniority_from_title(title)
    requirements = extract_experience(description)
    if seniority.value == SeniorityLevel.UNKNOWN:
        inferred, _ = seniority_from_experience(requirements)
        seniority = type(seniority)(inferred, "description")
    return JobOffer(
        title=title[:500],
        company=company[:300],
        description=description,
        **salary_fields(description),
        location_text=location_text or None,
        country_code=country,
        contract_type=contract.value,
        remote_policy=remote.value,
        seniority=seniority.value,
        experience_requirements=[
            {
                "min_years": r.min_years,
                "max_years": r.max_years,
                "mandatory": r.mandatory,
                "evidence": r.evidence,
            }
            for r in requirements
        ],
        extraction_method="manual_url",
        canonical_url=url,
        source_id="manual",
        external_id=hashlib.sha256(url.encode("utf-8")).hexdigest(),
    )


def _public_ats_api(url: str) -> tuple[str, str] | None:
    """URL d'API déterministe pour quelques ATS publiant une API officielle.

    Aucun segment libre du chemin fourni n'est utilisé sans validation stricte.
    Les domaines cibles sont fixes ; jamais une URL fournie par un site tiers.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path
    if host == "jobs.smartrecruiters.com":
        found = re.fullmatch(r"/([A-Za-z0-9_-]{1,100})/(\d{8,20})(?:-[^/]*)?/?", path)
        if found:
            company, job_id = found.groups()
            return (
                f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job_id}",
                "smartrecruiters",
            )
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        found = re.fullmatch(
            r"/([A-Za-z0-9_-]{1,100})/jobs/(\d{4,20})/?",
            path,
        )
        if found:
            board, job_id = found.groups()
            return (
                f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?content=true",
                "greenhouse",
            )
    if host == "jobs.lever.co":
        found = re.fullmatch(
            r"/([A-Za-z0-9_-]{1,100})/([a-fA-F0-9-]{32,40})/?",
            path,
        )
        if found:
            company, job_id = found.groups()
            return (
                f"https://api.lever.co/v0/postings/{company}/{job_id}?mode=json",
                "lever",
            )
    return None


def _ats_offer(data: object, provider: str, original: str) -> JobOffer:
    """Adapter un détail d'API officiel en fiche manuelle (sans créer de source ATS)."""
    if not isinstance(data, dict):
        raise ImportError("L'API ne renvoie pas une fiche d'annonce")
    if provider == "smartrecruiters":
        title = clean_text(data.get("name"))
        employer = data.get("company") or {}
        company = clean_text(employer.get("name")) if isinstance(employer, dict) else ""
        sections = (data.get("jobAd") or {}).get("sections") or {}
        desc = (
            " ".join(
                clean_text(section.get("text"))
                for section in sections.values()
                if isinstance(section, dict)
            )
            if isinstance(sections, dict)
            else ""
        )
        loc = data.get("location") or {}
        location = clean_text(loc.get("fullLocation")) if isinstance(loc, dict) else ""
    elif provider == "greenhouse":
        title = clean_text(data.get("title"))
        company = clean_text(urlsplit(original).path.split("/")[1])
        desc = clean_text(data.get("content"))
        loc = data.get("location") or {}
        location = clean_text(loc.get("name")) if isinstance(loc, dict) else ""
    elif provider == "lever":
        title = clean_text(data.get("text"))
        company = clean_text(urlsplit(original).path.split("/")[1])
        desc = clean_text(data.get("descriptionPlain") or data.get("description"))
        if not desc:
            desc = clean_text(data.get("additionalPlain") or data.get("additional"))
        categories = data.get("categories") or {}
        location = clean_text(categories.get("location")) if isinstance(categories, dict) else ""
    else:
        raise ImportError("Fournisseur d'API non reconnu")
    if len(title) < 5 or len(desc) < 80:
        raise ImportError("La fiche publiée par l'API est incomplète")
    return build_pasted_offer(
        original,
        title=title,
        company=company or "Entreprise à vérifier",
        description=desc[:_MAX_DESCRIPTION],
        location=location,
    ).model_copy(update={"extraction_method": f"manual_api_{provider}"})


async def _limited_body(response: httpx.Response) -> bytes:
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > _MAX_HTML_BYTES:
            raise ImportError("Page trop volumineuse")
        data.extend(chunk)
    return bytes(data)


async def _read_ats_offer(client: httpx.AsyncClient, url: str) -> ImportedOffer | None:
    match = _public_ats_api(url)
    if match is None:
        return None
    api_url, provider = match
    try:
        async with client.stream(
            "GET", api_url, headers={"Accept": "application/json"}
        ) as response:
            if response.status_code != 200:
                return None
            if "json" not in response.headers.get("content-type", "").lower():
                return None
            source_payload = json.loads(await _limited_body(response))
        return ImportedOffer(
            _ats_offer(source_payload, provider, url),
            "json",
            source_payload,
        )
    except (httpx.HTTPError, ValueError, TypeError, ImportError):
        # Un échec de l'API n'empêche pas l'analyse HTML standard ni la saisie.
        return None


async def read_offer_url_with_source(url: str) -> ImportedOffer:
    normalized = validate_public_url(url)
    async with httpx.AsyncClient(
        timeout=15.0, follow_redirects=False, trust_env=False, transport=_PublicOnlyTransport()
    ) as client:
        ats_offer = await _read_ats_offer(client, normalized)
        if ats_offer is not None:
            return ats_offer
        try:
            async with client.stream(
                "GET",
                normalized,
                headers={
                    "Accept": "text/html",
                    "User-Agent": "JobAssistantPersonal/0.7 (manual import)",
                },
            ) as response:
                if response.is_redirect:
                    raise ImportError("Page redirigée : fournir l'URL finale officielle")
                if response.status_code != 200:
                    site = (urlsplit(normalized).hostname or "").removeprefix("www.")
                    raise ImportError(
                        f"Le site {site} refuse l'accès (HTTP {response.status_code})"
                    )
                if "text/html" not in response.headers.get("content-type", "").lower():
                    raise ImportError("Le lien ne renvoie pas une page HTML")
                data = await _limited_body(response)
        except httpx.HTTPError as exc:
            raise ImportError(f"Page inaccessible : {type(exc).__name__}") from exc
    source_payload = data.decode("utf-8", errors="replace")
    return ImportedOffer(extract_html_offer(source_payload, normalized), "html", source_payload)


async def read_offer_url(url: str) -> JobOffer:
    """API rétrocompatible ne renvoyant que l'offre normalisée."""
    return (await read_offer_url_with_source(url)).offer


def build_pasted_offer(
    url: str,
    *,
    title: str,
    company: str,
    description: str,
    location: str = "",
) -> JobOffer:
    """Construire une fiche depuis un texte fourni par l'utilisateur, sans accès réseau HTTP.

    L'URL reste vérifiée contre les cibles internes : aucune requête vers la page
    n'est toutefois effectuée dans ce mode.
    """
    normalized = validate_public_url(url) if url else None
    title = clean_text(title)
    company = clean_text(company)
    description = clean_text(description)
    location = clean_text(location)
    title = "Intitulé non renseigné" if title in {"", "-"} else title
    company = "Entreprise non renseignée" if company in {"", "-"} else company
    location = "" if location == "-" else location
    if not (5 <= len(title) <= 500):
        raise ImportError("Le titre doit comporter entre 5 et 500 caractères")
    if not (2 <= len(company) <= 300):
        raise ImportError("Le nom de l'entreprise doit comporter entre 2 et 300 caractères")
    if not (80 <= len(description) <= _MAX_DESCRIPTION):
        raise ImportError("Collez au moins 80 caractères de description (maximum 30 000)")
    requirements = extract_experience(description)
    seniority = seniority_from_title(title)
    if seniority.value == SeniorityLevel.UNKNOWN:
        inferred, _evidence = seniority_from_experience(requirements)
        seniority = type(seniority)(inferred, "description")
    return JobOffer(
        title=title,
        company=company,
        description=description,
        **salary_fields(description),
        location_text=location or None,
        contract_type=contract_from_text(title + " " + description).value,
        remote_policy=remote_from_text(location + " " + description).value,
        seniority=seniority.value,
        experience_requirements=[
            {
                "min_years": r.min_years,
                "max_years": r.max_years,
                "mandatory": r.mandatory,
                "evidence": r.evidence,
            }
            for r in requirements
        ],
        extraction_method="manual_paste",
        canonical_url=normalized,
        source_id="manual",
        external_id=hashlib.sha256(
            (
                normalized
                or json.dumps([title, company, location, description], ensure_ascii=False)
            ).encode()
        ).hexdigest(),
    )
