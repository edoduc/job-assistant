"""Recording shortcuts work without OS-level modifiers, including in modals."""

import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src/job_assistant/web/static"


def test_plain_recording_shortcuts():
    playwright = pytest.importorskip("playwright.sync_api")
    executable = shutil.which("chromium") or shutil.which("chromium-browser")
    if not executable:
        pytest.skip("Chromium not installed")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable, headless=True, args=["--no-sandbox"]
        )
        try:
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.set_content(
                '<!doctype html><input id="editor"><div style="height:4000px">Demo</div>'
                '<div id="analysis-overlay" class="analysis-overlay" hidden></div>'
                '<dialog class="offer-preview" id="modal"><button>Close</button>'
                '<div style="height:4000px">Modal content</div></dialog>'
            )
            page.add_style_tag(path=str(STATIC / "app.css"))
            page.add_script_tag(path=str(STATIC / "demo-recording.js"))
            page.locator("#editor").fill("")
            page.keyboard.type("jkl+-d")
            assert page.locator("#editor").input_value() == "jkl+-d"
            assert page.locator(".demo-pdf-library").count() == 0
            page.locator("#editor").evaluate("el => el.blur()")
            page.keyboard.press("l")
            page.wait_for_timeout(650)
            first = page.evaluate("scrollY")
            assert first > 30
            page.keyboard.press("k")
            page.wait_for_timeout(400)
            stopped = page.evaluate("scrollY")
            page.wait_for_timeout(200)
            assert page.evaluate("scrollY") == stopped
            page.keyboard.press("j")
            page.wait_for_timeout(500)
            assert page.evaluate("scrollY") < stopped
            page.keyboard.press("k")
            page.wait_for_timeout(400)
            page.evaluate("document.querySelector('#modal').showModal()")
            page.keyboard.press("l")
            page.wait_for_timeout(650)
            assert page.locator("#modal").evaluate("el => el.scrollTop") > 30
            page.keyboard.press("k")
            page.wait_for_timeout(400)
            modal_stopped = page.locator("#modal").evaluate("el => el.scrollTop")
            page.wait_for_timeout(200)
            assert page.locator("#modal").evaluate("el => el.scrollTop") == modal_stopped
            page.evaluate("document.querySelector('#modal').close()")
            page.keyboard.press("d")
            assert page.locator(".demo-pdf-library").is_visible()
            page.locator(".demo-pdf-library").get_by_role("button", name="Fermer").click()
            # Keep the original shortcuts compatible too.
            page.evaluate("window.scrollTo(0, 0)")
            page.keyboard.press("Alt+Shift+ArrowDown")
            page.wait_for_timeout(650)
            assert page.evaluate("scrollY") > 30
        finally:
            browser.close()
