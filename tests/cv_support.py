"""Données fictives communes aux tests du CV personnalisé."""

from pathlib import Path

from job_assistant.cv.personal import PersonalData, load_personal
from job_assistant.cv.schema import CvContent
from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer

JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-data"
NAME = "Jean Dupont"
EMAIL = "jean.dupont@example.org"
PHONE = "06 12 34 56 78"
LINKEDIN = "https://www.linkedin.com/in/jdupont-demo"
GITHUB = "https://github.com/jdupont-demo"

PERSONAL_YAML = f"""
name: "{NAME}"
photo_path: "assets/photo.jpg"
contact:
  phone_display: "{PHONE}"
  phone_uri: "tel:+33612345678"
  email: "{EMAIL}"
  location:
    fr: "Lyon, France"
    en: "Lyon, France"
  linkedin:
    url: "{LINKEDIN}"
    label: "LinkedIn"
  github:
    url: "{GITHUB}"
    label: "GitHub"
interests:
  fr: ["Tennis", "Musique"]
  en: ["Tennis", "Music"]
"""


def write_personal(folder: Path, *, photo: bytes | None = JPEG) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "personal.yaml"
    path.write_text(PERSONAL_YAML, encoding="utf-8")
    if photo is not None:
        (folder / "assets").mkdir(exist_ok=True)
        (folder / "assets" / "photo.jpg").write_bytes(photo)
    return path


def sample_personal(folder: Path, *, photo: bytes | None = JPEG) -> PersonalData:
    return load_personal(write_personal(folder, photo=photo))


def content_data() -> dict:
    return {
        "title": "Ingénieur IA",
        "subtitle": "Python, PyTorch, Vision par ordinateur",
        "profile": "Ingénieur orienté vision par ordinateur, R&D et mise en production.",
        "experiences": [
            {
                "source_ref": "exp1",
                "role": "Stagiaire développement",
                "company": "Invention du modèle",
                "dates": "2000",
                "bullets": ["Prototype d'analyse d'images", "Gain de 20 % sur le temps de calcul"],
            }
        ],
        "education": [
            {
                "source_ref": "edu1",
                "degree": "Master IA",
                "institution": "Invention du modèle",
                "dates": "2000",
                "details": "Apprentissage profond",
            }
        ],
        "skills": [
            {"category": "Programmation", "items": ["Python", "C++ & R"]},
            {"category": "Deep Learning", "items": ["PyTorch"]},
        ],
        "projects": [
            {
                "source_ref": "proj1",
                "title": "Classification d'images",
                "description": "Classifieur entraîné sur données ouvertes.",
            }
        ],
        "qualities": ["Rigueur", "Autonomie"],
        "languages": [
            {"language": "Français", "level": "Natif"},
            {"language": "Anglais", "level": "Courant"},
        ],
    }


def sample_content(**changes) -> CvContent:
    return CvContent.model_validate({**content_data(), **changes})


def sample_candidate(presentation: str = "Développeur IA junior.") -> Candidate:
    return Candidate.model_validate(
        {
            "presentation": presentation,
            "experiences": [
                {
                    "job_title": "Stagiaire développement",
                    "organization": "Entreprise de démonstration",
                    "start_date": "2025-02",
                    "end_date": "2025-07",
                    "description": "Prototype d'analyse d'images.",
                }
            ],
            "education": [
                {
                    "institution": "Établissement fictif",
                    "qualification": "Master IA",
                    "start_date": "2023-09",
                    "end_date": "2025-09",
                }
            ],
            "projects": [{"name": "Classification d'images", "description": "Projet ouvert."}],
            "skills": [{"name": "Python"}, {"name": "PyTorch"}],
            "qualities": ["Rigueur"],
            "languages": [{"name": "Français", "level": "Natif"}],
        }
    )


def sample_offer(description: str = "Python et PyTorch pour la vision.") -> JobOffer:
    return JobOffer(
        title="AI Engineer",
        company="Demo",
        description=description,
        country_code="FR",
        remote_policy="HYBRID",
        contract_type="CDI",
        seniority="JUNIOR",
        source_id="demo",
        external_id="42",
        canonical_url="https://example.org/42",
    )


def sample_analysis() -> dict:
    return {
        "missions": {"main_tasks": ["Entraîner des modèles"], "technologies": ["PyTorch"]},
        "technical_fit": {"matching_skills": ["Python"], "missing_skills": ["Kubernetes"]},
        "career_fit": {"positive_aspects": ["Poste de R&D"]},
        "additional_information": {"company": "Demo"},
        "conclusion": {"recommended_cv_title": "Ingénieur IA", "skills_to_highlight": ["Python"]},
    }
