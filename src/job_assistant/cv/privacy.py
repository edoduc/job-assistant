"""Projection professionnelle envoyée au LLM : aucune donnée personnelle ne doit en sortir."""

import json
import re
from dataclasses import dataclass, replace

from job_assistant.cv.personal import PersonalData
from job_assistant.cv.reference import generalist_reference, localize_highlight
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
    source_title: str | None = None
    priority: str = "medium"
    protected_facts: tuple[str, ...] = ()
    mandatory: bool = False
    include_by_default: bool = True
    experience_type: str = "employment"
    parent_experience: str | None = None
    source_title_en: str | None = None


@dataclass
class CvContext:
    payload: dict
    refs: dict[str, SourceRef]
    removed: int


def _value_pattern(value: str) -> re.Pattern[str]:
    word = re.fullmatch(r"[\w-]+", value) is not None
    escaped = re.escape(value)
    return re.compile(rf"(?<!\w){escaped}(?!\w)" if word else escaped, re.IGNORECASE)


def sanitize_text(
    text: str, personal: PersonalData | None = None, *, preserve_layout: bool = False
) -> tuple[str, int]:
    count = 0
    if personal is not None:
        for value in sorted(personal.private_values(), key=len, reverse=True):
            text, hits = _value_pattern(value).subn(" ", text)
            count += hits
    for pattern in (_URL, _EMAIL, _PHONE):
        text, hits = pattern.subn(" ", text)
        count += hits
    if preserve_layout:
        text = "\n".join(
            re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.splitlines()
        )
    else:
        text = re.sub(r"\(\s*\)", "", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"[ \t]+([,;.:])", r"\1", text)
        text = "\n".join(line.strip() for line in text.splitlines())
    return text.strip(), count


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


def find_private_data(text: str, personal: PersonalData | None = None) -> list[str]:
    """Catégories de données privées présentes (jamais leurs valeurs)."""
    found = []
    if _URL.search(text):
        found.append("URL")
    if _EMAIL.search(text):
        found.append("e-mail")
    if _PHONE.search(text):
        found.append("téléphone")
    if personal is not None and any(
        _value_pattern(value).search(text) for value in personal.private_values()
    ):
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
        ref = item.id or f"exp{index}"
        refs[ref] = SourceRef(
            "experience",
            item.organization,
            item.start_date,
            item.end_date,
            item.end_date is None,
            item.job_title,
            "required" if item.mandatory or item.cv_priority == "required" else item.cv_priority,
            tuple(item.cv_highlights),
            item.mandatory or item.cv_priority == "required",
            item.include_by_default,
            item.experience_type,
            item.parent_experience,
        )
        experiences.append(
            {
                "ref": ref,
                "id": item.id,
                "job_title": item.job_title,
                "organization": item.organization,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "in_progress": item.end_date is None,
                "description": item.description,
                "mandatory": item.mandatory or item.cv_priority == "required",
                "include_by_default": item.include_by_default,
                "experience_type": item.experience_type,
                "parent_experience": item.parent_experience,
                "cv_priority": "high"
                if item.mandatory or item.cv_priority == "required"
                else item.cv_priority,
                "cv_highlights": item.cv_highlights,
            }
        )
    education = []
    for index, item in enumerate(candidate.education, start=1):
        ref = item.id or f"edu{index}"
        refs[ref] = SourceRef(
            "education",
            item.institution,
            item.start_date,
            item.end_date,
            source_title=item.qualification,
            priority=item.cv_priority,
            source_title_en=item.qualification_en,
        )
        education.append(
            {
                "ref": ref,
                "id": item.id,
                "qualification": item.qualification,
                "qualification_en": item.qualification_en,
                "institution": item.institution,
                "institution_en": item.institution_en,
                "field_of_study": item.field_of_study,
                "field_of_study_en": item.field_of_study_en,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "status": item.status,
                "description": item.description,
                "description_en": item.description_en,
                "cv_priority": "high" if item.cv_priority == "required" else item.cv_priority,
            }
        )
    projects = []
    for index, item in enumerate(candidate.projects, start=1):
        ref = item.id or f"proj{index}"
        refs[ref] = SourceRef(
            kind="project",
            label=item.name,
            source_title=item.name,
            priority=item.cv_priority,
            mandatory=item.cv_priority == "required",
            source_title_en=item.name_en,
        )
        projects.append(
            {
                "ref": ref,
                "id": item.id,
                "name": item.name,
                "name_en": item.name_en,
                "description": item.description,
                "cv_priority": "high" if item.cv_priority == "required" else item.cv_priority,
            }
        )
    profile = {
        "presentation_and_aspirations": candidate.presentation,
        "experiences": experiences,
        "education": education,
        "projects": projects,
        "skills": [
            {
                "id": skill.id,
                "name": skill.name,
                "category": skill.category,
                "level": skill.level.value if skill.level else None,
                "years_practice": skill.years_practice,
                "evidence": skill.evidence,
            }
            for skill in candidate.skills
        ],
        "qualities": list(candidate.qualities),
        "languages": [
            {
                "name": item.name,
                "name_en": item.name_en,
                "level": item.level,
                "level_en": item.level_en,
                "description": item.description,
                "description_en": item.description_en,
                "certification_name": item.certification_name,
                "certification_score": item.certification_score,
                "certification_max_score": item.certification_max_score,
            }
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
                "points_of_caution",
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
    skill_category_count = len(
        {
            skill.category
            for skill in candidate.skills
            if skill.category
        }
    )
    contract = offer.contract_type.value if offer.contract_type else None
    payload = {
        "language": language,
        "candidate_profile": profile,
        "project_selection_target": min(
            3,
            sum(
                reference.kind == "project" and reference.priority != "low"
                for reference in refs.values()
            ),
        ),
        "skill_category_target": min(6, skill_category_count),
        "required_source_refs": [
            ref_id
            for ref_id, ref in refs.items()
            if ref.kind in {"experience", "project"}
            and (ref.mandatory or ref.priority == "required")
        ],
        "optional_source_refs": [
            ref_id
            for ref_id, ref in refs.items()
            if ref.kind == "experience"
            and ref.experience_type == "transverse_assignment"
            and not ref.include_by_default
        ],
        "job_offer": {
            "title": offer.title,
            "company": offer.company,
            "location": offer.location_text,
            "contract_type": contract,
            "description": offer.description,
        },
        "job_analysis": _analysis_projection(analysis),
    }
    reference = generalist_reference(profile, language)
    if reference is not None:
        payload["generalist_cv_reference"] = reference
        roles = {item["source_ref"]: item["role"] for item in reference["experiences"]}
        for experience in profile["experiences"]:
            ref_id = experience["ref"]
            if ref_id in roles:
                if language == "en":
                    refs[ref_id] = replace(refs[ref_id], source_title_en=roles[ref_id])
                experience["cv_highlights"] = [
                    localize_highlight(fact, language) for fact in experience["cv_highlights"]
                ]
    cleaned, removed = sanitize_value(payload, personal)
    assert_clean(cleaned, personal)
    for experience in cleaned["candidate_profile"]["experiences"]:
        reference = refs.get(experience["ref"])
        if reference is not None:
            refs[experience["ref"]] = replace(
                reference,
                protected_facts=tuple(experience.get("cv_highlights", [])),
            )
    return CvContext(payload=cleaned, refs=refs, removed=removed)
