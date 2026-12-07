"""Stratégie de mise en page : réductions progressives, sans modifier les faits."""

import asyncio

import pytest
from cv_support import sample_content, sample_personal

from job_assistant.cv.compiler import CompileResult, CompilerUnavailable
from job_assistant.cv.pipeline import (
    CvCancelled,
    build_cv,
    compact,
    describe,
    shorten_header,
    shorten_subtitle,
    shorten_title,
)

PDF = b"%PDF-fake"


def good() -> CompileResult:
    return CompileResult(ok=True, pages=1, a4=True, pdf=PDF)


def too_long() -> CompileResult:
    return CompileResult(ok=False, pages=2, a4=True, pdf=PDF)


def header(text: bool = False, contacts: bool = False) -> CompileResult:
    return CompileResult(
        ok=False,
        pages=1,
        a4=True,
        pdf=PDF,
        header_text_overflow=text,
        header_contacts_overflow=contacts,
    )


def broken() -> CompileResult:
    return CompileResult(ok=False, errors=["./cv.tex:3: Undefined control sequence."])


class Scripted:
    def __init__(self, *results: CompileResult) -> None:
        self.results = list(results)
        self.sources: list[str] = []
        self.photos: list[bytes | None] = []

    async def compile(self, tex: str, photo: bytes | None) -> CompileResult:
        self.sources.append(tex)
        self.photos.append(photo)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class Unavailable:
    async def compile(self, tex: str, photo: bytes | None) -> CompileResult:
        raise CompilerUnavailable("pas de compilateur")


@pytest.fixture
def personal(tmp_path):
    return sample_personal(tmp_path)


def build(content, personal, compiler, **kwargs):
    return asyncio.run(build_cv(content, personal, "fr", compiler, **kwargs))


def test_first_attempt_conform(personal) -> None:
    compiler = Scripted(good())
    result = build(sample_content(), personal, compiler)
    assert result.conform and result.error is None
    assert len(compiler.sources) == 1 and result.tex == compiler.sources[0]
    assert compiler.photos == [personal.photo]
    assert result.density == 0 and len(result.steps) == 1


def test_compiler_unavailable_still_returns_latex(personal) -> None:
    result = build(sample_content(), personal, Unavailable())
    assert not result.conform and result.result is None
    assert "pas de compilateur" in result.error
    assert r"\begin{document}" in result.tex


def test_latex_error_is_not_retried(personal) -> None:
    compiler = Scripted(broken(), good())
    result = build(sample_content(), personal, compiler)
    assert not result.conform and "échoué" in result.error
    assert len(compiler.sources) == 1


def test_compact_preset_is_tried_before_content_changes(personal) -> None:
    compiler = Scripted(too_long(), good())
    result = build(sample_content(), personal, compiler)
    assert result.conform and result.density == 1
    assert r"\renewcommand{\cvDensity}{1}" in result.tex
    assert result.content == sample_content()


def test_deterministic_reduction_removes_projects_first(personal) -> None:
    compiler = Scripted(too_long(), too_long(), too_long(), good())
    shortened = []

    async def shorten(content):
        shortened.append(content)
        return content

    result = build(sample_content(), personal, compiler, shorten=shorten)
    assert result.conform and shortened == []
    assert result.content.projects == []
    assert result.steps[-1].startswith("Réduction déterministe 1")
    assert result.content.experiences == sample_content().experiences


def test_header_overflow_shortens_title_then_subtitle(personal) -> None:
    content = sample_content(
        title="Ingénieur IA - Vision par ordinateur et R&D", subtitle="A, B, C, D, E"
    )
    compiler = Scripted(header(text=True), good())
    result = build(content, personal, compiler)
    assert result.conform
    assert result.content.title == "Ingénieur IA"
    assert result.content.subtitle == "A, B, C"
    assert result.steps[1].startswith("Bandeau abrégé (1)")


def test_contacts_overflow_abbreviates_contacts(personal) -> None:
    compiler = Scripted(header(contacts=True), good())
    result = build(sample_content(), personal, compiler)
    assert result.conform and len(compiler.sources) == 2


def test_model_shortening_is_the_last_resort(personal) -> None:
    compiler = Scripted(too_long())
    calls = []
    shorter = sample_content(profile="Court.")

    async def shorten(content):
        calls.append(content)
        return shorter

    result = build(sample_content(), personal, compiler, shorten=shorten)
    assert not result.conform and "ne tient pas" in result.error
    assert len(calls) == 1
    assert calls[0].projects == [] and calls[0].education[0].details == ""
    assert result.content == shorter
    assert result.result is not None and not result.result.ok


def test_final_failure_without_model_keeps_editable_source(personal) -> None:
    result = build(sample_content(), personal, Scripted(too_long()))
    assert not result.conform and result.tex
    assert result.error


def test_cancellation_stops_before_compiling(personal) -> None:
    compiler = Scripted(good())

    async def cancelled() -> bool:
        return True

    with pytest.raises(CvCancelled):
        build(sample_content(), personal, compiler, cancelled=cancelled)
    assert compiler.sources == []


def test_compact_levels_are_cumulative_and_pure() -> None:
    content = sample_content()
    original = content.model_dump()
    assert compact(content, 1).projects == []
    level4 = compact(content, 4)
    assert level4.projects == [] and level4.education[0].details == ""
    assert all(len(item.bullets) <= 2 for item in level4.experiences)
    assert content.model_dump() == original


def test_header_helpers() -> None:
    assert shorten_title("Ingénieur IA : vision", 1) == "Ingénieur IA"
    assert shorten_title("Court", 1) == "Court"
    assert len(shorten_title("mot " * 40, 2)) <= 55
    assert shorten_subtitle("A, B, C, D", 2) == "A, B"
    content = sample_content(subtitle="A, B, C, D")
    assert shorten_header(content, 2).subtitle == "A, B"


def test_describe_messages() -> None:
    assert describe(good()) == "une page A4 conforme"
    assert "2 page(s)" in describe(too_long())
    assert describe(broken()) == "erreur LaTeX"
    assert describe(CompileResult(ok=False)) == "aucun PDF produit"
    assert "titre trop long" in describe(header(text=True))
