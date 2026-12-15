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
from job_assistant.cv.personal import PersonalData
from job_assistant.cv.schema import CvContent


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
    assert escape_tex("a\x00b\x1bc") == "abc"
    assert escape_tex("  plusieurs \n lignes\t ") == "plusieurs lignes"


def test_escape_rejects_printable_unsupported_characters() -> None:
    with pytest.raises(RenderError, match=r"U\+1F600"):
        escape_tex("emoji \U0001f600")


def test_escape_url_scheme_and_characters() -> None:
    assert escape_url("https://x.org/a_b%20c") == r"https://x.org/a\_b\%20c"
    assert escape_url("mailto:jean@example.org") == "mailto:jean@example.org"
    for bad in ("javascript:alert(1)", "http://x.org", "file:///etc/passwd", "https://a b"):
        with pytest.raises(RenderError):
            escape_url(bad)


def test_contacts_are_escaped_without_abbreviation(personal) -> None:
    contacts = render_contacts(personal, "fr")
    assert r"\href{tel:+33612345678}{06 12 34 56 78}" in contacts
    assert r"\href{mailto:jean.dupont@example.org}" in contacts
    assert r"\href{https://www.linkedin.com/in/jdupont-demo}{LinkedIn}" in contacts
    assert r"\faMapMarker*" in contacts
    unchanged = render_contacts(personal, "en", abbreviate=2)
    assert "Lyon, France" in unchanged
    assert "{LinkedIn}" in unchanged


def test_selected_projects_github_link_is_local_and_optional(personal) -> None:
    french = render_cv(sample_content(), personal, "fr")
    english = render_cv(sample_content(), personal, "en")
    assert r"PROJETS PERSONNELS ET ACADÉMIQUES" in french
    assert r"\href{https://github.com/jdupont-demo}{Autres projets sur GitHub}" in french
    assert r"\href{https://github.com/jdupont-demo}{More projects on GitHub}" in english

    contact = personal.config.contact.model_copy(
        update={"github": personal.config.contact.github.model_copy(update={"url": ""})}
    )
    without_github = PersonalData(
        config=personal.config.model_copy(update={"contact": contact}), photo=personal.photo
    )
    tex = render_cv(sample_content(), without_github, "fr")
    assert "Autres projets sur GitHub" not in tex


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
    assert r"20\%" in tex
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
        assert r"\begin{tabularx}{\linewidth}" in template
        assert r"\arraybackslash}p{50mm}" in template
        assert r"\mbox{\color{muted}\fontsize{9}{10.5}\selectfont #3}" in template
    with pytest.raises(RenderError):
        load_template("de")


@pytest.mark.parametrize("separator", [" ", "\u00a0", "\u202f", "\u2009", "\t", "\n"])
def test_percentages_have_no_space(separator):
    assert escape_tex(f"2,4{separator}% à 16.8{separator}%") == r"2,4\% à 16.8\%"


def test_four_projects_and_new_headings(personal):
    content = sample_content()
    content = CvContent.model_validate(
        {
            **content.model_dump(),
            "projects": [
                {**content.projects[0].model_dump(), "source_ref": f"p{i}", "title": f"Projet {i}"}
                for i in range(4)
            ],
        }
    )
    for lang, heading in [
        ("fr", "PROJETS PERSONNELS ET ACADÉMIQUES"),
        ("en", "PERSONAL AND ACADEMIC PROJECTS"),
    ]:
        tex = render_cv(content, personal, lang)
        assert heading in tex
        assert all(f"Projet {i}" in tex for i in range(4))
