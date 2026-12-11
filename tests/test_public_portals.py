"""Tests locaux : deux nouveaux portails, jamais de fermetures depuis un aperçu."""

import asyncio

import httpx
import pytest

from job_assistant.connectors.http import SourceFetchError
from job_assistant.connectors.public_portals import PublicPortalConnector, extract_portal_links
from job_assistant.connectors.source_config import SourceDefinition, SourcesConfig
from job_assistant.ingestion.normalize import normalize_job
from job_assistant.ingestion.pipeline import collect


def source(name):
    return SourceDefinition(
        id=name,
        organization=name,
        board_identifier=name,
        provider="public_portal",
        enabled=True,
        country="FR",
    )


SII = """<html><a href="/fr-FR/offers/data-engineer-fh"><h3>Data Engineer (F/H)</h3></a>
<a href="https://evil.example/fr-FR/offers/bad">Data Scientist</a>
<a href="/fr-FR/offers/stage-ingenieur-ia"><span>Stage Ingénieur IA</span></a></html>"""
GE = """<a href="/fr/ai-engineer/job/R5051916"><h3>AI Engineer</h3></a>
<a href="/fr/data-scientist/job/R5056280">Data Scientist</a>"""


def test_link_extraction_whitelisted_and_ids():
    s = extract_portal_links(SII, "groupe_sii")
    assert set(s) == {"data-engineer-fh", "stage-ingenieur-ia"}
    g = extract_portal_links(GE, "ge_vernova")
    assert set(g) == {"R5051916", "R5056280"}
    assert all(url.startswith("https://careers.gevernova.com/") for _, url in g.values())


def test_unknown_portal_rejected():
    with pytest.raises(ValueError):
        PublicPortalConnector(
            source("groupe_sii").model_copy(update={"board_identifier": "unknown"}),
            httpx.AsyncClient(),
        )


@pytest.mark.parametrize(
    "name,html,count",
    [
        ("groupe_sii", SII, 2),
        ("ge_vernova", GE, 2),
    ],
)
def test_portal_collects_and_normalizes(name, html, count):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if "page=" in str(request.url) or "/page/2" in str(request.url):
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<html></html>")
        if "/offers/" in request.url.path or "/job/" in request.url.path:
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html><p>CDI. Python, machine learning.</p></html>",
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            jobs = await PublicPortalConnector(source(name), client).fetch_jobs()
        assert len(jobs) == count
        assert all(job.source_payload_kind in {"listing-html", "html"} for job in jobs)
        assert all(job.source_payload for job in jobs)
        offer = normalize_job(jobs[0], source(name))
        assert offer.title
        assert offer.country_code is None
        assert all(j.source_id == name for j in jobs)
        assert len(calls) >= 3

    asyncio.run(run())


def test_portal_rejects_403_and_unexpected_html():
    async def run(code, body):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(code, text=body))
        ) as client:
            with pytest.raises(SourceFetchError):
                await PublicPortalConnector(source("groupe_sii"), client).fetch_jobs()

    asyncio.run(run(403, "Access denied"))
    asyncio.run(run(200, "<html>Captcha</html>"))


def test_pipeline_marks_public_portal_partial(monkeypatch):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        def handler(request):
            if "/offers/" in request.url.path:
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    text="<p>Machine learning engineer</p>",
                )
            return httpx.Response(200, headers={"content-type": "text/html"}, text=SII)

        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr("job_assistant.ingestion.pipeline.httpx.AsyncClient", factory)
    result = asyncio.run(collect(SourcesConfig(sources=[source("groupe_sii")])))
    assert result.partial_sources == {"groupe_sii"}
    assert result.counts["groupe_sii"] >= 1


def test_naval_group_talentsoft_rss_is_validated():
    from job_assistant.connectors.talentsoft_rss import TalentsoftRSSConnector

    feed = b"""<?xml version="1.0"?><rss><channel><item>
    <guid>naval-10</guid><title>Data Scientist</title>
    <link>https://dcns-recrute.talent-soft.com/offre-de-emploi/emploi-data-scientist_10.aspx</link>
    <description>Machine learning et Python</description>
    </item></channel></rss>"""
    naval = SourceDefinition(
        id="naval_group",
        provider="talentsoft_rss",
        organization="Naval Group",
        board_identifier="naval_group",
        enabled=True,
    )

    async def run():
        def handler(request):
            assert request.url.host == "dcns-recrute.talent-soft.com"
            return httpx.Response(200, content=feed)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            jobs = await TalentsoftRSSConnector(naval, client).fetch_jobs()
        assert len(jobs) == 1
        assert normalize_job(jobs[0], naval).company == "Naval Group"
        assert jobs[0].source_payload_kind == "rss-xml-feed"
        assert jobs[0].source_payload_shared is True
        assert "<item>" in jobs[0].source_payload

    asyncio.run(run())


