"""Rendu LaTeX du CV : échappement, modèles FR/EN, marqueurs et absence d'injection."""

import re

import pytest
from cv_support import sample_content, sample_personal

from job_assistant.cv.latex import (
    RenderError,
    build_fragments,
    escape_tex,
    escape_url,
    fill_template,
    load_template,
    render_contacts,
    render_cv,
    split_skills,
)


@pytest.fixture
def personal(tmp_path):
    return sample_personal(tmp_path)


def test_escape_special_characters() -> None:
    assert escape_tex("R&D 100% #1 a_b $5") == r"R\&D 100\% \#1 a\_b \$5"
    assert escape_tex("{x}") == r"\{x\}"
    assert escape_tex("a~b^c") == r"a\textasciitilde{}b\textasciicircum{}c"


def test_escape_neutralises_commands() -> None:
    text = escape_tex(r"\input{/etc/passwd} \write18{rm -rf /} \def\x{y}")
    assert r"\input" not in text
    assert r"\write" not in text
    assert r"\def" not in text
    assert text.count(r"\textbackslash{}") == 4


def test_escape_typography_and_unsupported_characters() -> None:
    assert escape_tex("l\u2019\u00e9quipe \u2014 \u201ctest\u201d") == "l'\u00e9quipe --- ``test''"
    assert escape_tex("a\x00b\U0001f600c\x1b") == "abc"
    assert escape_tex("  plusieurs \n lignes\t ") == "plusieurs lignes"


def test_escape_url_scheme_and_characters() -> None:
    assert escape_url("https://x.org/a_b%20c") == r"https://x.org/a\_b\%20c"
    assert escape_url("mailto:jean@example.org") == "mailto:jean@example.org"
    for bad in ("javascript:alert(1)", "http://x.org", "file:///etc/passwd", "https://a b"):
        with pytest.raises(RenderError):
            escape_url(bad)


def test_contacts_are_escaped_and_abbreviated(personal) -> None:
    contacts = render_contacts(personal, "fr")
    assert r"\href{tel:+33612345678}{06 12 34 56 78}" in contacts
    assert r"\href{mailto:jean.dupont@example.org}" in contacts
    assert r"\href{https://www.linkedin.com/in/jdupont-demo}{LinkedIn}" in contacts
    assert r"\faMapMarker*" in contacts
    short = render_contacts(personal, "en", abbreviate=2)
    assert "Lyon, France" not in short
    assert "{Lyon}" in short


def test_split_skills_keeps_order_and_categories() -> None:
    content = sample_content()
    left, right = split_skills(content)
    assert [item.category for item in left + right] == ["Programmation", "Deep Learning"]
    assert left and right
    assert split_skills(content.model_copy(update={"skills": content.skills[:1]}))[1] == []


@pytest.mark.parametrize("language", ["fr", "en"])
def test_render_fills_every_marker(personal, language) -> None:
    tex = render_cv(sample_content(), personal, language)
    assert not re.search(r"^%%CV:", tex, re.MULTILINE)
    assert r"\renewcommand{\cvName}{Jean Dupont}" in tex
    assert "Stagiaire développement" in tex
    assert r"R\&D" in tex
    assert r"C++ \& R" in tex
    assert r"20 \%" in tex
    assert r"\renewcommand{\cvDensity}{0}" in tex
    assert "Tennis" in tex
    assert tex.count(r"\begin{document}") == 1


def test_language_specific_punctuation(personal) -> None:
    assert r"\skill{Programmation :}" in render_cv(sample_content(), personal, "fr")
    assert r"\skill{Programmation:}" in render_cv(sample_content(), personal, "en")


def test_density_and_optional_sections(personal) -> None:
    tex = render_cv(sample_content(projects=[]), personal, "fr", density=2)
    assert r"\renewcommand{\cvDensity}{2}" in tex
    assert r"\project{" not in tex
    with pytest.raises(RenderError):
        render_cv(sample_content(), personal, "fr", density=3)


def test_hostile_model_output_cannot_inject_latex(personal) -> None:
    hostile = sample_content(
        title=r"\input{secret}",
        profile=r"\immediate\write18{id} %%CV:PROFILE%% \end{document}",
        qualities=[r"\catcode`\%=12"],
    )
    tex = render_cv(hostile, personal, "fr")
    assert r"\input{secret}" not in tex
    assert r"\immediate" not in tex
    assert r"\write18" not in tex
    assert tex.count(r"\end{document}") == 1
    assert not re.search(r"^%%CV:", tex, re.MULTILINE)


def test_fill_template_rules() -> None:
    assert fill_template("a\n%%CV:X%%\nb", {"X": "ligne"}) == "a\nligne\nb"
    assert fill_template("a\n%%CV:X%%\nb", {"X": ""}) == "a\nb"
    with pytest.raises(RenderError):
        fill_template("%%CV:X%%\n%%CV:Y%%", {"X": "1"})  # marqueur inconnu
    with pytest.raises(RenderError):
        fill_template("%%CV:X%%", {"X": "1", "Y": "2"})  # fragment non utilisé
    with pytest.raises(RenderError):
        fill_template("%%CV:A%%\n%%CV:B%%", {"A": "%%CV:B%%", "B": "x"})  # pas de réinjection


def test_templates_and_fragments_are_consistent(personal) -> None:
    fragments = build_fragments(sample_content(), personal, "fr")
    for language in ("fr", "en"):
        template = load_template(language)
        markers = set(re.findall(r"^%%CV:([A-Z_]+)%%$", template, re.MULTILINE))
        assert markers == set(fragments)
    with pytest.raises(RenderError):
        load_template("de")
