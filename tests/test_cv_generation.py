"""Génération du contenu du CV : appel LLM dédié, validation stricte, faits du profil."""

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest
from cv_support import (
    EMAIL,
    NAME,
    content_data,
    generation_data,
    sample_analysis,
    sample_candidate,
    sample_content,
    sample_offer,
    sample_personal,
)

from job_assistant.cv import generation
from job_assistant.cv.generation import (
    CvGenerationError,
    apply_source_facts,
    format_period,
    generate_cv_content,
)
from job_assistant.cv.privacy import CvContext, PrivacyError, SourceRef, build_context
from job_assistant.cv.prompts import CV_FULLER_INSTRUCTION, CV_SHORTER_INSTRUCTION, CV_SYSTEM
from job_assistant.cv.schema import CvContent, CvGeneration
from job_assistant.semantic.llm_client import ChatReply
from job_assistant.semantic.settings import TaskSettings


class FakeChat:
    def __init__(self, *replies: dict | str) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []

    async def __call__(self, client, settings, system, user, schema, **kwargs) -> ChatReply:
        self.calls.append(
            {"system": system, "user": user, "schema": schema, "url": kwargs.get("ollama_url")}
        )
        reply = self.replies.pop(0)
        return ChatReply(content=reply if isinstance(reply, str) else json.dumps(reply))


@pytest.fixture
def personal(tmp_path):
    return sample_personal(tmp_path)


@pytest.fixture
def context(personal) -> CvContext:
    return build_context(sample_candidate(), sample_offer(), sample_analysis(), personal, "fr")


def run(context, personal, language="fr", **kwargs):
    return asyncio.run(
        generate_cv_content(
            context,
            language,
            personal,
            settings=TaskSettings(),
            base_url="http://localhost:11434",
            **kwargs,
        )
    )


def test_generation_uses_dedicated_prompt_and_schema(monkeypatch, context, personal) -> None:
    fake = FakeChat(generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    content = run(context, personal)
    call = fake.calls[0]
    assert call["system"] == CV_SYSTEM
    assert call["schema"] == generation.CvGeneration.model_json_schema()
    assert "education" not in call["schema"]["properties"]
    assert "languages" not in call["schema"]["properties"]
    assert call["url"] == "http://localhost:11434/api/chat"
    assert "AI Engineer" in call["user"]
    assert "Kubernetes" in call["user"]
    for secret in (NAME, EMAIL, "Dupont", "06 12", "linkedin.com"):
        assert secret not in call["user"]
    assert isinstance(content, CvContent)
    assert content.education[0].degree == "Master IA"
    assert content.education[0].dates == "2023 – 2025"
    assert [item.language for item in content.languages] == ["Français"]


def test_cv_generation_accepts_candidates_from_different_non_ai_domains(
    monkeypatch, personal, tmp_path
):
    from job_assistant.domain.candidate import Candidate, Education, Experience

    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(tmp_path / "personal.yaml"))
    profiles = [
        (
            Candidate(
                presentation="Jeune diplômée en comptabilité.",
                education=[
                    Education(qualification="Licence comptable", institution="Université Exemple")
                ],
                skills=[{"name": "Comptabilité", "category": "Finance"}],
            ),
            "Comptable junior",
        ),
        (
            Candidate(
                presentation="Professionnel expérimenté de la logistique.",
                experiences=[
                    Experience(
                        job_title="Responsable logistique",
                        organization="Entreprise Exemple",
                        description="Coordination des flux et des stocks.",
                    )
                ],
                skills=[{"name": "Gestion des stocks", "category": "Logistique"}],
            ),
            "Responsable des opérations",
        ),
        (
            Candidate(
                presentation="En reconversion vers la médiation culturelle.",
                experiences=[
                    Experience(
                        job_title="Enseignante",
                        organization="Établissement Exemple",
                        description="Préparation des cours et accompagnement des élèves.",
                    )
                ],
                education=[
                    Education(qualification="Formation en médiation", institution="Centre Exemple")
                ],
                skills=[{"name": "Pédagogie", "category": "Formation"}],
            ),
            "Médiateur culturel",
        ),
        (
            Candidate(
                presentation="Spécialiste des analyses chimiques en laboratoire.",
                experiences=[
                    Experience(
                        job_title="Technicienne de laboratoire",
                        organization="Laboratoire Exemple",
                        description="Préparation des échantillons et contrôle qualité.",
                    )
                ],
                skills=[{"name": "Chromatographie", "category": "Chimie"}],
            ),
            "Technicien de laboratoire",
        ),
    ]
    for candidate, title in profiles:
        offer = sample_offer().model_copy(
            update={
                "title": title,
                "company": "Employeur de démonstration",
                "description": f"Missions et compétences attendues pour le poste de {title}.",
            }
        )
        context = build_context(candidate, offer, {}, personal, "fr")
        candidate_profile = context.payload["candidate_profile"]
        grouped_skills = {}
        for skill in candidate_profile["skills"]:
            grouped_skills.setdefault(skill["category"], []).append(skill["name"])
        response = {
            "title": title,
            "subtitle": ", ".join(skill["name"] for skill in candidate_profile["skills"]),
            "profile": candidate_profile["presentation_and_aspirations"],
            "experiences": [
                {
                    "source_ref": item["ref"],
                    "priority": "high",
                    "bullets": [item["description"] or item["job_title"]],
                }
                for item in candidate_profile["experiences"]
            ],
            "skills": [
                {"category": category, "items": names, "priority": "medium"}
                for category, names in grouped_skills.items()
            ],
            "projects": [],
            "qualities": candidate_profile["qualities"],
        }
        fake = FakeChat(response)
        monkeypatch.setattr(generation, "chat", fake)

        generated = run(context, personal)

        assert generated.title == title
        assert len(fake.calls) == 1
        assert "candidate_profile" in fake.calls[0]["user"]


