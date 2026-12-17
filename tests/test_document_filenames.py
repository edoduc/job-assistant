"""Noms d'enregistrement des documents, indépendants de la langue."""

import pytest
from test_cv_routes import env, generated, post  # noqa: F401

from job_assistant.cover_letter.generation import LetterContent, MessageContent
from job_assistant.web import document_routes
from job_assistant.web.cv_routes import document_basename


@pytest.mark.parametrize("letter,prefix", [(False, "CV"), (True, "Lettre_motivation")])
def test_document_basename(letter, prefix):
    assert document_basename("Élodie Le Gall", "Société & Cie", letter=letter) == (
        f"{prefix}_Elodie_Le_Gall_Societe_Cie_ja"
    )
    assert document_basename("Jean Dupont", "../A/B:C?*", letter=letter) == (
        f"{prefix}_Jean_Dupont_A_B_C_ja"
    )
    assert document_basename("...", "///", letter=letter) == f"{prefix}_Candidat_Entreprise_ja"
    assert len(document_basename("A" * 120, "B" * 500, letter=letter) + ".pdf") < 255


@pytest.mark.parametrize("language", ["fr", "en"])
def test_cv_filename(generated, language):  # noqa: F811
    http, app, _ = generated
    response = post(http, app, "/jobs/1/cv/generate", language=language)
    assert response.status_code == 200
    assert response.json()["basename"] == "CV_Jean_Dupont_Demo_ja"


@pytest.mark.parametrize("language", ["fr", "en"])
def test_letter_filename(env, monkeypatch, language):  # noqa: F811
    http, app, _ = env

    async def fake(*_args, kind, **_kwargs):
        if kind == "letter":
            return LetterContent(paragraphs=["Une phrase de test."] * 4)
        return MessageContent(text="Message de test.")

    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    response = post(http, app, "/jobs/1/letter/generate", language=language, kind="letter")
    assert response.status_code == 200, response.text
    assert response.json()["basename"] == "Lettre_motivation_Jean_Dupont_Demo_ja"
    message = post(http, app, "/jobs/1/letter/generate", language=language, kind="message")
    assert message.status_code == 200, message.text
    assert message.json()["basename"] == f"message-1-demo-ai-engineer-{language}"
