"""Projection professionnelle envoyée au LLM : aucune donnée personnelle ne doit en sortir."""

import json
import re
from dataclasses import dataclass

from job_assistant.cv.personal import PersonalData
from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer

_URL = re.compile(
    r"(?i)(?:https?://|www\.)[^\s<>\"')\]]+"
    r"|\b(?:linkedin|github|gitlab|twitter|x|medium|kaggle|huggingface)\.(?:com|co|io)/[^\s<>\"')\]]*"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(
    r"(?<![\w.])0[1-9](?:[ .-]?\d{2}){4}(?!\w)|(?<!\w)(?:\+|00)\d{1,3}(?:[ .()-]?\d){6,12}(?!\w)"
)


class PrivacyError(RuntimeError):
    """Une donnée privée n'a pas pu être retirée : l'envoi au modèle est bloqué."""


@dataclass(frozen=True)
class SourceRef:
    kind: str
    label: str
    start: str | None = None
    end: str | None = None
    current: bool = False


@dataclass
class CvContext:
    payload: dict
    refs: dict[str, SourceRef]
    removed: int


def _value_pattern(value: str) -> re.Pattern[str]:
    word = re.fullmatch(r"[\w-]+", value) is not None
    escaped = re.escape(value)
    return re.compile(rf"(?<!\w){escaped}(?!\w)" if word else escaped, re.IGNORECASE)


def sanitize_text(text: str, personal: PersonalData) -> tuple[str, int]:
    count = 0
    for value in sorted(personal.private_values(), key=len, reverse=True):
        text, hits = _value_pattern(value).subn(" ", text)
        count += hits
    for pattern in (_URL, _EMAIL, _PHONE):
        text, hits = pattern.subn(" ", text)
        count += hits
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+([,;.:])", r"\1", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip(), count


def sanitize_value(value, personal: PersonalData):
    """Nettoie récursivement les chaînes d'une structure JSON ; renvoie (valeur, nombre)."""
    if isinstance(value, str):
        return sanitize_text(value, personal)
    if isinstance(value, list):
        results = [sanitize_value(item, personal) for item in value]
        return [item for item, _ in results], sum(hits for _, hits in results)
    if isinstance(value, dict):
        results = {key: sanitize_value(item, personal) for key, item in value.items()}
        return {key: item for key, (item, _) in results.items()}, sum(
            hits for _, hits in results.values()
        )
    return value, 0


def find_private_data(text: str, personal: PersonalData) -> list[str]:
    """Catégories de données privées présentes (jamais leurs valeurs)."""
    found = []
    if _URL.search(text):
        found.append("URL")
    if _EMAIL.search(text):
        found.append("e-mail")
    if _PHONE.search(text):
        found.append("téléphone")
    if any(_value_pattern(value).search(text) for value in personal.private_values()):
        found.append("donnée personnelle")
    return found


def assert_clean(payload: dict, personal: PersonalData) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    if find_private_data(text, personal):
        raise PrivacyError(
            "Une donnée personnelle n'a pas pu être retirée du profil ou de l'annonce : "
            "supprime-la dans les champs libres avant de générer le CV."
        )


def _profile_projection(candidate: Candidate) -> tuple[dict, dict[str, SourceRef]]:
    refs: dict[str, SourceRef] = {}
    experiences = []
    for index, item in enumerate(candidate.experiences, start=1):
        ref = f"exp{index}"
        refs[ref] = SourceRef(
            "experience", item.organization, item.start_date, item.end_date, item.end_date is None
        )
        experiences.append(
            {
                "ref": ref,
                "job_title": item.job_title,
                "organization": item.organization,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "in_progress": item.end_date is None,
                "description": item.description,
            }
        )
    education = []
    for index, item in enumerate(candidate.education, start=1):
        ref = f"edu{index}"
        refs[ref] = SourceRef("education", item.institution, item.start_date, item.end_date)
        education.append(
            {
                "ref": ref,
                "qualification": item.qualification,
                "institution": item.institution,
                "field_of_study": item.field_of_study,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "description": item.description,
            }
        )
    projects = []
    for index, item in enumerate(candidate.projects, start=1):
        ref = f"proj{index}"
        refs[ref] = SourceRef("project", item.name)
        projects.append({"ref": ref, "name": item.name, "description": item.description})
    profile = {
        "presentation_and_aspirations": candidate.presentation,
        "experiences": experiences,
        "education": education,
        "projects": projects,
        "skills": [skill.name for skill in candidate.skills],
        "qualities": list(candidate.qualities),
        "languages": [
            {"name": item.name, "level": item.level, "description": item.description}
            for item in candidate.languages
        ],
    }
    return profile, refs


def _section(analysis: dict, name: str, keys: tuple[str, ...]) -> dict:
    data = analysis.get(name) or {}
    return {key: data[key] for key in keys if data.get(key)}


def _analysis_projection(analysis: dict) -> dict:
    return {
        "missions": _section(
            analysis, "missions", ("context", "objectives", "main_tasks", "technologies")
        ),
        "technical_fit": _section(
            analysis,
            "technical_fit",
            (
                "matching_skills",
                "transferable_skills",
                "differentiating_strengths",
                "missing_skills",
                "unconfirmed_skills",
            ),
        ),
        "career_fit": _section(analysis, "career_fit", ("positive_aspects", "negative_aspects")),
        "conclusion": _section(
            analysis,
            "conclusion",
            (
                "recommended_cv_title",
                "main_arguments",
                "experiences_to_highlight",
                "projects_to_highlight",
                "skills_to_highlight",
            ),
        ),
    }


def build_context(
    candidate: Candidate,
    offer: JobOffer,
    analysis: dict,
    personal: PersonalData,
    language: str,
) -> CvContext:
    """Construit explicitement la charge utile professionnelle, nettoyée et vérifiée."""
    profile, refs = _profile_projection(candidate)
    contract = offer.contract_type.value if offer.contract_type else None
    payload = {
        "language": language,
        "candidate_profile": profile,
        "job_offer": {
            "title": offer.title,
            "company": offer.company,
            "location": offer.location_text,
            "contract_type": contract,
            "description": offer.description,
        },
        "job_analysis": _analysis_projection(analysis),
    }
    cleaned, removed = sanitize_value(payload, personal)
    assert_clean(cleaned, personal)
    return CvContext(payload=cleaned, refs=refs, removed=removed)
