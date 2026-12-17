"""Génération documentaire bilingue pour des métiers non techniques fictifs."""

import asyncio
import json

import pytest
from cv_support import EMAIL, NAME, sample_offer, sample_personal
from test_cv_generation import FakeChat

from job_assistant.cover_letter import generation as letters
from job_assistant.cover_letter.latex import render_letter
from job_assistant.cv import generation as cvs
from job_assistant.cv.latex import render_cv
from job_assistant.cv.privacy import build_context
from job_assistant.domain.candidate import Candidate, Education, Experience
from job_assistant.semantic.settings import TaskSettings


@pytest.mark.parametrize("language", ["fr", "en"])
@pytest.mark.parametrize(
    "role,skill,category,achievement_fr,achievement_en",
    [
        (
            "Responsable marketing digital",
            "CRM",
            "Marketing",
            "Hausse de 14% du taux de conversion.",
            "Conversion rate increased by 14%.",
        ),
        (
            "Responsable de magasin",
            "Gestion des stocks",
            "Commerce",
            "Réduction de 12% des ruptures de stock.",
            "Stockouts reduced by 12%.",
        ),
    ],
)
def test_document_pipeline_for_non_technical_career(
    monkeypatch, tmp_path, language, role, skill, category, achievement_fr, achievement_en
):
    personal = sample_personal(tmp_path, photo=None)
    candidate = Candidate(
        presentation=f"Professionnelle expérimentée : {role}.",
        experiences=[
            Experience(
                id="career1",
                job_title=role,
                organization="Entreprise Exemple",
                start_date="2019-03",
                end_date="2025-08",
                mandatory=True,
                description=achievement_fr,
                cv_highlights=[achievement_fr],
                cv_highlights_en=[achievement_en],
            )
        ],
        education=[Education(qualification="Master de gestion", institution="Institut Exemple")],
        skills=[{"name": skill, "category": category}],
    )
    offer = sample_offer().model_copy(
        update={
            "title": role,
            "company": "Société Exemple",
            "description": f"Missions : {skill}.",
        }
    )
    ctx = build_context(candidate, offer, {}, personal, language)
    achievement = achievement_fr if language == "fr" else achievement_en
    ref = ctx.payload["candidate_profile"]["experiences"][0]["ref"]
    response = {
        "title": role,
        "subtitle": skill,
        "profile": candidate.presentation,
        "experiences": [{"source_ref": ref, "priority": "high", "bullets": [achievement]}],
        "skills": [{"category": category, "items": [skill], "priority": "medium"}],
        "projects": [],
        "qualities": [],
    }
    fake_cv = FakeChat(response)
    monkeypatch.setattr(cvs, "chat", fake_cv)
    content = asyncio.run(cvs.generate_cv_content(ctx, language, personal, settings=TaskSettings()))
    assert content.experiences[0].company == "Entreprise Exemple"
    assert achievement in content.experiences[0].bullets
    assert content.education[0].institution == "Institut Exemple"
    assert role in render_cv(content, personal, language)
    assert NAME not in fake_cv.calls[0]["user"] and EMAIL not in fake_cv.calls[0]["user"]
    payload = letters.letter_context(candidate, offer, {}, personal, language, "letter", content)
    assert achievement in json.dumps(payload, ensure_ascii=False)
    paragraphs = (
        [f"Votre poste de {role} correspond à mon parcours."] * 4
        if language == "fr"
        else [f"I would welcome the opportunity to apply my experience in {skill}."] * 4
    )
    fake_letter = FakeChat(
        letters.StructuredLetter(
            company_and_motivation=paragraphs[0],
            candidate_fit=paragraphs[1],
            additional_fit=None,
            future_collaboration=paragraphs[2],
            conclusion=paragraphs[3],
        ).model_dump()
    )
    monkeypatch.setattr(letters, "chat", fake_letter)
    letter = asyncio.run(
        letters.generate_letter_content(
            payload,
            personal,
            TaskSettings(),
            kind="letter",
        )
    )
    assert letter.paragraphs == paragraphs
    assert "Société Exemple" in render_letter(letter, personal, offer, language)
    assert NAME not in fake_letter.calls[0]["user"] and EMAIL not in fake_letter.calls[0]["user"]
