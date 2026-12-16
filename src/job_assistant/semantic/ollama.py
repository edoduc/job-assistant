"""Analyse locale ou en ligne : le LLM conseille le candidat sur une offre en un seul appel."""

import json
import logging
import os
import re
import time
from datetime import UTC, date, datetime
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from job_assistant.cv.personal import PersonalData, PersonalError, load_personal
from job_assistant.cv.privacy import find_private_data, sanitize_text
from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.domain.mobility import without_relocation_sentences
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.experience import extract_experience
from job_assistant.ingestion.extraction import contract_from_text, remote_from_text
from job_assistant.ingestion.field_values import (
    city_name,
    experience_minimum,
    weekly_days_for_offer,
)
from job_assistant.ingestion.filtering import Compatibility, assess
from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.matching import rank_job
from job_assistant.persistence.llm_analysis import digest
from job_assistant.persistence.repository import initial_job_fields
from job_assistant.semantic.llm_client import chat
from job_assistant.semantic.llm_client import ollama_model_name as ollama_model_name
from job_assistant.semantic.prompts import RETRY_PREFIX, SYSTEM, USER_TEMPLATE
from job_assistant.semantic.settings import TaskSettings, load_settings, provider_of
from job_assistant.semantic.versions import ANALYSIS_PROMPT_VERSION, ANALYSIS_SCHEMA_VERSION

logger = logging.getLogger(__name__)


Bullet = Annotated[str, Field(max_length=300)]
Bullets = Annotated[list[Bullet], Field(max_length=10)]
Label = Annotated[str, Field(max_length=300)] | None
Confidence = Literal["low", "medium", "high"]
MetadataStatus = Literal["identified", "unknown", "ambiguous", "invalidated"]


class MetadataProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: MetadataStatus = "unknown"
    value: str | None = Field(default=None, max_length=300)
    evidence: str | None = Field(default=None, max_length=500)
    confidence: Confidence = "low"
    invalidates_existing: bool = False

    @model_validator(mode="after")
    def consistent_proposal(self) -> "MetadataProposal":
        if self.status == "identified" and (not self.value or not self.evidence):
            raise ValueError("Une valeur identifiée doit comporter une preuve")
        if self.status == "invalidated" and (not self.invalidates_existing or not self.evidence):
            raise ValueError("Une invalidation doit justifier la valeur rejetée")
        if self.status in {"unknown", "ambiguous"} and self.invalidates_existing:
            raise ValueError("Une valeur inconnue ou ambiguë ne peut pas invalider une donnée")
        return self


class OfferMetadataProposals(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: MetadataProposal = Field(default_factory=MetadataProposal)
    company: MetadataProposal = Field(default_factory=MetadataProposal)
    location: MetadataProposal = Field(default_factory=MetadataProposal)
    experience: MetadataProposal = Field(default_factory=MetadataProposal)
    contract: MetadataProposal = Field(default_factory=MetadataProposal)
    telework: MetadataProposal = Field(default_factory=MetadataProposal)


class OfferFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str | None = Field(max_length=150)
    experience_years: int | None = Field(ge=0, le=60)
    contract_label: Literal["CDI", "CDD", "INTERIM", "FREELANCE", "INTERNSHIP"] | None
    remote_label: Literal["REMOTE", "HYBRID", "ONSITE"] | None
    remote_days: int | None = Field(ge=0, le=5)
    city_evidence: str | None = Field(default=None, max_length=300)
    experience_evidence: str | None = Field(default=None, max_length=300)
    published_date: date | None = None
    published_date_evidence: str | None = Field(default=None, max_length=300)
    job_reference: str | None = Field(default=None, max_length=100)
    salary_min: float | None = Field(default=None, ge=0)
    salary_max: float | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, max_length=12)
    salary_period: str | None = Field(default=None, max_length=32)
    salary_evidence: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def salary_bounds(self) -> "OfferFacts":
        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_max < self.salary_min
        ):
            raise ValueError("salary_max ne peut pas être inférieur à salary_min")
        return self


class Missions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: Bullets = Field(default_factory=list)
    objectives: Bullets = Field(default_factory=list)
    main_tasks: Bullets
    technologies: Bullets
    potential_tasks: Bullets = Field(default_factory=list)
    job_nature: Bullets = Field(default_factory=list)


class TechnicalFit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int | None = Field(ge=0, le=100)
    confidence: Confidence = "low"
    matching_skills: Bullets
    transferable_skills: Bullets
    differentiating_strengths: Bullets
    missing_skills: Bullets
    unconfirmed_skills: Bullets
    blocking_requirements: Bullets


