"""Métadonnées compactes : extraction, formulaires, persistance et anciennes offres."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from job_assistant import __version__
from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.experience import extract_experience
from job_assistant.ingestion.extraction import contract_from_text, remote_from_text
from job_assistant.ingestion.field_values import city_name, remote_days_from_text
from job_assistant.persistence.job_metadata import display_offer_metadata, merge_analysis_fields
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.persistence.repository import save_manual_job
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def job(**updates):
    return JobOffer(
        title="AI Engineer",
        company="Exemple",
        description="Développement de logiciels.",
        source_id="manual",
        external_id="test",
        canonical_url="https://example.org/job",
        **updates,
    )


@pytest.mark.parametrize(
    "location,expected",
    [
        ("Aix-les-Bains, Auvergne-Rhône-Alpes, FR", "Aix-les-Bains"),
        ("75015 Paris, France", "Paris"),
        ("Paris (75)", "Paris"),
        ("France, Lyon", "Lyon"),
        ("Île-de-France, France", None),
        ("Paris ou Lyon", None),
        (None, None),
    ],
)
def test_city(location, expected):
    assert city_name(location) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2 jours de télétravail par semaine", 2),
        ("Télétravail : deux jours/semaine", 2),
        ("2 days remote per week", 2),
        ("Télétravail : 1 jour par semaine", 1),
        ("3 jours/semaine en télétravail", 3),
        ("2 jours de télétravail par mois", None),
        ("2 à 3 jours de télétravail par semaine", None),
        ("4 days on-site per week", None),
        ("Télétravail possible", None),
        ("2 jours de télétravail par semaine ou 3 jours de télétravail par semaine", None),
    ],
)
def test_weekly_days(text, expected):
    assert remote_days_from_text(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("5 ans d'expérience dont 3 ans d'expérience en Python", "5 ans"),
        ("3 à 5 ans d'expérience en IA", "3 ans"),
        ("Au moins 2 ans d'expérience", "2 ans"),
        ("Une première expérience souhaitée", "-"),
        ("Fort de plus de 130 ans d'expérience", "-"),
        ("Avec 5 ans de garantie", "-"),
    ],
)
def test_experience_display(text, expected):
    from dataclasses import asdict

    offer = job().model_copy(
        update={
            "description": text,
            "experience_requirements": [asdict(r) for r in extract_experience(text)],
        }
    )
    assert display_offer_metadata(offer)["experience"] == expected


def test_contract_and_unknown_display():
    assert contract_from_text("Mission en intérim").value == ContractType.INTERIM
    assert remote_from_text("Télétravail : 2 jours/semaine").value == RemotePolicy.HYBRID
    assert remote_from_text("remote-first").value == RemotePolicy.UNKNOWN
    assert display_offer_metadata(job(contract_type=ContractType.INTERIM))["contract"] == "Intérim"
    assert display_offer_metadata(job(contract_type=ContractType.INTERNSHIP))["contract"] == "-"
    assert display_offer_metadata(job(remote_policy=RemotePolicy.HYBRID))["telework"] == "-"
    assert (
        display_offer_metadata(job(remote_policy=RemotePolicy.ONSITE))["telework"]
        == "0 jours/semaine"
    )
    assert (
        display_offer_metadata(job(remote_policy=RemotePolicy.REMOTE))["telework"]
        == "5 jours/semaine"
    )
    assert (
        display_offer_metadata(
            job().model_copy(
                update={"description": "Sans télétravail. 2 jours de télétravail par semaine."}
            )
        )["telework"]
        == "-"
    )
    assert display_offer_metadata(job()) == {
        "title": "AI Engineer",
        "company": "Exemple",
        "location": "-",
        "experience": "-",
        "contract": "-",
        "telework": "-",
    }


def test_regional_source_can_be_completed_by_model():
    source = job(location_text="Île-de-France, France")
    merged, metadata = merge_analysis_fields(source, None, {"city": "Paris"})
    assert display_offer_metadata(merged, metadata)["location"] == "Paris"


def test_edit_preserves_ranges_and_only_locks_changed_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'fields.db'}")
    Base.metadata.create_all(engine)
    original = job(
        location_text="Lyon, France",
        remote_policy=RemotePolicy.HYBRID,
        experience_requirements=[
            {"min_years": 3, "max_years": 5, "mandatory": False, "evidence": "3 à 5 ans"}
        ],
    )
    original = original.model_copy(
        update={"description": "Télétravail : 2 jours/semaine. 3 à 5 ans d'expérience."}
    )
    job_id, _ = save_manual_job(engine, original)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        page = client.get(f"/jobs/{job_id}").text
        assert 'name="experience_years"' in page
        assert 'name="remote_days"' in page
        assert 'name="experience_mode"' not in page
        assert "<strong>Lyon</strong>" in page
        assert "<strong>3 ans</strong>" in page
        assert "<strong>2 jours/semaine</strong>" in page
        form = {
            "csrf_token": app.state.csrf_token,
            "metadata_format": "simple",
            "title": original.title,
            "company": original.company,
            "location": "Lyon",
            "experience_years": "3",
            "contract": "INTERIM",
            "remote_days": "2",
        }
        response = client.post(f"/jobs/{job_id}/metadata", data=form, follow_redirects=False)
        assert response.status_code == 303, response.text
        with Session(engine) as session:
            row = session.get(StoredJob, job_id)
            assert row.payload["location_text"] == "Lyon, France"
            assert row.payload["experience_requirements"] == original.experience_requirements
            assert row.field_metadata["contract"]["manual_override"]
            assert not row.field_metadata["experience"]["manual_override"]
            assert not row.field_metadata["telework"]["manual_override"]
            assert row.remote_days == 2
        response = client.post(
            f"/jobs/{job_id}/metadata",
            data={**form, "experience_years": "", "remote_days": ""},
            follow_redirects=False,
        )
        assert response.status_code == 303
        with Session(engine) as session:
            row = session.get(StoredJob, job_id)
            assert row.remote_days is None
            assert row.field_metadata["telework"]["manual_override"]
            assert row.field_metadata["experience"]["manual_override"]
            assert row.payload["experience_requirements"] == []
            merged, metadata = merge_analysis_fields(
                JobOffer.model_validate(row.payload),
                row.field_metadata,
                {"remote_label": "HYBRID", "remote_days": 2, "experience_years": 3},
            )
            assert display_offer_metadata(merged, metadata)["telework"] == "-"
            assert display_offer_metadata(merged, metadata)["experience"] == "-"
        assert (
            client.post(f"/jobs/{job_id}/metadata", data={**form, "remote_days": "6"}).status_code
            == 422
        )
        assert (
            client.post(
                f"/jobs/{job_id}/metadata", data={**form, "contract": "FREELANCE"}
            ).status_code
            == 422
        )
        assert "Intérim" in client.get("/jobs?contract=INTERIM").text
        listing = client.get("/jobs").text
        manual = listing.split('<details class="manual-paste">', 1)[1].split("</details>", 1)[0]
        assert (
            manual.index('name="url"')
            < manual.index('name="title"')
            < manual.index('name="company"')
            < manual.index('name="city"')
            < manual.index('name="description"')
        )
        assert 'name="contract"' not in manual
        assert 'name="remote_days"' not in manual
        assert f'<footer class="container footer">Job Assistant v{__version__}</footer>' in listing
    engine.dispose()


def test_all_unknown_edit_does_not_lock_empty_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    Base.metadata.create_all(engine)
    job_id, _ = save_manual_job(engine, job())
    app = create_app(engine=engine)
    with TestClient(app) as client:
        response = client.post(
            f"/jobs/{job_id}/metadata",
            data={
                "csrf_token": app.state.csrf_token,
                "metadata_format": "simple",
                "title": "AI Engineer",
                "company": "Exemple",
                "location": "",
                "experience_years": "",
                "contract": "UNKNOWN",
                "remote_days": "",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
    with Session(engine) as session:
        row = session.get(StoredJob, job_id)
        assert all(not state["manual_override"] for state in row.field_metadata.values())
    engine.dispose()
