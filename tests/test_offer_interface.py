"""Non-régressions de la refonte du tableau et du matching."""

from pathlib import Path

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.semantic.ollama import validated_result

ROOT = Path(__file__).resolve().parents[1]


def test_interface_contains_async_favorite_and_rejected_checkboxes():
    template = (ROOT / "src/job_assistant/web/templates/jobs.html").read_text()
    assert 'class="favorite-toggle"' in template
    assert 'name="rejected"' in template
    assert 'name="favorite"' in template
    assert 'name="q"' not in template
    assert 'name="status"' not in template
    js = (ROOT / "src/job_assistant/web/static/jobs.js").read_text()
    assert "event.preventDefault()" in js
    assert "X-Requested-With" in js


def test_detail_has_polling_overlay_preview_and_context():
    template = (ROOT / "src/job_assistant/web/templates/detail.html").read_text()
    assert 'id="analysis-overlay"' in template
    assert 'id="offer-preview"' in template
    assert 'class="context-bar"' in template
    assert "Synthèse de l'annonce" not in template
    js = (ROOT / "src/job_assistant/web/static/job_detail.js").read_text()
    assert "analysis-status" in js
    assert "location.reload()" in js


def test_verified_bullets_and_explicit_gaps():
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
    result = validated_result(
        {
            "missions": [{"text": "Développement Python", "evidence": "Développement Python"}],
            "requirements": [
                {
                    "skill": "Python",
                    "offer_evidence": "Python",
                    "profile_evidence": "Python",
                    "assessment": "MATCH",
                },
                {
                    "skill": "Robotique",
                    "offer_evidence": "robotique",
                    "profile_evidence": "",
                    "assessment": "GAP",
                },
            ],
            "aspirations": [
                {
                    "offer_evidence": "robotique",
                    "profile_evidence": "robotique",
                    "assessment": "MATCH",
                },
            ],
            "comments": [
                {"text": "CDI à Paris", "evidence": "CDI à Paris"},
                {"text": "Fausse info", "evidence": "INVENTÉ"},
            ],
            "city": "Paris",
            "city_evidence": "CDI à Paris",
            "experience_evidence": "3-5 ans d'expérience",
        },
        offer,
        candidate,
        search,
    )
    assert result["missions"] == ["Développement Python"]
    assert result["matched"] == ["Python"]
    assert result["unverified"] == ["Robotique"]
    assert result["missing"] == []
    assert result["aspiration_matches"] == ["robotique"]
    assert result["comments"] == ["CDI à Paris"]
    assert result["experience_years"] == 3
    assert result["city"] == "Paris"
