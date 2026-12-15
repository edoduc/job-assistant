"""Limites de sortie proposées pour les trois tâches LLM."""

import os
import re
import shutil
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from job_assistant.persistence.models import Base
from job_assistant.semantic.settings import LlmSettings, TaskTuning, load_settings, save_settings
from job_assistant.web import settings_routes
from job_assistant.web.app import create_app


@pytest.fixture
def settings_page(tmp_path, monkeypatch):
    async def installed():
        return {"qwen2.5:3b"}

    monkeypatch.setattr(settings_routes, "installed_models", installed)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("HF_TOKEN", "test-key")
    save_settings(
        LlmSettings(
            analysis_model="openai:gpt-6.1-terra",
            analysis_num_predict=32768,
            cv_model="hf:Qwen/Qwen2.5-72B-Instruct",
            cv_num_predict=16384,
            letter_model="qwen2.5:3b",
            letter_num_predict=1024,
            letter_parameters=TaskTuning(num_ctx=4096),
        )
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'settings.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with TestClient(app) as client:
        yield client, app
    engine.dispose()


def test_output_choices_and_persistence(settings_page):
    client, app = settings_page

    class Outputs(HTMLParser):
        def __init__(self):
            super().__init__()
            self.groups = []
            self.active = False

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if tag == "select" and values.get("name") == "num_predict":
                self.active = True
                self.groups.append([])
            if tag == "option" and self.active:
                self.groups[-1].append((int(values["value"]), "selected" in values))

        def handle_endtag(self, tag):
            if tag == "select":
                self.active = False

    parser = Outputs()
    parser.feed(client.get("/settings").text)
    assert parser.groups == [
        [(8192, False), (16384, False), (32768, True), (65536, False)],
        [(8192, False), (16384, True), (32768, False)],
        [(1024, True), (4096, False)],
    ]
    for task, model, limit in (
        ("analysis", "openai:gpt-6.1-terra", 65536),
        ("cv", "hf:Qwen/Qwen2.5-72B-Instruct", 8192),
        ("letter", "qwen2.5:3b", 4096),
    ):
        response = client.post(
            "/settings/task",
            data={
                "csrf_token": app.state.csrf_token,
                "task": task,
                "model": model,
                "num_predict": limit,
            },
            follow_redirects=False,
        )
        assert response.status_code == 303, response.text
        assert load_settings().for_task(task).num_predict == limit
    assert load_settings().for_task("analysis").num_predict == 65536


def test_output_choices_update_in_browser(settings_page):
    playwright = pytest.importorskip("playwright.sync_api")
    executable = (
        os.getenv("CHROMIUM_EXECUTABLE")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not executable:
        pytest.skip("Chromium n'est pas installé")
    client, _ = settings_page
    html = client.get("/settings").text
    script = re.search(r'<script src="([^\"]+/settings\.js\?[^\"]+)" defer>', html)
    assert script is not None
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=executable, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.set_content(re.sub(r'<script src="[^"]+" defer></script>', "", html))
            page.add_script_tag(content=client.get(script[1]).text)
            form = page.locator(".task-model-form").nth(2)
            output = form.locator('[name="num_predict"]')
            context = form.locator('[name="num_ctx"]')
            model = form.locator('[name="model"]')

            def choices():
                return output.locator("option").evaluate_all("els => els.map(el => +el.value)")

            assert choices() == [1024, 4096]
            assert output.input_value() == "1024"
            model.select_option("openai:gpt-6.1-terra")
            assert choices() == [8192, 16384, 32768, 65536]
            assert output.input_value() == "32768"
            output.select_option("65536")
            model.select_option("qwen2.5:3b")
            assert choices() == [4096]
            context.select_option("32768")
            assert choices() == [4096, 8192, 16384, 32768]
            output.select_option("32768")
            context.select_option("8192")
            assert choices() == [8192]
            assert output.input_value() == "8192"
            analysis_output = page.locator('.task-model-form [name="num_predict"]').nth(0)
            assert analysis_output.input_value() == "32768"
        finally:
            browser.close()
