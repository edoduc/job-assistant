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
)
from job_assistant.semantic.llm_client import LlmError

PDF = b"%PDF-fake"


def good() -> CompileResult:
    return CompileResult(ok=True, pages=1, a4=True, pdf=PDF)


def roomy(remaining: float) -> CompileResult:
    return CompileResult(ok=True, pages=1, a4=True, pdf=PDF, remaining_vertical_pt=remaining)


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


def test_underfilled_cv_adopts_fuller_content_when_it_still_fits(personal) -> None:
    original = sample_content(profile="Court.")
    fuller = original.model_copy(update={"profile": "Profil professionnel plus développé."})
    compiler = Scripted(roomy(220), roomy(80))
    calls = []

    async def expand(content):
        calls.append(content)
        return fuller

    result = build(original, personal, compiler, expand=expand)

    assert result.conform
    assert result.content == fuller
    assert result.result.remaining_vertical_pt == 80
    assert calls == [original]


def test_underfill_expansion_failure_keeps_original_conforming_cv(personal) -> None:
    original = sample_content(profile="Court.")
    compiler = Scripted(roomy(220))

    async def fail_expansion(_content):
        raise LlmError("provider unavailable")

    result = build(original, personal, compiler, expand=fail_expansion)

    assert result.conform
    assert result.content == original
    assert result.result.remaining_vertical_pt == 220
    assert len(compiler.sources) == 1


def test_overflowing_expansion_keeps_original_conforming_cv(personal) -> None:
    original = sample_content(profile="Court.")
    fuller = original.model_copy(update={"profile": "Profil professionnel plus développé."})
    compiler = Scripted(roomy(220), too_long())

    async def expand(_content):
        return fuller

    result = build(original, personal, compiler, expand=expand)

    assert result.conform
    assert result.content == original
    assert result.result.remaining_vertical_pt == 220
    assert len(compiler.sources) == 2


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


def test_header_overflow_does_not_truncate_title_or_subtitle(personal) -> None:
    content = sample_content(
        title="Ingénieur IA - Vision par ordinateur et R&D", subtitle="A, B, C, D, E"
    )
    compiler = Scripted(header(text=True), good())
    result = build(content, personal, compiler)
    assert result.conform
    assert result.content.title == "Ingénieur IA - Vision par ordinateur et R&D"
    assert result.content.subtitle == "A, B, C, D, E"
    assert result.steps[1].startswith("Préréglage compact")


def test_contacts_overflow_preserves_full_contact_text(personal) -> None:
    compiler = Scripted(header(contacts=True), good())
    result = build(sample_content(), personal, compiler)
    assert result.conform and len(compiler.sources) == 2
    assert "Lyon, France" in result.tex
    assert "LinkedIn" in result.tex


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
    assert calls[0].projects == []
    assert calls[0].education[0].details == "Apprentissage profond"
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
    assert level4.projects == []
    assert level4.education[0].details == "Apprentissage profond"
    assert all(len(item.bullets) <= 2 for item in level4.experiences)
    assert content.model_dump() == original


def test_education_details_are_preserved_during_compaction() -> None:
    content = sample_content(
        education=[
            {
                **sample_content().education[0].model_dump(),
                "priority": "low",
            }
        ]
    )
    assert compact(content, 4).education[0].degree == content.education[0].degree
    assert compact(content, 4).education[0].details == content.education[0].details


def test_compaction_uses_declared_priority_not_recency() -> None:
    data = sample_content().model_dump()
    high_experience = {
        **data["experiences"][0],
        "priority": "high",
        "bullets": ["A", "B", "C", "D", "E"],
    }
    low_experience = {
        **data["experiences"][0],
        "source_ref": None,
        "priority": "low",
        "bullets": ["E", "F", "G"],
    }
    high_project = {**data["projects"][0], "priority": "high", "title": "Projet prioritaire"}
    low_project = {
        **data["projects"][0],
        "source_ref": None,
        "priority": "low",
        "title": "Projet secondaire",
    }
    high_skill = {"category": "Vision", "items": ["OpenCV"], "priority": "high"}
    low_skill = {"category": "Divers", "items": ["Outil secondaire"], "priority": "low"}
    content = sample_content(
        experiences=[high_experience, low_experience],
        projects=[high_project, low_project],
        skills=[low_skill, high_skill],
    )

    assert [item.title for item in compact(content, 1).projects] == ["Projet prioritaire"]
    assert [item.category for item in compact(content, 2).skills] == ["Vision"]
    reduced = compact(content, 3)
    assert [len(item.bullets) for item in reduced.experiences] == [4, 1]
    final = compact(content, 4)
    assert [item.role for item in final.experiences] == [content.experiences[0].role]
    assert len(final.experiences[0].bullets) == 3


def test_compaction_preserves_protected_fact_in_later_bullet() -> None:
    experience = {
        **sample_content().experiences[0].model_dump(),
        "priority": "high",
        "bullets": ["A", "B", "C", "D", "Score de validation de 72 % à 88 %"],
    }
    content = sample_content(experiences=[experience])
    protected = {"exp1": ("Score de validation de 72 % à 88 %",)}

    reduced = compact(content, 4, protected)

    assert reduced.experiences[0].bullets == [
        "A",
        "B",
        "Score de validation de 72 % à 88 %",
    ]


def test_describe_messages() -> None:
    assert describe(good()) == "une page A4 conforme"
    assert "2 page(s)" in describe(too_long())
    assert describe(broken()) == "erreur LaTeX"
    assert describe(CompileResult(ok=False)) == "aucun PDF produit"
    assert "titre trop long" in describe(header(text=True))
    assert "contenu vertical trop long" in describe(
        CompileResult(ok=False, pages=1, a4=True, pdf=PDF, overfull_vbox_pt=8.0)
    )


def test_required_experience_can_be_condensed_but_never_removed():
    experience = {
        **sample_content().experiences[0].model_dump(),
        "priority": "required",
        "editorial_priority": "low",
        "bullets": ["A", "B", "C", "Score de validation de 72 % à 88 % sur des images"],
    }
    content = sample_content(experiences=[experience])
    reduced = compact(content, 4, {"exp1": ("Score de validation de 72 % à 88 %",)})
    assert len(reduced.experiences) == 1
    assert reduced.experiences[0].bullets == [experience["bullets"][-1]]


def test_four_projects_reduce_to_best_three_first():
    content = sample_content()
    project = content.projects[0]
    content.projects = [
        project.model_copy(update={"source_ref": str(i), "priority": priority})
        for i, priority in enumerate(["high", "low", "medium", "high"])
    ]
    reduced = compact(content, 1)
    assert [p.source_ref for p in reduced.projects] == ["0", "2", "3"]
    assert len(content.projects) == 4


def test_moderately_underfilled_cv_can_be_expanded(personal):
    original = sample_content()
    fuller = original.model_copy(update={"profile": "Profil professionnel plus développé."})
    compiler = Scripted(roomy(100), roomy(40))

    async def expand(content):
        return fuller

    result = build(original, personal, compiler, expand=expand)
    assert result.conform and result.content == fuller


def test_attribution_survives_compaction_and_unavailable_compiler(personal) -> None:
    compiler = Scripted(too_long(), good())
    result = build(sample_content(), personal, compiler, include_attribution=True)
    assert result.conform and result.density == 1
    assert len(compiler.sources) == 2
    assert all("CV personnalisé avec Job Assistant" in source for source in compiler.sources)
    unavailable = build(sample_content(), personal, Unavailable(), include_attribution=True)
    assert not unavailable.conform
    assert "CV personnalisé avec Job Assistant" in unavailable.tex