def test_english_generation_uses_profile_translation_for_protected_highlight(
    monkeypatch, personal, tmp_path
):
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(tmp_path / "personal.yaml"))
    candidate = sample_candidate()
    fact_fr = "Temps de préparation réduit de 6 heures à moins d'une heure."
    fact_en = "Preparation time reduced from 6 hours to under one hour."
    experience = candidate.experiences[0].model_copy(
        update={"cv_highlights": [fact_fr], "cv_highlights_en": [fact_en]}
    )
    candidate = candidate.model_copy(update={"experiences": [experience]})
    context = build_context(candidate, sample_offer(), sample_analysis(), personal, "en")
    response = generation_data()
    response["experiences"][0]["bullets"] = [fact_en]
    fake = FakeChat(response)
    monkeypatch.setattr(generation, "chat", fake)

    result = run(context, personal, language="en")

    user = fake.calls[0]["user"]
    assert fact_en in user
    assert fact_fr not in user
    assert result.experiences[0].bullets == [fact_en]


def test_generation_supports_young_experienced_reconversion_and_non_ai_profiles(
    monkeypatch, personal, tmp_path
):
    from job_assistant.domain.candidate import Candidate, Education, Experience

    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(tmp_path / "personal.yaml"))
    cases = [
        (
            Candidate(
                presentation="Jeune diplômée en comptabilité.",
                education=[
                    Education(qualification="Licence comptable", institution="Université Exemple")
                ],
                skills=[{"name": "Comptabilité", "category": "Finance"}],
            ),
            "Comptable junior",
        ),
        (
            Candidate(
                presentation="Professionnel expérimenté de la logistique.",
                experiences=[
                    Experience(
                        job_title="Responsable logistique",
                        organization="Entreprise Exemple",
                        description="Coordination des flux et des stocks.",
                    )
                ],
                skills=[{"name": "Gestion des stocks", "category": "Logistique"}],
            ),
            "Responsable des opérations",
        ),
        (
            Candidate(
                presentation="En reconversion vers la médiation culturelle.",
                experiences=[
                    Experience(
                        job_title="Enseignante",
                        organization="Établissement Exemple",
                        description="Préparation des cours et accompagnement des élèves.",
                    )
                ],
                education=[
                    Education(qualification="Formation en médiation", institution="Centre Exemple")
                ],
                skills=[{"name": "Pédagogie", "category": "Formation"}],
            ),
            "Médiateur culturel",
        ),
        (
            Candidate(
                presentation="Spécialiste des analyses chimiques en laboratoire.",
                experiences=[
                    Experience(
                        job_title="Technicienne de laboratoire",
                        organization="Laboratoire Exemple",
                        description="Préparation des échantillons et contrôle qualité.",
                    )
                ],
                skills=[{"name": "Chromatographie", "category": "Chimie"}],
            ),
            "Technicien de laboratoire",
        ),
    ]
    for candidate, title in cases:
        offer = sample_offer().model_copy(
            update={
                "title": title,
                "company": "Employeur de démonstration",
                "description": f"Missions et compétences attendues pour le poste de {title}.",
            }
        )
        ctx = build_context(candidate, offer, {}, personal, "fr")
        source_profile = ctx.payload["candidate_profile"]
        grouped_skills = {}
        for skill in source_profile["skills"]:
            grouped_skills.setdefault(skill["category"], []).append(skill["name"])
        response = {
            "title": title,
            "subtitle": ", ".join(skill["name"] for skill in source_profile["skills"]),
            "profile": source_profile["presentation_and_aspirations"],
            "experiences": [
                {
                    "source_ref": item["ref"],
                    "priority": "high",
                    "bullets": [item["description"] or item["job_title"]],
                }
                for item in source_profile["experiences"]
            ],
            "skills": [
                {"category": category, "items": names, "priority": "medium"}
                for category, names in grouped_skills.items()
            ],
            "projects": [],
            "qualities": source_profile["qualities"],
        }
        fake = FakeChat(response)
        monkeypatch.setattr(generation, "chat", fake)

        result = run(ctx, personal)

        assert result.title == title
        assert len(fake.calls) == 1
        assert "candidate_profile" in fake.calls[0]["user"]


