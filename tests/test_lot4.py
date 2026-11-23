"""LOT 4 : scoring explicable, filtres métier et suivi persistant."""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from job_assistant.cli import main
from job_assistant.domain.candidate import Candidate, Experience, Project
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.matching import candidate_skills, contains_term, rank_job
from job_assistant.persistence.migrations import upgrade_database
from job_assistant.persistence.models import StoredJob
from job_assistant.persistence.reviews import ReviewStatus, list_reviews, set_review

ROOT = Path(__file__).resolve().parents[1]


def search() -> SearchProfile:
    return SearchProfile(
        id="junior",
        name="Junior AI",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID, RemotePolicy.REMOTE],
        contract_types=[ContractType.CDI, ContractType.CDD],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )


def job(**overrides: object) -> JobOffer:
    data: dict[str, object] = {
        "title": "AI Engineer",
        "company": "Demo",
        "description": "Python, PyTorch, SQL",
        "country_code": "FR",
        "remote_policy": "HYBRID",
        "contract_type": "CDI",
        "seniority": "JUNIOR",
        "source_id": "demo",
        "external_id": "42",
    }
    data.update(overrides)
    return JobOffer.model_validate(data)


def candidate() -> Candidate:
    return Candidate(skills=["Python", "PyTorch", "SQL"])


def test_full_score_and_evidence() -> None:
    ranked = rank_job(job(), candidate(), search())
    assert ranked.score == 100
    assert ranked.compatibility.value == "COMPATIBLE"
    assert ranked.matched_skills == ("Python", "PyTorch", "SQL")
    assert ranked.missing_skills == ()
    assert any("+30" in reason for reason in ranked.reasons)


def test_partial_skill_score() -> None:
    ranked = rank_job(job(description="Knowledge of Python only"), candidate(), search())
    assert ranked.score == 73  # 30 titre + 13 compétences + 30 critères
    assert ranked.missing_skills == ("PyTorch", "SQL")


def test_short_skills_have_word_boundaries() -> None:
    assert not contains_term("PostgreSQL", "SQL")
    assert not contains_term("Career path", "R")
    assert contains_term("SQL and Python", "SQL")
    assert contains_term("Machine-Learning", "machine learning")


def test_accents_and_case() -> None:
    assert contains_term("Vision par ORDINATEUR", "vision par ordinateur")


def test_incompatible_remains_incompatible_despite_high_score() -> None:
    ranked = rank_job(job(seniority="SENIOR"), candidate(), search())
    assert ranked.score == 90
    assert ranked.compatibility.value == "INCOMPATIBLE"


def test_unknown_fields_are_not_assumed_compatible() -> None:
    ranked = rank_job(
        job(contract_type="UNKNOWN", remote_policy="UNKNOWN", seniority="UNKNOWN"),
        candidate(),
        search(),
    )
    assert ranked.score == 70
    assert ranked.compatibility.value == "REVIEW"


def test_candidate_technologies_are_included() -> None:
    person = Candidate(
        skills=["Python"],
        experiences=[Experience(job_title="Dev", organization="Demo", technologies=["PyTorch"])],
        projects=[Project(name="Test", technologies=["pytorch", "FastAPI"])],
    )
    assert candidate_skills(person) == ("Python", "PyTorch", "FastAPI")


def test_no_skills_still_explained() -> None:
    ranked = rank_job(job(), Candidate(), search())
    assert ranked.score == 60
    assert "Aucune compétence" in " ".join(ranked.reasons)


@pytest.fixture
def migrated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database_url = f"sqlite:///{tmp_path / 'lot4.db'}"
    monkeypatch.setenv("JOB_ASSISTANT_MIGRATIONS_DIR", str(ROOT / "migrations"))
    upgrade_database(database_url)
    engine = create_engine(database_url)
    assert "job_reviews" in inspect(engine).get_table_names()
    with Session(engine) as session, session.begin():
        offer = job()
        session.add(
            StoredJob(
                source_id=offer.source_id,
                external_id=offer.external_id,
                title=offer.title,
                company=offer.company,
                canonical_url=None,
                status="OPEN",
                fingerprint="a" * 64,
                payload=offer.model_dump(mode="json"),
                first_seen_at=offer.first_seen_at,
                last_seen_at=offer.last_seen_at,
                missing_successful_runs=0,
            )
        )
    yield engine, database_url
    engine.dispose()


