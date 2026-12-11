"""Comparaison explicite de modèles sur les mêmes données d'offre et de profil."""

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from job_assistant.cv.generation import generate_cv_content
from job_assistant.cv.personal import PersonalData
from job_assistant.cv.privacy import build_context, find_private_data
from job_assistant.cv.prompts import (
    CV_REPAIR_INSTRUCTION,
    CV_SHORTER_INSTRUCTION,
    CV_SYSTEM,
    CV_USER_INTRO,
)
from job_assistant.cv.schema import CvGeneration
from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.semantic.ollama import (
    ANALYSIS_PROMPT_VERSION,
    ANALYSIS_SCHEMA_VERSION,
    analyze,
)
from job_assistant.semantic.settings import LlmSettings, TaskSettings, provider_of

ComparisonTask = Literal["analysis", "cv"]
MAX_COMPARISON_MODELS = 4


class ComparisonError(ValueError):
    """Paramètres invalides pour une comparaison de modèles."""


def validate_models(models: Sequence[str], settings: LlmSettings) -> list[str]:
    selected = list(models)
    if not 2 <= len(selected) <= MAX_COMPARISON_MODELS:
        raise ComparisonError("Choisir de deux à quatre modèles avec --model.")
    if len(set(selected)) != len(selected):
        raise ComparisonError("Chaque modèle doit être sélectionné une seule fois.")
    unknown = [model for model in selected if model not in settings.model_windows]
    if unknown:
        raise ComparisonError(f"Modèle non autorisé : {unknown[0]}")
    return selected


