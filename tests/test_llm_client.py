"""Fournisseurs LLM : Ollama local et Hugging Face en ligne, choisis par le modèle."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APITimeoutError
from sqlalchemy import create_engine
from test_semantic_ollama import candidate, offer, response, search

import job_assistant.semantic.llm_client as llm_client
from job_assistant.persistence.models import Base
from job_assistant.semantic.llm_client import HF_CHAT_URL, LlmError, chat
from job_assistant.semantic.ollama import analyze
from job_assistant.semantic.pricing import estimate_openai_cost
from job_assistant.semantic.profile_tokens import profile_token_info
from job_assistant.semantic.settings import (
    MODEL_CONTEXTS,
    MODEL_LABELS,
    LlmSettings,
    TaskSettings,
    hf_model_id,
    load_settings,
    openai_model_id,
    provider_of,
)
from job_assistant.semantic.token_count import count_chat_tokens, count_tokens
from job_assistant.web.app import create_app

HF = TaskSettings(model="hf:meta-llama/Llama-3.3-70B-Instruct", num_ctx=131072)
OPENAI = TaskSettings(
    model="openai:gpt-6.2-sol", num_ctx=1050000, num_predict=32768, reasoning_effort="medium"
)
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def completion(content, finish="stop"):
    message = {"role": "assistant", "content": content}
    return {
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    }


def run_chat(handler, settings=HF, schema=SCHEMA, **kwargs):
    async def go():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await chat(client, settings, "SYS", "USER", schema, **kwargs)

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def hf_token(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_secret_token")


def test_model_catalog_distinguishes_providers():
    assert provider_of("qwen2.5:3b") == "ollama"
    assert provider_of("hf:Qwen/Qwen2.5-72B-Instruct") == "huggingface"
    assert hf_model_id("hf:Qwen/Qwen2.5-72B-Instruct") == "Qwen/Qwen2.5-72B-Instruct"
    assert provider_of(OPENAI.model) == "openai"
    assert openai_model_id(OPENAI.model) == "gpt-6.2-sol"
    online = [model for model in MODEL_CONTEXTS if provider_of(model) == "huggingface"]
    assert online
    assert set(MODEL_LABELS) == set(MODEL_CONTEXTS)
    assert LlmSettings().model_windows[online[0]] == MODEL_CONTEXTS[online[0]]
    with pytest.raises(ValueError):
        TaskSettings(model="hf:inconnu/modele", num_ctx=4096)


def test_huggingface_request_uses_router_token_and_json_schema():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=completion('{"ok": true}'))

    reply = run_chat(handler)
    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == HF_CHAT_URL
    assert request.headers["Authorization"] == "Bearer hf_secret_token"
    assert body["model"] == "meta-llama/Llama-3.3-70B-Instruct"
    assert body["max_tokens"] == HF.num_predict
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "USER"},
    ]
    assert reply.content == '{"ok": true}'
    assert (reply.done_reason, reply.prompt_tokens, reply.completion_tokens) == ("stop", 120, 30)


def test_huggingface_falls_back_to_json_object_when_schema_is_refused():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if body["response_format"]["type"] == "json_schema":
            return httpx.Response(400, json={"error": "response_format unsupported"})
        return httpx.Response(200, json=completion('{"ok": true}'))

    assert run_chat(handler).content == '{"ok": true}'
    assert [b["response_format"]["type"] for b in bodies] == ["json_schema", "json_object"]
    assert '"properties"' in bodies[1]["messages"][0]["content"]
    assert bodies[1]["messages"][0]["content"].startswith("SYS")


@pytest.mark.parametrize(
    ("status", "text"),
    [(401, "Jeton"), (403, "Jeton"), (402, "Crédits"), (404, "introuvable"), (429, "débit")],
)
def test_huggingface_errors_are_explicit_and_never_leak_the_token(status, text):
    def handler(request):
        return httpx.Response(status, json={"error": "refus"})

    with pytest.raises(LlmError, match=text) as error:
        run_chat(handler)
    assert "hf_secret_token" not in str(error.value)


def test_missing_token_is_reported_without_network_call(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "  ")

    def handler(request):
        raise AssertionError("aucun appel réseau attendu")

    with pytest.raises(LlmError, match="HF_TOKEN absent"):
        run_chat(handler)


def test_reasoning_block_and_markdown_fence_are_removed():
    def handler(request):
        return httpx.Response(
            200, json=completion('<think>je réfléchis</think>\n```json\n{"ok": true}\n```')
        )

    assert run_chat(handler).content == '{"ok": true}'


def test_ollama_request_keeps_native_payload():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "done_reason": "stop",
                "prompt_eval_count": 7,
                "eval_count": 3,
                "total_duration": 9,
                "message": {"content": '{"ok": true}'},
            },
        )

    local = TaskSettings(model="llama3.2:3b", keep_alive="15m")
    reply = run_chat(handler, local, ollama_url="http://localhost:11434/api/chat")
    assert seen[0]["model"] == "llama3.2"
    assert seen[0]["format"] == SCHEMA
    assert seen[0]["keep_alive"] == "15m"
    assert seen[0]["options"]["num_ctx"] == local.num_ctx
    assert (reply.prompt_tokens, reply.completion_tokens, reply.duration_ns) == (7, 3, 9)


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
    settings = TaskSettings(
        model=configured_model,
        num_ctx=1050000,
        num_predict=32768,
        reasoning_effort="medium",
    )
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
    result = asyncio.run(
        analyze(
            offer(),
            candidate(),
            search(),
            model=OPENAI.model,
            base_url="http://localhost:11434",
            settings=OPENAI,
        )
    )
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


def hf_reply(content):
    return httpx.Response(
        200, request=httpx.Request("POST", HF_CHAT_URL), json=completion(json.dumps(content))
    )


def test_analysis_with_online_model_ignores_ollama_url(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append((url, kwargs))
        return hf_reply(response())

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            offer(),
            candidate(),
            search(),
            model=HF.model,
            base_url="https://example.com",  # refusé pour Ollama, sans effet pour HF
            settings=HF,
        )
    )
    assert [url for url, _ in calls] == [HF_CHAT_URL]
    body = calls[0][1]["json"]
    assert body["model"] == "meta-llama/Llama-3.3-70B-Instruct"
    assert body["response_format"]["json_schema"]["schema"]["required"][0] == "offer_facts"
    assert result["technical_fit"]["matching_skills"] == ["Python : expériences en entreprise"]


def test_online_access_error_is_not_retried(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(url)
        return httpx.Response(402, request=httpx.Request("POST", url), json={})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with pytest.raises(LlmError, match="Crédits"):
        asyncio.run(
            analyze(
                offer(),
                candidate(),
                search(),
                model=HF.model,
                base_url="http://localhost:11434",
                settings=HF,
            )
        )
    assert len(calls) == 1


def test_token_counters_are_unavailable_for_online_models_without_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("aucun appel réseau attendu")

    monkeypatch.setattr(httpx.AsyncClient, "post", refuse)
    assert asyncio.run(count_tokens("texte", HF)) is None
    assert asyncio.run(count_chat_tokens("s", "u", HF, SCHEMA)) is None
    assert asyncio.run(count_tokens("", HF)) == 0


def test_profile_token_info_is_unavailable_for_online_models(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    from job_assistant.semantic.settings import save_settings

    save_settings(LlmSettings(llm=HF))
    info = asyncio.run(profile_token_info("profil"))
    assert info["tokens"] is None
    assert "en ligne" in info["method"]


def web_app(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.setenv(
        "PROFILE_CONFIG_PATH", str(Path(__file__).parents[1] / "config/profile.demo.yaml")
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    Base.metadata.create_all(engine)
    return create_app(engine=engine)


def settings_form(app, model, num_ctx):
    return {
        "model": model,
        "num_ctx": str(num_ctx),
        "temperature": "0.2",
        "num_predict": "2048",
        "keep_alive": "5m",
        "timeout_seconds": "300",
        "parallel": "1",
        "analysis_mode": "single",
        "csrf_token": app.state.csrf_token,
    }


def test_settings_page_groups_models_by_provider(tmp_path, monkeypatch):
    import job_assistant.web.settings_routes as routes

    async def installed():
        return {"qwen2.5:3b"}

    monkeypatch.setattr(routes, "installed_models", installed)
    app = web_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        html = client.get("/settings").text
        assert 'optgroup label="Ollama' in html
        assert 'optgroup label="Hugging Face' in html
        assert "Llama 3.3 70B Instruct" in html
        assert "HF_TOKEN absent" not in html
        assert 'optgroup label="OpenAI' in html
        assert "GPT-6.2 Sol" in html and "OPENAI_API_KEY absent" in html
        assert "GPT-6 Luna" in html
        assert "GPT-6.1 Terra" in html
        monkeypatch.setenv("HF_TOKEN", "")
        assert "HF_TOKEN absent" in client.get("/settings").text
        openai_missing = client.post(
            "/settings", data=settings_form(app, "openai:gpt-6.2-sol", 1050000)
        )
        assert openai_missing.status_code == 422
        assert "OPENAI_API_KEY" in openai_missing.text


def test_online_model_is_saved_without_ollama(tmp_path, monkeypatch):
    import job_assistant.web.settings_routes as routes

    async def offline():
        raise httpx.ConnectError("ollama arrêté")

    monkeypatch.setattr(routes, "installed_models", offline)
    app = web_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        response = client.post(
            "/settings", data=settings_form(app, HF.model, 131072), follow_redirects=False
        )
        assert response.status_code == 303
        assert load_settings().llm.model == HF.model
        assert load_settings().llm.num_ctx == 131072
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        openai_saved = client.post(
            "/settings",
            data=settings_form(app, "openai:gpt-6.2-sol", 1050000),
            follow_redirects=False,
        )
        assert openai_saved.status_code == 303
        assert load_settings().llm.model == "openai:gpt-6.2-sol"
        # Un modèle local reste vérifié auprès d'Ollama.
        local = client.post("/settings", data=settings_form(app, "qwen2.5:3b", 4096))
        assert local.status_code == 503


def test_online_model_requires_token(tmp_path, monkeypatch):
    app = web_app(tmp_path, monkeypatch)
    monkeypatch.setenv("HF_TOKEN", "")
    with TestClient(app) as client:
        response = client.post("/settings", data=settings_form(app, HF.model, 131072))
        assert response.status_code == 422
        assert "HF_TOKEN" in response.text
