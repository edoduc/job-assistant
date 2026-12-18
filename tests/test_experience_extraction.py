"""LOT 2.2 : exigences, preuves, Ollama facultatif et benchmark hors réseau."""

from pathlib import Path

import pytest

from job_assistant.domain.enums import SeniorityLevel
from job_assistant.ingestion.experience import extract_experience

ROOT = Path(__file__).resolve().parents[1]


def offer(description):
    from job_assistant.ingestion.manual_url import build_pasted_offer

    return build_pasted_offer(
        "",
        title="AI Engineer",
        company="Acme",
        description=description + " " + "Description du poste. " * 5,
    )


def test_minimum_five_is_senior() -> None:
    item = offer(description="Minimum 5 years of experience in Python.")
    assert item.seniority == SeniorityLevel.SENIOR
    assert item.experience_requirements[0]["mandatory"] is True
    assert "5 years" in str(item.experience_requirements[0]["evidence"])


def test_three_plus_is_mid() -> None:
    item = offer(description="You have 3+ years of experience building systems.")
    assert item.seniority == SeniorityLevel.MID


def test_preferred_years_not_mandatory() -> None:
    item = offer(description="Ideally, 6 years of experience in AI.")
    assert item.seniority == SeniorityLevel.UNKNOWN
    assert item.experience_requirements[0]["mandatory"] is False


def test_no_years_in_team_bio() -> None:
    item = offer(description="Our team has 10 years of experience.")
    assert item.seniority == SeniorityLevel.UNKNOWN
    assert item.experience_requirements == []
    assert extract_experience("We are a team with 10 years of experience.") == []


def test_company_history_is_not_a_candidate_experience_requirement() -> None:
    assert extract_experience("Fort de plus de 130 ans d’expérience, GE Vernova développe...") == []
    assert extract_experience("Notre entreprise compte 30 ans d’expérience sur le marché.") == []


@pytest.mark.parametrize(
    ("text", "minimum", "maximum"),
    [
        ("Between 3 and 5 years of experience in Data Science.", 3, 5),
        ("From 3 to 5 years of experience in Data Science.", 3, 5),
        ("Entre 3 et 5 ans d’expérience en Data Science.", 3, 5),
        ("De 3 à 5 ans d’expérience en Data Science.", 3, 5),
        ("At least 2 years of experience in Python.", 2, None),
        ("Minimum de 2 années d'expérience en Python.", 2, None),
        ("5 years or more of experience in Python.", 5, None),
        ("5 ans ou plus d'expérience en Python.", 5, None),
    ],
)
def test_experience_ranges_keep_both_bounds(text, minimum, maximum) -> None:
    requirements = extract_experience(text)
    assert len(requirements) == 1
    assert (requirements[0].min_years, requirements[0].max_years) == (minimum, maximum)
