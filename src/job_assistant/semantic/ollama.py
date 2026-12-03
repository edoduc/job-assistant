"""Analyse locale ou en ligne : le LLM conseille le candidat sur une offre en un seul appel."""

import json
import logging
import re
import time
from datetime import date
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.filtering import Compatibility, assess
from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.matching import rank_job
from job_assistant.persistence.repository import initial_job_fields
from job_assistant.semantic.llm_client import chat
from job_assistant.semantic.llm_client import ollama_model_name as ollama_model_name
from job_assistant.semantic.prompts import RETRY_PREFIX, SYSTEM, USER_TEMPLATE
from job_assistant.semantic.settings import TaskSettings, load_settings, provider_of

logger = logging.getLogger(__name__)


Bullet = Annotated[str, Field(max_length=300)]
Bullets = Annotated[list[Bullet], Field(max_length=10)]
Label = Annotated[str, Field(max_length=300)] | None


class OfferFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str | None = Field(max_length=150)
    experience_years: int | None = Field(ge=0, le=60)
    contract_label: Literal["CDI", "CDD", "FREELANCE", "INTERNSHIP"] | None
    remote_label: Literal["REMOTE", "HYBRID", "ONSITE"] | None
    remote_days: int | None = Field(ge=0, le=5)


class Missions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: Bullets
    objectives: Bullets
    main_tasks: Bullets
    technologies: Bullets
    potential_tasks: Bullets
    job_nature: Bullets


class TechnicalFit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int | None = Field(ge=0, le=100)
    matching_skills: Bullets
    transferable_skills: Bullets
    differentiating_strengths: Bullets
    missing_skills: Bullets
    unconfirmed_skills: Bullets
    blocking_requirements: Bullets


class CareerFit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int | None = Field(ge=0, le=100)
    positive_aspects: Bullets
    negative_aspects: Bullets
    learning_opportunities: Bullets
    career_perspectives: Bullets


class AdditionalInformation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: Label
    industry: Label
    location: Label
    contract_type: Label
    contract_duration: Label
    start_date: Label
    salary: Label
    remote_work: Label
    benefits: Bullets
    constraints: Bullets
    questions_for_recruiter: Bullets


class Conclusion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommendation: (
        Literal[
            "strongly_recommended", "recommended", "conditional", "low_priority", "not_recommended"
        ]
        | None
    )
    confidence: Literal["low", "medium", "high"] | None
    main_arguments: Bullets
    points_of_caution: Bullets
    recommended_cv_title: Label
    experiences_to_highlight: Bullets
    projects_to_highlight: Bullets
    skills_to_highlight: Bullets


class Analysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_facts: OfferFacts
    missions: Missions
    technical_fit: TechnicalFit
    career_fit: CareerFit
    additional_information: AdditionalInformation
    conclusion: Conclusion


def _duration_label(start: str | None, end: str | None, today: date | None = None) -> str:
    """Durée calculée par le code (AAAA-MM) : un LLM calcule mal les écarts de dates."""
    first = re.fullmatch(r"(\d{4})-(\d{2})", start or "")
    if not first:
        return ""
    today = today or date.today()
    last = re.fullmatch(r"(\d{4})-(\d{2})", end or "")
    stop = min(
        (int(last[1]), int(last[2])) if last else (today.year, today.month),
        (today.year, today.month),
    )
    months = (stop[0] - int(first[1])) * 12 + stop[1] - int(first[2])
    if months < 0:
        return ""
    if months == 0:
        return "moins d'un mois"
    years, rest = divmod(months, 12)
    parts = ([f"{years} an{'s' if years > 1 else ''}"] if years else []) + (
        [f"{rest} mois"] if rest else []
    )
    return "environ " + " et ".join(parts)


