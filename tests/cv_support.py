"""Données fictives communes aux tests du CV personnalisé."""

import base64
from pathlib import Path

from job_assistant.cv.personal import PersonalData, load_personal
from job_assistant.cv.schema import CvContent
from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer

JPEG = base64.b64decode(
    b"/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIs"
    b"IxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
    b"MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAQABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAA"
    b"AAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAk"
    b"M2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKT"
    b"lJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QA"
    b"HwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdh"
    b"cRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hp"
    b"anN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk"
    b"5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD1yiiigD//2Q=="
)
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
                "priority": "high",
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
            {"category": "Programmation", "items": ["Python", "C++ & R"], "priority": "medium"},
            {"category": "Deep Learning", "items": ["PyTorch"], "priority": "medium"},
        ],
        "projects": [
            {
                "source_ref": "proj1",
                "title": "Classification d'images",
                "description": "Classifieur entraîné sur données ouvertes.",
                "priority": "low",
            }
        ],
        "qualities": ["Rigueur", "Autonomie"],
        "languages": [
            {"language": "Français", "level": "Natif"},
            {"language": "Anglais", "level": "Courant"},
        ],
    }


def generation_data() -> dict:
    return {
        "title": "Ingénieur IA",
        "subtitle": "Python, PyTorch, Vision par ordinateur",
        "profile": "Ingénieur orienté vision par ordinateur, R&D et mise en production.",
        "experiences": [
            {
                "source_ref": "exp1",
                "priority": "high",
                "bullets": [
                    "Prototype d'analyse d'images",
                    "Gain de 20 % sur le temps de calcul",
                ],
            }
        ],
        "skills": [
            {"category": "Programmation", "items": ["Python"], "priority": "medium"},
            {"category": "Deep Learning", "items": ["PyTorch"], "priority": "medium"},
        ],
        "projects": [
            {
                "source_ref": "proj1",
                "description": "Classifieur entraîné sur données ouvertes.",
                "priority": "low",
            }
        ],
        "qualities": ["Rigueur"],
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
                    "cv_highlights": ["Prototype d'analyse d'images"],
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