def test_fixed_english_education_and_certified_language_are_assembled(monkeypatch, personal):
    from job_assistant.domain.candidate import Candidate

    candidate_data = sample_candidate().model_dump(mode="python")
    candidate_data.update(
        {
            "education": [
                {
                    "id": "ml-engineer",
                    "qualification": "Machine Learning Engineer en alternance",
                    "qualification_en": "Machine Learning Engineer (Work-Study)",
                    "institution": "Institut de démonstration",
                    "institution_en": "Demonstration Institute",
                    "start_date": "2024-01",
                    "end_date": "2025-01",
                    "description": "Formation en cours.",
                    "description_en": "Professional certification training.",
                    "field_of_study": "Machine Learning, bases de données",
                    "field_of_study_en": "Machine Learning, Databases",
                    "status": "in_progress",
                }
            ],
            "languages": [
                {
                    "name": "Anglais",
                    "name_en": "English",
                    "level": "Professionnel",
                    "level_en": "Professional",
                    "certification_name": "Certification C1",
                    "certification_score": 85,
                    "certification_max_score": 100,
                }
            ],
        }
    )
    candidate = Candidate.model_validate(candidate_data)
    fixed_context = build_context(candidate, sample_offer(), sample_analysis(), personal, "en")
    monkeypatch.setattr(generation, "chat", FakeChat(generation_data()))

    content = run(fixed_context, personal, language="en")

    assert content.education[0].degree == "Machine Learning Engineer (Work-Study)"
    assert content.education[0].dates == "2024 – in progress"
    assert content.education[0].details == "Machine Learning, Databases"
    assert [(item.language, item.level) for item in content.languages] == [
        ("English", "Professional, Certification C1 85/100")
    ]


def test_cv_prompt_prioritizes_experiences_and_complementary_projects() -> None:
    assert "développe les plus pertinentes" in CV_SYSTEM
    assert "sans répéter une expérience ou son résultat" in CV_SYSTEM
    assert "noms source" in CV_SYSTEM
    assert "ne coupe jamais une chaîne" in CV_SHORTER_INSTRUCTION.lower()