def _fingerprint(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _settings_for_model(settings: LlmSettings, task: ComparisonTask, model: str) -> TaskSettings:
    key = "analysis_model" if task == "analysis" else "cv_model"
    return settings.model_copy(update={key: model}).for_task(task)


def _raw_outputs(trace: dict[str, object]) -> list[dict]:
    calls = trace.get("debug_calls", [])
    if not isinstance(calls, list):
        return []
    outputs = []
    for index, call in enumerate(calls, start=1):
        if not isinstance(call, dict):
            continue
        output = {"attempt": call.get("attempt", index)}
        for key in ("raw_response", "raw_response_validation", "validation_errors"):
            if key in call:
                output[key] = call[key]
        outputs.append(output)
    return outputs


def _usage_totals(calls: object) -> dict:
    if not isinstance(calls, list):
        calls = []
    fields = {
        "prompt_tokens": "input_tokens",
        "cached_prompt_tokens": "cached_input_tokens",
        "output_tokens": "output_tokens",
        "reasoning_tokens": "reasoning_tokens",
        "cost_usd_estimate": "cost_usd_estimate",
        "api_attempts": "api_attempts",
    }
    totals = {}
    for source, target in fields.items():
        values = [
            call[source]
            for call in calls
            if isinstance(call, dict) and isinstance(call.get(source), (int, float))
        ]
        totals[target] = sum(values) if values else None
    return totals


def _analysis_run(
    model: str,
    model_settings: TaskSettings,
    result: dict,
    trace: dict[str, object],
) -> dict:
    metadata = result.get("analysis_metadata") or {}
    usage = {
        "input_tokens": metadata.get("input_tokens"),
        "cached_input_tokens": metadata.get("cached_input_tokens"),
        "output_tokens": metadata.get("output_tokens"),
        "reasoning_tokens": metadata.get("reasoning_tokens"),
        "cost_usd_estimate": metadata.get("cost_usd_estimate"),
        "api_attempts": metadata.get("attempts"),
    }
    validated = {
        key: value
        for key, value in result.items()
        if key not in {"analysis_metadata", "analysis_seconds"}
    }
    return {
        "model": model,
        "provider": provider_of(model),
        "settings": model_settings.model_dump(mode="json"),
        "status": "passed",
        "prompt_version": metadata.get("prompt_version", ANALYSIS_PROMPT_VERSION),
        "schema_version": metadata.get("schema_version", ANALYSIS_SCHEMA_VERSION),
        "prompt_fingerprint": metadata.get("prompt_fingerprint"),
        "raw_outputs": _raw_outputs(trace),
        "validated_output": validated,
        "validation": {
            "status": metadata.get("validation", "passed"),
            "attempts": metadata.get("validation_attempts"),
            "repairs": metadata.get("repair_attempts"),
        },
        "usage": usage,
    }


def _failed_run(
    model: str, model_settings: TaskSettings, trace: dict[str, object], error: Exception
) -> dict:
    calls = trace.get("debug_calls", [])
    validation_errors = (
        [
            error
            for call in calls
            if isinstance(call, dict)
            for error in call.get("validation_errors", [])
            if isinstance(error, str)
        ]
        if isinstance(calls, list)
        else []
    )
    return {
        "model": model,
        "provider": provider_of(model),
        "settings": model_settings.model_dump(mode="json"),
        "status": "failed",
        "error_type": type(error).__name__,
        "raw_outputs": _raw_outputs(trace),
        "validation": {"status": "failed", "errors": validation_errors},
        "usage": _usage_totals(trace.get("usage_calls", trace.get("llm_calls", []))),
    }


async def run_model_comparison(
    *,
    offer: JobOffer,
    candidate: Candidate,
    models: Sequence[str],
    tasks: Sequence[ComparisonTask],
    settings: LlmSettings,
    base_url: str,
    search: SearchProfile | None = None,
    analysis_reference: dict | None = None,
    personal: PersonalData | None = None,
    language: str = "fr",
) -> dict:
    selected_models = validate_models(models, settings)
    selected_tasks = list(tasks)
    if not selected_tasks or len(set(selected_tasks)) != len(selected_tasks):
        raise ComparisonError("Sélection de tâches vide ou dupliquée.")
    if any(task not in ("analysis", "cv") for task in selected_tasks):
        raise ComparisonError("Les tâches autorisées sont analysis et cv.")
    if "analysis" in selected_tasks and search is None:
        raise ComparisonError("Une recherche doit être sélectionnée pour comparer l'analyse.")
    if "cv" in selected_tasks:
        if analysis_reference is None:
            raise ComparisonError(
                "Une analyse réussie de référence est requise pour comparer le CV."
            )
        if personal is None:
            raise ComparisonError("Le fichier personnel est requis pour filtrer les sorties CV.")
        if language not in ("fr", "en"):
            raise ComparisonError("La langue du CV doit être fr ou en.")

    cv_context = (
        build_context(candidate, offer, analysis_reference, personal, language)
        if "cv" in selected_tasks and personal is not None and analysis_reference is not None
        else None
    )
    versions = {}
    if "analysis" in selected_tasks:
        versions["analysis"] = {
            "prompt": ANALYSIS_PROMPT_VERSION,
            "schema": ANALYSIS_SCHEMA_VERSION,
        }
    if "cv" in selected_tasks:
        versions["cv"] = {
            "prompt_sha256": _fingerprint(
                {
                    "system": CV_SYSTEM,
                    "user_intro": CV_USER_INTRO,
                    "repair": CV_REPAIR_INSTRUCTION,
                    "shorter": CV_SHORTER_INSTRUCTION,
                }
            ),
            "schema_sha256": _fingerprint(CvGeneration.model_json_schema()),
        }

    report = {
        "format_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "offer_key_sha256": _fingerprint([offer.source_id, offer.external_id]),
        "models": selected_models,
        "tasks": selected_tasks,
        "versions": versions,
        "input_fingerprints": {
            "offer_sha256": _fingerprint(offer.model_dump(mode="json")),
            "profile_sha256": _fingerprint(candidate.model_dump(mode="json")),
            "search_sha256": _fingerprint(search.model_dump(mode="json"))
            if search is not None
            else None,
            "analysis_reference_sha256": _fingerprint(analysis_reference)
            if analysis_reference is not None
            else None,
            "cv_context_sha256": _fingerprint(cv_context.payload) if cv_context else None,
        },
        "cost_note": "Coûts estimatifs retournés par le fournisseur ; null signifie indisponible.",
        "runs": {},
    }

    runs_by_task: dict[str, list[dict]] = {}
    for task in selected_tasks:
        task_runs = []
        for model in selected_models:
            model_settings = _settings_for_model(settings, task, model)
            trace: dict[str, object] = {}
            try:
                if task == "analysis":
                    assert search is not None
                    result = await analyze(
                        offer,
                        candidate,
                        search,
                        model=model,
                        base_url=base_url,
                        settings=model_settings,
                        trace=trace,
                    )
                    run = _analysis_run(model, model_settings, result, trace)
                else:
                    assert cv_context is not None and personal is not None
                    content = await generate_cv_content(
                        cv_context,
                        language,
                        personal,
                        settings=model_settings,
                        base_url=base_url,
                        trace=trace,
                        capture_debug=True,
                    )
                    run = {
                        "model": model,
                        "provider": provider_of(model),
                        "settings": model_settings.model_dump(mode="json"),
                        "status": "passed",
                        "prompt_fingerprint": _fingerprint(
                            {"context": cv_context.payload, "language": language}
                        ),
                        "raw_outputs": _raw_outputs(trace),
                        "validated_output": content.model_dump(mode="json"),
                        "validation": {
                            "status": "passed",
                            "attempts": trace.get("llm_attempts"),
                            "repairs": trace.get("repair_attempts"),
                        },
                        "usage": _usage_totals(trace.get("llm_calls", [])),
                    }
            except Exception as error:
                run = _failed_run(model, model_settings, trace, error)
            task_runs.append(run)
        runs_by_task[task] = task_runs
    report["runs"] = runs_by_task
    if find_private_data(json.dumps(report, ensure_ascii=False), personal):
        raise ComparisonError("Le rapport contient une donnée privée et n'a pas été exporté.")
    return report
