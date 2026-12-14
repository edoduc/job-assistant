import asyncio
import json

import pytest

import job_assistant.semantic.comparison as comparison
from job_assistant.cv.personal import PersonalConfig, PersonalData
from job_assistant.cv.privacy import CvContext
from job_assistant.cv.schema import CvContent, CvGeneration
from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.semantic.settings import LlmSettings

MODELS = ["qwen2.5:3b", "mistral:7b"]


def offer() -> JobOffer:
    return JobOffer(
        title="Data Scientist",
        company="Example",
        description="Développer des modèles de données.",
        source_id="fixture",
        external_id="offer-1",
    )


def search() -> SearchProfile:
    return SearchProfile(
        id="data",
        name="Data",
        target_roles=["Data Scientist"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.UNKNOWN],
        contract_types=[ContractType.UNKNOWN],
        seniority_levels=[SeniorityLevel.UNKNOWN],
    )


def test_validate_models_requires_a_supported_distinct_pair():
    settings = LlmSettings()
    assert comparison.validate_models(MODELS, settings) == MODELS
    with pytest.raises(comparison.ComparisonError, match="deux à quatre"):
        comparison.validate_models([MODELS[0]], settings)
    with pytest.raises(comparison.ComparisonError, match="une seule fois"):
        comparison.validate_models([MODELS[0], MODELS[0]], settings)


def test_model_failure_is_isolated_and_exception_text_is_not_exported(monkeypatch):
    async def failing_analyze(*args, **kwargs):
        if kwargs["model"] == MODELS[1]:
            return {"missions": {"context": "Missions techniques"}}
        kwargs["trace"]["debug_calls"] = [
            {
                "attempt": 1,
                "raw_response": "[masquée : donnée personnelle détectée]",
                "raw_response_validation": "redacted",
                "validation_errors": ["personal_data_detected"],
            }
        ]
        kwargs["trace"]["usage_calls"] = [{"api_attempts": 2, "cost_usd_estimate": 0.003}]
        raise RuntimeError("Private failure for jane@example.org")

    monkeypatch.setattr(comparison, "analyze", failing_analyze)
    report = asyncio.run(
        comparison.run_model_comparison(
            offer=offer(),
            candidate=Candidate(),
            models=MODELS,
            tasks=["analysis"],
            settings=LlmSettings(),
            base_url="http://localhost:11434",
            search=search(),
        )
    )

    runs = report["runs"]["analysis"]
    assert [run["status"] for run in runs] == ["failed", "passed"]
    assert runs[0]["error_type"] == "RuntimeError"
    assert runs[0]["usage"]["cost_usd_estimate"] == 0.003
    assert runs[0]["validation"]["errors"] == ["personal_data_detected"]
    serialized = json.dumps(report)
    assert "jane@example.org" not in serialized
    assert "Private failure" not in serialized


def test_comparison_rejects_personal_data_in_validated_output(monkeypatch):
    async def leaking_analyze(*args, **kwargs):
        return {"missions": {"context": "Contact jane@example.org"}}

    monkeypatch.setattr(comparison, "analyze", leaking_analyze)
    with pytest.raises(comparison.ComparisonError, match="donnée privée"):
        asyncio.run(
            comparison.run_model_comparison(
                offer=offer(),
                candidate=Candidate(),
                models=MODELS,
                tasks=["analysis"],
                settings=LlmSettings(),
                base_url="http://localhost:11434",
                search=search(),
            )
        )


