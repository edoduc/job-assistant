"""Recording UI is isolated from model settings; PDFs survive tab navigation."""

import base64
import shutil
from importlib.resources import files

import pytest
from fastapi.testclient import TestClient
from seed import queue, seed
from test_demo import environment  # noqa: F401

from job_assistant.persistence.llm_analysis import claim, finish
from job_assistant.semantic.settings import LlmSettings, save_settings
from job_assistant.web.app import create_app


def test_recording_masks_model_and_statistics(environment, monkeypatch):  # noqa: F811
    engine, cfg = environment
    ids = seed(engine)
    (cfg / "web_features.yaml").write_text("{}\n", encoding="utf-8")
    marker = "openai:gpt-6.1-terra"
    save_settings(LlmSettings(analysis_model=marker, cv_model=marker, letter_model=marker))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-used")
    monkeypatch.setenv("JOB_ASSISTANT_DEMO", "1")
    monkeypatch.setenv("JOB_ASSISTANT_DEMO_RECORDING", "1")
    with TestClient(create_app(engine=engine)) as http:
        queue(engine, [ids[0]])
        page = http.get(f"/jobs/{ids[0]}").text
        assert "Analyse de l'annonce en cours" in page
        assert marker not in page
        assert 'id="analysis-context"' not in page
        assert 'id="analysis-prompt-open"' not in page
        assert "demo-recording.js?v=" in page
        assert 'class="demo-recording"' in page
        profile = http.get("/profile").text
        assert marker not in profile and 'id="profile-llm-model"' not in profile
        request = claim(engine)
        assert request is not None
        finish(
            engine,
            request[0],
            result={
                "missions": {"main_tasks": ["Piloter l'acquisition"]},
                "technical_fit": {"score": 95, "confidence": "high"},
                "career_fit": {"score": 85, "confidence": "medium"},
                "additional_information": {},
                "conclusion": {"recommendation": "recommended"},
                "skills_score": 95,
                "aspirations_score": 85,
                "analysis_seconds": 56,
                "analysis_metadata": {"input_tokens": 5000, "cost_usd_estimate": 0.1},
            },
        )
        page = http.get(f"/jobs/{ids[0]}").text
        assert "95/100" in page and "85/100" in page and "Recommandée" in page
        assert "Durée d’analyse" not in page and "Coût estimé" not in page
        assert marker not in page
        assert 'id="cv-open"' in page and 'id="letter-open"' in page
        # Disable recording without touching saved LLM settings or the pointer.
        monkeypatch.setenv("JOB_ASSISTANT_DEMO_RECORDING", "0")
        normal = http.get(f"/jobs/{ids[0]}").text
        assert marker in normal and "Coût estimé" in normal
        assert "demo-pointer.js?v=" in normal and "demo-recording.js" not in normal
        monkeypatch.delenv("JOB_ASSISTANT_DEMO")
        monkeypatch.setenv("JOB_ASSISTANT_DEMO_RECORDING", "1")
        assert "demo-recording.js" not in http.get("/jobs").text


def test_scroll_and_pdf_library_browser():
    playwright = pytest.importorskip("playwright.sync_api")
    executable = shutil.which("chromium") or shutil.which("chromium-browser")
    if not executable:
        pytest.skip("Chromium not installed")
    script = files("job_assistant.web").joinpath("static/demo-recording.js").read_text(
        encoding="utf-8"
    )
    # Synthetic PDF bytes are sufficient to test exact download, not rendering.
    pdf = b"%PDF-1.4 demo cache test"
    data = base64.b64encode(pdf).decode("ascii")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable, headless=True, args=["--no-sandbox"]
        )
        try:
            page = browser.new_page(viewport={"width": 1200, "height": 800})

            # Simulate same-tab storage across documents, without network navigation.
            # Chromium in the test sandbox blocks even intercepted HTTP navigations.
            def load_page(root, stored):
                page.set_content(root + '<div style="height:4000px">Demo</div>')
                page.evaluate(
                    """stored => {
                        const map = new Map(Object.entries(stored));
                        Object.defineProperty(window, 'sessionStorage', {
                            configurable: true, value: {
                                get length() { return map.size; },
                                key: index => [...map.keys()][index] ?? null,
                                getItem: key => map.get(key) ?? null,
                                setItem: (key, value) => map.set(key, String(value)),
                                removeItem: key => map.delete(key),
                            }
                        });
                    }""",
                    stored,
                )
                page.add_script_tag(content=script)

            load_page('<div id="document-tasks" data-job-id="1"></div>', {})
            page.keyboard.press("Alt+Shift+ArrowDown")
            page.wait_for_timeout(600)
            first = page.evaluate("scrollY")
            page.wait_for_timeout(500)
            second = page.evaluate("scrollY")
            assert first > 20 and second - first > 30
            page.keyboard.press("Alt+Shift+Space")
            page.wait_for_timeout(400)
            stopped = page.evaluate("scrollY")
            page.wait_for_timeout(300)
            assert page.evaluate("scrollY") == stopped
            page.keyboard.press("Alt+Shift+ArrowUp")
            page.wait_for_timeout(500)
            assert page.evaluate("scrollY") < stopped
            page.mouse.click(10, 10)
            page.wait_for_timeout(200)
            stopped = page.evaluate("scrollY")
            page.wait_for_timeout(300)
            assert page.evaluate("scrollY") == stopped
            page.evaluate(
                """data => {
                    const r = {conform:true, pdf_base64:data};
                    jobAssistantRecording.remember('cv', r, 'CV_Demo');
                    jobAssistantRecording.remember('letter', r, 'Lettre_Demo');
                    jobAssistantRecording.remember('cv', {...r, conform:false}, 'Bad');
                }""",
                data,
            )
            # Navigate back to the list (same tab), then retrieve the exact bytes.
            stored = page.evaluate(
                """Object.fromEntries(Array.from({length:sessionStorage.length}, (_, i) => {
                    const key = sessionStorage.key(i);
                    return [key, sessionStorage.getItem(key)];
                }))"""
            )
            page.close()
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            load_page('', stored)
            page.keyboard.press("Alt+Shift+D")
            dialog = page.locator(".demo-pdf-library")
            assert dialog.is_visible()
            assert "CV_Demo.pdf" in dialog.inner_text()
            assert "Lettre_Demo.pdf" in dialog.inner_text()
            assert "Bad.pdf" not in dialog.inner_text()
            assert dialog.get_by_role("button", name="Afficher").count() == 2
            with page.expect_download() as downloaded:
                dialog.get_by_role("button", name="Télécharger").first.click()
            assert downloaded.value.suggested_filename == "CV_Demo.pdf"
            assert downloaded.value.path().read_bytes() == pdf
            dialog.get_by_role("button", name="Effacer les PDF de cet onglet").click()
            assert "Aucun PDF enregistré" in dialog.inner_text()
            assert page.evaluate("sessionStorage.length") == 0
        finally:
            browser.close()
