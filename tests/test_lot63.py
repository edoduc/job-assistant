"""LOT 6.3 : seuil junior et écarts d'expérience sans dépendre du YAML personnel."""

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.experience import extract_experience, seniority_from_experience
from job_assistant.ingestion.filtering import Compatibility, assess
from job_assistant.matching import rank_job


def search() -> SearchProfile:
    return SearchProfile(
        id="strict",
        name="Junior France",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID],
        contract_types=[ContractType.CDI],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )


def offer(**changes: object) -> JobOffer:
    values: dict[str, object] = {
        "title": "AI Engineer",
        "company": "Démo",
        "description": "Python",
        "country_code": "FR",
        "remote_policy": "HYBRID",
        "contract_type": "CDI",
        "seniority": "JUNIOR",
        "source_id": "test",
        "external_id": "123",
    }
    values.update(changes)
    return JobOffer.model_validate(values)


def req(years: int, mandatory: bool) -> list[dict[str, object]]:
    return [{"min_years": years, "mandatory": mandatory, "evidence": "phrase exacte"}]


def test_explicit_0_1_2_years_classified_junior() -> None:
    for years in (0, 1, 2):
        results = extract_experience(f"At least {years} years of experience.")
        level, why = seniority_from_experience(results)
        assert level == SeniorityLevel.JUNIOR
        assert f"{years} ans" in why


def test_three_mid_five_senior() -> None:
    for years, expected in (
        (3, SeniorityLevel.MID),
        (4, SeniorityLevel.MID),
        (5, SeniorityLevel.SENIOR),
    ):
        requirements = extract_experience(f"At least {years} years of experience.")
        assert seniority_from_experience(requirements)[0] == expected


def test_preferred_and_unspecified_not_hard_requirement() -> None:
    preferred = extract_experience("Ideally, 6 years of experience in AI.")
    assert preferred and preferred[0].mandatory is False
    assert seniority_from_experience(preferred)[0] == SeniorityLevel.UNKNOWN
    assert seniority_from_experience([])[0] == SeniorityLevel.UNKNOWN


def test_seniority_disagreement_is_review_not_rejection() -> None:
    assessment = assess(offer(seniority="SENIOR"), search())
    assert assessment.compatibility == Compatibility.REVIEW
    assert "écart à examiner" in " ".join(assessment.reasons)


def test_mandatory_gap_penalized_and_reviewed() -> None:
    ranked = rank_job(
        offer(experience_requirements=req(3, True)),
        Candidate(skills=["Python"], years_experience=1),
        search(),
    )
    assert ranked.score == 90
    assert ranked.compatibility == Compatibility.REVIEW
    assert any("1/3" in reason and "-10" in reason for reason in ranked.reasons)


def test_requirement_met_does_not_penalize() -> None:
    ranked = rank_job(
        offer(experience_requirements=req(2, True)),
        Candidate(skills=["Python"], years_experience=2),
        search(),
    )
    assert ranked.score == 100
    assert ranked.compatibility == Compatibility.COMPATIBLE


def test_unknown_candidate_experience_is_reviewed_without_penalty() -> None:
    ranked = rank_job(
        offer(experience_requirements=req(2, True)),
        Candidate(skills=["Python"]),
        search(),
    )
    assert ranked.score == 100
    assert ranked.compatibility == Compatibility.REVIEW
    assert "non renseignée" in " ".join(ranked.reasons)


def test_preferred_years_do_not_penalize() -> None:
    job = offer(experience_requirements=req(6, False))
    ranked = rank_job(job, Candidate(skills=["Python"], years_experience=0), search())
    assert ranked.score == 100
    assert ranked.compatibility == Compatibility.COMPATIBLE
    assert "souhaitée" in " ".join(ranked.reasons)


def test_explicit_country_contract_still_incompatible() -> None:
    ranked = rank_job(
        offer(country_code="GB", contract_type="INTERNSHIP", seniority="SENIOR"),
        Candidate(),
        search(),
    )
    assert ranked.compatibility == Compatibility.INCOMPATIBLE


def test_french_postfixed_mandatory_and_preferred() -> None:
    required = extract_experience("2 ans d'expérience requis pour ce poste.")
    assert required[0].mandatory is True
    assert seniority_from_experience(required)[0] == SeniorityLevel.JUNIOR
    preferred = extract_experience("Une expérience de 2 ans est souhaitée.")
    assert preferred and preferred[0].mandatory is False
    assert seniority_from_experience(preferred)[0] == SeniorityLevel.UNKNOWN
