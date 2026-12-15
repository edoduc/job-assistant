"""Prompts du conseiller, remplissage du modèle utilisateur et durées calculées par le code."""

from datetime import date

import pytest

from job_assistant.domain.candidate import Candidate, Education, Experience
from job_assistant.domain.enums import ContractType
from job_assistant.domain.job import JobOffer
from job_assistant.semantic.ollama import (
    RETRY_PREFIX,
    SYSTEM,
    _duration_label,
    _make_prompt,
    profile_fragments,
    split_user_prompt,
)
from job_assistant.semantic.settings import LlmSettings, TaskSettings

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


def test_system_prompt_asks_for_short_bullets_facts_and_a_json_only_answer():
    assert SYSTEM.startswith(
        "**Rôle**\n\nTu es un conseiller en recrutement et en orientation professionnelle"
    )
    assert "Tu agis comme un conseiller personnel du candidat" in SYSTEM
    assert "Arrondir les scores au multiple de 5" in SYSTEM
    assert "ESN/conseil sans client ou mission identifié" in SYSTEM
    assert "cumulatif ou alternatif" in SYSTEM
    assert "Renseigner technical_fit.confidence et career_fit.confidence séparément" in SYSTEM
    assert "75–85 : forte correspondance" in SYSTEM
    assert "60–70 : bonne correspondance" in SYSTEM
    assert "ne pas réduire la couverture des sections 2 et 3" in SYSTEM
    assert "Ne retourner aucun texte avant ou après le JSON." in SYSTEM
    # Les informations factuelles sont demandées avant le format de sortie.
    assert SYSTEM.index("offer_facts") < SYSTEM.index("**Format de sortie**")
    for field in ("city", "experience_years", "contract_label", "remote_label", "remote_days"):
        assert field in SYSTEM
    for value in ("strongly_recommended", "not_recommended", "low", "high"):
        assert value in SYSTEM
    for section in ("missions", "technical_fit", "career_fit", "additional_information"):
        assert section in SYSTEM


def test_french_output_is_required_whatever_the_offer_language():
    assert "Tous les textes du JSON" in SYSTEM
    assert "même lorsque l’offre est rédigée en anglais" in SYSTEM
    assert "en français" in RETRY_PREFIX
    listing = JobOffer(
        title="AI Engineer",
        company="Acme",
        source_id="manual",
        external_id="7",
        description="You will build ML pipelines.",
    )
    assert "en français" in _make_prompt(listing, Candidate())
    assert _make_prompt(listing, Candidate(), retry=True).startswith(RETRY_PREFIX)


def test_user_prompt_puts_profile_and_offer_data_in_the_right_places():
    person = Candidate(
        presentation="Je veux faire de la robotique.",
        experiences=[
            Experience(
                job_title="Ingénieur IA",
                organization="Acme",
                start_date="2024-07",
                end_date="2025-01",
                description="Vision.",
            )
        ],
        education=[Education(qualification="Master IA", institution="Paris")],
        projects=[{"name": "Projet X", "description": "Segmentation."}],
        skills=["Python", "PyTorch"],
        qualities=["Autonomie", "Rigueur"],
        languages=[
            {
                "name": "Anglais",
                "level": "Professionnel",
                "description": "Certification linguistique 85/100",
            }
        ],
    )
    listing = JobOffer(
        title="AI Engineer",
        company="Acme",
        source_id="manual",
        external_id="1",
        description="Mission {{presentation}} à Paris.",
        location_text="Paris, France",
        contract_type=ContractType.UNKNOWN,
    )
    user = _make_prompt(listing, person)
    assert "{{" not in user.replace("{{presentation}} à Paris", "")
    # Une valeur contenant un repère n'est jamais réinterprétée.
    assert "Mission {{presentation}} à Paris." in user

    def block(tag):
        return user.split(f"<{tag}>")[1].split(f"</{tag}>")[0]

    assert "Je veux faire de la robotique." in block("presentation")
    assert "Intitulé : Ingénieur IA" in block("experiences")
    assert "Durée : environ 6 mois" in block("experiences")
    assert "Diplôme : Master IA" in block("formations")
    assert "Nom : Projet X" in block("projets")
    assert "Python, PyTorch" in block("competences")
    assert "Langues : Anglais (Professionnel — Certification linguistique 85/100)" in block(
        "competences"
    )
    assert block("qualites").strip() == "Autonomie, Rigueur"
    offer_block = block("offre_emploi")
    assert "Intitulé : AI Engineer" in offer_block
    assert "Entreprise : Acme" in offer_block
    assert "Localisation : Paris, France" in offer_block
    assert "Type de contrat : Non renseigné" in offer_block
    assert user.index("<profil_candidat>") < user.index("<offre_emploi>")
    assert user.endswith("même si l’offre est rédigée en anglais ou dans une autre langue.")
    assert "Donne-moi une recommandation claire, argumentée et personnalisée." in user


