"""Appel LLM dédié : contenu professionnel du CV, validé puis recalé sur les faits du profil."""

import json
import os
import re
from datetime import date

import httpx
from pydantic import ValidationError

from job_assistant.cv.personal import PersonalData
from job_assistant.cv.privacy import (
    CvContext,
    SourceRef,
    assert_clean,
    find_private_data,
    sanitize_value,
)
from job_assistant.cv.prompts import (
    CV_FULLER_INSTRUCTION,
    CV_REPAIR_INSTRUCTION,
    CV_SHORTER_INSTRUCTION,
    CV_SYSTEM,
    CV_USER_INTRO,
)
from job_assistant.cv.reference import fact_in_bullet
from job_assistant.cv.schema import (
    CvContent,
    CvEducation,
    CvExperience,
    CvGeneration,
    CvLanguage,
    CvProject,
)
from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.semantic.document_prompts import render_prompt
from job_assistant.semantic.llm_client import chat
from job_assistant.semantic.settings import TaskSettings, load_settings, provider_of

LANGUAGES = ("fr", "en")
_MONTHS = {
    "fr": [
        "Janv.",
        "Févr.",
        "Mars",
        "Avr.",
        "Mai",
        "Juin",
        "Juil.",
        "Août",
        "Sept.",
        "Oct.",
        "Nov.",
        "Déc.",
    ],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}


class CvGenerationError(RuntimeError):
    """Le modèle n'a pas fourni de contenu de CV exploitable."""


def format_month(value: str, language: str) -> str:
    if re.fullmatch(r"\d{4}", value):
        return value
    year, month = value.split("-")
    return f"{_MONTHS[language][int(month) - 1]} {year}"


def format_period(ref: SourceRef, language: str, today: date | None = None) -> str:
    """Période localisée, calculée à partir des dates du profil (jamais du modèle)."""
    if not ref.start:
        return ""
    today = today or date.today()
    present = "Présent" if language == "fr" else "Present"
    ongoing = "en cours" if language == "fr" else "ongoing"
    start = format_month(ref.start, language)
    if ref.kind == "experience":
        return f"{start} – {format_month(ref.end, language) if ref.end else present}"
    if ref.end and ref.start[:4] == ref.end[:4]:
        return ref.start[:4]
    if not ref.end:
        return f"{start} – {ongoing}"
    suffix = f" ({ongoing})" if ref.end > today.strftime("%Y-%m") else ""
    return f"{start} – {format_month(ref.end, language)}{suffix}"


def _chronological(items: list, refs: dict[str, SourceRef]) -> list:
    keyed = [(refs.get(item.source_ref or ""), item) for item in items]
    if not keyed or any(ref is None for ref, _ in keyed):
        return items
    keyed.sort(key=lambda pair: (pair[0].end or "9999-99", pair[0].start or ""), reverse=True)
    return [item for _, item in keyed]


def apply_source_facts(content: CvContent, refs: dict[str, SourceRef], language: str) -> CvContent:
    """Restore profile titles, organizations and dates for source-linked entries."""
    experiences = []
    for item in content.experiences:
        ref = refs.get(item.source_ref or "")
        if ref and ref.kind == "experience":
            item = item.model_copy(
                update={
                    "role": ref.source_title or item.role,
                    "company": ref.label,
                    "dates": format_period(ref, language) or item.dates,
                    "priority": ref.priority,
                }
            )
        experiences.append(item)
    education = []
    for item in content.education:
        ref = refs.get(item.source_ref or "")
        if ref and ref.kind == "education":
            item = item.model_copy(
                update={
                    "degree": ref.source_title or item.degree,
                    "institution": ref.label,
                    "dates": format_period(ref, language) or item.dates,
                    "priority": ref.priority,
                }
            )
        education.append(item)
    projects = []
    for item in content.projects:
        ref = refs.get(item.source_ref or "")
        if ref and ref.kind == "project":
            item = item.model_copy(update={"title": ref.label, "priority": ref.priority})
        projects.append(item)
    return content.model_copy(
        update={
            "experiences": _chronological(experiences, refs),
            "education": _chronological(education, refs),
            "projects": projects,
        }
    )


