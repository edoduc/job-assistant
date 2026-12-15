"""Contrats du profil YAML, de l'éditeur web et de l'import CV éphémère."""

from io import BytesIO
from pathlib import Path

import pytest
import yaml
from docx import Document
from fastapi.testclient import TestClient
from pydantic import ValidationError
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


def test_mobility_is_written_in_presentation_without_a_dedicated_field(environment):
    client, app, _engine, profile_path = environment
    page = client.get("/profile").text
    assert 'id="mobility"' not in page
    assert "/profile/mobility" not in page
    assert "Ouverture à la mobilité" not in page
    assert client.post("/profile/mobility").status_code == 404

    presentation = "Actuellement basé en Île-de-France, je suis ouvert à la mobilité."
    response = client.post(
        "/profile/presentation",
        data={"csrf_token": app.state.csrf_token, "presentation": presentation},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert load_profile(profile_path).candidate.presentation == presentation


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
                cv_highlights=["Prototype livré en trois mois."],
                cv_highlights_en=["Prototype delivered in three months."],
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
                qualification="Master en informatique",
                qualification_en="Master of Computing",
                institution="Institut de démonstration",
                institution_en="Demonstration Institute",
                description="Machine Learning.",
                description_en="Machine learning.",
                status="completed",
                start_date="2019-09",
                end_date="2021-02",
            )
        ],
        projects=[Project(id="project", name="Projet", name_en="Project")],
        languages=[
            Language(
                name="Anglais",
                name_en="English",
                level="Professionnel",
                level_en="Professional",
                certification_name="Certification C1",
                certification_score=85,
                certification_max_score=100,
            )
        ],
        skills=[
            Skill(
                id="skill-python",
                name="Python",
                category="Programmation",
                level="ADVANCED",
                years_practice=3,
                evidence="Développement en entreprise",
            )
        ],
    )
    save_profile(engine, candidate)
    loaded = current_profile(engine, path)
    assert loaded.experiences[1].parent_experience == "project-manager"
    assert loaded.experiences[1].experience_type == "transverse_assignment"
    assert loaded.experiences[1].include_by_default is False
    assert loaded.experiences[0].cv_highlights_en == ["Prototype delivered in three months."]
    assert loaded.education[0].qualification_en == "Master of Computing"
    assert loaded.education[0].status == "completed"
    assert loaded.languages[0].certification_score == 85
    assert loaded.skills[0].category == "Programmation"
    skill_data = yaml.safe_load(path.read_text(encoding="utf-8"))["candidate"]["skills"][0]
    assert skill_data["id"] == "skill-python"


def test_english_highlights_must_align_with_french_highlights():
    with pytest.raises(ValidationError, match="réalisations anglaises"):
        Experience(
            job_title="Rôle de démonstration",
            organization="Entreprise Exemple",
            cv_highlights=["Réalisation A", "Réalisation B"],
            cv_highlights_en=["Achievement A"],
        )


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
                "cv_highlights": "Score de validation de 72 % à 88 %\nPrototype de démonstration",
                "cv_highlights_en": (
                    "Validation score improved from 72% to 88%\nDemonstration prototype"
                ),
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
        ("skills", {"name": "Python"}),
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
            "Score de validation de 72 % à 88 %",
            "Prototype de démonstration",
        ]
        assert candidate.experiences[0].cv_highlights_en == [
            "Validation score improved from 72% to 88%",
            "Demonstration prototype",
        ]
    if kind == "skills":
        skill_data = yaml.safe_load(path.read_text())["candidate"]["skills"][0]
        assert skill_data["name"] == "Python"
        assert skill_data["id"].startswith("skill-")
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
            "education": [{"qualification": "Master", "institution": "Université"}],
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
    assert (
        markup.count(
            '<details class="profile-record profile-record-collapsible" data-profile-menu="record:'
        )
        == 5
    )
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


