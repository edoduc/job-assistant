"""Compilation du CV : isolation locale, service par dossiers, contrôle d'une page A4."""

import asyncio
import io
import json
import os
import shutil
import sys
import threading
import time

import pytest
from cv_support import JPEG, sample_content, sample_personal
from pypdf import PdfWriter

from job_assistant.cv import compiler as compiler_module
from job_assistant.cv.compile_worker import serve
from job_assistant.cv.compiler import (
    JOB_ID,
    MAX_PHOTO_BYTES,
    MAX_TEX_BYTES,
    CompilerUnavailable,
    LocalCompiler,
    ServiceCompiler,
    default_compiler,
    inspect_log,
    inspect_pdf,
    process_job,
    read_regular_file,
    sweep,
)
from job_assistant.cv.latex import render_cv

FAKE_PDFLATEX = r"""
import json
import os
import sys
import time
from pathlib import Path

from pypdf import PdfWriter

tex = Path("cv.tex").read_text(encoding="utf-8")
mode = tex.split("%MODE:", 1)[1].split()[0] if "%MODE:" in tex else "ok"
with Path("passes").open("a") as handle:
    handle.write("x")
log = [
    "ARGS " + " ".join(sys.argv[1:]),
    "ENV " + json.dumps(sorted(os.environ)),
    "PHOTO " + str(Path("photo.jpg").exists()),
    "CWD " + Path.cwd().name,
    "PASSES " + str(len(Path("passes").read_text())),
]
size = {"letter": (612, 792)}.get(mode, (595.276, 841.89))
pages = 2 if mode == "two" else 1
if mode == "hang":
    time.sleep(60)
if mode == "header":
    log.append("Package cv Warning: CV_HEADER_OVERFLOW: title or subtitle too long")
if mode == "contacts":
    log.append("Package cv Warning: CV_HEADER_OVERFLOW: contact details too long")
if mode == "overfull-vbox":
    log.append("Overfull " + chr(92) + "vbox (8.0pt too high) has occurred while output is active")
if mode == "overfull":
    log.append(r"Overfull \hbox (12.3pt too wide) in paragraph at lines 1--2")
Path("cv.log").write_text("\n".join(log), encoding="utf-8")
if mode == "error":
    Path("cv.log").write_text(
        "\n".join(log + ["./cv.tex:12: Undefined control sequence.", "! Emergency stop."]),
        encoding="utf-8",
    )
    sys.exit(1)
writer = PdfWriter()
for _ in range(pages):
    writer.add_blank_page(width=size[0], height=size[1])
with Path("cv.pdf").open("wb") as handle:
    writer.write(handle)
"""


@pytest.fixture
def fake(tmp_path) -> LocalCompiler:
    script = tmp_path / "fake_pdflatex.py"
    script.write_text(FAKE_PDFLATEX, encoding="utf-8")
    return LocalCompiler([sys.executable, str(script)])


def tex(mode: str = "ok") -> str:
    return f"\\documentclass{{article}}\n%MODE:{mode}\n\\begin{{document}}x\\end{{document}}\n"


def pdf_bytes(width: float, height: float, pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width, height=height)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_inspect_pdf_checks_pages_and_format() -> None:
    assert inspect_pdf(pdf_bytes(595.276, 841.89)) == (1, True)
    assert inspect_pdf(pdf_bytes(595.276, 841.89, pages=2)) == (2, True)
    assert inspect_pdf(pdf_bytes(612, 792)) == (1, False)


def test_inspect_log_extracts_findings() -> None:
    log = "\n".join(
        [
            "./cv.tex:12: Undefined control sequence.",
            "! LaTeX Error: nope.",
            "Overfull " + chr(92) + "vbox (8.0pt too high) has occurred while output is active",
            r"Overfull \hbox (7.5pt too wide) in paragraph",
            r"Overfull \hbox (2.0pt too wide) in paragraph",
            "CV_REMAINING_VERTICAL_PT:112.5pt",
            "Package cv Warning: CV_HEADER_OVERFLOW: title or subtitle too long",
        ]
    )
    findings = inspect_log(log)
    assert len(findings["errors"]) == 2
    assert findings["overfull_pt"] == 7.5
    assert findings["overfull_vbox_pt"] == 8.0
    assert findings["remaining_vertical_pt"] == 112.5
    assert findings["header_text_overflow"] is True
    assert findings["header_contacts_overflow"] is False