def _education_period(item: dict, language: str) -> str:
    start = item.get("start_date")
    end = item.get("end_date")
    start_year = start[:4] if isinstance(start, str) and len(start) >= 4 else ""
    end_year = end[:4] if isinstance(end, str) and len(end) >= 4 else ""
    if start_year and start_year == end_year:
        return start_year
    if item.get("status") == "in_progress":
        present = "en cours" if language == "fr" else "in progress"
        return f"{start_year} – {present}" if start_year else present
    if start_year and end_year:
        return f"{start_year} – {end_year}"
    return start_year or end_year


def _fixed_languages(profile: dict, language: str) -> list[CvLanguage]:
    result = []
    for item in profile.get("languages", []):
        name = item.get("name_en") if language == "en" else item.get("name")
        name = name or item.get("name") or item.get("name_en") or ""
        level = item.get("level_en") if language == "en" else item.get("level")
        level = level or item.get("level") or item.get("level_en") or ""
        certification = item.get("certification_name")
        score = item.get("certification_score")
        maximum = item.get("certification_max_score")
        if certification and score is not None:
            suffix = (
                f"{certification} {score}/{maximum}"
                if maximum is not None
                else f"{certification} {score}"
            )
            level = f"{level}, {suffix}" if level else suffix
        result.append(CvLanguage(language=name, level=level))
    return result


def _assemble_cv_content(generated: CvGeneration, context: CvContext, language: str) -> CvContent:
    profile = context.payload["candidate_profile"]
    experiences = []
    for item in generated.experiences:
        ref = context.refs[item.source_ref]
        priority = "required" if ref.mandatory or ref.priority == "required" else item.priority
        experiences.append(
            CvExperience(
                source_ref=item.source_ref,
                role=(ref.source_title_en if language == "en" else None) or ref.source_title or "",
                company=ref.label,
                dates=format_period(ref, language),
                priority=priority,
                editorial_priority=item.priority,
                bullets=item.bullets,
            )
        )
    education = []
    for item in profile.get("education", []):
        ref = context.refs.get(item.get("ref", ""))
        if ref is None or ref.kind != "education":
            continue
        degree = item.get("qualification_en") if language == "en" else None
        degree = degree or item.get("qualification") or ""
        institution = item.get("institution_en") if language == "en" else None
        institution = institution or item.get("institution") or ""
        # Le profil courant est la seule source du libellé et de la spécialisation.
        # Les descriptions longues et les exemples généralistes ne sont pas des
        # substituts au domaine de spécialisation, même si celui-ci est vide.
        details = item.get("field_of_study_en") if language == "en" else None
        details = details or item.get("field_of_study") or ""
        details = " ".join(details.split())
        education.append(
            CvEducation(
                source_ref=item.get("ref"),
                degree=degree,
                institution=institution,
                dates=_education_period(item, language),
                details=details,
                priority="required" if ref.priority == "required" else ref.priority,
            )
        )
    projects = []
    for item in generated.projects:
        ref = context.refs[item.source_ref]
        title = ref.source_title_en if language == "en" else None
        title = title or ref.source_title or ""
        projects.append(
            CvProject(
                source_ref=item.source_ref,
                title=title,
                description=item.description,
                priority="required" if ref.priority == "required" else item.priority,
            )
        )
    source_skills = {
        item.get("name"): item
        for item in profile.get("skills", [])
        if isinstance(item, dict) and item.get("name")
    }
    level_labels = {
        "fr": {
            "BEGINNER": "débutant",
            "INTERMEDIATE": "intermédiaire",
            "ADVANCED": "avancé",
            "EXPERT": "expert",
        },
        "en": {
            "BEGINNER": "beginner",
            "INTERMEDIATE": "intermediate",
            "ADVANCED": "advanced",
            "EXPERT": "expert",
        },
    }
    skills = []
    for group in generated.skills:
        items = []
        for name in group.items:
            source = source_skills.get(name, {})
            details = []
            if source.get("level"):
                level = source["level"]
                details.append(level_labels[language].get(level, level))
            if source.get("years_practice") is not None:
                years = source["years_practice"]
                details.append(f"{years} ans" if language == "fr" else f"{years} years")
            items.append(f"{name} ({', '.join(details)})" if details else name)
        skills.append(group.model_copy(update={"items": items}))
    summary = generated.profile
    return CvContent(
        title=generated.title,
        subtitle=generated.subtitle,
        profile=summary,
        experiences=_chronological(experiences, context.refs),
        education=_chronological(education, context.refs),
        skills=skills,
        projects=projects,
        qualities=generated.qualities,
        languages=_fixed_languages(profile, language),
    )