def profile_fragments(candidate: Candidate) -> dict[str, str]:
    """Fiches exactes assemblées pour le texte transmis au matching."""
    fragments = {
        "presentation": "PRÉSENTATION ET OBJECTIFS PROFESSIONNELS\n" + candidate.presentation
    }
    for i, e in enumerate(candidate.experiences):
        duration = _duration_label(e.start_date, e.end_date)
        fragments[f"experiences:{i}"] = "\n".join(
            [
                "EXPÉRIENCE",
                f"Intitulé : {e.job_title}",
                f"Employeur : {e.organization}",
                f"URL : {e.url or ''}",
                f"Début : {e.start_date or ''}",
                f"Fin : {e.end_date or 'En cours'}",
                *([f"Durée : {duration}"] if duration else []),
                f"Missions et réalisations : {e.description}",
            ]
        )
    for i, e in enumerate(candidate.education):
        fragments[f"education:{i}"] = "\n".join(
            [
                "FORMATION",
                f"Diplôme : {e.qualification}",
                f"Établissement : {e.institution}",
                f"Spécialisation : {e.field_of_study}",
                f"URL : {e.url or ''}",
                f"Début : {e.start_date or ''}",
                f"Fin : {e.end_date or 'En cours'}",
                f"Enseignements et réalisations : {e.description}",
            ]
        )
    for i, project in enumerate(candidate.projects):
        fragments[f"projects:{i}"] = "\n".join(
            [
                "PROJET",
                f"Nom : {project.name}",
                f"URL : {project.url or ''}",
                f"Description et réalisations : {project.description}",
            ]
        )
    fragments["skills"] = "\n".join(
        [
            "COMPÉTENCES",
            *(s.name for s in candidate.skills),
        ]
    )
    fragments["qualities"] = "\n".join(
        [
            "QUALITÉS PROFESSIONNELLES",
            *candidate.qualities,
        ]
    )
    for i, lang in enumerate(candidate.languages):
        fragments[f"languages:{i}"] = (
            f"LANGUE : {lang.name} ; niveau : {lang.level} ; {lang.description}"
        )
    for i, link in enumerate(candidate.urls):
        fragments[f"urls:{i}"] = f"LIEN : {link.title} ; {link.url}"
    return fragments


def profile_text(candidate: Candidate) -> str:
    """Sérialisation exhaustive et déterministe réellement envoyée au matching."""
    return "\n".join(profile_fragments(candidate).values())


def evidence_present(evidence: str, source: str) -> bool:
    # Tolérer une différence d'espaces ; refuser les paraphrases et hallucinations.
    def collapsed(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip().casefold()

    return bool(evidence.strip() and collapsed(evidence) in collapsed(source))


def _round_to_five(score: int | None) -> int | None:
    return None if score is None else min(100, max(0, 5 * round(score / 5)))


def validated_result(
    raw: dict, offer: JobOffer, candidate: Candidate, search: SearchProfile
) -> dict:
    """Mise en forme du jugement du LLM ; les règles objectives gardent la priorité."""
    parsed = Analysis.model_validate(raw)
    fit_score = _round_to_five(parsed.technical_fit.score)
    interest_score = _round_to_five(parsed.career_fit.score)
    # Un résultat sémantique ne modifie pas les incompatibilités objectives.
    base = rank_job(offer, candidate, search)
    compatibility = base.compatibility.value
    # Une annonce volontairement importée et jugée pertinente par le modèle ne doit pas rester
    # exclue sur son seul intitulé. Les refus objectifs de pays, contrat ou modalité restent
    # prioritaires.
    objective_block = (
        (offer.country_code is not None and offer.country_code not in search.country_codes)
        or (
            offer.contract_type not in search.contract_types
            and offer.contract_type != ContractType.UNKNOWN
        )
        or (
            offer.remote_policy not in search.remote_policies
            and not (offer.remote_policy == RemotePolicy.UNKNOWN and search.include_unknown_remote)
        )
    )
    favourable = parsed.conclusion.recommendation not in ("low_priority", "not_recommended")
    if (
        offer.source_id == "manual"
        and not assess(offer, search).title_match
        and favourable
        and not objective_block
    ):
        compatibility = Compatibility.REVIEW.value
    if compatibility != Compatibility.INCOMPATIBLE.value and (
        parsed.technical_fit.blocking_requirements or parsed.technical_fit.unconfirmed_skills
    ):
        compatibility = Compatibility.REVIEW.value
    # Les valeurs déjà connues par la collecte priment ; le LLM complète les manquantes.
    facts = parsed.offer_facts
    llm_fields = {
        "city": (facts.city or "").strip() or None,
        "experience_years": facts.experience_years,
        "contract_label": facts.contract_label,
        "remote_label": facts.remote_label,
        "remote_days": facts.remote_days,
    }
    collected = {k: v for k, v in initial_job_fields(offer).items() if v is not None}
    fields = {k: v for k, v in {**llm_fields, **collected}.items() if v is not None}
    analysis = parsed.model_dump(exclude={"offer_facts"})
    analysis["technical_fit"]["score"] = fit_score
    analysis["career_fit"]["score"] = interest_score
    return {
        **fields,
        **analysis,
        # La liste et le classement lisent ces clés : scores technique, envies et global.
        "score": fit_score if fit_score is not None else base.score,
        "skills_score": fit_score,
        "aspirations_score": interest_score,
        "rules_score": base.score,
        "compatibility": compatibility,
        "reasons": list(base.reasons),
        "caution": "Analyse indicative produite par le modèle : à relire avant toute candidature.",
    }


def _render(template: str, values: dict[str, str]) -> str:
    # Une seule passe : une valeur contenant « {{x}} » n'est jamais réinterprétée.
    return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match.group(1)], template)