class CareerFit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int | None = Field(ge=0, le=100)
    confidence: Confidence = "low"
    positive_aspects: Bullets
    negative_aspects: Bullets
    learning_opportunities: Bullets
    career_perspectives: Bullets


class AdditionalInformation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: Label = None
    industry: Label
    location: Label = None
    contract_type: Label = None
    contract_duration: Label
    start_date: Label
    salary: Label
    remote_work: Label = None
    publication_date: Label = None
    reference: Label = None
    languages: Bullets = Field(default_factory=list)
    travel: Bullets = Field(default_factory=list)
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
    recommended_cv_title: Label = None
    experiences_to_highlight: Bullets = Field(default_factory=list)
    projects_to_highlight: Bullets = Field(default_factory=list)
    skills_to_highlight: Bullets = Field(default_factory=list)


class Analysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_facts: OfferFacts
    offer_metadata: OfferMetadataProposals
    missions: Missions
    technical_fit: TechnicalFit
    career_fit: CareerFit
    additional_information: AdditionalInformation
    conclusion: Conclusion


class ConciseMissions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    main_tasks: Bullets
    technologies: Bullets


class ConciseAdditionalInformation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: Label
    contract_duration: Label
    start_date: Label
    salary: Label
    languages: Bullets
    travel: Bullets
    benefits: Bullets
    constraints: Bullets
    questions_for_recruiter: Bullets


class ConciseConclusion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommendation: (
        Literal[
            "strongly_recommended", "recommended", "conditional", "low_priority", "not_recommended"
        ]
        | None
    )
    confidence: Confidence | None
    main_arguments: Bullets
    points_of_caution: Bullets


class ConciseAnalysis(BaseModel):
    """Contrat envoyé au LLM ; Analysis accepte aussi les anciens résultats."""

    model_config = ConfigDict(extra="forbid")
    offer_facts: OfferFacts
    offer_metadata: OfferMetadataProposals
    missions: ConciseMissions
    technical_fit: TechnicalFit
    career_fit: CareerFit
    additional_information: ConciseAdditionalInformation
    conclusion: ConciseConclusion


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
    presentation = without_relocation_sentences(candidate.presentation)
    fragments = {"presentation": "PRÉSENTATION ET OBJECTIFS PROFESSIONNELS\n" + presentation}
    for i, e in enumerate(candidate.experiences):
        duration = _duration_label(e.start_date, e.end_date)
        fragments[f"experiences:{i}"] = "\n".join(
            [
                "EXPÉRIENCE",
                f"Intitulé : {e.job_title}",
                f"Employeur : {e.organization}",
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
                f"Description et réalisations : {project.description}",
            ]
        )
    fragments["skills"] = "\n".join(
        [
            "COMPÉTENCES",
            *(
                "; ".join(
                    part
                    for part in (
                        skill.name,
                        f"catégorie : {skill.category}" if skill.category else "",
                        f"niveau : {skill.level.value}" if skill.level else "",
                        f"années de pratique : {skill.years_practice}"
                        if skill.years_practice is not None
                        else "",
                        f"preuve : {skill.evidence}" if skill.evidence else "",
                    )
                    if part
                )
                for skill in candidate.skills
            ),
        ]
    )
    fragments["qualities"] = "\n".join(
        [
            "QUALITÉS PROFESSIONNELLES",
            *candidate.qualities,
        ]
    )
    for i, lang in enumerate(candidate.languages):
        parts = [f"LANGUE : {lang.name}", f"niveau : {lang.level}"]
        if lang.description:
            parts.append(lang.description)
        if lang.certification_name and lang.certification_score is not None:
            score = (
                f"{lang.certification_score}/{lang.certification_max_score}"
                if lang.certification_max_score is not None
                else str(lang.certification_score)
            )
            parts.append(f"certification : {lang.certification_name} {score}")
        fragments[f"languages:{i}"] = " ; ".join(parts)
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


def _salary_amount(value: float) -> str:
    formatted = f"{value:,.2f}".rstrip("0").rstrip(".")
    return formatted.replace(",", "\0").replace(".", ",").replace("\0", " ")


def _salary_label(
    minimum: float | None,
    maximum: float | None,
    currency: str | None,
    period: str | None,
) -> str | None:
    if minimum is None and maximum is None:
        return None
    if minimum is None:
        amount = f"Jusqu'à {_salary_amount(maximum)}"
    elif maximum is None:
        amount = f"À partir de {_salary_amount(minimum)}"
    elif minimum == maximum:
        amount = _salary_amount(minimum)
    else:
        amount = f"{_salary_amount(minimum)}–{_salary_amount(maximum)}"
    parts = [amount]
    if currency:
        parts.append(currency)
    period_labels = {
        "hour": "par heure",
        "hourly": "par heure",
        "day": "par jour",
        "daily": "par jour",
        "month": "par mois",
        "monthly": "par mois",
        "year": "par an",
        "annual": "par an",
        "annually": "par an",
        "yearly": "par an",
    }
    if period:
        parts.append(period_labels.get(period.casefold(), period))
    return " ".join(parts)