def test_schema_allows_priority_sized_content_and_matches_json_file() -> None:
    schema = CvGeneration.model_json_schema()
    experiences = schema["$defs"]["GeneratedExperience"]["properties"]
    assert experiences["bullets"]["maxItems"] == 7
    assert experiences["priority"]["default"] == "medium"
    assert experiences["priority"]["enum"] == ["high", "medium", "low"]
    assert schema["properties"]["experiences"]["maxItems"] == 12
    assert "education" not in schema["properties"]
    assert "languages" not in schema["properties"]
    assert schema["properties"]["profile"]["maxLength"] == 1100
    assert schema["properties"]["qualities"]["maxItems"] == 6
    static_schema = json.loads(
        (
            Path(__file__).resolve().parents[1] / "src/job_assistant/cv/cv_content.schema.json"
        ).read_text(encoding="utf-8")
    )
    static_experiences = static_schema["$defs"]["GeneratedExperience"]["properties"]
    assert static_experiences["bullets"]["maxItems"] == 7
    assert static_experiences["priority"]["default"] == "medium"
    assert static_experiences["priority"]["enum"] == ["high", "medium", "low"]
    assert static_schema["properties"]["experiences"]["maxItems"] == 12
    assert "education" not in static_schema["properties"]
    assert "languages" not in static_schema["properties"]
    assert static_schema["properties"]["qualities"]["maxItems"] == 6


def test_profile_facts_override_model_facts(monkeypatch, context, personal) -> None:
    monkeypatch.setattr(generation, "chat", FakeChat(generation_data()))
    content = run(context, personal)
    assert content.experiences[0].role == "Stagiaire développement"
    assert content.experiences[0].company == "Entreprise de démonstration"
    assert content.experiences[0].dates == "Févr. 2025 – Juil. 2025"
    assert content.education[0].degree == "Master IA"
    assert content.education[0].institution == "Établissement fictif"
    assert content.education[0].dates == "2023 – 2025"
    assert content.projects[0].title == "Classification d'images"


def test_required_source_cannot_be_omitted(monkeypatch, personal) -> None:
    candidate = sample_candidate()
    required_experience = candidate.experiences[0].model_copy(update={"cv_priority": "required"})
    candidate = candidate.model_copy(update={"experiences": [required_experience]})
    required_context = build_context(candidate, sample_offer(), sample_analysis(), personal, "fr")
    assert required_context.payload["required_source_refs"] == ["exp1"]
    assert required_context.payload["candidate_profile"]["experiences"][0]["cv_priority"] == "high"
    omitted = generation_data()
    omitted["experiences"] = []
    fake = FakeChat(omitted, generation_data())
    monkeypatch.setattr(generation, "chat", fake)

    result = run(required_context, personal)

    assert len(fake.calls) == 2
    assert "toutes les expériences obligatoires du profil" in fake.calls[1]["user"]
    assert result.experiences[0].source_ref == "exp1"
    assert result.experiences[0].priority == "required"


def test_optional_transverse_assignment_needs_internal_reason(monkeypatch, personal) -> None:
    from job_assistant.domain.candidate import Experience

    candidate = sample_candidate()
    core = candidate.experiences[0].model_copy(
        update={"id": "core", "mandatory": True, "cv_priority": "high"}
    )
    optional = Experience(
        id="duty",
        job_title="Duty Officer de rang 1",
        organization="Entreprise maritime fictive",
        start_date="2019-08",
        end_date="2022-08",
        description="Assistance d'urgence et analyse d'incidents maritimes.",
        mandatory=False,
        include_by_default=False,
        experience_type="transverse_assignment",
        parent_experience="core",
    )
    candidate = candidate.model_copy(update={"experiences": [core, optional]})
    optional_context = build_context(candidate, sample_offer(), sample_analysis(), personal, "fr")
    assert optional_context.payload["required_source_refs"] == ["core"]
    assert optional_context.payload["optional_source_refs"] == ["duty"]
    data = generation_data()
    data["experiences"][0]["source_ref"] = "core"
    data["experiences"].append(
        {
            "source_ref": "duty",
            "priority": "medium",
            "bullets": ["Assistance technique aux équipages de méthaniers."],
        }
    )
    repaired = {
        **data,
        "experiences": [
            data["experiences"][0],
            {
                **data["experiences"][1],
                "selection_reason": "Valorise la gestion des risques maritimes.",
            },
        ],
    }
    fake = FakeChat(data, repaired)
    monkeypatch.setattr(generation, "chat", fake)

    content = run(optional_context, personal)

    assert len(fake.calls) == 2
    assert "mission transverse facultative exige une justification" in fake.calls[1]["user"]
    assert [item.source_ref for item in content.experiences] == ["core", "duty"]
    assert "selection_reason" not in json.dumps(content.model_dump())


