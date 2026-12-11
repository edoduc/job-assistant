"""Contrats du profil YAML, de l'éditeur web et de l'import CV éphémère."""

from io import BytesIO
from pathlib import Path

import pytest
import yaml
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from job_assistant.core.config import load_profile
from job_assistant.domain.candidate import Candidate, Education, Experience
from job_assistant.persistence.models import Base
from job_assistant.persistence.profile_store import current_profile, save_profile
from job_assistant.semantic.ollama import profile_text
from job_assistant.web.app import create_app


@pytest.fixture
def environment(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    Base.metadata.create_all(engine)
    target = tmp_path / "profile.yaml"
    target.write_text("candidate:\n  presentation: Début du profil\n", encoding="utf-8")
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(target))
    monkeypatch.setenv(
        "SEARCH_CONFIG_PATH", str(Path(__file__).resolve().parents[1] / "config/searches.yaml")
    )
    app = create_app(engine=engine)
    with TestClient(app) as client:
        yield client, app, engine, target
    engine.dispose()


def test_yaml_is_only_source_even_when_database_has_profile(environment):
    client, app, engine, path = environment
    assert "Début du profil" in client.get("/profile").text
    assert current_profile(engine, path).presentation == "Début du profil"
    resp = client.post(
        "/profile/presentation",
        data={
            "csrf_token": app.state.csrf_token,
            "presentation": "IA appliquée et vision artificielle\nObjectif : R&D",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert load_profile(path).candidate.presentation.startswith("IA appliquée")
    assert "candidate_profile_versions" not in path.read_text(encoding="utf-8")
    assert list(tmp_path for tmp_path in path.parent.glob(".profile-*.yaml.tmp")) == []


def test_structured_cv_profile_metadata_round_trips_yaml(environment):
    from job_assistant.domain.candidate import Language, Project
    from job_assistant.domain.skills import Skill

    _, _, engine, path = environment
    candidate = Candidate(
        experiences=[
            Experience(
                id="project-manager",
                job_title="Chef de projet",
                organization="Example",
                mandatory=True,
                include_by_default=True,
            ),
            Experience(
                id="transverse-duty",
                job_title="Duty Officer",
                organization="Example",
                mandatory=False,
                include_by_default=False,
                experience_type="transverse_assignment",
                parent_experience="project-manager",
            ),
        ],
        education=[
            Education(
                id="degree",
                qualification="Mastère Spécialisé IA",
                qualification_en="Specialized Master in AI",
                institution="Télécom Paris",
                institution_en="Télécom Paris",
                description="Machine Learning.",
                description_en="Machine learning.",
                status="completed",
                start_date="2023-09",
                end_date="2025-02",
            )
        ],
        projects=[Project(id="project", name="Projet", name_en="Project")],
        languages=[
            Language(
                name="Anglais",
                name_en="English",
                level="Professionnel",
                level_en="Professional",
                certification_name="TOEIC",
                certification_score=910,
                certification_max_score=990,
            )
        ],
        skills=[
            Skill(
                id="skill-python",
                name="Python",
                category="Programmation",
                level="ADVANCED",
                years_practice=8,
                evidence="Développement en entreprise",
            )
        ],
    )
    save_profile(engine, candidate)
    loaded = current_profile(engine, path)
    assert loaded.experiences[1].parent_experience == "project-manager"
    assert loaded.experiences[1].experience_type == "transverse_assignment"
    assert loaded.experiences[1].include_by_default is False
    assert loaded.education[0].qualification_en == "Specialized Master in AI"
    assert loaded.education[0].status == "completed"
    assert loaded.languages[0].certification_score == 910
    assert loaded.skills[0].category == "Programmation"
    skill_data = yaml.safe_load(path.read_text(encoding="utf-8"))["candidate"]["skills"][0]
    assert skill_data["id"] == "skill-python"


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        (
            "experiences",
            {
                "job_title": "Ingénieure ML",
                "organization": "Acme",
                "start_date": "2022-01",
                "end_date": "2024-02",
                "url": "https://acme.test",
                "description": "Python, entraînement et RAG",
                "cv_priority": "required",
                "cv_highlights": "mAP50 de 1,9 % à 19,1 %\nPrototype validé sur jeux métier",
            },
        ),
        (
            "education",
            {
                "qualification": "Master IA",
                "institution": "Université",
                "field_of_study": "Vision",
                "start_date": "2020-09",
                "end_date": "2022-06",
                "description": "Apprentissage profond",
                "cv_priority": "high",
            },
        ),
        (
            "projects",
            {
                "name": "Vision",
                "description": "Projet PyTorch",
                "url": "https://github.com/exemple/vision",
                "cv_priority": "low",
            },
        ),
        ("languages", {"name": "Anglais", "level": "C1", "description": "Professionnel"}),
        (
            "skills",
            {
                "name": "Python",
                "category": "Programmation",
                "level": "ADVANCED",
                "years_practice": "8",
                "evidence": "Développement professionnel",
            },
        ),
        ("qualities", {"name": "Autonomie"}),
        ("urls", {"title": "GitHub", "url": "https://github.com/exemple"}),
    ],
)
def test_add_edit_delete_each_section(environment, kind, values):
    client, app, engine, path = environment
    token = app.state.csrf_token
    response = client.post(
        f"/profile/{kind}/save",
        data={
            "csrf_token": token,
            "index": -1,
            **values,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    candidate = load_profile(path).candidate
    assert len(getattr(candidate, kind)) == 1
    if kind in ("experiences", "education", "projects"):
        assert getattr(candidate, kind)[0].cv_priority == values["cv_priority"]
    if kind == "experiences":
        assert candidate.experiences[0].cv_highlights == [
            "mAP50 de 1,9 % à 19,1 %",
            "Prototype validé sur jeux métier",
        ]
    if kind == "skills":
        skill_data = yaml.safe_load(path.read_text(encoding="utf-8"))["candidate"]["skills"][0]
        assert skill_data["name"] == "Python"
        assert skill_data["id"].startswith("skill-")
        assert skill_data["category"] == "Programmation"
        assert skill_data["level"] == "ADVANCED"
        assert skill_data["years_practice"] == 8
        assert skill_data["evidence"] == "Développement professionnel"
    first = next(iter(values))
    updated = {**values, first: "Nouveau" if first not in ("url",) else "https://example.com"}
    response = client.post(
        f"/profile/{kind}/save",
        data={
            "csrf_token": token,
            "index": 0,
            **updated,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    assert len(getattr(load_profile(path).candidate, kind)) == 1
    if kind == "skills":
        skill = load_profile(path).candidate.skills[0]
        assert skill.name == "Nouveau"
        assert skill.category == "Programmation"
        assert skill.level == "ADVANCED"
        assert skill.years_practice == 8
        assert skill.evidence == "Développement professionnel"
    response = client.post(
        f"/profile/{kind}/delete",
        data={
            "csrf_token": token,
            "index": 0,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert not getattr(load_profile(path).candidate, kind)


def test_invalid_dates_and_csrf_do_not_touch_file(environment):
    client, app, _, path = environment
    before = path.read_bytes()
    assert (
        client.post(
            "/profile/presentation",
            data={
                "csrf_token": "invalid",
                "presentation": "secret",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/profile/experiences/save",
            data={
                "csrf_token": app.state.csrf_token,
                "index": -1,
                "job_title": "Stage",
                "organization": "Acme",
                "start_date": "2026-12",
                "end_date": "2025-01",
            },
        ).status_code
        == 422
    )
    assert path.read_bytes() == before


def test_legacy_profile_entries_default_to_complementary_priority():
    candidate = Candidate.model_validate(
        {
            "experiences": [
                {"job_title": "Stage", "organization": "École", "description": "Projet IA"}
            ],
            "education": [
                {"qualification": "Master", "institution": "Université"}
            ],
            "projects": [{"name": "Projet", "description": "Données"}],
        }
    )
    assert [item.cv_priority for item in candidate.experiences] == ["medium"]
    assert [item.cv_priority for item in candidate.education] == ["medium"]
    assert [item.cv_priority for item in candidate.projects] == ["medium"]


def test_profile_text_contains_all_information(environment):
    client, app, engine, path = environment
    candidate = Candidate(
        presentation="Je souhaite développer l'IA médicale",
        experiences=[
            Experience(
                job_title="Ingénieur", organization="Acme", description="Déploiement FastAPI"
            )
        ],
        education=[
            Education(qualification="Master", institution="Paris", description="Vision numérique")
        ],
        languages=[{"name": "Anglais", "level": "C1", "description": "Réunions"}],
        projects=[{"name": "Projet IA", "description": "Objectifs RAG"}],
        skills=["Python"],
        qualities=["Esprit critique"],
        urls=[{"title": "GitHub", "url": "https://github.com/exemple"}],
    )
    save_profile(engine, candidate)
    output = profile_text(load_profile(path).candidate)
    for expected in (
        "IA médicale",
        "Déploiement FastAPI",
        "Vision numérique",
        "Réunions",
        "Objectifs RAG",
        "Python",
        "Esprit critique",
    ):
        assert expected in output
    assert "github.com/exemple" not in output


def _docx_bytes(text):
    document = Document()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_cv_is_not_persisted_and_suggestions_are_editable(environment, monkeypatch):
    import job_assistant.web.profile_routes as routes

    async def suggestions(text):
        return [
            {"kind": "skills", "fields": {"name": "Python"}, "evidence": "Python"},
            {
                "kind": "experiences",
                "fields": {
                    "job_title": "Data Scientist",
                    "organization": "Acme",
                    "description": "Analyse de données",
                },
                "evidence": "Data Scientist",
            },
        ]

    monkeypatch.setattr(routes, "analyze_cv", suggestions)
    client, app, _, path = environment
    response = client.post(
        "/profile/cv/upload",
        data={
            "csrf_token": app.state.csrf_token,
        },
        files={
            "cv": (
                "cv.docx",
                _docx_bytes("Python Data Scientist Acme. " * 5),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert response.status_code == 200
    assert "Data Scientist" in response.text
    assert list(path.parent.glob("*.docx")) == []
    assert load_profile(path).candidate.skills == []
    response = client.post(
        "/profile/cv/accept",
        data={
            "csrf_token": app.state.csrf_token,
            "selected": ["0", "1"],
            "kind_0": "skills",
            "0_name": "Python",
            "kind_1": "experiences",
            "1_job_title": "Data Scientist",
            "1_organization": "Acme",
            "1_description": "Analyse de données",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    saved = load_profile(path).candidate
    assert saved.skills[0].name == "Python"
    assert saved.experiences[0].job_title == "Data Scientist"


def test_token_endpoint_uses_only_saved_profile(environment, monkeypatch):
    import job_assistant.web.profile_routes as routes

    passed = []

    async def token_info(content):
        passed.append(content)
        return {"model": "qwen2.5:3b", "context_used": 4096, "tokens": 74, "method": "exacte"}

    monkeypatch.setattr(routes, "profile_token_info", token_info)
    client, app, _, _ = environment
    csrf = app.state.csrf_token
    client.post(
        "/profile/presentation",
        data={
            "csrf_token": csrf,
            "presentation": "Mes aspirations en IA",
        },
    )
    response = client.get("/profile/tokens")
    assert response.status_code == 200
    assert response.json()["tokens"] == 74
    assert len(passed) == 1
    assert "Mes aspirations" in passed[0]
    assert (
        client.post(
            "/profile/tokens",
            json={
                "csrf_token": csrf,
                "candidate": {"presentation": "NON SAUVEGARDÉ"},
            },
        ).status_code
        == 405
    )


def test_cv_import_has_loading_feedback_and_french_suggestion_labels(environment, monkeypatch):
    import job_assistant.web.profile_routes as routes

    client, app, _, _ = environment
    profile_page = client.get("/profile")
    assert profile_page.status_code == 200
    assert 'id="cv-upload-form"' in profile_page.text
    assert 'id="cv-upload-progress"' in profile_page.text
    assert "Analyse du CV en cours" in profile_page.text

    async def suggestions(_text):
        return [
            {
                "kind": "experiences",
                "fields": {
                    "job_title": "Ingénieur logiciel",
                    "organization": "Acme",
                    "start_date": "2026-01",
                    "description": "Python",
                },
                "evidence": "Ingénieur logiciel",
            }
        ]

    monkeypatch.setattr(routes, "analyze_cv", suggestions)
    result = client.post(
        "/profile/cv/upload",
        data={
            "csrf_token": app.state.csrf_token,
        },
        files={
            "cv": (
                "profil.docx",
                _docx_bytes("Ingénieur logiciel chez Acme. Python et automatisation. " * 5),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert result.status_code == 200, result.text
    for label in ("Intitulé du poste", "Employeur", "Date de début", "Missions et réalisations"):
        assert label in result.text
    assert "Job title" not in result.text
    assert "Organization" not in result.text


def test_cv_accept_merges_with_existing_experience_without_http_500(environment):
    """Une entrée existante reste un objet métier, pas un dictionnaire brut."""
    client, app, _, path = environment
    token = app.state.csrf_token
    first = client.post(
        "/profile/experiences/save",
        data={
            "csrf_token": token,
            "index": -1,
            "job_title": "Data Scientist",
            "organization": "Acme",
            "description": "Missions initiales",
        },
        follow_redirects=False,
    )
    assert first.status_code == 303

    response = client.post(
        "/profile/cv/accept",
        data={
            "csrf_token": token,
            "selected": ["0", "1"],
            "kind_0": "experiences",
            "0_job_title": "Data Scientist",
            "0_organization": "Acme",
            "0_description": "Projet Python",
            "kind_1": "skills",
            "1_name": "Python",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    saved = load_profile(path).candidate
    assert len(saved.experiences) == 1
    assert "Missions initiales" in saved.experiences[0].description
    assert "Projet Python" in saved.experiences[0].description
    assert len(saved.skills) == 1
    assert saved.skills[0].name == "Python"


def test_cv_accept_deduplicates_existing_skill_and_keeps_other_entries(environment):
    client, app, _, path = environment
    token = app.state.csrf_token
    assert (
        client.post(
            "/profile/skills/save",
            data={
                "csrf_token": token,
                "index": -1,
                "name": "Python",
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    response = client.post(
        "/profile/cv/accept",
        data={
            "csrf_token": token,
            "selected": ["0", "1"],
            "kind_0": "skills",
            "0_name": "Python",
            "kind_1": "skills",
            "1_name": "Docker",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    assert [item.name for item in load_profile(path).candidate.skills] == [
        "Python",
        "Docker",
    ]


def test_settings_page_has_no_implementation_comment(environment):
    client, _, _, _ = environment
    response = client.get("/settings")
    assert response.status_code == 200
    assert "Un modèle LLM et des paramètres communs" not in response.text


@pytest.mark.parametrize(
    ("kind", "text", "expected"),
    [
        ("skills", " Python, Docker,  python, PyTorch , ", ["Python", "Docker", "PyTorch"]),
        ("qualities", "Autonomie, Rigueur, autonomie", ["Autonomie", "Rigueur"]),
        ("skills", "  ", []),
    ],
)
def test_comma_separated_profile_text_updates_yaml(environment, kind, text, expected):
    client, app, _, path = environment
    response = client.post(
        f"/profile/{kind}/bulk",
        data={
            "csrf_token": app.state.csrf_token,
            "entries": text,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    candidate = load_profile(path).candidate
    result = [item.name for item in candidate.skills] if kind == "skills" else candidate.qualities
    assert result == expected


def test_profile_is_readonly_until_edit_requested(environment):
    client, _, _, _ = environment
    markup = client.get("/profile").text
    assert 'data-edit-target="presentation-form"' in markup
    assert 'id="presentation-form" hidden' in markup
    assert 'action="/profile/skills/save"' in markup
    assert 'id="qualities-form" hidden' in markup
    assert 'name="entries"' in markup
    assert "profile-cancel" in markup
    assert "profile-readonly" in markup


def test_skills_bulk_rejects_invalid_csrf_without_modifying_yaml(environment):
    client, _, _, path = environment
    original = path.read_bytes()
    response = client.post(
        "/profile/skills/bulk",
        data={
            "csrf_token": "wrong",
            "entries": "Python, Docker",
        },
    )
    assert response.status_code == 403
    assert path.read_bytes() == original


def test_profile_categories_and_records_collapsed_by_default(environment):
    client, app, _, path = environment
    token = app.state.csrf_token
    for kind, values in [
        ("experiences", {"job_title": "Développeur", "organization": "Acme"}),
        ("education", {"qualification": "Master", "institution": "Université"}),
        ("projects", {"name": "Projet Python"}),
        ("languages", {"name": "Français", "level": "C2"}),
        ("urls", {"title": "GitHub", "url": "https://github.com/example"}),
    ]:
        response = client.post(
            f"/profile/{kind}/save",
            data={"csrf_token": token, "index": -1, **values},
            follow_redirects=False,
        )
        assert response.status_code == 303
    markup = client.get("/profile").text
    for kind in (
        "presentation",
        "experiences",
        "education",
        "projects",
        "languages",
        "urls",
        "skills",
        "qualities",
    ):
        assert f'class="panel padded profile-section profile-collapsible" id="{kind}"' in markup
    assert markup.count('<details class="profile-record profile-record-collapsible">') == 5
    assert 'class="profile-record-meta"' in markup
    assert 'id="presentation-form" hidden' in markup
    assert 'id="experiences-edit-0" hidden' in markup
    assert 'id="qualities-form" hidden' in markup


def test_profile_record_whitespace_does_not_expand_template_indentation():
    """Les espaces Jinja ne doivent pas étirer les fiches développées."""
    css = (Path(__file__).resolve().parents[1] / "src/job_assistant/web/static/app.css").read_text(
        encoding="utf-8"
    )
    assert ".profile-record-body .profile-readonly{white-space:normal}" in css
    assert (
        ".profile-record-body .profile-readonly-field span:last-child{white-space:pre-wrap}"
    ) in css
