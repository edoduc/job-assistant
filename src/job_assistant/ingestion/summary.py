"""Synthèse factuelle courte, sans LLM ni extrapolation de compétences."""

import re

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer
from job_assistant.matching import RankedJob, candidate_skills, contains_term

_MISSION_WORDS = (
    "développ",
    "concevoir",
    "conception",
    "constru",
    "entraîn",
    "entrain",
    "déploy",
    "deploy",
    "develop",
    "build",
    "design",
    "implement",
    "analy",
    "modèle",
    "model",
    "pipeline",
    "automatis",
    "optimis",
    "mainten",
    "réalis",
    "particip",
    "responsab",
    "mission",
    "projet",
)


def summarize_missions(offer: JobOffer, *, limit: int = 4) -> list[str]:
    """Extraits courts du texte source, sans réécriture inventée."""
    sentences = re.split(r"(?<=[.!?])\s+|\s*[•\n]\s*", offer.description)
    cleaned = [re.sub(r"\s+", " ", s).strip(" -:;\t") for s in sentences]
    selected = [
        s
        for s in cleaned
        if 25 <= len(s) <= 360 and any(key in s.casefold() for key in _MISSION_WORDS)
    ]
    if not selected:
        selected = [s for s in cleaned if 25 <= len(s) <= 360]
    unique = list(dict.fromkeys(selected))
    return [s[:240] + ("…" if len(s) > 240 else "") for s in unique[:limit]]


# Vocabulaire de technologies, utilisé comme indices explicites, pas comme
# extraction exhaustive de toutes les exigences d'une offre.
_TECH_TERMS = (
    "Python",
    "SQL",
    "PyTorch",
    "TensorFlow",
    "scikit-learn",
    "Docker",
    "Kubernetes",
    "Azure",
    "AWS",
    "GCP",
    "Spark",
    "Airflow",
    "MLflow",
    "LangChain",
    "Hugging Face",
    "LLM",
    "NLP",
    "Computer Vision",
    "Git",
    "CI/CD",
    "FastAPI",
    "Java",
    "C++",
    "R",
    "JavaScript",
    "Linux",
)


def profile_analysis(offer: JobOffer, ranked: RankedJob, candidate: Candidate) -> dict:
    reasons = [reason for reason in ranked.reasons if "+" not in reason]
    known = candidate_skills(candidate)
    mentioned_not_declared = [
        name
        for name in _TECH_TERMS
        if contains_term(offer.description, name)
        and not any(contains_term(skill, name) for skill in known)
    ]
    return {
        "missions": summarize_missions(offer),
        "compatibility": ranked.compatibility.value,
        "score": ranked.score,
        "matched": ranked.matched_skills,
        "not_declared": mentioned_not_declared,
        "reasons": reasons,
        "search_id": ranked.search_id,
        "caution": (
            "Score indicatif calculé par règles. Les technologies indiquées comme "
            "non renseignées ne prouvent pas que vous ne les maîtrisez pas. "
            "L'analyse LLM sera ajoutée dans un lot ultérieur."
        ),
    }