def _joined(fragments: dict[str, str], prefix: str) -> str:
    return "\n\n".join(text for key, text in fragments.items() if key.startswith(prefix + ":"))


def _or_missing(text: str) -> str:
    return text.strip() or "Non renseigné."


def user_prompt_values(offer: JobOffer, candidate: Candidate) -> dict[str, str]:
    """Données de l'offre et du profil insérées dans le prompt utilisateur."""
    fragments = profile_fragments(candidate)
    skills = ", ".join(skill.name for skill in candidate.skills)
    languages = " ; ".join(
        f"{lang.name} ({lang.level}{' — ' + lang.description if lang.description else ''})"
        for lang in candidate.languages
    )
    competences = skills + (f"\n\nLangues : {languages}" if languages else "")
    unknown_contract = offer.contract_type == ContractType.UNKNOWN
    return {
        "presentation": _or_missing(candidate.presentation),
        "experiences": _or_missing(_joined(fragments, "experiences")),
        "formations": _or_missing(_joined(fragments, "education")),
        "projets": _or_missing(_joined(fragments, "projects")),
        "competences": _or_missing(competences),
        "qualites": _or_missing(", ".join(candidate.qualities)),
        "job_title": offer.title,
        "company_name": offer.company,
        "location": offer.location_text or offer.country_code or "Non renseignée",
        "contract_type": "Non renseigné" if unknown_contract else offer.contract_type.value,
        "job_description": offer.description,
    }


def _make_prompt(offer: JobOffer, candidate: Candidate, *, retry: bool = False) -> str:
    prompt = _render(USER_TEMPLATE, user_prompt_values(offer, candidate))
    return RETRY_PREFIX + prompt if retry else prompt


def split_user_prompt(user: str) -> tuple[str, str] | None:
    """Blocs profil et offre d'un prompt utilisateur, pour la jauge de contexte."""
    profile = re.search(r"<profil_candidat>(.*?)</profil_candidat>", user, re.DOTALL)
    listing = re.search(r"<offre_emploi>(.*?)</offre_emploi>", user, re.DOTALL)
    if not profile or not listing:
        return None
    return profile.group(1).strip(), listing.group(1).strip()


async def analyze(
    offer: JobOffer,
    candidate: Candidate,
    search: SearchProfile,
    *,
    model: str,
    base_url: str,
    timeout: float = 120,
    settings: TaskSettings | None = None,
    system_override: str | None = None,
    prompt_override: str | None = None,
) -> dict:
    settings = settings or load_settings().llm
    if settings.model != model:
        settings = settings.model_copy(update={"model": model})
    timeout = settings.timeout_seconds
    # L'URL Ollama n'est contrôlée que pour un modèle local ; un modèle en ligne ne l'utilise pas.
    local = provider_of(model) == "ollama"
    url = validate_ollama_url(base_url) + "/api/chat" if local else None
    if not model.strip():
        raise ValueError("Aucun modèle LLM défini")
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        started = time.perf_counter()
        for attempt in range(2):
            retry = attempt == 1
            reply = await chat(
                client,
                settings,
                SYSTEM if system_override is None else system_override,
                (
                    _make_prompt(offer, candidate, retry=retry)
                    if prompt_override is None
                    else (RETRY_PREFIX + prompt_override if retry else prompt_override)
                ),
                Analysis.model_json_schema(),
                ollama_url=url,
            )
            content = reply.content
            if not isinstance(content, str):
                raise ValueError("Réponse du modèle absente")
            try:
                result = validated_result(json.loads(content), offer, candidate, search)
                sections = ("missions", "technical_fit", "career_fit", "conclusion")
                if not any(any(result[name].values()) for name in sections):
                    raise ValueError(
                        "Le modèle n'a extrait aucune information exploitable. "
                        "Augmente la fenêtre de contexte ou réessaie l'analyse."
                    )
                result["analysis_seconds"] = round(time.perf_counter() - started, 1)
                return result
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                # HTTP 200 ne garantit ni un JSON complet ni un schéma respecté.
                # Ne jamais exploiter ou enregistrer une réponse partielle.
                logger.warning(
                    "Réponse du modèle invalide (tentative %d/2, done_reason=%s, longueur=%d): %s",
                    attempt + 1,
                    reply.done_reason,
                    len(content),
                    exc,
                )
                if not retry:
                    continue
                label = (
                    "JSON incomplet"
                    if isinstance(exc, json.JSONDecodeError)
                    else "structure JSON invalide"
                    if isinstance(exc, ValidationError)
                    else "résultat inexploitable"
                )
                raise ValueError(
                    f"Le modèle a produit un {label} après deux tentatives. "
                    "Réessaie l'analyse ou utilise un modèle/contexte plus adapté."
                ) from exc
    raise RuntimeError("Aucune réponse exploitable du modèle")