def test_skill_form_only_name_category_and_retains_legacy_metadata(environment):
    from job_assistant.domain.skills import Skill

    client, app, engine, path = environment
    save_profile(
        engine,
        Candidate(
            skill_categories=["Data Science", "Cloud"],
            skills=[Skill(name="Python", category="Langages", level="ADVANCED", years_practice=3)],
        ),
    )
    markup = client.get("/profile").text
    skill_section = markup.split('id="skills"', 1)[1].split('id="urls"', 1)[0]
    assert 'name="name"' in skill_section and 'name="category"' in skill_section
    for field in ("id", "level", "years_practice", "evidence"):
        assert f'name="{field}"' not in skill_section
    old = load_profile(path).candidate.skills[0]
    for index, name, category in (
        (0, "Python", "Data Science"),
        (-1, "Docker", "Cloud"),
        (-1, "SQL", ""),
    ):
        response = client.post(
            "/profile/skills/save",
            data={
                "csrf_token": app.state.csrf_token,
                "index": index,
                "name": name,
                "category": category,
            },
            follow_redirects=False,
        )
        assert response.status_code == 303, response.text
    skills = load_profile(path).candidate.skills
    assert (skills[0].id, skills[0].category, skills[0].level, skills[0].years_practice) == (
        old.id,
        "Data Science",
        old.level,
        3,
    )
    assert skills[1].category == "Cloud" and skills[1].level is None
    assert skills[2].category is None


def _category_action(environment, action, name, *, csrf=None):
    client, app, _, _ = environment
    return client.post(
        f"/profile/skill_categories/{action}",
        data={"csrf_token": app.state.csrf_token if csrf is None else csrf, "name": name},
        follow_redirects=False,
    )


def _skill_action(environment, action, index=-1, **fields):
    client, app, _, _ = environment
    return client.post(
        f"/profile/skills/{action}",
        data={"csrf_token": app.state.csrf_token, "index": index, **fields},
        follow_redirects=False,
    )


def _skill_groups(markup):
    import re

    return re.findall(r'data-skill-category="([^"\n]+)"', markup)


def test_legacy_skill_categories_inferred_and_sorted(environment):
    client, _, _, path = environment
    path.write_text(
        """candidate:
  skills:
    - name: Python
      category: Langages
    - name: PyTorch
      category: IA
    - name: Bash
      category: ' langages '
    - name: Java
    - name: SQL
      category: Autre
    - name: FEM
      category: Études
""",
        encoding="utf-8",
    )
    saved = load_profile(path).candidate
    assert saved.skill_categories == ["Études", "IA", "Langages"]
    assert [s.category for s in saved.skills] == [
        "Langages",
        "IA",
        "Langages",
        None,
        None,
        "Études",
    ]
    markup = client.get("/profile").text
    assert _skill_groups(markup) == ["Études", "IA", "Langages", "Autre"]
    assert 'name="category"' in markup
    assert 'value="Langages"' in markup
    assert 'value="Études"' in markup
    assert 'title="Supprimer la catégorie Autre"' not in markup


def test_skills_sorted_in_groups_and_dialog_without_changing_saved_indices(environment):
    import re

    client, _, _, path = environment
    for name, category in (
        ("zèbre", "Tests"),
        ("Éclair", "Tests"),
        ("alpha", "Tests"),
        ("Zulu", ""),
        ("Bash", ""),
    ):
        if category and category not in load_profile(path).candidate.skill_categories:
            assert _category_action(environment, "save", category).status_code == 303
        assert _skill_action(environment, "save", name=name, category=category).status_code == 303
    groups = dict(
        re.findall(
            r'<section class="skill-category-group" '
            r'data-skill-category="([^"\n]+)">(.*?)</section>',
            client.get("/profile").text,
            re.S,
        )
    )
    for category, expected_names, expected_indices in (
        ("Tests", ["alpha", "Éclair", "zèbre"], ["2", "1", "0"]),
        ("Autre", ["Bash", "Zulu"], ["4", "3"]),
    ):
        group = groups[category]
        items = re.search(r'<ul class="skill-name-list">(.*?)</ul>', group, re.S).group(1)
        assert re.findall(r"<li>(.*?)</li>", items) == expected_names
        assert re.findall(r'data-skill-index="(\d+)"', group) == expected_indices
        assert 'class="icon-action icon-delete"' in group
    assert [skill.name for skill in load_profile(path).candidate.skills] == [
        "zèbre",
        "Éclair",
        "alpha",
        "Zulu",
        "Bash",
    ]
    assert _skill_action(environment, "delete", index=2).status_code == 303
    assert [skill.name for skill in load_profile(path).candidate.skills] == [
        "zèbre",
        "Éclair",
        "Zulu",
        "Bash",
    ]


