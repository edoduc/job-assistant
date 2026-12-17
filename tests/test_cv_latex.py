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


@pytest.mark.parametrize(
    ("language", "label"),
    [("fr", "CV personnalisé avec Job Assistant"), ("en", "Resume tailored with Job Assistant")],
)
def test_attribution_is_opt_in_and_local(personal, language, label) -> None:
    content = sample_content()
    default = render_cv(content, personal, language)
    assert default == render_cv(content, personal, language, include_attribution=False)
    assert "github.com/edoduc/job-assistant" not in default
    for density in (0, 1, 2):
        source = render_cv(content, personal, language, density, include_attribution=True)
        assert rf"\href{{https://github.com/edoduc/job-assistant}}{{{label} · GitHub}}" in source
        assert source.index(label) < source.index("CV_REMAINING_VERTICAL_PT")
        assert source.count(label) == 1


def test_attribution_customization_escapes_text_and_url(personal) -> None:
    config = personal.config.model_dump()
    config["cv_attribution"] = {
        "fr": r"Projet R&D développé par mes soins \input{test}",
        "en": "My own project",
        "url": "https://example.org/project_name",
    }
    custom = PersonalData(config=type(personal.config).model_validate(config))
    source = render_cv(sample_content(), custom, "fr", include_attribution=True)
    assert r"Projet R\&D développé par mes soins \textbackslash{}input\{test\}" in source
    assert r"\href{https://example.org/project\_name}" in source
    assert "My own project" not in source
    assert "My own project" in render_cv(sample_content(), custom, "en", include_attribution=True)
    assert "example.org/project" not in render_cv(sample_content(), custom, "fr")


@pytest.mark.parametrize("language", ["fr", "en"])
def test_toggle_attribution_preserves_manual_and_legacy_source(personal, language):
    from job_assistant.cv.latex import set_cv_attribution

    original = render_cv(sample_content(), personal, language) + "\n% manual edit"
    on = set_cv_attribution(original, personal, language, True)
    assert on == set_cv_attribution(on, personal, language, True)
    assert set_cv_attribution(on, personal, language, False) == original
    legacy = "\n".join(
        line for line in on.split("\n") if not line.startswith("% JOB_ASSISTANT_ATTRIBUTION_")
    )
    assert set_cv_attribution(legacy, personal, language, False) == original
    assert set_cv_attribution(legacy, personal, language, True) == on
    assert set_cv_attribution(on.replace("\n", "\r\n"), personal, language, False) == (
        original.replace("\n", "\r\n")
    )
    assert set_cv_attribution(original.replace("\n", "\r\n"), personal, language, True) == (
        on.replace("\n", "\r\n")
    )