def test_local_compile_success_and_isolation(fake, monkeypatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "secret-token")
    monkeypatch.setenv("CV_SECRET_TEST", "secret-value")
    result = fake.compile_sync(tex(), JPEG)
    assert result.ok and result.pages == 1 and result.a4
    assert result.pdf and result.pdf.startswith(b"%PDF")
    log = result.log_excerpt
    for option in ("-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode"):
        assert option in log
    assert "PASSES 2" in log
    assert "PHOTO True" in log
    assert "CWD cv-" in log
    line = next(item for item in log.splitlines() if item.startswith("ENV "))
    names = {name.lower() for name in json.loads(line[4:])}  # Windows met les noms en majuscules
    for name in ("openin_any", "openout_any", "shell_escape", "texmfhome"):
        assert name in names
    assert "hf_token" not in names and "cv_secret_test" not in names


def test_local_compile_without_photo_and_cleanup(fake, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(compiler_module.tempfile, "tempdir", str(tmp_path / "scratch"))
    (tmp_path / "scratch").mkdir()
    result = fake.compile_sync(tex(), None)
    assert "PHOTO False" in result.log_excerpt
    assert list((tmp_path / "scratch").iterdir()) == []


@pytest.mark.parametrize(
    ("mode", "check"),
    [
        ("two", lambda r: r.pages == 2 and r.a4),
        ("letter", lambda r: r.pages == 1 and not r.a4),
        ("header", lambda r: r.header_text_overflow and r.header_overflow),
        ("contacts", lambda r: r.header_contacts_overflow),
        ("overfull", lambda r: r.overfull_pt == 12.3 and r.warnings),
        ("overfull-vbox", lambda r: r.overfull_vbox_pt == 8.0 and r.warnings),
    ],
)
def test_conformity_failures_are_reported(fake, mode, check) -> None:
    result = fake.compile_sync(tex(mode), None)
    assert not result.ok
    assert check(result)


def test_latex_error_stops_after_first_pass(fake) -> None:
    result = fake.compile_sync(tex("error"), None)
    assert not result.ok and result.pdf is None
    assert result.errors and "Undefined control sequence" in result.errors[0]
    assert "PASSES 1" in result.log_excerpt


def test_timeout_is_reported(fake, monkeypatch) -> None:
    monkeypatch.setattr(compiler_module, "PASS_TIMEOUT_SECONDS", 1)
    result = fake.compile_sync(tex("hang"), None)
    assert not result.ok and "Délai" in result.errors[0]


def test_size_limits_and_missing_binary(fake) -> None:
    assert not fake.compile_sync("x" * (MAX_TEX_BYTES + 1), None).ok
    assert not fake.compile_sync(tex(), b"x" * (MAX_PHOTO_BYTES + 1)).ok
    with pytest.raises(CompilerUnavailable):
        LocalCompiler(["binaire-introuvable-cv"]).compile_sync(tex(), None)


def test_default_compiler_modes(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("CV_COMPILER_MODE", raising=False)
    with pytest.raises(CompilerUnavailable):
        default_compiler()
    monkeypatch.setenv("CV_COMPILER_MODE", "local")
    monkeypatch.delenv("CV_ALLOW_LOCAL_COMPILE", raising=False)
    with pytest.raises(CompilerUnavailable):
        default_compiler()
    monkeypatch.setenv("CV_ALLOW_LOCAL_COMPILE", "1")
    assert isinstance(default_compiler(), LocalCompiler)
    monkeypatch.setenv("CV_COMPILER_MODE", "service")
    monkeypatch.setenv("CV_JOBS_DIR", str(tmp_path))
    service = default_compiler()
    assert isinstance(service, ServiceCompiler) and service.jobs_dir == tmp_path


def start_worker(jobs, compiler):
    stop = threading.Event()
    ready = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            (jobs / "worker.alive").write_text("1", encoding="utf-8")
            ready.set()
            inbox = jobs / "in"
            if inbox.is_dir():
                for entry in inbox.iterdir():
                    if JOB_ID.fullmatch(entry.name) and not (jobs / "out" / entry.name).exists():
                        process_job(jobs, entry.name, compiler)
            time.sleep(0.05)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    if not ready.wait(timeout=5):
        stop.set()
        thread.join(5)
        pytest.fail("Le faux service LaTeX n’a pas signalé sa disponibilité.")
    return stop, thread


def test_service_round_trip_removes_private_files(fake, tmp_path) -> None:
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    stop, thread = start_worker(jobs, fake)
    try:
        result = asyncio.run(ServiceCompiler(jobs, timeout=30).compile(tex(), JPEG))
    finally:
        stop.set()
        thread.join(5)
    assert result.ok and result.pdf and "PHOTO True" in result.log_excerpt
    assert list((jobs / "in").iterdir()) == []
    assert list((jobs / "out").iterdir()) == []


def test_service_requires_a_live_worker(tmp_path) -> None:
    client = ServiceCompiler(tmp_path)
    with pytest.raises(CompilerUnavailable):
        asyncio.run(client.compile(tex(), None))
    beat = tmp_path / "worker.alive"
    beat.write_text("1", encoding="utf-8")
    assert client.unavailable_reason() is None
    old = time.time() - 120
    os.utime(beat, (old, old))
    assert client.unavailable_reason() is not None


def test_service_times_out_when_worker_is_silent(tmp_path) -> None:
    (tmp_path / "worker.alive").write_text("1", encoding="utf-8")
    result = asyncio.run(ServiceCompiler(tmp_path, timeout=0.5).compile(tex(), None))
    assert not result.ok and "pas répondu" in result.errors[0]
    assert list((tmp_path / "in").iterdir()) == []


def test_worker_reports_missing_compiler_and_deletes_request(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CV_PDFLATEX", "binaire-introuvable-cv")
    job = "a" * 32
    (tmp_path / "in" / job).mkdir(parents=True)
    (tmp_path / "in" / job / "cv.tex").write_text(tex(), encoding="utf-8")
    serve(tmp_path, once=True)
    data = json.loads((tmp_path / "out" / job / "result.json").read_text(encoding="utf-8"))
    assert data["ok"] is False and "pdflatex" in data["errors"][0]
    assert not (tmp_path / "in" / job).exists()
    assert (tmp_path / "worker.alive").is_file()


def test_worker_rejects_oversized_or_invalid_requests(fake, tmp_path) -> None:
    job = "b" * 32
    (tmp_path / "in" / job).mkdir(parents=True)
    (tmp_path / "in" / job / "cv.tex").write_text("x" * (MAX_TEX_BYTES + 10), encoding="utf-8")
    process_job(tmp_path, job, fake)
    data = json.loads((tmp_path / "out" / job / "result.json").read_text(encoding="utf-8"))
    assert data["ok"] is False
    empty = "c" * 32
    (tmp_path / "in" / empty).mkdir(parents=True)
    process_job(tmp_path, empty, fake)
    data = json.loads((tmp_path / "out" / empty / "result.json").read_text(encoding="utf-8"))
    assert "incomplète" in data["errors"][0]


@pytest.mark.skipif(os.name != "posix", reason="liens symboliques non fiables sous Windows")
def test_symbolic_links_are_not_followed(tmp_path) -> None:
    target = tmp_path / "secret.txt"
    target.write_text("secret", encoding="utf-8")
    link = tmp_path / "cv.tex"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        read_regular_file(link, 1000)
    assert read_regular_file(tmp_path / "absent", 1000) is None


def test_sweep_removes_only_stale_entries(tmp_path) -> None:
    for folder in ("in", "out"):
        for name in ("old", "new"):
            (tmp_path / folder / name).mkdir(parents=True)
    old = time.time() - 3600
    for folder in ("in", "out"):
        os.utime(tmp_path / folder / "old", (old, old))
    sweep(tmp_path, max_age=600)
    assert sorted(item.name for item in (tmp_path / "in").iterdir()) == ["new"]
    assert sorted(item.name for item in (tmp_path / "out").iterdir()) == ["new"]


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex non installé")
@pytest.mark.parametrize("language", ["fr", "en"])
def test_real_pdflatex_produces_one_a4_page(tmp_path, language) -> None:
    personal = sample_personal(tmp_path)
    source = render_cv(sample_content(), personal, language)
    result = LocalCompiler().compile_sync(source, personal.photo)
    assert result.ok, result.errors or result.log_excerpt
    assert result.pages == 1 and result.a4


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex non installé")
@pytest.mark.parametrize("language", ["fr", "en"])
def test_real_cv_attribution_is_clickable_and_one_page(tmp_path, language) -> None:
    from pypdf import PdfReader

    personal = sample_personal(tmp_path)
    source = render_cv(sample_content(), personal, language, include_attribution=True)
    result = LocalCompiler().compile_sync(source, personal.photo)
    assert result.ok, result.errors or result.log_excerpt
    assert result.pdf and result.pages == 1 and result.a4
    page = PdfReader(io.BytesIO(result.pdf)).pages[0]
    text = page.extract_text()
    assert "Job Assistant" in text
    assert any(
        annot.get_object().get("/A", {}).get("/URI") == "https://github.com/edoduc/job-assistant"
        for annot in page.get("/Annots", [])
    )