def _clean_markup(value):
    """Retire d'éventuels marqueurs Markdown ou puces que le modèle aurait ajoutés."""
    if isinstance(value, str):
        value = value.replace("**", "").replace("`", "")
        return re.sub(r"^\s*(?:[-•*]\s+)", "", value).strip()
    if isinstance(value, list):
        return [_clean_markup(item) for item in value]
    if isinstance(value, dict):
        return {key: _clean_markup(item) for key, item in value.items()}
    return value


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _has_duplicates(values: list[str]) -> bool:
    normalized = [_normalize_text(value) for value in values]
    normalized = [value for value in normalized if value]
    return len(normalized) != len(set(normalized))


def _parse(
    raw: str, context: CvContext, personal: PersonalData
) -> tuple[CvGeneration | None, list]:
    try:
        data = _clean_markup(json.loads(raw))
    except json.JSONDecodeError:
        return None, ["la réponse n'est pas un JSON complet et valide"]
    try:
        content = CvGeneration.model_validate(data)
    except ValidationError as error:
        return None, [
            f"{'.'.join(str(step) for step in item['loc'])} : {item['msg']}"
            for item in error.errors()[:8]
        ]
    problems = []
    kinds = (
        ("experience", content.experiences),
        ("project", content.projects),
    )
    for kind, items in kinds:
        used_refs: set[str] = set()
        for item in items:
            ref = context.refs.get(item.source_ref or "")
            if ref is None or ref.kind != kind:
                problems.append("source_ref doit être une référence fournie")
                break
            if item.source_ref in used_refs:
                problems.append("une même source ne peut être répétée dans une rubrique")
                break
            used_refs.add(item.source_ref)
            if (
                kind == "experience"
                and not ref.include_by_default
                and not getattr(item, "selection_reason", None)
            ):
                problems.append("une mission transverse facultative exige une justification")
        required_refs = {
            ref_id
            for ref_id, ref in context.refs.items()
            if ref.kind == kind and (ref.mandatory or ref.priority == "required")
        }
        if not required_refs.issubset(used_refs):
            problems.append(
                "toutes les expériences obligatoires du profil doivent être sélectionnées"
            )
    for experience in content.experiences:
        if any(not bullet.strip() for bullet in experience.bullets):
            problems.append("les puces d’expérience ne doivent pas être vides")
        reference = context.refs.get(experience.source_ref or "")
        if reference is None or not reference.protected_facts:
            continue
        if any(
            not any(fact_in_bullet(fact, bullet) for bullet in experience.bullets)
            for fact in reference.protected_facts
        ):
            problems.append("toutes les réalisations marquées à préserver doivent être reprises")
            break
    if _has_duplicates([skill.category for skill in content.skills]):
        problems.append("les catégories de compétences ne doivent pas être répétées")
    if _has_duplicates([item for skill in content.skills for item in skill.items]):
        problems.append("les compétences exactes ne doivent pas être répétées")
    if _has_duplicates(content.qualities):
        problems.append("les qualités exactes ne doivent pas être répétées")
    candidate_profile = context.payload.get("candidate_profile", {})
    source_skills = candidate_profile.get("skills", [])
    skill_names = {
        item.get("name") for item in source_skills if isinstance(item, dict) and item.get("name")
    }
    if skill_names:
        for group in content.skills:
            if any(name not in skill_names for name in group.items):
                problems.append("une compétence ne figure pas dans le profil")
                break
    source_qualities = set(candidate_profile.get("qualities", []))
    if source_qualities and any(item not in source_qualities for item in content.qualities):
        problems.append("une qualité ne figure pas dans le profil")
    experience_text = _normalize_text(
        " ".join(
            str(experience.get(field, ""))
            for experience in candidate_profile.get("experiences", [])
            for field in ("job_title", "description")
        )
    )
    for project in content.projects:
        reference = context.refs.get(project.source_ref)
        title = _normalize_text(reference.source_title or "") if reference else ""
        description = _normalize_text(project.description)
        if (len(title) >= 8 and title in experience_text) or (
            len(description) >= 40 and description in experience_text
        ):
            problems.append("un projet déjà décrit dans une expérience doit être omis")
            break
    private = find_private_data(json.dumps(data, ensure_ascii=False), personal)
    if private:
        problems.append("le contenu ne doit contenir aucun(e) " + ", ".join(private))
    return (None if problems else content), problems


