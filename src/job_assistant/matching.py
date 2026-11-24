"""Classement explicable hors-ligne des offres déjà enregistrées."""

import re
import unicodedata
from dataclasses import dataclass

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.filtering import Compatibility, assess


def normalize_term(value: str) -> str:
    text = unicodedata.normalize("NFKD", value.casefold())
    ascii_text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def contains_term(haystack: str, term: str) -> bool:
    """Éviter qu'une compétence courte (SQL, R, C) corresponde dans un autre mot."""
    needle = normalize_term(term)
    return bool(needle and f" {needle} " in f" {normalize_term(haystack)} ")


def candidate_skills(candidate: Candidate) -> tuple[str, ...]:
    """Inclure les technologies démontrées par les expériences et les projets."""
    names = [skill.name for skill in candidate.skills]
    for experience in candidate.experiences:
        names.extend(experience.technologies)
    for project in candidate.projects:
        names.extend(project.technologies)
    unique: dict[str, str] = {}
    for name in names:
        key = normalize_term(name)
        if key:
            unique.setdefault(key, name)
    return tuple(unique.values())


@dataclass(frozen=True)
class RankedJob:
    job: JobOffer
    score: int
    compatibility: Compatibility
    matched_skills: tuple[str, ...]
    missing_skills: tuple[str, ...]
    reasons: tuple[str, ...]
    search_id: str


def rank_job(job: JobOffer, candidate: Candidate, search: SearchProfile) -> RankedJob:
    """Score indicatif sur 100 ; ne remplace jamais les contraintes d'exclusion."""
    assessment = assess(job, search)
    reasons = list(assessment.reasons)
    score = 0
    if assessment.title_match:
        score += 30
        reasons.append("Intitulé correspondant (+30)")
    else:
        reasons.append("Intitulé non ciblé (+0)")

    skills = candidate_skills(candidate)
    detected = tuple(name for name in skills if contains_term(job.description, name))
    absent = tuple(name for name in skills if name not in detected)
    if skills:
        skill_points = round(40 * len(detected) / len(skills))
        score += skill_points
        reasons.append(
            f"Compétences citées dans l'annonce : {len(detected)}/{len(skills)} (+{skill_points})"
        )
    else:
        reasons.append("Aucune compétence renseignée dans le profil (+0)")

    if job.contract_type in search.contract_types:
        score += 10
        reasons.append("Contrat recherché (+10)")
    elif job.contract_type == ContractType.UNKNOWN:
        reasons.append("Contrat inconnu (+0)")

    if job.remote_policy in search.remote_policies:
        score += 10
        reasons.append("Télétravail compatible (+10)")
    elif job.remote_policy == RemotePolicy.UNKNOWN:
        reasons.append("Télétravail inconnu (+0)")

    if job.seniority in search.seniority_levels:
        score += 10
        reasons.append("Séniorité recherchée (+10)")
    elif job.seniority == SeniorityLevel.UNKNOWN:
        reasons.append("Séniorité inconnue (+0)")

    # Les préférences d'expérience ne pénalisent jamais le score.
    # Une exigence explicite non satisfaite entraîne une pénalité limitée,
    # mais ne constitue pas une exclusion automatique.
    required_years = [
        float(item["min_years"])
        for item in job.experience_requirements
        if item.get("mandatory") is True
        and isinstance(item.get("min_years"), (int, float))
        and not isinstance(item.get("min_years"), bool)
    ]
    if required_years:
        minimum = max(required_years)
        if candidate.years_experience is None:
            reasons.append(
                f"Expérience exigée : {minimum:g} an(s) ; expérience du profil non renseignée"
            )
            if assessment.compatibility != Compatibility.INCOMPATIBLE:
                compatibility = Compatibility.REVIEW
            else:
                compatibility = assessment.compatibility
        elif candidate.years_experience < minimum:
            difference = minimum - candidate.years_experience
            penalty = min(15, round(5 * difference))
            score = max(0, score - penalty)
            reasons.append(
                f"Écart d'expérience : {candidate.years_experience:g}/{minimum:g} "
                f"an(s) exigé(s) (-{penalty})"
            )
            compatibility = (
                Compatibility.INCOMPATIBLE
                if assessment.compatibility == Compatibility.INCOMPATIBLE
                else Compatibility.REVIEW
            )
        else:
            reasons.append(
                f"Expérience exigée satisfaite : {candidate.years_experience:g} "
                f"an(s) pour {minimum:g} demandé(s)"
            )
            compatibility = assessment.compatibility
    else:
        compatibility = assessment.compatibility

    return RankedJob(
        job=job,
        score=score,
        compatibility=compatibility,
        matched_skills=detected,
        missing_skills=absent,
        reasons=tuple(reasons),
        search_id=search.id,
    )
