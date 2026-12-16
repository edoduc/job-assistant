"""Le téléchargement natif utilise une URL nommée, sans persistance des PDF."""

import asyncio
import base64
import logging

import pytest
from test_cv_routes import PDF, env, generated, post  # noqa: F401

from job_assistant.cover_letter.generation import LetterContent, MessageContent
from job_assistant.cv.compiler import CompileResult
from job_assistant.web import document_routes, pdf_preview


def assert_named_preview(http, data, basename):
    url = data["preview_url"]
    filename = f"{basename}.pdf"
    assert url.endswith(f"/{filename}")
    assert data["basename"] == basename
    response = http.get(url)
    assert response.status_code == 200
    assert response.content == base64.b64decode(data["pdf_base64"]) == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == f'inline; filename="{filename}"'
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert http.get(url, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 404
    assert http.get(url.rsplit("/", 1)[0] + "/incorrect.pdf").status_code == 404
    return url


@pytest.mark.parametrize("language", ["fr", "en"])
def test_named_cv_preview(generated, language):  # noqa: F811
    http, app, _ = generated
    result = post(http, app, "/jobs/1/cv/generate", language=language)
    assert result.status_code == 200
    data = result.json()
    basename = "CV_Jean_Dupont_Demo_ja"
    url = assert_named_preview(http, data, basename)
    compiled = post(http, app, "/jobs/1/cv/compile", tex=data["tex"])
    assert compiled.status_code == 200
    assert assert_named_preview(http, compiled.json(), basename) != url


@pytest.mark.parametrize("language", ["fr", "en"])
def test_named_letter_preview(env, monkeypatch, language):  # noqa: F811
    http, app, _ = env

    async def fake(*_args, kind, **_kwargs):
        if kind == "letter":
            return LetterContent(paragraphs=["Une phrase de test."] * 5)
        return MessageContent(text="Message de test.")

    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    result = post(http, app, "/jobs/1/letter/generate", language=language, kind="letter")
    assert result.status_code == 200
    data = result.json()
    basename = "Lettre_motivation_Jean_Dupont_Demo_ja"
    url = assert_named_preview(http, data, basename)
    compiled = post(http, app, "/jobs/1/letter/compile", tex=data["tex"])
    assert compiled.status_code == 200
    assert assert_named_preview(http, compiled.json(), basename) != url
    message = post(http, app, "/jobs/1/letter/generate", language=language, kind="message")
    assert message.status_code == 200
    assert "preview_url" not in message.json()


def test_failed_compilation_has_no_preview(env):  # noqa: F811
    http, app, _ = env
    app.state.cv_compiler.result = CompileResult(ok=False, errors=["LaTeX invalide"])
    for kind in ("cv", "letter"):
        data = post(http, app, f"/jobs/1/{kind}/compile", tex="x").json()
        assert data["pdf_base64"] is None
        assert data["preview_url"] is None
    assert not app.state.pdf_previews.entries


def test_preview_cache_is_bounded_and_expires(monkeypatch):
    monkeypatch.setattr(pdf_preview, "_MAX_PREVIEWS", 2)
    monkeypatch.setattr(pdf_preview, "_PREVIEW_TTL", 0.01)

    async def exercise():
        previews = pdf_preview.PdfPreviews()
        first = previews.add(PDF, "CV_A")
        previews.add(PDF, "CV_B")
        third = previews.add(PDF, "CV_C")
        assert first and third
        assert len(previews.entries) == 2
        assert first.split("/")[-2] not in previews.entries
        assert previews.response(third.split("/")[-2], "CV_C.pdf").status_code == 200
        await asyncio.sleep(0.05)
        assert not previews.entries
        assert previews.response(third.split("/")[-2], "CV_C.pdf").status_code == 404
        assert previews.add(None, "CV_A") is None
        with pytest.raises(ValueError):
            previews.add(PDF, "../unsafe")

    asyncio.run(exercise())


def test_preview_access_log_is_filtered():
    filter_ = pdf_preview.PrivatePreviewAccessFilter()

    def record(path):
        return logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1", "GET", path, "1.1", 200),
            None,
        )

    assert not filter_.filter(record("/jobs/pdf-preview/token/CV_Jean_Dupont_Demo_ja.pdf"))
    assert filter_.filter(record("/jobs/1"))


