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
    CV_REPAIR_INSTRUCTION,
    CV_SHORTER_INSTRUCTION,
    CV_SYSTEM,
    CV_USER_INTRO,
)
from job_assistant.cv.schema import CvContent
from job_assistant.ingestion.llm import validate_ollama_url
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
    """Pour une entrée rattachée au profil, employeur, établissement et dates viennent du profil."""
    experiences = []
    for item in content.experiences:
        ref = refs.get(item.source_ref or "")
        if ref and ref.kind == "experience":
            item = item.model_copy(
                update={"company": ref.label, "dates": format_period(ref, language) or item.dates}
            )
        experiences.append(item)
    education = []
    for item in content.education:
        ref = refs.get(item.source_ref or "")
        if ref and ref.kind == "education":
            item = item.model_copy(
                update={
                    "institution": ref.label,
                    "dates": format_period(ref, language) or item.dates,
                }
            )
        education.append(item)
    return content.model_copy(
        update={
            "experiences": _chronological(experiences, refs),
            "education": _chronological(education, refs),
        }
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


def _parse(raw: str, context: CvContext, personal: PersonalData) -> tuple[CvContent | None, list]:
    try:
        data = _clean_markup(json.loads(raw))
    except json.JSONDecodeError:
        return None, ["la réponse n'est pas un JSON complet et valide"]
    try:
        content = CvContent.model_validate(data)
    except ValidationError as error:
        return None, [
            f"{'.'.join(str(step) for step in item['loc'])} : {item['msg']}"
            for item in error.errors()[:8]
        ]
    problems = []
    kinds = (
        ("experience", content.experiences),
        ("education", content.education),
        ("project", content.projects),
    )
    for kind, items in kinds:
        for item in items:
            ref = context.refs.get(item.source_ref or "")
            if item.source_ref is not None and (ref is None or ref.kind != kind):
                problems.append("source_ref doit être null ou une référence fournie")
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
) -> str:
    # Charge utile sérialisée en JSON : aucune concaténation non échappée.
    user = f"{instruction}\n\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    reply = await chat(
        client, settings, CV_SYSTEM, user, CvContent.model_json_schema(), ollama_url=url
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
) -> CvContent:
    if language not in LANGUAGES:
        raise CvGenerationError("Langue non prise en charge")
    settings = settings or load_settings().llm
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
    if density == "shorter" and previous is not None:
        cleaned, _ = sanitize_value(previous.model_dump(), personal)
        payload["previous_cv_content"] = cleaned
        instruction += "\n" + CV_SHORTER_INSTRUCTION
    assert_clean(payload, personal)
    async with httpx.AsyncClient(timeout=settings.timeout_seconds, trust_env=False) as client:
        raw = await _ask(client, settings, url, payload, instruction)
        content, problems = _parse(raw, context, personal)
        if content is None:
            repair = {**payload, "problems": problems}
            try:
                earlier, _ = sanitize_value(json.loads(raw), personal)
                repair["previous_output"] = earlier
            except json.JSONDecodeError:
                pass
            assert_clean(repair, personal)
            raw = await _ask(
                client, settings, url, repair, instruction + "\n" + CV_REPAIR_INSTRUCTION
            )
            content, problems = _parse(raw, context, personal)
    if content is None:
        raise CvGenerationError(
            "Le modèle n'a pas produit un contenu de CV valide : " + "; ".join(problems[:3])
        )
    return apply_source_facts(content, context.refs, language)