def _validated_metadata_proposals(
    proposals: OfferMetadataProposals, offer: JobOffer, source_text: str
) -> dict[str, dict]:
    result = {}
    for field in (
        "title",
        "company",
        "location",
        "experience",
        "contract",
        "telework",
    ):
        proposal = getattr(proposals, field)
        status = proposal.status
        evidence = proposal.evidence
        value = proposal.value
        if status in {"unknown", "ambiguous"}:
            result[field] = proposal.model_dump(mode="json")
            continue
        if not evidence or not evidence_present(evidence, source_text):
            result[field] = MetadataProposal(status="ambiguous", confidence="low").model_dump(
                mode="json"
            )
            continue
        if status == "invalidated":
            if proposal.confidence != "high":
                result[field] = MetadataProposal(
                    status="ambiguous", evidence=evidence, confidence="low"
                ).model_dump(mode="json")
            else:
                result[field] = proposal.model_dump(mode="json")
            continue
        valid = bool(value and proposal.confidence in {"medium", "high"})
        if field in {"title", "company", "location"}:
            valid = valid and evidence_present(value or "", evidence)
        elif field == "experience":
            valid = valid and bool(
                extract_experience(evidence) or evidence_present(value or "", evidence)
            )
        elif field == "contract":
            valid = valid and value in {
                item.value for item in ContractType if item != ContractType.UNKNOWN
            }
            if valid:
                valid = contract_from_text(evidence).value == ContractType(value)
        elif field == "telework":
            valid = valid and value in {
                item.value for item in RemotePolicy if item != RemotePolicy.UNKNOWN
            }
            if valid:
                valid = remote_from_text(evidence).value == RemotePolicy(value)
        result[field] = (
            proposal.model_dump(mode="json")
            if valid
            else MetadataProposal(status="ambiguous", confidence="low").model_dump(mode="json")
        )
    return result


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
    source_text = "\n".join(
        part
        for part in (offer.title, offer.company, offer.location_text or "", offer.description)
        if part
    )
    metadata_proposals = _validated_metadata_proposals(parsed.offer_metadata, offer, source_text)
    rule_contract = contract_from_text(f"{offer.title}\n{offer.description}").value
    rule_remote = remote_from_text(f"{offer.location_text or ''}\n{offer.description}").value
    explicit_years = experience_minimum(offer.experience_requirements)
    if explicit_years is None:
        direct_requirements = extract_experience(offer.description)
        explicit_years = max(
            (item.min_years for item in direct_requirements if item.min_years <= 60), default=None
        )
    llm_fields = {
        "city": (
            city_name(facts.city)
            if facts.city
            and evidence_present(facts.city_evidence or "", source_text)
            and evidence_present(facts.city, facts.city_evidence or "")
            else None
        ),
        "experience_years": (
            explicit_years
            if explicit_years is not None
            else facts.experience_years
            if facts.experience_years is not None
            and evidence_present(facts.experience_evidence or "", source_text)
            else None
        ),
        "contract_label": (
            offer.contract_type.value
            if offer.contract_type != ContractType.UNKNOWN
            else rule_contract.value
            if rule_contract != ContractType.UNKNOWN
            else None
        ),
        "remote_label": (
            offer.remote_policy.value
            if offer.remote_policy != RemotePolicy.UNKNOWN
            else rule_remote.value
            if rule_remote != RemotePolicy.UNKNOWN
            else None
        ),
        "remote_days": weekly_days_for_offer(offer),
    }
    collected = {k: v for k, v in initial_job_fields(offer).items() if v is not None}
    fields = {k: v for k, v in {**llm_fields, **collected}.items() if v is not None}
    analysis = parsed.model_dump(exclude={"offer_facts", "offer_metadata"})
    additional = analysis["additional_information"]
    facts = parsed.offer_facts
    additional["company"] = offer.company
    if offer.location_text:
        additional["location"] = offer.location_text
    if offer.published_at is not None:
        additional["publication_date"] = offer.published_at.date().isoformat()
    elif facts.published_date is not None and evidence_present(
        facts.published_date_evidence or "", source_text
    ):
        additional["publication_date"] = facts.published_date.isoformat()
    else:
        additional["publication_date"] = None
    if facts.job_reference and evidence_present(facts.job_reference, offer.description):
        additional["reference"] = facts.job_reference
    else:
        additional["reference"] = None
    if offer.salary_min is not None or offer.salary_max is not None:
        salary = _salary_label(
            offer.salary_min, offer.salary_max, offer.salary_currency, offer.salary_period
        )
    elif facts.salary_evidence and evidence_present(facts.salary_evidence, source_text):
        salary = _salary_label(
            facts.salary_min, facts.salary_max, facts.salary_currency, facts.salary_period
        )
    else:
        salary = None
    if salary:
        additional["salary"] = salary
    else:
        additional["salary"] = None
    if llm_fields["contract_label"] is not None:
        additional["contract_type"] = llm_fields["contract_label"]
    else:
        additional["contract_type"] = None
    if llm_fields["remote_label"] is not None:
        additional["remote_work"] = {
            "REMOTE": "Télétravail complet",
            "HYBRID": "Mode hybride",
            "ONSITE": "Présentiel",
        }[llm_fields["remote_label"]]
    else:
        additional["remote_work"] = None
    if not offer.location_text and not (
        facts.city and evidence_present(facts.city_evidence or "", source_text)
    ):
        additional["location"] = None
    for field in ("industry", "contract_duration", "start_date"):
        value = additional.get(field)
        if value and not evidence_present(value, source_text):
            additional[field] = None
    analysis["technical_fit"]["score"] = fit_score
    analysis["career_fit"]["score"] = interest_score
    return {
        **fields,
        **analysis,
        "metadata_proposals": metadata_proposals,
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
    presentation = without_relocation_sentences(candidate.presentation)
    skills = ", ".join(skill.name for skill in candidate.skills)
    languages = " ; ".join(
        f"{lang.name} ({lang.level}{' — ' + lang.description if lang.description else ''})"
        for lang in candidate.languages
    )
    competences = skills + (f"\n\nLangues : {languages}" if languages else "")
    unknown_contract = offer.contract_type == ContractType.UNKNOWN
    return {
        "presentation": _or_missing(presentation),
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


def _prompt_personal() -> PersonalData | None:
    try:
        return load_personal(include_photo=False)
    except PersonalError:
        return None


def sanitize_prompt(system: str, user: str) -> tuple[str, str]:
    personal = _prompt_personal()
    return (
        sanitize_text(system, personal, preserve_layout=True)[0],
        sanitize_text(user, personal, preserve_layout=True)[0],
    )


def _make_prompt(offer: JobOffer, candidate: Candidate, *, retry: bool = False) -> str:
    values = user_prompt_values(offer, candidate)
    personal = _prompt_personal()
    values = {
        key: sanitize_text(value, personal, preserve_layout=True)[0]
        for key, value in values.items()
    }
    prompt = _render(USER_TEMPLATE, values)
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
    trace: dict[str, object] | None = None,
) -> dict:
    settings = settings or load_settings().for_task("analysis")
    if settings.model != model:
        settings = settings.model_copy(update={"model": model})
    timeout = settings.timeout_seconds
    # L'URL Ollama n'est contrôlée que pour un modèle local ; un modèle en ligne ne l'utilise pas.
    local = provider_of(model) == "ollama"
    url = validate_ollama_url(base_url) + "/api/chat" if local else None
    if not model.strip():
        raise ValueError("Aucun modèle LLM défini")
    system_prompt = SYSTEM if system_override is None else system_override
    # Only the isolated demo stack evaluates its synthetic fixtures as a simulation.
    if os.getenv("JOB_ASSISTANT_DEMO") == "1" and (offer.canonical_url or "").startswith(
        "https://jobs.example.invalid/job-assistant-demo/"
    ):
        system_prompt += (
            "\n\nSimulation de candidature : le profil, les entreprises et les annonces "
            "sont fictifs. Évalue leur adéquation professionnelle comme s'ils étaient réels. "
            "Le caractère fictif, la mention de démonstration et l'URL de test ne doivent "
            "influencer ni les scores, ni la confiance, ni la recommandation. Ne les cite pas "
            "dans les arguments, réserves ou conclusion. Applique normalement tous les "
            "critères professionnels, sans favoriser artificiellement la candidature."
        )
    prompt_fingerprint = ""
    usage_calls: list[dict] = []
    debug_enabled = os.getenv("LLM_DEBUG", "0").strip() == "1"
    capture_trace = debug_enabled or trace is not None
    debug_personal = _prompt_personal()
    debug_calls: list[dict] = []
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        started = time.perf_counter()
        for attempt in range(2):
            retry = attempt == 1
            user_prompt = (
                _make_prompt(offer, candidate, retry=retry)
                if prompt_override is None
                else (RETRY_PREFIX + prompt_override if retry else prompt_override)
            )
            system_prompt, user_prompt = sanitize_prompt(system_prompt, user_prompt)
            prompt_fingerprint = digest({"system": system_prompt, "user": user_prompt})
            reply = await chat(
                client,
                settings,
                system_prompt,
                user_prompt,
                ConciseAnalysis.model_json_schema(),
                ollama_url=url,
            )
            usage_calls.append(
                {
                    "provider": reply.provider or provider_of(model),
                    "model": model,
                    "prompt_tokens": reply.prompt_tokens,
                    "cached_prompt_tokens": reply.cached_prompt_tokens,
                    "output_tokens": reply.completion_tokens,
                    "reasoning_tokens": reply.reasoning_tokens,
                    "duration_ns": reply.duration_ns,
                    "cost_usd_estimate": reply.cost_usd_estimate,
                    "api_attempts": reply.api_attempts,
                }
            )
            if trace is not None:
                trace["usage_calls"] = usage_calls
            content = reply.content
            if not isinstance(content, str):
                raise ValueError("Réponse du modèle absente")
            debug_entry = None
            if capture_trace:
                raw_private = find_private_data(content, debug_personal)
                debug_entry = {
                    "attempt": attempt + 1,
                    "system_prompt": system_prompt,
                    "user_prompt": user_prompt,
                    "raw_response": "[masquée : donnée personnelle détectée]"
                    if raw_private
                    else content,
                    "raw_response_validation": "redacted" if raw_private else "passed",
                }
                debug_calls.append(debug_entry)
                if trace is not None:
                    trace["debug_calls"] = debug_calls
            try:
                result = validated_result(json.loads(content), offer, candidate, search)
                private = find_private_data(json.dumps(result, ensure_ascii=False), debug_personal)
                if private:
                    raise ValueError("La réponse d'analyse contient des données personnelles.")
                sections = ("missions", "technical_fit", "career_fit", "conclusion")
                has_analysis_content = any(
                    value is not None and value != [] and value != ""
                    for name in sections
                    for key, value in result[name].items()
                    if key != "confidence"
                )
                if not has_analysis_content:
                    raise ValueError(
                        "Le modèle n'a extrait aucune information exploitable. "
                        "Augmente la fenêtre de contexte ou réessaie l'analyse."
                    )
                if debug_entry is not None:
                    debug_entry["validated_result"] = json.loads(
                        json.dumps(result, ensure_ascii=False)
                    )
                result["analysis_seconds"] = round(time.perf_counter() - started, 1)

                def usage_total(key: str):
                    values = [
                        call[key] for call in usage_calls if isinstance(call.get(key), (int, float))
                    ]
                    return sum(values) if values else None

                result["analysis_metadata"] = {
                    "model": model,
                    "provider": provider_of(model),
                    "prompt_version": ANALYSIS_PROMPT_VERSION,
                    "schema_version": ANALYSIS_SCHEMA_VERSION,
                    "reasoning_effort": settings.reasoning_effort
                    if provider_of(model) == "openai"
                    else None,
                    "custom_prompt": system_override is not None or prompt_override is not None,
                    "prompt_fingerprint": prompt_fingerprint,
                    "profile_fingerprint": digest(candidate.model_dump(mode="json")),
                    "offer_fingerprint": digest(offer.model_dump(mode="json")),
                    "search_fingerprint": digest(search.model_dump(mode="json")),
                    "generated_at": datetime.now(UTC).isoformat(),
                    "attempts": sum(call["api_attempts"] for call in usage_calls),
                    "validation_attempts": attempt + 1,
                    "repair_attempts": attempt,
                    "validation": "passed",
                    "input_tokens": usage_total("prompt_tokens"),
                    "cached_input_tokens": usage_total("cached_prompt_tokens"),
                    "output_tokens": usage_total("output_tokens"),
                    "reasoning_tokens": usage_total("reasoning_tokens"),
                    "cost_usd_estimate": usage_total("cost_usd_estimate"),
                }
                if debug_enabled:
                    result["analysis_metadata"]["debug_trace"] = debug_calls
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
                    else "données personnelles détectées"
                    if "données personnelles" in str(exc)
                    else "résultat inexploitable"
                )
                raise ValueError(
                    f"Le modèle a produit un {label} après deux tentatives. "
                    "Réessaie l'analyse ou utilise un modèle/contexte plus adapté."
                ) from exc
    raise RuntimeError("Aucune réponse exploitable du modèle")
