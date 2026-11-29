"""Prompts d'évaluation exigeants et durées d'expérience calculées par le code."""

from datetime import date

import pytest

from job_assistant.domain.candidate import Candidate, Experience
from job_assistant.semantic.ollama import (
    ASPIRATION_SYSTEM,
    CLOSING_REMINDER,
    FACTS_SYSTEM,
    SKILL_SYSTEM,
    SYSTEM,
    _duration_label,
    profile_fragments,
)

TODAY = date(2026, 11, 29)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2026-01", None, "environ 10 mois"),
        ("2013-01", "2020-07", "environ 7 ans et 6 mois"),
        ("2024-07", "2025-01", "environ 6 mois"),
        ("2020-08", "2023-08", "environ 3 ans"),
        ("2026-11", None, "moins d'un mois"),
        ("2026-01", "2030-01", "environ 10 mois"),
        ("2027-01", None, ""),
        (None, None, ""),
        ("2026", None, ""),
    ],
)
def test_experience_duration_is_computed_in_code(start, end, expected):
    assert _duration_label(start, end, TODAY) == expected


def test_profile_experience_shows_duration_only_when_dates_are_known():
    person = Candidate(
        experiences=[
            Experience(
                job_title="Ingénieur IA",
                organization="Acme",
                start_date="2024-07",
                end_date="2025-01",
                description="Vision.",
            ),
            Experience(job_title="Stage", organization="Beta", description="Sans dates."),
        ]
    )
    fragments = profile_fragments(person)
    assert "Durée : environ 6 mois" in fragments["experiences:0"]
    assert "Durée" not in fragments["experiences:1"]


def test_judgement_prompts_demand_precise_evidence():
    for prompt in (SYSTEM, SKILL_SYSTEM):
        assert "MÉTHODE D'ÉVALUATION D'UNE EXIGENCE" in prompt
        assert "lignes « Durée »" in prompt
        assert "choisis UNKNOWN" in prompt
    for prompt in (SYSTEM, ASPIRATION_SYSTEM):
        assert "MÉTHODE DE COMPARAISON AUX ASPIRATIONS" in prompt
        assert "N'invente aucune préférence" in prompt
    assert "années d'expérience" in FACTS_SYSTEM
    assert "Durée" in CLOSING_REMINDER