@pytest.mark.parametrize("demo_mode", [False, True])
def test_browser_uses_named_preview(generated, monkeypatch, demo_mode):  # noqa: F811
    import os
    import re
    import shutil

    from job_assistant.semantic.settings import LlmSettings, save_settings

    playwright = pytest.importorskip("playwright.sync_api")
    executable = (
        os.getenv("CHROMIUM_EXECUTABLE")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not executable:
        pytest.skip("Chromium n'est pas installé")
    http, _, _ = generated
    save_settings(
        LlmSettings(
            analysis_model="openai:gpt-6.1-terra",
            cv_model="hf:openai/gpt-oss-120b",
            letter_model="openai:gpt-6.1-terra",
        )
    )

    async def fake(*_args, **_kwargs):
        return LetterContent(paragraphs=["Une phrase de test."] * 5)

    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    if demo_mode:
        monkeypatch.setenv("JOB_ASSISTANT_DEMO", "1")
        monkeypatch.setenv("JOB_ASSISTANT_DEMO_RECORDING", "1")
    else:
        monkeypatch.delenv("JOB_ASSISTANT_DEMO", raising=False)
    html = http.get("/jobs/1").text
    css_url = re.search(r'<link rel="stylesheet" href="([^"]+)"', html)[1]
    css = http.get(css_url).text
    scripts = re.findall(r'<script src="([^"]+)" defer></script>', html)
    html = re.sub(r'<link rel="stylesheet"[^>]*>', "", html)
    html = re.sub(r'<script src="[^"]+" defer></script>', "", html)

    def test_fetch(path, method, body):
        response = http.request(
            method,
            path,
            content=body,
            headers={"Content-Type": "application/json"} if method == "POST" else {},
        )
        return {"status": response.status_code, "body": response.text}

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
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
                const store = new Map();
                Object.defineProperty(window, 'sessionStorage', {
                    configurable: true, value: {
                        get length() { return store.size; },
                        key: index => [...store.keys()][index] ?? null,
                        getItem: key => store.get(key) ?? null,
                        setItem: (key, value) => store.set(key, String(value)),
                        removeItem: key => store.delete(key),
                    }
                });
            }""")
            for url in dict.fromkeys(scripts):
                page.add_script_tag(content=http.get(url).text)

            def preview_and_recompile(kind, filename):
                iframe = page.locator(f"#{kind}-preview")
                suffix = r"\#page=1&view=FitH" if demo_mode else ""
                expected = re.compile(
                    r"^/jobs/pdf-preview/[^/]+/" + re.escape(filename) + suffix + r"$"
                )
                playwright.expect(iframe).to_have_attribute("src", expected)
                original = iframe.get_attribute("src")
                assert http.get(original).content == PDF
                page.locator(f"#{kind}-recompile").click()
                page.wait_for_function(
                    "([id, old]) => document.getElementById(id).getAttribute('src') !== old",
                    arg=[f"{kind}-preview", original],
                )
                playwright.expect(iframe).to_have_attribute("src", expected)
                assert http.get(iframe.get_attribute("src")).content == PDF

            page.locator("#cv-open").click()
            page.locator('[data-cv-language="fr"]').click()
            preview_and_recompile("cv", "CV_Jean_Dupont_Demo_ja.pdf")
            page.locator("#cv-close").click()
            page.locator("#letter-open").click()
            page.locator('[data-letter-kind="letter"][data-letter-language="en"]').click()
            preview_and_recompile("letter", "Lettre_motivation_Jean_Dupont_Demo_ja.pdf")
            if demo_mode:
                assert not page.locator("#cv-usage").is_visible()
                assert not page.locator("#letter-model").is_visible()
                assert not page.locator("#letter-details").is_visible()
                assert page.locator(".analysis-model-summary").count() == 0
                page.locator("#letter-close").click()
                page.keyboard.press("Alt+Shift+D")
                library = page.locator(".demo-pdf-library")
                assert library.is_visible()
                assert "CV_Jean_Dupont_Demo_ja.pdf" in library.inner_text()
                assert "Lettre_motivation_Jean_Dupont_Demo_ja.pdf" in library.inner_text()
                for kind in ("cv", "letter"):
                    stored = page.evaluate(
                        "kind => JSON.parse(sessionStorage.getItem("
                        "'job-assistant.demo-pdf.v1.1.' + kind))",
                        kind,
                    )
                    assert base64.b64decode(stored["pdf"]) == PDF
            else:
                assert page.locator("#letter-model").is_visible()
                assert page.locator(".analysis-model-summary").count() == 3
        finally:
            browser.close()
