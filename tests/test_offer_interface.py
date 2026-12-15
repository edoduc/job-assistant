"""Non-régressions de la refonte du tableau et du matching."""

from pathlib import Path

from test_semantic_ollama import response

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.semantic.ollama import validated_result

ROOT = Path(__file__).resolve().parents[1]


def test_interface_contains_async_favorite_and_rejected_checkboxes():
    template = (ROOT / "src/job_assistant/web/templates/jobs.html").read_text(encoding="utf-8")
    assert 'class="favorite-toggle"' in template
    assert 'name="rejected"' in template
    assert 'name="favorite"' in template
    assert 'name="q"' not in template
    assert 'name="status"' not in template
    js = (ROOT / "src/job_assistant/web/static/jobs.js").read_text(encoding="utf-8")
    assert "event.preventDefault()" in js
    assert "X-Requested-With" in js


def test_detail_has_polling_overlay_preview_and_context():
    template = (ROOT / "src/job_assistant/web/templates/detail.html").read_text(encoding="utf-8")
    assert 'id="analysis-overlay"' in template
    assert 'id="offer-preview"' in template
    assert 'class="context-bar"' in template
    assert "tf.get('confidence')" in template
    assert "cf.get('confidence')" in template
    assert "Confiance globale" in template
    assert "info.publication_date" in template
    assert "info.languages" in template
    assert "info.travel" in template
    assert "Synthèse de l'annonce" not in template
    js = (ROOT / "src/job_assistant/web/static/job_detail.js").read_text(encoding="utf-8")
    assert "analysis-status" in js
    assert "location.reload()" in js


def test_advisor_judgement_is_kept_and_feeds_job_fields_and_list_scores():
    offer = JobOffer(
        title="AI Engineer",
        company="Example",
        source_id="manual",
        external_id="x",
        description=(
            "Développement Python. Missions en robotique. CDI à Paris. 3-5 ans d'expérience."
        ),
        country_code="FR",
        remote_policy=RemotePolicy.HYBRID,
        contract_type=ContractType.CDI,
        seniority=SeniorityLevel.JUNIOR,
    )
    candidate = Candidate(presentation="Je souhaite travailler en robotique.", skills=["Python"])
    search = SearchProfile(
        id="test",
        name="Test",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID],
        contract_types=[ContractType.CDI],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )
    value = response(city="Paris", experience_years=3, contract_label="CDI")
    value["offer_facts"]["city_evidence"] = "Paris"
    value["offer_facts"]["experience_evidence"] = "3-5 ans d'expérience"
    value["technical_fit"]["transferable_skills"] = ["Robotique : stage en robots industriels"]
    value["technical_fit"]["missing_skills"] = ["Java : non maîtrisé"]
    result = validated_result(value, offer, candidate, search)
    assert result["technical_fit"]["transferable_skills"] == [
        "Robotique : stage en robots industriels"
    ]
    assert result["technical_fit"]["missing_skills"] == ["Java : non maîtrisé"]
    assert result["missions"]["main_tasks"] == ["Développer des modèles Python"]
    assert result["conclusion"]["recommended_cv_title"] == "Ingénieur IA"
    assert "offer_facts" not in result
    assert result["experience_years"] == 3
    assert result["city"] == "Paris"
    assert result["skills_score"] == 80
    assert result["aspirations_score"] == 60