async def _ask(
    client: httpx.AsyncClient,
    settings: TaskSettings,
    url: str | None,
    payload: dict,
    instruction: str,
    trace: dict[str, object] | None = None,
    personal: PersonalData | None = None,
    capture_debug: bool = False,
    prompt_overrides: dict | None = None,
    step: str = "standard",
) -> str:
    # Charge utile sérialisée en JSON : aucune concaténation non échappée.
    user = f"{instruction}\n\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    system = CV_SYSTEM
    if prompt_overrides and step in prompt_overrides:
        system, user = render_prompt("cv", step, payload, prompt_overrides)
    if find_private_data(system + "\n" + user, personal):
        raise CvGenerationError("Donnée personnelle détectée dans le prompt.")
    reply = await chat(
        client, settings, system, user, CvGeneration.model_json_schema(), ollama_url=url
    )
    if trace is not None:
        calls = trace.setdefault("llm_calls", [])
        if isinstance(calls, list):
            calls.append(
                {
                    "provider": reply.provider or provider_of(settings.model),
                    "model": settings.model,
                    "prompt_tokens": reply.prompt_tokens,
                    "cached_prompt_tokens": reply.cached_prompt_tokens,
                    "output_tokens": reply.completion_tokens,
                    "reasoning_tokens": reply.reasoning_tokens,
                    "duration_ns": reply.duration_ns,
                    "cost_usd_estimate": reply.cost_usd_estimate,
                    "api_attempts": reply.api_attempts,
                }
            )
            trace["api_attempts"] = trace.get("api_attempts", 0) + reply.api_attempts
    if trace is not None and capture_debug:
        private = find_private_data(reply.content or "", personal)
        debug_calls = trace.setdefault("debug_calls", [])
        if isinstance(debug_calls, list):
            debug_calls.append(
                {
                    "system_prompt": system,
                    "user_prompt": user,
                    "raw_response": "[masquée : donnée personnelle détectée]"
                    if private
                    else reply.content,
                    "raw_response_validation": "redacted" if private else "passed",
                }
            )
    if not isinstance(reply.content, str):
        raise CvGenerationError("Réponse du modèle absente")
    return reply.content


