"""Limite de caractères facultative, sans réduction du budget de tokens."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from cv_support import NAME, sample_candidate, sample_offer, sample_personal
from test_cv_routes import env, post  # noqa: F401

from job_assistant.cover_letter import generation as letters
from job_assistant.cover_letter.generation import LetterError, MessageLimitError
from job_assistant.semantic.document_prompts import render_prompt
from job_assistant.semantic.settings import LlmSettings, TaskSettings, save_settings


def context(personal, language="fr", place="Paris", maximum=None):
    offer = sample_offer().model_copy(update={"location_text": place, "country_code": "FR"})
    return letters.letter_context(
        sample_candidate(), offer, {}, personal, language, "message", max_chars=maximum
    )


@pytest.mark.parametrize("language,place", [("fr", "Paris"), ("en", "Lyon")])
def test_exact_limit_includes_local_additions(tmp_path, monkeypatch, language, place):
    personal = sample_personal(tmp_path)
    payload = context(personal, language, place, 500)
    budget = payload["message_body_max_chars"]
    text = "é" * budget
    settings = TaskSettings(num_predict=8192)
    calls = []

    async def chat(_client, received_settings, system, user, schema, **_kwargs):
        calls.append(user)
        assert received_settings.num_predict == 8192
        assert NAME not in system + user
        assert str(budget) + " caractères" in user
        assert "maxLength" not in schema["properties"]["text"]
        value = text + "x" if len(calls) == 1 else text
        return SimpleNamespace(content=json.dumps({"text": value}, ensure_ascii=False))

    monkeypatch.setattr(letters, "chat", chat)
    content = asyncio.run(
        letters.generate_letter_content(payload, personal, settings, kind="message")
    )
    final = letters.format_message(content, personal, language)
    assert len(final) == 500 and NAME in final
    assert len(calls) == 2 and "501 caractères" in calls[1]
    assert "I am open to relocation." not in final


def test_no_fixed_word_or_character_cap(tmp_path, monkeypatch):
    personal = sample_personal(tmp_path)
    payload = context(personal)
    assert "max_chars" not in payload
    _, user = render_prompt("letter", "message", payload)
    assert "70 à 120" not in user
    text = "Argument pertinent. " * 130

    async def chat(*_args, **_kwargs):
        return SimpleNamespace(content=json.dumps({"text": text}))

    monkeypatch.setattr(letters, "chat", chat)
    result = asyncio.run(
        letters.generate_letter_content(payload, personal, TaskSettings(), kind="message")
    )
    assert result.text == text.strip() and len(result.text) > 1800


@pytest.mark.parametrize("maximum", [0, -1, True, 2.5, "500", 1])
def test_invalid_limit(tmp_path, maximum):
    with pytest.raises(MessageLimitError):
        context(sample_personal(tmp_path), maximum=maximum)


def test_repeated_overflow_is_not_truncated(tmp_path, monkeypatch):
    personal = sample_personal(tmp_path)
    payload = context(personal, maximum=200)
    calls = []

    async def chat(*_args, **_kwargs):
        calls.append(True)
        return SimpleNamespace(content=json.dumps({"text": "x" * 500}))

    monkeypatch.setattr(letters, "chat", chat)
    with pytest.raises(LetterError, match="limite de caractères"):
        asyncio.run(
            letters.generate_letter_content(payload, personal, TaskSettings(), kind="message")
        )
    assert len(calls) == 2


def test_limit_route_and_prompt_preview(env, monkeypatch):  # noqa: F811
    http, app, _ = env
    path = "/jobs/1/letter/generate"
    calls = []

    async def chat(_client, settings, _system, user, _schema, **_kwargs):
        calls.append((settings.num_predict, user))
        return SimpleNamespace(content=json.dumps({"text": "Je souhaite échanger avec vous."}))

    monkeypatch.setattr(letters, "chat", chat)
    result = post(http, app, path, kind="message", max_chars=300)
    assert result.status_code == 200, result.text
    assert result.json()["max_chars"] == 300 and len(result.json()["text"]) <= 300
    assert "caractères" in calls[0][1]
    assert post(http, app, path, kind="message", max_chars=1).status_code == 422
    assert len(calls) == 1
    assert post(http, app, path, kind="message").json()["max_chars"] is None
    assert calls[0][0] == calls[1][0]
    preview = post(
        http, app, "/jobs/1/documents/letter/prompts", kind="message", max_chars=300
    ).json()
    assert "Contrainte prioritaire" in preview["preview"]["user"]
    assert 'id="message-max-chars"' in http.get("/jobs/1").text
    assert not app.state.cv_compiler.calls


def test_message_limit_in_browser(env, monkeypatch):  # noqa: F811
    import os
    import re
    import shutil

    playwright = pytest.importorskip("playwright.sync_api")
    executable = (
        os.getenv("CHROMIUM_EXECUTABLE")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not executable:
        pytest.skip("Chromium n'est pas installé")
    http, _, _ = env
    save_settings(
        LlmSettings(
            analysis=TaskSettings(model="openai:gpt-6.1-terra"),
            cv=TaskSettings(model="openai:gpt-6-luna"),
            letter=TaskSettings(model="openai:gpt-6.1-terra"),
        )
    )
    requests = []

    async def chat(*_args, **_kwargs):
        return SimpleNamespace(content=json.dumps({"text": "Je souhaite échanger avec vous."}))

    monkeypatch.setattr(letters, "chat", chat)
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})

            def test_fetch(path, method, body):
                if path.endswith("/letter/generate"):
                    requests.append(json.loads(body))
                response = http.request(
                    method,
                    path,
                    content=body,
                    headers={"Content-Type": "application/json"} if method == "POST" else {},
                )
                return {"status": response.status_code, "body": response.text}

            html = http.get("/jobs/1").text
            css_url = re.search(r'<link rel="stylesheet" href="([^"]+)"', html)[1]
            css = http.get(css_url).text
            html = re.sub(r'<link rel="stylesheet"[^>]*>', "", html)
            scripts = re.findall(r'<script src="([^"]+)" defer></script>', html)
            html = re.sub(r'<script src="[^"]+" defer></script>', "", html)
            page.set_content(html)
            page.add_style_tag(content=css)
            page.expose_function("testFetch", test_fetch)
            page.evaluate("""() => {
                window.fetch = async (path, opts = {}) => {
                    const data = await window.testFetch(
                        path, opts.method || 'GET', opts.body || '');
                    return new Response(data.body, {status: data.status});
                };
                history.replaceState = () => {};
            }""")
            for url in dict.fromkeys(scripts):
                page.add_script_tag(content=http.get(url).text)
            page.locator("#letter-open").click()
            limit = page.locator("#message-max-chars")
            option = page.locator('[data-letter-kind="message"][data-letter-language="fr"]')
            limit.fill("0")
            option.click()
            assert page.locator("#letter-choice").is_visible() and not requests
            limit.fill("250")
            option.click()
            page.locator("#message-workspace").wait_for(state="visible")
            assert requests[-1]["max_chars"] == 250
            counter = page.locator("#message-count")
            assert "/ 250 caractères" in counter.inner_text()
            page.locator("#message-source").fill("é" * 251)
            assert "251 / 250 caractères · Limite dépassée" in counter.inner_text()
            assert counter.evaluate("el => el.classList.contains('context-warning')")
            page.locator("#message-source").fill("Texte modifié")
            assert "Limite dépassée" not in counter.inner_text()
            page.on("dialog", lambda dialog: dialog.accept())
            page.locator("#letter-close").click()
            page.locator("#letter-open").click()
            limit.fill("")
            option.click()
            page.locator("#message-workspace").wait_for(state="visible")
            assert "max_chars" not in requests[-1]
            assert " / " not in counter.inner_text()
        finally:
            browser.close()
