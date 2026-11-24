"""LOT 7 : profil persistant, import CV consenti, historique, sécurité."""

from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from job_assistant.domain.candidate import Candidate
from job_assistant.persistence.models import Base, CvDocument
from job_assistant.persistence.profile_store import (
    current_profile,
    list_versions,
    restore_version,
    save_profile,
)
from job_assistant.profile_cv import CvExtractionError, extract_cv_text, propose_cv_data
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def environment(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'lot7.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "config/searches.yaml"))
    monkeypatch.setenv("CV_STORAGE_DIR", str(tmp_path / "private"))
    app = create_app(engine=engine)
    with TestClient(app) as client:
        yield client, app, engine, tmp_path
    engine.dispose()


def test_fallback_profile_and_versioned_edits(environment):
    client, app, engine, _ = environment
    initial = client.get("/profile")
    assert initial.status_code == 200
    assert "Développeur IA junior" in initial.text
    response = client.post(
        "/profile/details",
        data={
            "csrf_token": app.state.csrf_token,
            "headline": "Ingénieur ML",
            "summary": "Analyse de données et modèles en production",
            "years_experience": "2.5",
            "qualities": "Autonomie, Curiosité",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert current_profile(engine, ROOT / "config/profile.demo.yaml").headline == "Ingénieur ML"
    assert current_profile(engine, ROOT / "config/profile.demo.yaml").qualities == [
        "Autonomie",
        "Curiosité",
    ]
    assert len(list_versions(engine)) == 1
    # Same data does not generate a redundant revision.
    save_profile(engine, current_profile(engine, ROOT / "config/profile.demo.yaml"))
    assert len(list_versions(engine)) == 1


def test_add_edit_delete_experience_and_skills(environment):
    client, app, engine, _ = environment
    token = app.state.csrf_token
    assert (
        client.post(
            "/profile/experiences/save",
            data={
                "csrf_token": token,
                "index": "-1",
                "job_title": "MLOps Engineer",
                "organization": "Société test",
                "responsibilities": "Entraînement\nDéploiement",
                "technologies": "Python, Docker",
            },
        ).status_code
        == 200
    )  # redirect followed
    profile = current_profile(engine, ROOT / "config/profile.demo.yaml")
    assert profile.experiences[-1].responsibilities == ["Entraînement", "Déploiement"]
    assert (
        client.post(
            "/profile/skills/save",
            data={
                "csrf_token": token,
                "index": "-1",
                "name": "Kubernetes",
                "level": "BEGINNER",
            },
        ).status_code
        == 200
    )
    profile = current_profile(engine, ROOT / "config/profile.demo.yaml")
    assert "Kubernetes" in [s.name for s in profile.skills]
    index = len(profile.skills) - 1
    client.post("/profile/skills/delete", data={"csrf_token": token, "index": index})
    assert "Kubernetes" not in [
        skill.name for skill in current_profile(engine, ROOT / "config/profile.demo.yaml").skills
    ]


def test_csrf_and_invalid_dates(environment):
    client, app, _, _ = environment
    assert client.post("/profile/details", data={"csrf_token": "wrong"}).status_code == 403
    result = client.post(
        "/profile/experiences/save",
        data={
            "csrf_token": app.state.csrf_token,
            "index": "-1",
            "job_title": "Stage",
            "organization": "Entreprise",
            "start_date": "2026-11-01",
            "end_date": "2025-01-01",
        },
    )
    assert result.status_code == 422
    assert (
        client.post(
            "/profile/skills/delete",
            data={
                "csrf_token": app.state.csrf_token,
                "index": -1,
            },
        ).status_code
        == 404
    )


def test_restore_keeps_history(environment):
    client, app, engine, _ = environment
    original = Candidate(headline="Premier")
    save_profile(engine, original)
    save_profile(engine, Candidate(headline="Second"))
    assert (
        client.post(
            "/profile/versions/1/restore",
            data={
                "csrf_token": app.state.csrf_token,
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert current_profile(engine, ROOT / "config/profile.demo.yaml").headline == "Premier"
    assert len(list_versions(engine)) == 3
    assert restore_version(engine, 999) is None


def _docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def test_docx_extraction_and_proposals():
    text = extract_cv_text(
        "parcours.docx",
        _docx_bytes(
            "Développeur machine learning Python et PyTorch. "
            "Expériences\nCréation d'un pipeline Docker et SQL pour l'analyse."
        ),
    )
    proposal = propose_cv_data(text)
    assert "Python" in proposal["skills"]
    assert "PyTorch" in proposal["skills"]
    assert "Docker" in proposal["skills"]


def test_upload_preview_accept_selected_skills(environment):
    client, app, engine, tmp_path = environment
    file = _docx_bytes(
        "Formation en machine learning avec PyTorch, Docker et Python. "
        "Expérience en industrialisation et livraison de modèles."
    )
    response = client.post(
        "/profile/cv/upload",
        data={"csrf_token": app.state.csrf_token},
        files={"cv": ("mon_cv.docx", file)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    document_url = response.headers["location"]
    page = client.get(document_url)
    assert page.status_code == 200
    assert "PyTorch" in page.text
    names = [s.name for s in current_profile(engine, ROOT / "config/profile.demo.yaml").skills]
    assert "Docker" not in names
    assert (
        client.post(
            document_url + "/accept",
            data={
                "csrf_token": app.state.csrf_token,
                "selected_skills": ["Docker"],
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    names = [s.name for s in current_profile(engine, ROOT / "config/profile.demo.yaml").skills]
    assert "Docker" in names
    with Session(engine) as session:
        doc = session.get(CvDocument, 1)
        assert doc.accepted_at is not None
        assert (tmp_path / "private" / doc.stored_name).exists()


def test_upload_rejects_unsupported_and_bad_data(environment):
    client, app, engine, _ = environment
    for filename, data in [("cv.exe", b"hello"), ("cv.pdf", b"not a PDF")]:
        resp = client.post(
            "/profile/cv/upload",
            data={"csrf_token": app.state.csrf_token},
            files={"cv": (filename, data)},
            follow_redirects=False,
        )
        assert resp.status_code == 422
    assert client.get("/profile/cv/999").status_code == 404
    assert (
        client.post(
            "/profile/cv/upload", data={"csrf_token": "bad"}, files={"cv": ("a.docx", b"xx")}
        ).status_code
        == 403
    )
    assert len(list_versions(engine)) == 0


def test_proposal_skills_not_arbitrary(environment):
    client, app, _, _ = environment
    file = _docx_bytes(
        "Expérience professionnelle en Python pour la science des données. "
        "Développement de pipelines d'entraînement et de traitements."
    )
    client.post(
        "/profile/cv/upload",
        data={"csrf_token": app.state.csrf_token},
        files={"cv": ("cv.docx", file)},
    )
    assert (
        client.post(
            "/profile/cv/1/accept",
            data={
                "csrf_token": app.state.csrf_token,
                "selected_skills": ["Expertise inventée"],
            },
        ).status_code
        == 422
    )


def test_cv_limits():
    with pytest.raises(CvExtractionError):
        extract_cv_text("cv.docx", b"x" * (6 * 1024 * 1024 + 1))
    with pytest.raises(CvExtractionError):
        extract_cv_text("cv.pdf", b"%PDF-" + b"x" * 150)


def test_migration_0005(tmp_path):
    from alembic import command
    from alembic.config import Config

    database = tmp_path / "migration.db"
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{database}")
    names = inspect(engine).get_table_names()
    assert "candidate_profile_versions" in names
    assert "cv_documents" in names
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0005"
    engine.dispose()