async def generate_cv_content(
    context: CvContext,
    language: str,
    personal: PersonalData,
    *,
    settings: TaskSettings | None = None,
    base_url: str | None = None,
    density: str = "standard",
    previous: CvContent | None = None,
    trace: dict[str, object] | None = None,
    capture_debug: bool = False,
    prompt_overrides: dict | None = None,
) -> CvContent:
    if language not in LANGUAGES:
        raise CvGenerationError("Langue non prise en charge")
    settings = settings or load_settings().for_task("cv")
    capture_debug = capture_debug or os.getenv("LLM_DEBUG", "0").strip() == "1"
    local = provider_of(settings.model) == "ollama"
    url = (
        validate_ollama_url(
            base_url or os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
        )
        + "/api/chat"
        if local
        else None
    )
    payload = {**context.payload, "density_request": density}
    instruction = CV_USER_INTRO
    if density in {"shorter", "fuller"} and previous is not None:
        previous_data = {
            "title": previous.title,
            "subtitle": previous.subtitle,
            "profile": previous.profile,
            "experiences": [
                {
                    "source_ref": item.source_ref,
                    "priority": item.editorial_priority
                    or ("high" if item.priority == "required" else item.priority),
                    "bullets": item.bullets,
                }
                for item in previous.experiences
            ],
            "skills": [item.model_dump(mode="json") for item in previous.skills],
            "projects": [
                {
                    "source_ref": item.source_ref,
                    "description": item.description,
                    "priority": item.priority,
                }
                for item in previous.projects
            ],
            "qualities": previous.qualities,
        }
        cleaned, _ = sanitize_value(previous_data, personal)
        payload["previous_cv_content"] = cleaned
        instruction += "\n" + (
            CV_SHORTER_INSTRUCTION if density == "shorter" else CV_FULLER_INSTRUCTION
        )
    attempts = 0
    repair_attempts = 0
    try:
        assert_clean(payload, personal)
        async with httpx.AsyncClient(timeout=settings.timeout_seconds, trust_env=False) as client:
            raw = await _ask(
                client,
                settings,
                url,
                payload,
                instruction,
                trace,
                personal,
                capture_debug,
                prompt_overrides,
                density,
            )
            attempts += 1
            content, problems = _parse(raw, context, personal)
            if trace is not None and capture_debug:
                debug_calls = trace.get("debug_calls", [])
                if isinstance(debug_calls, list) and debug_calls:
                    debug_calls[-1]["validation_errors"] = list(problems)
                    if content is not None:
                        debug_calls[-1]["parsed_json"] = content.model_dump(mode="json")
            if content is None:
                repair_attempts += 1
                repair = {**payload, "problems": problems}
                try:
                    earlier, _ = sanitize_value(json.loads(raw), personal)
                    repair["previous_output"] = earlier
                except json.JSONDecodeError:
                    pass
                assert_clean(repair, personal)
                raw = await _ask(
                    client,
                    settings,
                    url,
                    repair,
                    instruction + "\n" + CV_REPAIR_INSTRUCTION,
                    trace,
                    personal,
                    capture_debug,
                    prompt_overrides,
                    "repair",
                )
                attempts += 1
                content, problems = _parse(raw, context, personal)
                if trace is not None and capture_debug:
                    debug_calls = trace.get("debug_calls", [])
                    if isinstance(debug_calls, list) and debug_calls:
                        debug_calls[-1]["validation_errors"] = list(problems)
                        if content is not None:
                            debug_calls[-1]["parsed_json"] = content.model_dump(mode="json")
    finally:
        if trace is not None:
            trace["llm_attempts"] = trace.get("llm_attempts", 0) + attempts
            trace["repair_attempts"] = trace.get("repair_attempts", 0) + repair_attempts
    if content is None:
        raise CvGenerationError(
            "Le modèle n'a pas produit un contenu de CV valide : " + "; ".join(problems[:3])
        )
    normalized = _assemble_cv_content(content, context, language)
    if trace is not None:
        trace["optional_selection_reasons"] = {
            item.source_ref: item.selection_reason
            for item in content.experiences
            if item.selection_reason
        }
    if trace is not None and capture_debug:
        trace["normalized_json"], _ = sanitize_value(normalized.model_dump(mode="json"), personal)
    return normalized