def test_project_target_is_advisory(monkeypatch, personal):
    from job_assistant.domain.candidate import Candidate

    candidate_data = sample_candidate().model_dump(mode="python")
    candidate_data["projects"] = [
        {
            "id": f"project-{index}",
            "name": f"Projet {index}",
            "description": f"Faits projet {index}",
        }
        for index in range(1, 4)
    ]
    candidate = Candidate.model_validate(candidate_data)
    project_context = build_context(candidate, sample_offer(), sample_analysis(), personal, "fr")
    assert project_context.payload["project_selection_target"] == 3
    too_few = generation_data()
    too_few["projects"] = [{"source_ref": "project-1", "description": "Résumé factuel."}]
    fake = FakeChat(too_few)
    monkeypatch.setattr(generation, "chat", fake)
    content = run(project_context, personal)
    assert len(fake.calls) == 1
    assert len(content.projects) == 1


def test_profile_highlight_cannot_be_omitted(monkeypatch, context, personal) -> None:
    omitted = generation_data()
    omitted["experiences"][0]["bullets"] = ["Autre réalisation pertinente"]
    fake = FakeChat(omitted, generation_data())
    monkeypatch.setattr(generation, "chat", fake)

    result = run(context, personal)

    assert len(fake.calls) == 2
    assert "réalisations marquées à préserver" in fake.calls[1]["user"]
    assert "Prototype d'analyse d'images" in result.experiences[0].bullets


def test_english_dates(monkeypatch, context, personal) -> None:
    monkeypatch.setattr(generation, "chat", FakeChat(generation_data()))
    content = run(context, personal, language="en")
    assert content.experiences[0].dates == "Feb 2025 – Jul 2025"


def test_format_period_cases() -> None:
    today = date(2026, 1, 15)
    current = SourceRef("experience", "X", "2025-02", None, True)
    assert format_period(current, "fr", today) == "Févr. 2025 – Présent"
    assert format_period(current, "en", today) == "Feb 2025 – Present"
    pending = SourceRef("education", "X", "2025-09", "2026-06")
    assert format_period(pending, "fr", today) == "Sept. 2025 – Juin 2026 (en cours)"
    assert format_period(SourceRef("education", "X"), "fr", today) == ""
    assert (
        format_period(
            SourceRef("education", "Institut de démonstration", "2024-01", "2024"), "fr", today
        )
        == "2024"
    )


def test_entries_follow_reverse_chronological_order() -> None:
    data = content_data()
    first = {**data["experiences"][0], "source_ref": "exp1", "role": "Ancien"}
    second = {**data["experiences"][0], "source_ref": "exp2", "role": "Récent"}
    content = sample_content(experiences=[first, second])
    refs = {
        "exp1": SourceRef("experience", "A", "2020-01", "2021-01"),
        "exp2": SourceRef("experience", "B", "2022-01", None, True),
    }
    ordered = apply_source_facts(content, refs, "fr")
    assert [item.role for item in ordered.experiences] == ["Récent", "Ancien"]
    unknown = apply_source_facts(
        sample_content(experiences=[{**first, "source_ref": None}, second]), refs, "fr"
    )
    assert [item.role for item in unknown.experiences] == ["Ancien", "Récent"]