def test_empty_category_persists_and_can_be_deleted(environment):
    client, _, _, path = environment
    assert _skill_groups(client.get("/profile").text) == []
    assert _category_action(environment, "save", "  Cloud  ").status_code == 303
    assert _category_action(environment, "save", "Backend").status_code == 303
    assert load_profile(path).candidate.skill_categories == ["Backend", "Cloud"]
    markup = client.get("/profile").text
    assert _skill_groups(markup) == ["Backend", "Cloud"]
    assert 'title="Supprimer la catégorie Cloud"' in markup
    assert 'value="Cloud"' in markup
    assert _category_action(environment, "delete", "Cloud").status_code == 303
    assert load_profile(path).candidate.skill_categories == ["Backend"]
    assert _skill_groups(client.get("/profile").text) == ["Backend"]


def test_skill_move_preserves_empty_category_and_original_index(environment):
    client, _, _, path = environment
    for name in ("Cloud", "Backend"):
        assert _category_action(environment, "save", name).status_code == 303
    assert _skill_action(environment, "save", name="Docker", category="Cloud").status_code == 303
    assert _skill_action(environment, "save", name="FastAPI", category="Backend").status_code == 303
    original = load_profile(path).candidate.skills[0]
    # Backend is first visually but Docker retains index 0 in the underlying list.
    assert (
        _skill_action(environment, "save", 0, name="Docker", category="backend").status_code == 303
    )
    saved = load_profile(path).candidate
    assert [s.name for s in saved.skills] == ["Docker", "FastAPI"]
    assert saved.skills[0].id == original.id
    assert [s.category for s in saved.skills] == ["Backend", "Backend"]
    assert saved.skill_categories == ["Backend", "Cloud"]
    assert 'title="Supprimer la catégorie Cloud"' in client.get("/profile").text
    assert 'title="Supprimer la catégorie Backend"' not in client.get("/profile").text
    assert _skill_action(environment, "delete", 0).status_code == 303
    assert _skill_action(environment, "delete", 0).status_code == 303
    assert load_profile(path).candidate.skill_categories == ["Backend", "Cloud"]
    assert 'title="Supprimer la catégorie Backend"' in client.get("/profile").text


def test_uncategorized_group_appears_last_and_disappears_when_empty(environment):
    client, _, _, path = environment
    assert _category_action(environment, "save", "Zoologie").status_code == 303
    assert _skill_action(environment, "save", name="Python").status_code == 303
    assert _skill_action(environment, "save", name="SQL", category="Autre").status_code == 303
    assert _skill_groups(client.get("/profile").text) == ["Zoologie", "Autre"]
    assert [s.category for s in load_profile(path).candidate.skills] == [None, None]
    assert (
        _skill_action(environment, "save", 0, name="Python", category="Zoologie").status_code == 303
    )
    assert _skill_action(environment, "delete", 1).status_code == 303
    assert _skill_groups(client.get("/profile").text) == ["Zoologie"]
    assert load_profile(path).candidate.skill_categories == ["Zoologie"]