def test_explicit_mobility_statement_is_excluded_from_offer_analysis():
    person = Candidate(
        presentation=(
            "Expérimenté en conduite de projets. "
            "Actuellement basé en Île-de-France, je suis ouvert à la mobilité. "
            "J'ai dirigé des équipes pluridisciplinaires."
        )
    )
    listing = JobOffer(
        title="Responsable de projet",
        company="Acme",
        source_id="manual",
        external_id="mobility",
        description="Pilotage de projets.",
        location_text="Lyon, France",
    )

    user = _make_prompt(listing, person)
    assert "Actuellement basé" not in user
    assert "ouvert à la mobilité" not in user
    assert "Expérimenté en conduite de projets." in user
    assert "J'ai dirigé des équipes pluridisciplinaires." in user


def test_empty_profile_sections_are_explicit_and_retry_is_shorter():
    listing = JobOffer(
        title="T", company="C", source_id="manual", external_id="2", description="Texte."
    )
    user = _make_prompt(listing, Candidate())
    assert user.count("Non renseigné.") >= 5
    assert _make_prompt(listing, Candidate(), retry=True).startswith("Réponse très courte")


def test_user_prompt_can_be_split_for_the_context_gauge():
    listing = JobOffer(
        title="T", company="C", source_id="manual", external_id="3", description="Description."
    )
    user = _make_prompt(listing, Candidate(presentation="Ma présentation."))
    profile, offer_text = split_user_prompt(user)
    assert "Ma présentation." in profile
    assert "Description." in offer_text
    assert "Ma présentation." not in offer_text
    assert split_user_prompt("prompt libre") is None


def test_analysis_prompt_scrubs_personal_values_and_profile_urls(tmp_path, monkeypatch):
    personal = tmp_path / "personal.yaml"
    personal.write_text(
        """
name: "Jane Candidate"
contact:
  email: "jane.candidate@example.org"
  phone_display: "06 12 34 56 78"
  phone_uri: "tel:+33612345678"
  linkedin:
    url: "https://linkedin.example/jane-candidate"
  github:
    url: "https://github.example/jane-candidate"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(personal))
    person = Candidate(
        presentation=(
            "Jane Candidate, joindre jane.candidate@example.org ou 06 12 34 56 78. "
            "Compétences : Python."
        ),
        experiences=[
            Experience(
                job_title="Ingénieur IA",
                organization="Acme",
                url="https://linkedin.example/jane-candidate",
                description="Contact jane.candidate@example.org; Python en production.",
            )
        ],
        urls=[{"title": "GitHub", "url": "https://github.example/jane-candidate"}],
    )
    listing = JobOffer(
        title="AI Engineer",
        company="Acme",
        source_id="manual",
        external_id="privacy",
        description="Poste Python avec contact jane.candidate@example.org.",
    )
    prompt = _make_prompt(listing, person)
    for private in (
        "Jane Candidate",
        "jane.candidate@example.org",
        "06 12 34 56 78",
        "tel:+33612345678",
        "linkedin.example",
        "github.example",
    ):
        assert private.casefold() not in prompt.casefold()
    assert "Python" in prompt and "Ingénieur IA" in prompt


def test_removed_analysis_mode_is_tolerated_in_old_settings():
    legacy = TaskSettings.model_validate({"model": "qwen2.5:3b", "analysis_mode": "staged"})
    assert "analysis_mode" not in legacy.model_dump()
    assert "analysis_mode" not in LlmSettings(llm=legacy).model_dump()["llm"]
    assert TaskSettings().num_ctx >= 16384