def test_sii_real_sector_path_and_rejects_unknown_paths():
    html = """<a href="/fr-FR/offers/aeronautique-spatial-et-defense/stage-ingenieur-ia-fh">
    Stage Ingénieur IA (F/H)</a>
    <a href="/fr-FR/offers/ingenieur-ia-automatisation?source=external">
    Ingénieur IA & Automatisation</a>
    <a href="/fr-FR/offers/one/two/three">Too deep</a>
    <a href="https://evil.example/fr-FR/offers/ia">Evil</a>"""
    matches = extract_portal_links(html, "groupe_sii")
    assert set(matches) == {"stage-ingenieur-ia-fh", "ingenieur-ia-automatisation"}
    assert all(u.startswith("https://sii-group.com/fr-FR/offers/") for _, u in matches.values())


def test_naval_rss_accepts_relative_and_http_offer_urls_and_skips_bad_links():
    from job_assistant.connectors.talentsoft_rss import TalentsoftRSSConnector

    feed = b"""<rss><channel>
    <item><guid>naval-1</guid><title>Data Scientist</title>
    <link>http://dcns-recrute.talent-soft.com/offre-de-emploi/emploi-data-scientist_1.aspx</link>
    </item>
    <item><guid>naval-2</guid><title>AI Engineer</title>
    <link>/offre-de-emploi/emploi-ai-engineer_2.aspx</link></item>
    <item><guid>naval-bad</guid><title>Bad</title>
    <link>https://malicious.example/offre-de-emploi/bad.aspx</link></item>
    </channel></rss>"""
    naval = SourceDefinition(
        id="naval_group",
        provider="talentsoft_rss",
        organization="Naval Group",
        board_identifier="naval_group",
        enabled=True,
    )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=feed))
        ) as client:
            jobs = await TalentsoftRSSConnector(naval, client).fetch_jobs()
        assert len(jobs) == 2
        assert {j.external_id for j in jobs} == {"naval-1", "naval-2"}
        assert all(
            j.payload["url"].startswith("https://dcns-recrute.talent-soft.com/offre-de-emploi/")
            for j in jobs
        )

    asyncio.run(run())


def test_naval_group_real_rss_urls_without_guid_and_rejects_external_hosts():
    """Cas réel observé : RSS Talentsoft, fiches sur naval-group.com, sans GUID."""
    from job_assistant.connectors.talentsoft_rss import TalentsoftRSSConnector

    feed = b"""<rss><channel>
    <item><title>P2026-001815-1 - CDD - Technicien de maintenance - H/F</title>
    <link>https://www.naval-group.com/fr/talents/offer/P2026-001815-1</link>
    </item>
    <item><title>P2017-001991-2 - CDI - Preparateur maintenance</title>
    <link>https://www.naval-group.com/fr/talents/offer/P2017-001991-2</link>
    </item>
    <item><title>Entree dupliquee</title>
    <link>https://www.naval-group.com/fr/talents/offer/P2026-001815-1?LCID=1036</link>
    </item>
    <item><title>Hote externe</title>
    <link>https://evil.example/fr/talents/offer/P2026-001815-1</link>
    </item>
    <item><title>Fausse page</title>
    <link>https://www.naval-group.com/fr/talents/offer/not-a-job</link>
    </item>
    </channel></rss>"""
    naval = SourceDefinition(
        id="naval_group",
        provider="talentsoft_rss",
        organization="Naval Group",
        board_identifier="naval_group",
        enabled=True,
    )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=feed))
        ) as client:
            jobs = await TalentsoftRSSConnector(naval, client).fetch_jobs()
        assert len(jobs) == 2
        assert {job.external_id for job in jobs} == {"P2026-001815-1", "P2017-001991-2"}
        assert all(
            job.payload["url"].startswith("https://www.naval-group.com/fr/talents/offer/")
            for job in jobs
        )

    asyncio.run(run())