def test_invalid_json_triggers_one_repair(monkeypatch, context, personal) -> None:
    fake = FakeChat("{pas du json", generation_data())
    trace = {}
    monkeypatch.setattr(generation, "chat", fake)
    assert run(context, personal, trace=trace).title == "Ingénieur IA"
    assert len(fake.calls) == 2
    assert trace["llm_attempts"] == 2
    assert trace["repair_attempts"] == 1
    assert len(trace["llm_calls"]) == 2
    assert "problems" in fake.calls[1]["user"]


def test_schema_violations_are_rejected(monkeypatch, context, personal) -> None:
    too_long = {**generation_data(), "title": "x" * 200}
    extra = {**generation_data(), "photo": "ignored"}
    fake = FakeChat(too_long, extra)
    monkeypatch.setattr(generation, "chat", fake)
    with pytest.raises(CvGenerationError):
        run(context, personal)
    assert len(fake.calls) == 2


def test_unknown_source_reference_is_rejected(monkeypatch, context, personal) -> None:
    data = generation_data()
    data["experiences"][0]["source_ref"] = "exp9"
    fake = FakeChat(data, generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    assert run(context, personal).experiences[0].source_ref == "exp1"
    assert "source_ref" in fake.calls[1]["user"]


def test_duplicate_source_reference_is_rejected(monkeypatch, context, personal) -> None:
    data = generation_data()
    data["experiences"].append({**data["experiences"][0]})
    fake = FakeChat(data, generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    result = run(context, personal)
    assert len(result.experiences) == 1
    assert "même source ne peut être répétée" in fake.calls[1]["user"]


def test_exact_skill_and_quality_duplicates_trigger_repair(monkeypatch, context, personal) -> None:
    data = generation_data()
    data["skills"][1]["items"] = ["Python"]
    data["qualities"] = ["Rigueur", "rigueur"]
    fake = FakeChat(data, generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    run(context, personal)
    assert "compétences exactes ne doivent pas être répétées" in fake.calls[1]["user"]
    assert "qualités exactes ne doivent pas être répétées" in fake.calls[1]["user"]


def test_project_already_named_in_experience_is_rejected(context, personal) -> None:
    payload = json.loads(json.dumps(context.payload))
    experience = payload["candidate_profile"]["experiences"][0]
    experience["description"] += " Classification d'images"
    duplicated_context = CvContext(payload, context.refs, context.removed)
    content, problems = generation._parse(
        json.dumps(generation_data()), duplicated_context, personal
    )
    assert content is None
    assert "un projet déjà décrit dans une expérience doit être omis" in problems


def test_model_cannot_return_personal_data(monkeypatch, context, personal) -> None:
    leaking = generation_data()
    leaking["profile"] = f"Écrire à {EMAIL}"
    fake = FakeChat(leaking, generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    content = run(context, personal)
    assert EMAIL not in content.profile
    # La demande de correction ne renvoie pas la valeur privée au modèle.
    assert EMAIL not in fake.calls[1]["user"]
    persistent = FakeChat(leaking, leaking)
    monkeypatch.setattr(generation, "chat", persistent)
    with pytest.raises(CvGenerationError):
        run(context, personal)


def test_markup_added_by_the_model_is_removed(monkeypatch, context, personal) -> None:
    data = generation_data()
    data["experiences"][0]["bullets"] = [
        "- **Prototype d'analyse d'images**",
        "`Python` en production",
    ]
    monkeypatch.setattr(generation, "chat", FakeChat(data))
    bullets = run(context, personal).experiences[0].bullets
    assert bullets == ["Prototype d'analyse d'images", "Python en production"]


def test_shorter_request_sends_previous_content(monkeypatch, context, personal) -> None:
    fake = FakeChat(generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    run(context, personal, density="shorter", previous=sample_content())
    user = fake.calls[0]["user"]
    assert CV_SHORTER_INSTRUCTION in user
    assert "previous_cv_content" in user


def test_fuller_request_sends_only_previous_editorial_content(monkeypatch, context, personal):
    fake = FakeChat(generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    run(context, personal, density="fuller", previous=sample_content())
    user = fake.calls[0]["user"]
    assert CV_FULLER_INSTRUCTION in user
    assert "previous_cv_content" in user
    previous = user.split('"previous_cv_content": ', 1)[1]
    assert '"education"' not in previous
    assert '"languages"' not in previous


def test_unsupported_language_and_blocked_payload(monkeypatch, context, personal) -> None:
    fake = FakeChat(generation_data())
    monkeypatch.setattr(generation, "chat", fake)
    with pytest.raises(CvGenerationError):
        run(context, personal, language="de")
    leaking = CvContext(payload={"texte": NAME}, refs={}, removed=0)
    with pytest.raises(PrivacyError):
        run(leaking, personal)
    assert fake.calls == []


def test_four_projects_seven_bullets_and_advisory_categories(monkeypatch, personal):
    from job_assistant.domain.candidate import Project

    candidate = sample_candidate()
    candidate.projects.extend(Project(id=f"extra-{i}", name=f"Projet {i}") for i in range(3))
    candidate.skills[0].category = "Programmation"
    ctx = build_context(candidate, sample_offer(), sample_analysis(), personal, "fr")
    value = generation_data()
    value["skills"][0]["category"] = "Machine Learning"
    value["experiences"][0]["bullets"].extend(f"Puce complémentaire {i}" for i in range(5))
    value["projects"].extend(
        {"source_ref": f"extra-{i}", "description": f"Description {i}", "priority": "high"}
        for i in range(3)
    )
    monkeypatch.setattr(generation, "chat", FakeChat(value))
    result = run(ctx, personal)
    assert len(result.projects) == 4
    assert len(result.experiences[0].bullets) == 7
    assert result.skills[0].category == "Machine Learning"
    assert result.projects[-1].priority == "high"
    assert CvGeneration.model_json_schema()["properties"]["projects"]["maxItems"] == 4


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_same_year_education_only_one_year(monkeypatch, personal, lang):
    from job_assistant.domain.candidate import Education

    candidate = sample_candidate()
    candidate.education = [
        Education(
            qualification="Machine Learning Engineer",
            institution="Institut de démonstration",
            start_date="2024-01",
            end_date="2024",
            status="in_progress",
        )
    ]
    ctx = build_context(candidate, sample_offer(), sample_analysis(), personal, lang)
    monkeypatch.setattr(generation, "chat", FakeChat(generation_data()))
    result = run(ctx, personal, language=lang)
    assert result.education[0].institution == "Institut de démonstration"
    assert result.education[0].dates == "2024"


@pytest.mark.parametrize("language", ["fr", "en"])
def test_education_uses_current_titles_institutions_and_fields_only(
    monkeypatch, personal, language
):
    from job_assistant.domain.candidate import Education

    candidate = sample_candidate()
    candidate.education = [
        Education(
            id="degree",
            qualification="Intitulé actuel",
            qualification_en="Current degree",
            institution="École A - École B",
            institution_en="School A / School B",
            field_of_study="Mécanique, matériaux",
            field_of_study_en="Mechanics, materials",
            description="Description longue à exclure",
            description_en="Long description to exclude",
            start_date="2026-01",
            end_date="2026",
        ),
        Education(
            id="empty",
            qualification="Autre formation",
            institution="Université",
            description="Ne pas utiliser comme remplacement",
            description_en="No fallback to description",
            start_date="2008-09",
            end_date="2012-06",
        ),
    ]
    ctx = build_context(candidate, sample_offer(), sample_analysis(), personal, language)
    ctx.payload["generalist_cv_reference"] = {
        "education": [
            {
                "source_ref": "degree",
                "degree": "Ancien titre",
                "institution": "Ancienne école",
                "details": "Ancienne description",
            }
        ]
    }
    monkeypatch.setattr(generation, "chat", FakeChat(generation_data()))
    result = run(ctx, personal, language=language)
    first, second = result.education
    assert (first.degree, first.institution, first.details) == (
        ("Intitulé actuel", "École A - École B", "Mécanique, matériaux")
        if language == "fr"
        else ("Current degree", "School A / School B", "Mechanics, materials")
    )
    assert first.dates == "2026"
    assert second.details == ""
    assert second.dates == "2008 – 2012"
