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
