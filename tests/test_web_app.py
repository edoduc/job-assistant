"""LOT 5 : vues HTML, classement, filtres et sécurité du suivi local."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.persistence.models import Base, CollectionRun, StoredJob
from job_assistant.web.app import create_app, safe_external_url

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'web.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    with Session(engine) as session, session.begin():
        offer = JobOffer(
            title="AI Engineer",
            company="Demo",
            description="Python et PyTorch",
            country_code="FR",
            remote_policy="HYBRID",
            contract_type="CDI",
            seniority="JUNIOR",
            source_id="demo",
            external_id="42",
            canonical_url="https://example.org/42",
        )
        session.add(
            StoredJob(
                source_id="demo",
                external_id="42",
                title=offer.title,
                company=offer.company,
                canonical_url=offer.canonical_url,
                status="OPEN",
                fingerprint="a" * 64,
                payload=offer.model_dump(mode="json"),
                first_seen_at=offer.first_seen_at,
                last_seen_at=offer.last_seen_at,
                missing_successful_runs=0,
            )
        )
        session.add(
            CollectionRun(
                started_at=offer.first_seen_at,
                finished_at=offer.last_seen_at,
                created=1,
                updated=0,
                unchanged=0,
                reopened=0,
                possibly_closed=0,
            )
        )
    app = create_app(engine=engine)
    with TestClient(app) as test_client:
        yield test_client, app, engine
    engine.dispose()


def test_dashboard_and_runs(client) -> None:
    http, _, _ = client
    response = http.get("/")
    assert response.status_code == 200
    assert "Annonces enregistrées" in response.text
    assert "Collectes récentes" in response.text
    assert "#1" in http.get("/runs").text


def test_job_list_filters(client) -> None:
    http, _, _ = client
    assert "AI Engineer" in http.get("/jobs").text
    assert "AI Engineer" in http.get("/jobs?title=Engineer").text
    assert "AI Engineer" not in http.get("/jobs?title=absent").text
    assert "AI Engineer" not in http.get("/jobs?rejected=true").text
    assert http.get("/jobs?page=0").status_code == 422
    assert http.get("/jobs?page_size=7").status_code == 422


def test_details_and_missing(client) -> None:
    http, _, _ = client
    page = http.get("/jobs/1")
    assert page.status_code == 200
    assert "Analyse de l'annonce" in page.text
    assert "Expérience demandée" in page.text
    assert "https://example.org/42" in page.text
    assert http.get("/jobs/999").status_code == 404


def test_ranking(client) -> None:
    http, _, _ = client
    response = http.get("/ranking?min_score=0")
    assert response.status_code == 200
    assert "AI Engineer" in response.text
    assert "Compétences reconnues" in response.text
    assert http.get("/ranking?min_score=101").status_code == 422
    assert http.get("/ranking?search=missing").status_code == 404


def test_favorite_and_rejection(client) -> None:
    http, app, engine = client
    token = app.state.csrf_token
    assert http.post("/jobs/1/favorite", data={"csrf_token": "bad"}).status_code == 403
    result = http.post("/jobs/1/favorite", data={"csrf_token": token}, follow_redirects=False)
    assert result.status_code == 303
    assert "AI Engineer" in http.get("/jobs?favorite=true").text
    assert "AI Engineer" in http.get("/jobs?favorite=false").text
    response = http.post("/jobs/1/reject", data={"csrf_token": token}, follow_redirects=False)
    assert response.status_code == 303
    assert "AI Engineer" not in http.get("/jobs").text
    assert "AI Engineer" in http.get("/jobs?rejected=true").text
    with Session(engine) as session:
        assert session.get(StoredJob, 1).status == "REJECTED"
    http.post("/jobs/1/restore", data={"csrf_token": token})
    assert "AI Engineer" in http.get("/jobs").text


def test_template_escapes_html_and_blocks_javascript_url(client) -> None:
    http, _, engine = client
    assert safe_external_url("javascript:alert(1)") is None
    assert safe_external_url("https://example.org/") == "https://example.org/"
    with Session(engine) as session, session.begin():
        item = session.get(StoredJob, 1)
        item.title = "<script>alert('oops')</script>"
        item.payload = {**item.payload, "title": item.title}
        item.canonical_url = "javascript:alert(1)"
    response = http.get("/jobs/1")
    assert "&lt;script&gt;" in response.text
    assert "<script>alert" not in response.text
    assert "Voir l'annonce originale" not in response.text


def test_missing_job_actions(client) -> None:
    http, app, _ = client
    for action in ("favorite", "reject", "restore"):
        result = http.post(f"/jobs/99/{action}", data={"csrf_token": app.state.csrf_token})
        assert result.status_code == 404


def test_untrusted_host_rejected(client) -> None:
    http, _, _ = client
    assert http.get("/", headers={"host": "attacker.example"}).status_code == 400


def test_favorite_ajax_does_not_redirect(client) -> None:
    http, app, engine = client
    response = http.post(
        "/jobs/1/favorite",
        data={"csrf_token": app.state.csrf_token},
        headers={"X-Requested-With": "XMLHttpRequest"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert response.json() == {"favorite": True}
    with Session(engine) as session:
        assert session.get(StoredJob, 1).favorite is True


def test_analysis_status_is_available_for_polling(client) -> None:
    http, _, engine = client
    from job_assistant.persistence.llm_analysis import claim, finish

    result = http.get("/jobs/1")
    assert result.status_code == 200
    assert http.get("/jobs/1/analysis-status").json()["status"] == "PENDING"
    task = claim(engine)
    assert task is not None
    assert http.get("/jobs/1/analysis-status").json()["status"] == "RUNNING"
    finish(engine, task[0], result={"missions": ["Develop Python"]})
    status = http.get("/jobs/1/analysis-status").json()
    assert status["status"] == "SUCCESS"
    assert isinstance(status["analysis_id"], int)
    assert http.get("/jobs/99/analysis-status").status_code == 404


def test_application_status_is_independent_and_persistent(client) -> None:
    http, app, engine = client
    token = app.state.csrf_token
    page = http.get("/jobs/1").text
    assert 'aria-pressed="false"' in page
    assert 'title="Marquer comme postulée"' in page
    assert 'class="offer-rejected-status"' not in page
    assert 'title="Non postulée"' in http.get("/jobs").text
    url = "/jobs/1/applied"
    assert http.post(url, data={"csrf_token": "bad", "applied": "true"}).status_code == 403
    assert http.post(url, data={"csrf_token": token, "applied": "invalid"}).status_code == 422
    assert (
        http.post("/jobs/99/applied", data={"csrf_token": token, "applied": "true"}).status_code
        == 404
    )
    with Session(engine) as session, session.begin():
        job = session.get(StoredJob, 1)
        # Generating a CV must not mark the job as applied.
        job.cv_generated_at = job.first_seen_at
    assert 'title="Non postulée"' in http.get("/jobs").text
    for attempt in range(2):
        result = http.post(
            url, data={"csrf_token": token, "applied": "true"}, follow_redirects=False
        )
        assert result.status_code == 303
        assert result.headers["location"] == "/jobs/1"
        with Session(engine) as session:
            job = session.get(StoredJob, 1)
            assert job.applied_at is not None
            assert job.status == "OPEN"
            if attempt == 0:
                applied_at = job.applied_at
            else:
                assert job.applied_at == applied_at
    assert 'title="Annuler le statut postulée"' in http.get("/jobs/1").text
    assert 'class="applied-indicator"' in http.get("/jobs").text
    http.post("/jobs/1/reject", data={"csrf_token": token})
    rejected = http.get("/jobs/1").text
    assert '<span class="offer-rejected-status">REJECTED</span>' in rejected
    assert 'href="/jobs?rejected=true">← Retour aux annonces' in rejected
    assert 'class="applied-indicator"' in http.get("/jobs?rejected=true").text
    http.post("/jobs/1/restore", data={"csrf_token": token})
    assert 'class="applied-indicator"' in http.get("/jobs").text
    http.post(url, data={"csrf_token": token, "applied": "false"})
    with Session(engine) as session:
        job = session.get(StoredJob, 1)
        assert job.applied_at is None
        assert job.cv_generated_at is not None
        assert job.status == "OPEN"
    assert 'title="Non postulée"' in http.get("/jobs").text


@pytest.mark.parametrize(
    "skills,aspirations,expected",
    [
        (80, 59, '<span class="score-high">80</span> / <span class="score-low">59</span>'),
        (60, 79, "<span>60</span> / <span>79</span>"),
        (0, 100, '<span class="score-low">0</span> / <span class="score-high">100</span>'),
        (None, None, '<span class="muted">—</span> / <span class="muted">—</span>'),
    ],
)
def test_listing_score_thresholds(client, skills, aspirations, expected) -> None:
    http, _, engine = client
    from job_assistant.persistence.llm_analysis import claim, finish

    http.get("/jobs/1")
    task = claim(engine)
    assert task is not None
    finish(engine, task[0], result={"skills_score": skills, "aspirations_score": aspirations})
    listing = http.get("/jobs").text
    assert expected in listing
    assert '<th class="applied-cell" title="Candidature envoyée">Post.</th>' in listing
    assert "<th>CV</th>" not in listing


def test_sort_applied_first(client) -> None:
    http, app, engine = client
    from job_assistant.persistence.models import now_utc

    with Session(engine) as session, session.begin():
        original = session.get(StoredJob, 1)
        payload = {**original.payload, "external_id": "43", "title": "Autre annonce"}
        session.add(
            StoredJob(
                source_id=original.source_id,
                external_id="43",
                title="Autre annonce",
                company=original.company,
                fingerprint="b" * 64,
                payload=payload,
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
            )
        )
    http.post("/jobs/1/applied", data={"csrf_token": app.state.csrf_token, "applied": "true"})
    listing = http.get("/jobs?sort=applied").text
    assert listing.index('href="/jobs/1"') < listing.index('href="/jobs/2"')
    recent = http.get("/jobs").text
    assert recent.index('href="/jobs/2"') < recent.index('href="/jobs/1"')


def test_application_header_in_browser(client) -> None:
    """Render real FastAPI HTML/CSS/JS and simulate form navigation in Chromium."""
    import os
    import shutil

    from job_assistant.persistence.llm_analysis import claim, finish

    playwright = pytest.importorskip("playwright.sync_api")
    executable = (
        os.getenv("CHROMIUM_EXECUTABLE")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not executable:
        pytest.skip("Chromium n'est pas installé")
    http, app, engine = client
    http.get("/jobs/1")
    task = claim(engine)
    assert task is not None
    finish(engine, task[0], result={"skills_score": 80, "aspirations_score": 59})
    with Session(engine) as session, session.begin():
        job = session.get(StoredJob, 1)
        job.source_payload = {"description": "Raw source example"}
        job.source_payload_kind = "json"
        job.payload = {**job.payload, "location_text": "Paris"}
        job.field_metadata = None
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})

            def render(path):
                nonlocal page
                import re

                html = http.get(path).text
                css_url = re.search(r'<link rel="stylesheet" href="([^"]+)"', html)[1]
                css = http.get(css_url).text
                html = re.sub(r'<link rel="stylesheet"[^>]*>', "", html)
                scripts = re.findall(r'<script src="([^"]+)" defer></script>', html)
                html = re.sub(r'<script src="[^"]+" defer></script>', "", html)
                # A fresh document avoids redeclaring top-level JS constants.
                viewport = page.viewport_size
                page.close()
                page = browser.new_page(viewport=viewport)
                page.set_content(html)
                page.add_style_tag(content=css)
                for url in dict.fromkeys(scripts):
                    page.add_script_tag(content=http.get(url).text)
                page.evaluate("""() => {
                    window.submitted = null;
                    document.addEventListener('submit', event => {
                        if (!event.target.classList.contains('offer-applied-form')) return;
                        event.preventDefault();
                        window.submitted = {
                            action: event.target.getAttribute('action'),
                            fields: Object.fromEntries(new FormData(event.target)),
                        };
                    });
                }""")

            def submit_application(name):
                page.get_by_role("button", name=name).click()
                submitted = page.evaluate("window.submitted")
                assert submitted is not None
                response = http.post(
                    submitted["action"], data=submitted["fields"], follow_redirects=False
                )
                assert response.status_code == 303
                render(response.headers["location"])

            render("/jobs/1")
            header = page.locator(".offer-header-actions")
            controls = header.locator("a, button")
            assert controls.count() == 4
            assert controls.nth(0).inner_text() == "← Retour aux annonces"
            assert controls.nth(2).inner_text().strip() == "Données brutes"
            assert page.locator(".offer-page-header h1").inner_text() == "AI Engineer"
            assert page.locator(".offer-page-header .muted").inner_text() == "Demo · Paris"
            assert page.locator(".offer-summary-grid > div").count() == 3
            styles = controls.evaluate_all("""els => els.map(el => {
                const rect = el.getBoundingClientRect();
                const style = getComputedStyle(el);
                return {y: rect.y, height: rect.height, background: style.backgroundColor,
                        border: style.borderColor, color: style.color};
            })""")
            assert len({(s["y"], s["height"], s["background"], s["border"]) for s in styles}) == 1
            assert styles[1]["color"] == "rgb(154, 163, 177)"
            assert styles[0]["background"] == "rgb(255, 255, 255)"
            assert (
                page.locator(".offer-summary-grid > div").evaluate_all(
                    "els => new Set(els.map(el => el.getBoundingClientRect().y)).size"
                )
                == 1
            )
            page.get_by_role("button", name="Données brutes").click()
            assert page.locator("#offer-preview").evaluate("el => el.open")
            assert page.locator("#offer-source-data").is_visible()
            assert "Raw source example" in page.locator("#offer-source-data").inner_text()
            page.locator("#offer-preview-close").click()
            submit_application("Marquer comme postulée")
            button = page.get_by_role("button", name="Annuler le statut postulée")
            assert button.get_attribute("aria-pressed") == "true"
            assert button.evaluate("el => getComputedStyle(el).color") == "rgb(33, 131, 61)"
            render(page.get_by_role("link", name="Retour aux annonces").get_attribute("href"))
            assert page.locator(".applied-indicator").count() == 1
            assert (
                page.locator(".score-high").evaluate("el => getComputedStyle(el).color")
                == "rgb(33, 131, 61)"
            )
            assert (
                page.locator(".score-low").evaluate("el => getComputedStyle(el).color")
                == "rgb(180, 35, 24)"
            )
            http.post("/jobs/1/reject", data={"csrf_token": app.state.csrf_token})
            render("/jobs/1")
            rejected = page.locator(".offer-rejected-status")
            assert rejected.inner_text() == "REJECTED"
            assert rejected.evaluate("el => getComputedStyle(el).color") == "rgb(180, 35, 24)"
            assert (
                abs(
                    rejected.bounding_box()["x"]
                    + rejected.bounding_box()["width"]
                    - page.locator(".offer-header-actions").bounding_box()["x"]
                    - page.locator(".offer-header-actions").bounding_box()["width"]
                )
                < 1
            )
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            submit_application("Annuler le statut postulée")
            assert page.get_by_role("button", name="Marquer comme postulée").is_visible()
        finally:
            browser.close()