def test_review_create_update_and_list(migrated_db) -> None:
    engine, _ = migrated_db
    first = set_review(engine, "demo", "42", ReviewStatus.SAVED, note="À relire")
    second = set_review(engine, "demo", "42", ReviewStatus.APPLIED)
    assert first.job_id == second.job_id
    reviews = list_reviews(engine)
    assert len(reviews) == 1
    assert reviews[0][0].status == "APPLIED"
    assert reviews[0][0].note == "À relire"
    assert list_reviews(engine, status=ReviewStatus.SAVED) == []
    assert len(list_reviews(engine, status=ReviewStatus.APPLIED)) == 1


def test_review_cannot_create_unknown_offer(migrated_db) -> None:
    engine, _ = migrated_db
    with pytest.raises(ValueError, match="introuvable"):
        set_review(engine, "demo", "absent", ReviewStatus.REJECTED)


def test_review_note_length_validation(migrated_db) -> None:
    engine, _ = migrated_db
    with pytest.raises(ValueError, match="2000"):
        set_review(engine, "demo", "42", ReviewStatus.SAVED, note="x" * 2001)


def test_review_survives_job_content_update(migrated_db) -> None:
    engine, _ = migrated_db
    set_review(engine, "demo", "42", ReviewStatus.SAVED)
    with Session(engine) as session, session.begin():
        stored = session.scalar(select(StoredJob).where(StoredJob.external_id == "42"))
        assert stored is not None
        stored.title = "AI Engineer — updated"
    assert list_reviews(engine)[0][0].status == "SAVED"


def test_cli_review_and_reviews(migrated_db, monkeypatch, capsys) -> None:
    _, database_url = migrated_db
    monkeypatch.setenv("DATABASE_URL", database_url)
    assert main(["jobs", "review", "demo", "42", "--review-status", "SAVED", "--note", "OK"]) == 0
    assert "SUIVI demo/42: SAVED" in capsys.readouterr().out
    assert main(["jobs", "reviews", "--review-status", "SAVED"]) == 0
    assert "[SAVED] demo/42" in capsys.readouterr().out


def test_cli_rank(migrated_db, monkeypatch, tmp_path, capsys) -> None:
    _, database_url = migrated_db
    monkeypatch.setenv("DATABASE_URL", database_url)
    profile = tmp_path / "profile.yaml"
    profile.write_text("candidate:\n  skills: [Python, PyTorch, SQL]\n", encoding="utf-8")
    searches = tmp_path / "searches.yaml"
    searches.write_text(
        "searches:\n  - id: junior\n    name: Junior\n    target_roles: [AI Engineer]\n"
        "    country_codes: [FR]\n    remote_policies: [HYBRID, REMOTE]\n"
        "    contract_types: [CDI]\n    seniority_levels: [JUNIOR]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(searches))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(profile))
    assert main(["jobs", "rank", "--search", "junior"]) == 0
    output = capsys.readouterr().out
    assert "100/100 COMPATIBLE" in output
    assert "Compétences trouvées" in output


def test_cli_rank_requires_search_if_multiple(migrated_db, monkeypatch, tmp_path, capsys) -> None:
    _, database_url = migrated_db
    monkeypatch.setenv("DATABASE_URL", database_url)
    searches = tmp_path / "searches.yaml"
    searches.write_text(
        "searches:\n"
        "  - id: a\n    name: A\n    target_roles: [AI Engineer]\n"
        "    country_codes: [FR]\n    remote_policies: [REMOTE]\n"
        "    contract_types: [CDI]\n    seniority_levels: [JUNIOR]\n"
        "  - id: b\n    name: B\n    target_roles: [AI Engineer]\n"
        "    country_codes: [FR]\n    remote_policies: [REMOTE]\n"
        "    contract_types: [CDI]\n    seniority_levels: [JUNIOR]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(searches))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    assert main(["jobs", "rank"]) == 1
    assert "--search" in capsys.readouterr().err