def test_category_operations_are_validated_without_data_loss(environment):
    _, _, _, path = environment
    assert _category_action(environment, "save", "Cloud").status_code == 303
    assert _skill_action(environment, "save", name="Docker", category="Cloud").status_code == 303
    original = path.read_bytes()
    for action, name, status in (
        ("save", " cloud ", 409),
        ("save", "Autre", 422),
        ("save", "", 422),
        ("delete", "Cloud", 409),
        ("delete", "Autre", 422),
        ("delete", "Inconnue", 404),
    ):
        assert _category_action(environment, action, name).status_code == status
        assert path.read_bytes() == original
    assert _category_action(environment, "save", "IA", csrf="invalid").status_code == 403
    assert _category_action(environment, "delete", "Cloud", csrf="invalid").status_code == 403
    assert _skill_action(environment, "save", name="Python", category="Inconnue").status_code == 422
    assert path.read_bytes() == original


def test_bulk_and_cv_import_keep_empty_categories(environment):
    client, app, _, path = environment
    assert _category_action(environment, "save", "Cloud").status_code == 303
    assert _skill_action(environment, "save", name="Docker", category="Cloud").status_code == 303
    response = client.post(
        "/profile/skills/bulk",
        data={"csrf_token": app.state.csrf_token, "entries": ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert load_profile(path).candidate.skill_categories == ["Cloud"]
    response = client.post(
        "/profile/cv/accept",
        data={
            "csrf_token": app.state.csrf_token,
            "selected": "0",
            "kind_0": "skills",
            "0_name": "Python",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    saved = load_profile(path).candidate
    assert saved.skill_categories == ["Cloud"]
    assert saved.skills[0].category is None
    assert _skill_groups(client.get("/profile").text) == ["Cloud", "Autre"]


def test_profile_menus_have_independent_keys(environment):
    import re

    client, _, _, _ = environment
    for category in ("Cloud", "Backend", "Vide"):
        assert _category_action(environment, "save", category).status_code == 303
    assert _skill_action(environment, "save", name="Docker", category="Cloud").status_code == 303
    assert _skill_action(environment, "save", name="Python", category="Backend").status_code == 303
    assert _skill_action(environment, "save", name="SQL").status_code == 303
    html = client.get("/profile").text
    menus = re.findall(r'<details\b[^>]*data-profile-menu="([^"]+)"[^>]*>', html)
    assert len(menus) == len(set(menus))
    assert not re.search(r"<details\b[^>]*\sopen(?:[\s=>])", html)
    assert "section:skills" in menus
    assert not any(key.startswith("add:") for key in menus)
    assert "profile-add-skills-choice" not in html
    assert (
        'data-profile-add-open="profile-add-skill_categories" title="Ajouter une catégorie"' in html
    )
    assert 'data-profile-add-open="profile-add-skills" title="Ajouter une compétence"' in html
    assert 'id="profile-add-skills"' in html
    assert 'id="profile-add-skill_categories"' in html
    assert html.count('class="icon-action icon-add"') == 7
    assert _skill_groups(html) == ["Backend", "Cloud", "Vide", "Autre"]
    groups = dict(
        re.findall(
            r'<section class="skill-category-group" data-skill-category="([^"]+)">(.*?)</section>',
            html,
            re.S,
        )
    )
    for category, group in groups.items():
        assert (
            f'<details class="skill-category-menu" data-profile-menu="category:{category}">'
            in group
        )
        assert '<summary class="skill-category-heading profile-action-summary">' in group
        assert "data-skill-dialog-open=" in group
        assert 'class="skill-category-dialog"' in group
        assert 'data-profile-menu="record:skills:' not in group
    assert 'data-skill-index="1"' in groups["Backend"]
    assert 'data-skill-index="0"' in groups["Cloud"]
    assert "skill-category-delete" in groups["Vide"]
    assert "skill-category-delete" not in groups["Autre"]


def test_profile_stylesheet_url_tracks_served_css(environment):
    """The HTML must never point to a stale, unversioned CSS URL."""
    import re
    from hashlib import sha256
    from urllib.parse import parse_qs, urlsplit

    client, _, _, _ = environment
    html = client.get("/profile").text
    href = re.search(r'<link rel="stylesheet" href="([^"]+)"', html).group(1)
    url = urlsplit(href)
    assert url.path == "/static/app.css"
    css = client.get(href)
    assert css.status_code == 200
    assert parse_qs(url.query) == {"v": [sha256(css.content).hexdigest()[:16]]}
    assert "summary.profile-action-summary" in css.text
    assert "button.icon-action" in css.text
    assert 'class="action-icon" width="15" height="15"' in html
    script_src = re.search(r'<script src="([^"]+/profile\.js\?[^"]+)"', html).group(1)
    script = client.get(script_src)
    assert script.status_code == 200
    assert parse_qs(urlsplit(script_src).query) == {"v": [sha256(script.content).hexdigest()[:16]]}


def test_profile_menu_state_in_browser(environment):
    """Test facultatif du vrai JS (Playwright et Chromium installés localement)."""
    import os
    import re
    import shutil

    playwright = pytest.importorskip("playwright.sync_api")
    executable = (
        os.getenv("CHROMIUM_EXECUTABLE")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not executable:
        pytest.skip("Chromium n'est pas installé")
    client, app, _, _ = environment
    for category in ("Cloud", "Backend", "Vide"):
        assert _category_action(environment, "save", category).status_code == 303
    for name, category in (
        ("Docker", "Cloud"),
        ("Python", "Backend"),
        ("SQL", "Backend"),
        ("Git", ""),
    ):
        assert _skill_action(environment, "save", name=name, category=category).status_code == 303
    assert (
        client.post(
            "/profile/education/save",
            data={
                "csrf_token": app.state.csrf_token,
                "index": -1,
                "qualification": "Diplôme d'ingénieur",
                "institution": "École A - École B",
                "qualification_en": "Engineering Degree",
                "field_of_study_en": "Mechanical engineering",
                "description": "Première ligne\nDeuxième ligne",
                "description_en": (
                    "A long description of mechanical engineering. " * 8 + "\n\nSecond paragraph."
                ),
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    for name in ("Projet A", "Projet B", "Projet C"):
        assert (
            client.post(
                "/profile/projects/save",
                data={"csrf_token": app.state.csrf_token, "index": -1, "name": name},
                follow_redirects=False,
            ).status_code
            == 303
        )

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(viewport={"width": 1100, "height": 700})
            page.set_default_timeout(5000)
            static = Path(__file__).resolve().parents[1] / "src/job_assistant/web/static"
            script = (static / "profile.js").read_text(encoding="utf-8")
            # HTML réel de FastAPI, JS réel dans Chromium. Les navigations sont
            # simulées pour ne pas dépendre d'un serveur HTTP ou du réseau.
            storage = None

            def render(fragment=""):
                html = client.get("/profile").text
                # Load the stylesheet referenced by the actual response,
                # through FastAPI (not directly from the working tree).
                href = re.search(r'<link rel="stylesheet" href="([^"]+)"', html).group(1)
                css_response = client.get(href)
                assert css_response.status_code == 200
                css = css_response.text
                html = re.sub(r'<link rel="stylesheet"[^>]*>', "", html)
                html = re.sub(
                    r'<script src="[^"]+/profile.js(?:\?[^"]*)?" defer></script>', "", html
                )
                html = html.replace("<head>", '<head><base href="http://testserver/">')
                page.set_content(html)
                page.evaluate("fragment => { window.location.hash = fragment; }", fragment)
                page.add_style_tag(content=css)
                # about:blank ne fournit pas sessionStorage : isoler le stockage
                # de test tout en conservant exactement sa valeur entre deux rendus.
                page.evaluate(
                    """saved => {
                    const data = new Map();
                    if (saved !== null) data.set('job-assistant.profile-menus.v1', saved);
                    Object.defineProperty(window, 'sessionStorage', {configurable: true,
                        value: {getItem: key => data.get(key) ?? null,
                                setItem: (key, value) => data.set(key, String(value))}});
                    window.submittedForm = null;
                }""",
                    storage,
                )
                page.add_script_tag(content=script)
                page.evaluate("""() => document.addEventListener('submit', event => {
                    if (event.defaultPrevented) return;
                    event.preventDefault();
                    window.submittedForm = {
                        action: event.target.getAttribute('action'),
                        fields: Object.fromEntries(new FormData(event.target)),
                    };
                })""")

            def snapshot():
                return page.evaluate("sessionStorage.getItem('job-assistant.profile-menus.v1')")

            page.on("dialog", lambda dialog: dialog.accept())
            render()

            def menu(key):
                return page.locator(f'details[data-profile-menu="{key}"]')

            def opened(key):
                return menu(key).evaluate("el => el.open")

            def toggle(key):
                menu(key).locator(":scope > summary").click()

            def submit(button):
                nonlocal storage
                button.click()
                submitted = page.evaluate("window.submittedForm")
                assert submitted is not None
                storage = snapshot()
                response = client.post(
                    submitted["action"], data=submitted["fields"], follow_redirects=False
                )
                assert response.status_code == 303, response.text
                render(response.headers["location"].partition("#")[2])
                assert (
                    page.evaluate(
                        "JSON.parse(sessionStorage.getItem('job-assistant.profile-menus.v1')).pending"
                    )
                    is None
                )
                import json

                previous_scroll = json.loads(storage)["pending"]["scrollY"]
                page.wait_for_function(
                    """scroll => Math.abs(window.scrollY - Math.min(
                    scroll, Math.max(0, document.documentElement.scrollHeight - window.innerHeight)
                )) <= 2""",
                    arg=previous_scroll,
                )

            toggle("section:education")
            toggle("record:education:0")
            # Les valeurs courtes et longues commencent dans la même colonne.
            boxes = (
                menu("record:education:0")
                .locator(".profile-readonly-field")
                .evaluate_all(
                    """rows =>
                rows.map(row => ({label: row.children[0].getBoundingClientRect().x,
                                 value: row.children[1].getBoundingClientRect().x,
                                 labelTop: row.children[0].getBoundingClientRect().top,
                                 valueTop: row.children[1].getBoundingClientRect().top}))"""
                )
            )
            assert len(boxes) >= 4
            assert all(
                abs(box["label"] - boxes[0]["label"]) < 1
                and abs(box["value"] - boxes[0]["value"]) < 1
                and abs(box["labelTop"] - box["valueTop"]) < 1
                for box in boxes
            )
            title = menu("record:education:0").locator(":scope > summary")
            assert title.get_by_role("button", name="Modifier").is_visible()
            assert title.get_by_role("button", name="Supprimer").is_visible()
            # Le groupe d'actions est aligné sur le bord droit, même avec un titre court.
            for width in (1100, 480):
                page.set_viewport_size({"width": width, "height": 700})
                for key in ("section:presentation", "record:education:0", "section:qualities"):
                    header = menu(key).locator(":scope > summary")
                    geometry = header.evaluate("""el => {
                        const actions = el.querySelector('.profile-header-actions');
                        const edit = actions.querySelector('.icon-edit');
                        const del = actions.querySelector('.icon-delete');
                        return {right: el.getBoundingClientRect().right,
                                actionsRight: actions.getBoundingClientRect().right,
                                editWidth: edit.getBoundingClientRect().width,
                                editHeight: edit.getBoundingClientRect().height,
                                editBg: getComputedStyle(edit).backgroundColor,
                                layout: getComputedStyle(el).display,
                                titleCenter: el.querySelector('.profile-heading-text')
                                    .getBoundingClientRect().top + el
                                    .querySelector('.profile-heading-text')
                                    .getBoundingClientRect().height / 2,
                                editCenter: edit.getBoundingClientRect().top +
                                    edit.getBoundingClientRect().height / 2,
                                iconWidth: edit.querySelector('svg').getBoundingClientRect().width,
                                iconHeight: edit.querySelector('svg')
                                    .getBoundingClientRect().height,
                                delColor: del ? getComputedStyle(del).color : null};
                    }""")
                    assert abs(geometry["right"] - geometry["actionsRight"]) <= 1
                    assert geometry["editWidth"] == geometry["editHeight"] == 28
                    assert geometry["layout"] == "grid"
                    assert geometry["editBg"] == "rgba(0, 0, 0, 0)"
                    assert geometry["iconWidth"] == geometry["iconHeight"] == 15
                    assert abs(geometry["editCenter"] - geometry["titleCenter"]) <= 1
                    if geometry["delColor"]:
                        assert geometry["delColor"] == "rgb(180, 35, 24)"
            page.set_viewport_size({"width": 1100, "height": 700})
            toggle("section:projects")
            toggle("record:projects:1")
            toggle("section:skills")
            toggle("category:Backend")
            assert not opened("category:Cloud")
            # Tous les en-têtes utilisent le même triangle et la même colonne.
            geometry = page.locator("details[data-profile-menu] > summary").evaluate_all(
                """headers => headers.map(el => {
                const marker = getComputedStyle(el, '::before');
                const box = el.getBoundingClientRect();
                return {width: marker.width, height: marker.height, clip: marker.clipPath,
                        color: marker.backgroundColor,
                        grid: getComputedStyle(el).gridTemplateColumns.split(' ')[0],
                        transform: marker.transform, open: el.parentElement.open,
                        visible: box.width > 0,
                        topLevel: el.parentElement.classList.contains('profile-section'),
                        left: box.left};
            })"""
            )
            assert all(
                (m["width"], m["height"], m["grid"]) == ("10px", "10px", "16px")
                for m in geometry
                if m["visible"]
            )
            assert len({(m["clip"], m["color"]) for m in geometry}) == 1
            assert len({m["left"] for m in geometry if m["visible"] and m["topLevel"]}) == 1
            assert all(
                m["transform"]
                == ("matrix(0, 1, -1, 0, 0, 0)" if m["open"] else "matrix(1, 0, 0, 1, 0, 0)")
                for m in geometry
            )
            assert not opened("section:experiences")
            menu("section:experiences").get_by_role("button", name="Ajouter une expérience").click()
            add_experience = page.locator("#profile-add-experiences")
            assert add_experience.evaluate("el => el.open") and not opened("section:experiences")
            add_experience.get_by_role("button", name="Annuler").click()
            assert not add_experience.evaluate("el => el.open") and not opened(
                "section:experiences"
            )
            menu("section:urls").get_by_role("button", name="Ajouter un lien").click()
            add_link = page.locator("#profile-add-urls")
            add_link.locator('[name="title"]').fill("Test link")
            add_link.locator('[name="url"]').fill("https://example.com/")
            submit(add_link.get_by_role("button", name="Ajouter", exact=True))
            assert add_link.evaluate("el => el.open") and not opened("section:urls")
            assert menu("record:urls:0").count() == 1
            add_link.get_by_role("button", name="Annuler").click()
            # Les deux actions sont accessibles même lorsque la section est repliée.
            toggle("section:skills")
            header = menu("section:skills").locator(":scope > summary")
            buttons = header.locator(".profile-header-actions button")
            assert buttons.count() == 2
            assert buttons.nth(0).get_attribute("aria-label") == "Ajouter une catégorie"
            assert buttons.nth(1).get_attribute("aria-label") == "Ajouter une compétence"
            assert buttons.nth(0).locator("svg path").get_attribute("d") != buttons.nth(1).locator(
                "svg path"
            ).get_attribute("d")
            header.get_by_role("button", name="Ajouter une catégorie", exact=True).click()
            add_category = page.locator("#profile-add-skill_categories")
            assert add_category.evaluate("el => el.open") and not opened("section:skills")
            add_category.get_by_role("button", name="Annuler").click()
            header.get_by_role("button", name="Ajouter une compétence", exact=True).click()
            add_skill = page.locator("#profile-add-skills")
            assert add_skill.evaluate("el => el.open") and not opened("section:skills")
            assert page.locator("#profile-add-skills-choice").count() == 0
            add_skill.get_by_role("button", name="Annuler").click()
            toggle("section:skills")
            header.get_by_role("button", name="Ajouter une compétence", exact=True).click()
            assert add_skill.evaluate("el => el.open") and opened("section:skills")
            add_skill.locator('[name="name"]').fill("Pydantic")
            add_skill.locator('[name="category"]').select_option("Backend")
            submit(add_skill.get_by_role("button", name="Ajouter", exact=True))
            for key in (
                "section:projects",
                "record:projects:1",
                "section:skills",
                "category:Backend",
            ):
                assert opened(key), key
            assert not opened("category:Cloud")
            assert add_skill.evaluate("el => el.open")
            assert add_skill.locator('[name="name"]').input_value() == ""
            add_skill.get_by_role("button", name="Annuler").click()
            menu("section:skills").get_by_role(
                "button", name="Ajouter une catégorie", exact=True
            ).click()
            add_category = page.locator("#profile-add-skill_categories")
            add_category.locator('[name="name"]').fill("Calcul scientifique")
            submit(add_category.get_by_role("button", name="Ajouter", exact=True))
            assert add_category.evaluate("el => el.open")
            add_category.get_by_role("button", name="Annuler").click()
            assert not opened("category:Calcul scientifique")
            assert opened("category:Backend") and opened("record:projects:1")

            # Le stylo ouvre un dialogue sans modifier l'état de la catégorie.
            page.get_by_role("button", name="Modifier les compétences : Backend").click()
            dialog = page.locator('dialog[data-skill-dialog="Backend"]')
            assert dialog.evaluate("el => el.open") and opened("category:Backend")
            dialog.locator('.skill-dialog-add [name="name"]').fill("FastAPI")
            submit(dialog.locator(".skill-dialog-add button"))
            assert dialog.evaluate("el => el.open")
            assert dialog.locator('input[value="FastAPI"]').count() == 1
            # Déplacer une compétence sans ouvrir la catégorie de destination.
            row = dialog.locator('[data-skill-index="1"]')
            row.locator('[name="category"]').select_option("Cloud")
            submit(row.get_by_role("button", name="Enregistrer"))
            assert dialog.evaluate("el => el.open")
            assert opened("category:Backend") and not opened("category:Cloud")
            assert dialog.locator('input[value="Python"]').count() == 0
            dialog.get_by_role("button", name="Fermer").click()
            # Le stylo d'une catégorie fermée ne la déplie pas.
            page.get_by_role("button", name="Modifier les compétences : Cloud").click()
            cloud = page.locator('dialog[data-skill-dialog="Cloud"]')
            assert cloud.evaluate("el => el.open") and not opened("category:Cloud")
            submit(cloud.get_by_role("button", name="Supprimer Docker"))
            assert cloud.evaluate("el => el.open")
            assert cloud.locator('input[value="Docker"]').count() == 0
            assert cloud.locator('input[value="Python"]').count() == 1
            cloud.get_by_role("button", name="Fermer").click()
            toggle("category:Cloud")
            assert opened("category:Cloud") and opened("category:Backend")

            # Supprimer une catégorie vide ne change pas les autres menus.
            submit(page.get_by_role("button", name="Supprimer la catégorie Vide"))
            assert menu("category:Vide").count() == 0
            assert opened("category:Cloud") and opened("category:Backend")
            assert opened("record:projects:1")
            # Modifier depuis l'en-tête d'une fiche fermée, puis annuler.
            assert not opened("record:projects:0")
            menu("record:projects:0").get_by_role("button", name="Modifier").click()
            assert opened("record:projects:0")
            menu("record:projects:0").get_by_role("button", name="Annuler").click()
            # Supprimer depuis le titre sans ouvrir la fiche.
            toggle("record:projects:0")
            assert not opened("record:projects:0")
            submit(menu("record:projects:0").get_by_role("button", name="Supprimer"))
            assert opened("record:projects:0")
            assert "Projet B" in menu("record:projects:0").locator(":scope > summary").inner_text()
            assert not opened("record:projects:1")
            toggle("category:Backend")
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
            storage = snapshot()
            render()
            assert not opened("category:Backend") and opened("category:Cloud")
            assert opened("section:skills") and opened("section:projects")
        finally:
            browser.close()