def test_analysis_models_receive_identical_inputs_and_export_no_prompts(monkeypatch):
    candidate = Candidate(presentation="Expérience en Python.")
    job = offer()
    criteria = search()
    observed = []

    async def fake_analyze(job_arg, candidate_arg, search_arg, **kwargs):
        model = kwargs["model"]
        trace = kwargs["trace"]
        observed.append((job_arg, candidate_arg, search_arg, kwargs["settings"].model))
        trace["debug_calls"] = [
            {
                "attempt": 1,
                "user_prompt": "private prompt text",
                "raw_response": f"raw {model}",
                "raw_response_validation": "passed",
            }
        ]
        trace["usage_calls"] = [
            {
                "prompt_tokens": 12,
                "cached_prompt_tokens": 0,
                "output_tokens": 7,
                "reasoning_tokens": 0,
                "cost_usd_estimate": 0.001,
                "api_attempts": 1,
            }
        ]
        return {
            "missions": {"context": "Missions techniques"},
            "analysis_metadata": {
                "prompt_version": "test-prompt",
                "schema_version": "test-schema",
                "prompt_fingerprint": "prompt-hash",
                "validation": "passed",
                "validation_attempts": 1,
                "repair_attempts": 0,
                "input_tokens": 12,
                "cached_input_tokens": 0,
                "output_tokens": 7,
                "reasoning_tokens": 0,
                "cost_usd_estimate": 0.001,
                "attempts": 1,
            },
        }

    monkeypatch.setattr(comparison, "analyze", fake_analyze)
    report = asyncio.run(
        comparison.run_model_comparison(
            offer=job,
            candidate=candidate,
            models=MODELS,
            tasks=["analysis"],
            settings=LlmSettings(),
            base_url="http://localhost:11434",
            search=criteria,
        )
    )

    assert [entry[3] for entry in observed] == MODELS
    assert all(
        entry[0] is job and entry[1] is candidate and entry[2] is criteria for entry in observed
    )
    runs = report["runs"]["analysis"]
    assert [run["status"] for run in runs] == ["passed", "passed"]
    assert [run["raw_outputs"][0]["raw_response"] for run in runs] == [
        "raw qwen2.5:3b",
        "raw mistral:7b",
    ]
    assert runs[0]["usage"]["cost_usd_estimate"] == 0.001
    assert "private prompt text" not in json.dumps(report)


def test_cv_models_share_one_fixed_analysis_context(monkeypatch):
    candidate = Candidate(presentation="Expérience en Python.")
    job = offer()
    personal = PersonalData(config=PersonalConfig(name="Test Candidate"))
    reference = {"technical_fit": {"matching_skills": ["Python"]}}
    context = CvContext(payload={"job": "Data Scientist"}, refs={}, removed=0)
    contexts = []
    observed_settings = []

    def fake_build_context(candidate_arg, offer_arg, analysis_arg, personal_arg, language):
        assert candidate_arg is candidate
        assert offer_arg is job
        assert analysis_arg is reference
        assert personal_arg is personal
        assert language == "fr"
        return context

    async def fake_generate(context_arg, language, personal_arg, **kwargs):
        contexts.append(context_arg)
        observed_settings.append(kwargs["settings"].model)
        trace = kwargs["trace"]
        trace["llm_calls"] = [
            {
                "prompt_tokens": 20,
                "cached_prompt_tokens": 0,
                "output_tokens": 30,
                "reasoning_tokens": 2,
                "cost_usd_estimate": 0.002,
                "api_attempts": 1,
            }
        ]
        trace["debug_calls"] = [
            {
                "user_prompt": "private CV prompt",
                "raw_response": '{"title":"Data Scientist"}',
                "raw_response_validation": "passed",
            }
        ]
        trace["llm_attempts"] = 1
        trace["repair_attempts"] = 0
        return CvContent(
            title="Data Scientist",
            subtitle="Python",
            profile="Expérience en science des données.",
            experiences=[],
            education=[],
            skills=[],
            projects=[],
            qualities=[],
            languages=[],
        )

    monkeypatch.setattr(comparison, "build_context", fake_build_context)
    monkeypatch.setattr(comparison, "generate_cv_content", fake_generate)
    report = asyncio.run(
        comparison.run_model_comparison(
            offer=job,
            candidate=candidate,
            models=MODELS,
            tasks=["cv"],
            settings=LlmSettings(),
            base_url="http://localhost:11434",
            analysis_reference=reference,
            personal=personal,
        )
    )

    assert contexts == [context, context]
    assert observed_settings == MODELS
    runs = report["runs"]["cv"]
    assert [run["status"] for run in runs] == ["passed", "passed"]
    assert runs[0]["usage"]["output_tokens"] == 30
    assert runs[0]["raw_outputs"][0]["raw_response_validation"] == "passed"
    assert "private CV prompt" not in json.dumps(report)
    assert report["input_fingerprints"]["analysis_reference_sha256"] == comparison._fingerprint(
        reference
    )
    assert report["versions"]["cv"]["schema_sha256"] == comparison._fingerprint(
        CvGeneration.model_json_schema()
    )
    assert report["versions"]["cv"]["schema_sha256"] != comparison._fingerprint(
        CvContent.model_json_schema()
    )
