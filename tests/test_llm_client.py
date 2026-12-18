"""Fournisseurs LLM : Ollama local et Hugging Face en ligne, choisis par le modèle."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import APITimeoutError
from test_semantic_analysis import candidate, offer, response

import job_assistant.semantic.llm_client as llm_client
from job_assistant.semantic.analysis import analyze
from job_assistant.semantic.llm_client import LlmError, chat
from job_assistant.semantic.pricing import estimate_openai_cost
from job_assistant.semantic.settings import (
    TaskSettings,
)

OPENAI = TaskSettings(model="openai:gpt-6.2-sol", num_predict=32768, reasoning_effort="medium")
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def run_chat(handler, settings=OPENAI, schema=SCHEMA, **kwargs):
    async def go():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await chat(client, settings, "SYS", "USER", schema, **kwargs)

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("configured_model", "model_id", "expected_cost"),
    [
        ("openai:gpt-6.2-sol", "gpt-6.2-sol", 0.00201),
        ("openai:gpt-6.2-astra", "gpt-6.2-astra", 0.00804),
        ("openai:gpt-6-luna", "gpt-6-luna", 0.000101),
        ("openai:gpt-6.1-terra", "gpt-6.1-terra", 0.001005),
    ],
)
def test_openai_responses_uses_strict_schema_store_false_and_reports_usage(
    monkeypatch, configured_model, model_id, expected_cost
):
    calls = []
    response = SimpleNamespace(
        status="completed",
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="output_text", text='{"ok": true}')],
            )
        ],
        output_text='{"ok": true}',
        incomplete_details=None,
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=20,
            input_tokens_details=SimpleNamespace(cached_tokens=100),
            output_tokens_details=SimpleNamespace(reasoning_tokens=8),
        ),
    )

    class FakeResponses:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return response

    class FakeOpenAI:
        def __init__(self, **kwargs):
            assert kwargs["api_key"] == "openai-test-secret"
            assert kwargs["max_retries"] == 0
            self.responses = FakeResponses()

    monkeypatch.setenv("OPENAI_API_KEY", "openai-test-secret")
    monkeypatch.setattr(llm_client, "AsyncOpenAI", FakeOpenAI)
    schema = {
        "title": "Example",
        "type": "object",
        "properties": {
            "name": {"type": "string", "default": "n"},
            "nested": {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
                "additionalProperties": True,
            },
        },
        "required": ["name"],
        "additionalProperties": True,
    }
    settings = TaskSettings(model=configured_model, num_predict=32768, reasoning_effort="medium")
    reply = run_chat(lambda request: None, settings, schema=schema)
    assert reply.content == '{"ok": true}'
    assert reply.provider == "openai"
    assert reply.prompt_tokens == 1000 and reply.cached_prompt_tokens == 100
    assert reply.completion_tokens == 20 and reply.reasoning_tokens == 8
    assert reply.cost_usd_estimate == expected_cost
    request = calls[0]
    assert request["model"] == model_id
    assert request["store"] is False
    assert request["reasoning"] == {"effort": "medium"}
    assert request["max_output_tokens"] == settings.num_predict
    assert "temperature" not in request and "top_p" not in request
    assert request["text"]["format"]["strict"] is True
    strict_schema = request["text"]["format"]["schema"]
    assert strict_schema["required"] == ["name", "nested"]
    assert strict_schema["additionalProperties"] is False
    assert "default" not in strict_schema["properties"]["name"]
    assert strict_schema["properties"]["nested"]["required"] == ["value"]
    assert strict_schema["properties"]["nested"]["additionalProperties"] is False


def test_analysis_runs_through_openai_responses_and_keeps_provenance(monkeypatch):
    calls = []
    payload = response()
    response_object = SimpleNamespace(
        status="completed",
        output=[
            SimpleNamespace(
                type="message",
                content=[
                    SimpleNamespace(
                        type="output_text", text=json.dumps(payload, ensure_ascii=False)
                    )
                ],
            )
        ],
        output_text=json.dumps(payload, ensure_ascii=False),
        incomplete_details=None,
        usage=SimpleNamespace(
            input_tokens=2000,
            output_tokens=600,
            input_tokens_details=SimpleNamespace(cached_tokens=200),
            output_tokens_details=SimpleNamespace(reasoning_tokens=450),
        ),
    )

    class FakeResponses:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return response_object

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.responses = FakeResponses()

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(llm_client, "AsyncOpenAI", FakeOpenAI)
    result = asyncio.run(analyze(offer(), candidate(), model=OPENAI.model, settings=OPENAI))
    request = calls[0]
    assert request["model"] == "gpt-6.2-sol"
    assert request["reasoning"] == {"effort": "medium"}
    assert request["store"] is False
    assert request["input"][0]["role"] == "developer"
    assert result["analysis_metadata"]["provider"] == "openai"
    assert result["analysis_metadata"]["reasoning_effort"] == "medium"
    assert result["analysis_metadata"]["input_tokens"] == 2000
    assert result["analysis_metadata"]["cached_input_tokens"] == 200
    assert result["analysis_metadata"]["output_tokens"] == 600
    assert result["analysis_metadata"]["reasoning_tokens"] == 450
    assert result["analysis_metadata"]["cost_usd_estimate"] == 0.00962


def test_openai_missing_key_fails_before_network(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    def refuse(request):
        raise AssertionError("no network request expected")

    with pytest.raises(LlmError, match="OPENAI_API_KEY absent"):
        run_chat(refuse, OPENAI)


def test_openai_retries_one_transient_timeout(monkeypatch):
    calls = []
    response_object = SimpleNamespace(
        status="completed",
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="output_text", text='{"ok": true}')],
            )
        ],
        output_text='{"ok": true}',
        incomplete_details=None,
        usage=None,
    )

    class FakeResponses:
        async def create(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise APITimeoutError(
                    request=httpx.Request("POST", "https://api.openai.com/v1/responses")
                )
            return response_object

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.responses = FakeResponses()

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(llm_client, "AsyncOpenAI", FakeOpenAI)
    assert run_chat(lambda request: None, OPENAI).content == '{"ok": true}'
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [("incomplete", "max_output_tokens", "incomplète"), ("failed", None, "statut failed")],
)
def test_openai_incomplete_responses_are_rejected(monkeypatch, status, reason, expected):
    response = SimpleNamespace(
        status=status,
        output=[],
        output_text="",
        incomplete_details=SimpleNamespace(reason=reason) if reason else None,
        usage=None,
    )

    class FakeResponses:
        async def create(self, **kwargs):
            return response

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.responses = FakeResponses()

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(llm_client, "AsyncOpenAI", FakeOpenAI)
    with pytest.raises(LlmError, match=expected):
        run_chat(lambda request: None, OPENAI)


def test_openai_refusal_is_detected(monkeypatch):
    response = SimpleNamespace(
        status="completed",
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="refusal", refusal="refused")],
            )
        ],
        output_text="",
        incomplete_details=None,
        usage=None,
    )

    class FakeResponses:
        async def create(self, **kwargs):
            return response

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.responses = FakeResponses()

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(llm_client, "AsyncOpenAI", FakeOpenAI)
    with pytest.raises(LlmError, match="refusé"):
        run_chat(lambda request: None, OPENAI)


def test_openai_cost_estimate_uses_cached_input_without_double_counting_reasoning():
    assert estimate_openai_cost("openai:gpt-6.2-sol", 1000, 100, 20) == 0.00201
    assert estimate_openai_cost("openai:gpt-6.2-astra", 1000, 100, 20) == 0.00804
    assert estimate_openai_cost("openai:gpt-6-luna", 1000, 100, 20) == 0.000101
    assert estimate_openai_cost("openai:gpt-6.1-terra", 1000, 100, 20) == 0.001005
    assert estimate_openai_cost("openai:gpt-6.2-sol", None, 100, 20) is None
