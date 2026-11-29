"""Fournisseurs LLM : Ollama local et Hugging Face en ligne, choisis par le modèle."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from test_staged_analysis import (
    aspiration_judgement,
    facts_response,
    fixtures,
    skill_judgement,
)

from job_assistant.persistence.models import Base
from job_assistant.semantic.llm_client import HF_CHAT_URL, LlmError, chat
from job_assistant.semantic.ollama import analyze
from job_assistant.semantic.profile_tokens import profile_token_info
from job_assistant.semantic.settings import (
    MODEL_CONTEXTS,
    MODEL_LABELS,
    LlmSettings,
    TaskSettings,
    hf_model_id,
    load_settings,
    provider_of,
)
from job_assistant.semantic.token_count import count_chat_tokens, count_tokens
from job_assistant.web.app import create_app

HF = TaskSettings(model="hf:meta-llama/Llama-3.3-70B-Instruct", num_ctx=131072)
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def completion(content, finish="stop"):
    message = {"role": "assistant", "content": content}
    return {
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    }


def run_chat(handler, settings=HF, **kwargs):
    async def go():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await chat(client, settings, "SYS", "USER", SCHEMA, **kwargs)

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def hf_token(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_secret_token")


def test_model_catalog_distinguishes_providers():
    assert provider_of("qwen2.5:3b") == "ollama"
    assert provider_of("hf:Qwen/Qwen2.5-72B-Instruct") == "huggingface"
    assert hf_model_id("hf:Qwen/Qwen2.5-72B-Instruct") == "Qwen/Qwen2.5-72B-Instruct"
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


def hf_reply(content):
    return httpx.Response(
        200, request=httpx.Request("POST", HF_CHAT_URL), json=completion(json.dumps(content))
    )


def test_single_analysis_with_online_model_ignores_ollama_url(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append((url, kwargs))
        return hf_reply(
            {
                **{k: v for k, v in facts_response().items() if k != "skills"},
                "requirements": [
                    {"skill": "Python", "justification": "Cité.", "assessment": "MATCH"}
                ],
                "aspirations": [],
            }
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            *fixtures(),
            model=HF.model,
            base_url="https://example.com",  # refusé pour Ollama, sans effet pour HF
            settings=HF.model_copy(update={"analysis_mode": "single"}),
        )
    )
    assert [url for url, _ in calls] == [HF_CHAT_URL]
    assert calls[0][1]["json"]["model"] == "meta-llama/Llama-3.3-70B-Instruct"
    assert result["matched"] == ["Python"]


def test_staged_analysis_with_online_model(monkeypatch):
    calls = []
    answers = [
        facts_response(),
        skill_judgement("MATCH"),
        skill_judgement("UNKNOWN", element=""),
        aspiration_judgement(),
    ]

    async def fake_post(self, url, **kwargs):
        calls.append(url)
        return hf_reply(answers[len(calls) - 1])

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            *fixtures(),
            model=HF.model,
            base_url="http://localhost:11434",
            settings=HF.model_copy(update={"analysis_mode": "staged"}),
        )
    )
    assert calls == [HF_CHAT_URL] * 4
    assert result["matched"] == ["Python"]
    assert result["diagnostics"]["stages"][0]["prompt_eval_count"] == 120


def test_online_access_error_stops_staged_analysis_immediately(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return hf_reply(facts_response())
        return httpx.Response(402, request=httpx.Request("POST", url), json={})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with pytest.raises(LlmError, match="Crédits"):
        asyncio.run(
            analyze(
                *fixtures(),
                model=HF.model,
                base_url="http://localhost:11434",
                settings=HF.model_copy(update={"analysis_mode": "staged"}),
            )
        )
    assert len(calls) == 2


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
        monkeypatch.setenv("HF_TOKEN", "")
        assert "HF_TOKEN absent" in client.get("/settings").text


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
