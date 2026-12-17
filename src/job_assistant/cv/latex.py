"""Rendu LaTeX déterministe : échappement caractère par caractère et remplissage du modèle."""

import re
import unicodedata
from importlib import resources
from urllib.parse import quote

from job_assistant.cv.personal import PersonalData
from job_assistant.cv.reference import display_label
from job_assistant.cv.schema import CvContent

_MARKER = re.compile(r"^%%CV:([A-Z_]+)%%$")
_SPECIAL = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "%": r"\%",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "_": r"\_",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
}
_TYPOGRAPHY = {
    "\u2018": "`",
    "\u2019": "'",
    "\u201a": ",",
    "\u201c": "``",
    "\u201d": "''",
    "\u201e": ",,",
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "--",
    "\u2013": "--",
    "\u2014": "---",
    "\u2212": "-",
    "\u2026": r"\ldots{}",
    "\u00a0": "~",
    "\u202f": "~",
    "\u2009": " ",
    "\u2022": r"\textbullet{}",
    "\u20ac": r"\texteuro{}",
    "\u2192": r"\textrightarrow{}",
    "\u2264": r"\ensuremath{\leq}",
    "\u2265": r"\ensuremath{\geq}",
}
_LABEL_DROP = frozenset("\u00ad")


class RenderError(ValueError):
    """Le modèle LaTeX ou une valeur à injecter est inutilisable."""


def _supported(char: str) -> bool:
    code = ord(char)
    return (
        0x20 <= code <= 0x7E
        or (0xA1 <= code <= 0xFF and char not in _LABEL_DROP)
        or (0x100 <= code <= 0x17F)
    )


def escape_tex(text: str) -> str:
    """Échappe le texte pour pdfLaTeX et refuse les caractères imprimables non pris en charge."""
    text = re.sub(r"(?<=\d)\s+%", "%", unicodedata.normalize("NFC", text))
    text = re.sub(r"[ \t\r\n\f\v]+", " ", text)
    out: list[str] = []
    for char in text:
        if char in _SPECIAL:
            out.append(_SPECIAL[char])
        elif char in _TYPOGRAPHY:
            out.append(_TYPOGRAPHY[char])
        elif _supported(char):
            out.append(char)
        elif char.isprintable():
            raise RenderError(f"Caractère U+{ord(char):04X} non pris en charge par le rendu PDF.")
    return "".join(out).strip()


def escape_url(url: str) -> str:
    """Cible de lien : schéma https/mailto/tel imposé, autres caractères encodés puis échappés."""
    if not re.match(r"(?i)(https://|mailto:|tel:)", url):
        raise RenderError("Schéma de lien non autorisé (https, mailto ou tel uniquement).")
    if any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise RenderError("Lien invalide : espaces ou caractères de contrôle.")
    encoded = quote(url, safe=":/?=&.-_@+,;%").replace("~", "%7E")
    return encoded.replace("%", r"\%").replace("&", r"\&").replace("_", r"\_")


def _contact(icon: str, body: str) -> str:
    return rf"\contact{{{icon}}}{{{body}}}"


def _link(url: str, label: str) -> str:
    return rf"\href{{{escape_url(url)}}}{{{escape_tex(label)}}}"


def render_contacts(personal: PersonalData, language: str, abbreviate: int = 0) -> str:
    contact = personal.config.contact
    lines = []
    if contact.phone_display:
        shown = contact.phone_display
        body = _link(contact.phone_uri, shown) if contact.phone_uri else escape_tex(shown)
        lines.append(_contact(r"\faPhone", body))
    location = personal.location(language)
    if location:
        lines.append(_contact(r"\faMapMarker*", escape_tex(location)))
    if contact.email:
        lines.append(_contact(r"\faEnvelope", _link(f"mailto:{contact.email}", contact.email)))
    for icon, link, default in (
        (r"\faLinkedin", contact.linkedin, "LinkedIn"),
        (r"\faGithub", contact.github, "GitHub"),
    ):
        if link.url:
            label = link.label or default
            lines.append(_contact(icon, _link(link.url, label)))
    return "\n".join(lines)


def _personal_fragment(personal: PersonalData, language: str, abbreviate: int) -> str:
    contacts = render_contacts(personal, language, abbreviate)
    interests = ", ".join(escape_tex(item) for item in personal.interests(language))
    parts = [
        rf"\renewcommand{{\cvName}}{{{escape_tex(personal.config.name)}}}",
        r"\renewcommand{\cvContacts}{%" + ("\n" + contacts if contacts else "") + "\n}",
        rf"\renewcommand{{\cvInterests}}{{{interests}}}",
    ]
    return "\n".join(parts)


def _experiences_fragment(content: CvContent) -> str:
    blocks = []
    for item in content.experiences:
        header = rf"\cventry{{{escape_tex(item.role)}}}{{{escape_tex(item.company)}}}"
        header += rf"{{{escape_tex(item.dates)}}}"
        lines = [header]
        bullets = [escape_tex(bullet) for bullet in item.bullets if escape_tex(bullet)]
        if bullets:
            lines.append(r"\begin{itemize}")
            lines += [rf"\item\relax {bullet}" for bullet in bullets]
            lines.append(r"\end{itemize}")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def _education_fragment(content: CvContent) -> str:
    lines = []
    for item in content.education:
        title = f"{escape_tex(item.degree)} -- {escape_tex(item.institution)}"
        lines.append(
            rf"\education{{{title}}}{{{escape_tex(item.dates)}}}{{{escape_tex(item.details)}}}"
        )
    return "\n".join(lines)


def split_skills(content: CvContent) -> tuple[list, list]:
    """Deux colonnes de longueurs proches, ordre conservé, catégories jamais coupées."""
    skills = content.skills
    if len(skills) < 2:
        return list(skills), []
    sizes = [len(item.category) + len(", ".join(item.items)) + 30 for item in skills]
    total = sum(sizes)
    best = min(range(1, len(skills)), key=lambda k: abs(total - 2 * sum(sizes[:k])))
    return list(skills[:best]), list(skills[best:])


def _skills_fragment(skills: list, language: str) -> str:
    colon = " :" if language == "fr" else ":"
    lines = []
    for item in skills:
        label = escape_tex(item.category) + colon
        values = ", ".join(
            escape_tex(display_label(text, language)) for text in item.items if text.strip()
        )
        lines.append(rf"\skill{{{label}}}{{{values}}}")
    return "\n".join(lines)


def _projects_fragment(content: CvContent, language: str) -> str:
    colon = " :" if language == "fr" else ":"
    return "\n".join(
        rf"\project{{{escape_tex(item.title)}{colon}}}{{{escape_tex(item.description)}}}"
        for item in content.projects
    )


def _projects_link_fragment(personal: PersonalData, language: str) -> str:
    url = personal.config.contact.github.url
    if not url:
        return ""
    label = "More projects on GitHub" if language == "en" else "Autres projets sur GitHub"
    return rf"\renewcommand{{\cvProjectsLink}}{{{_link(url, label)}}}"


def _languages_fragment(content: CvContent) -> str:
    parts = []
    for item in content.languages:
        name, level = escape_tex(item.language), escape_tex(item.level)
        parts.append(f"{name} ({level})" if level else name)
    return ", ".join(parts)


# Reconnaît aussi les trois lignes produites par la première version de la mention.
_ATTRIBUTION_BEGIN = "% JOB_ASSISTANT_ATTRIBUTION_BEGIN"
_ATTRIBUTION_END = "% JOB_ASSISTANT_ATTRIBUTION_END"
_ATTRIBUTION_BLOCK = re.compile(
    r"^% JOB_ASSISTANT_ATTRIBUTION_BEGIN\r?\n.*?"
    r"^% JOB_ASSISTANT_ATTRIBUTION_END(?:\r?\n|$)",
    re.MULTILINE | re.DOTALL,
)
_LEGACY_ATTRIBUTION = re.compile(
    r"^\\par\\nobreak\\vspace\{4pt\}\\vfill\r?\n"
    r"\{\\centering\\color\{muted\}\\fontsize\{8\}\{10\}\\selectfont\r?\n"
    r"\\hypersetup\{urlcolor=muted\}\\href[^\r\n]* · GitHub\}\\par\}(?:\r?\n|$)",
    re.MULTILINE,
)


def _attribution_fragment(personal: PersonalData, language: str) -> str:
    attribution = personal.config.cv_attribution
    text = attribution.fr if language == "fr" else attribution.en
    # Normal page flow: the footer counts towards the one-page compliance check.
    return "\n".join(
        (
            _ATTRIBUTION_BEGIN,
            r"\par\nobreak\vspace{4pt}\vfill",
            r"{\centering\color{muted}\fontsize{8}{10}\selectfont",
            r"\hypersetup{urlcolor=muted}" + _link(attribution.url, text + " · GitHub") + r"\par}",
            _ATTRIBUTION_END,
        )
    )


def set_cv_attribution(tex: str, personal: PersonalData, language: str, enabled: bool) -> str:
    """Modifie seulement le bloc de mention, sans régénérer le CV ni ses fragments."""
    if language not in ("fr", "en"):
        raise RenderError("Langue non prise en charge")
    clean = _LEGACY_ATTRIBUTION.sub("", _ATTRIBUTION_BLOCK.sub("", tex))
    if _ATTRIBUTION_BEGIN in clean or _ATTRIBUTION_END in clean:
        raise RenderError("Bloc de mention incomplet : corrige ses marqueurs dans le LaTeX.")
    if not enabled:
        return clean
    # Le marqueur de mesure doit rester après le pied de page. Les sources modifiées
    # manuellement sans ce marqueur sont prises en charge via la fin du document.
    endings = list(re.finditer(r"^[ \t]*\\end\{document\}[ \t]*(?:%[^\r\n]*)?\r?$", clean, re.M))
    if len(endings) != 1:
        raise RenderError("Impossible de localiser la fin du CV dans le LaTeX.")
    end = endings[0].start()
    measures = list(re.finditer(r"^[ \t]*\\typeout\{CV_REMAINING_VERTICAL_PT:", clean, re.M))
    if measures and measures[-1].start() < end:
        end = measures[-1].start()
    newline = "\r\n" if "\r\n" in clean else "\n"
    fragment = _attribution_fragment(personal, language).replace("\n", newline)
    return clean[:end] + fragment + newline + clean[end:]


def build_fragments(
    content: CvContent,
    personal: PersonalData,
    language: str,
    density: int = 0,
    abbreviate: int = 0,
    *,
    include_attribution: bool = False,
) -> dict[str, str]:
    if density not in (0, 1, 2):
        raise RenderError("Densité invalide")
    left, right = split_skills(content)
    return {
        "PERSONAL": _personal_fragment(personal, language, abbreviate),
        "TITLE": escape_tex(content.title),
        "SUBTITLE": escape_tex(content.subtitle),
        "DENSITY": rf"\renewcommand{{\cvDensity}}{{{int(density)}}}",
        "PROFILE": escape_tex(content.profile),
        "EXPERIENCES": _experiences_fragment(content),
        "EDUCATION": _education_fragment(content),
        "SKILLS_LEFT": _skills_fragment(left, language),
        "SKILLS_RIGHT": _skills_fragment(right, language),
        "PROJECTS": _projects_fragment(content, language),
        "PROJECTS_LINK": _projects_link_fragment(personal, language),
        "ATTRIBUTION": _attribution_fragment(personal, language) if include_attribution else "",
        "LANGUAGES": _languages_fragment(content),
        "QUALITIES": ", ".join(
            escape_tex(display_label(item, language)) for item in content.qualities if item.strip()
        ),
    }


def load_template(language: str) -> str:
    if language not in ("fr", "en"):
        raise RenderError("Langue non prise en charge")
    resource = resources.files("job_assistant.cv").joinpath(
        "templates", f"cv_template_{language}.tex"
    )
    return resource.read_text(encoding="utf-8")


def fill_template(template: str, fragments: dict[str, str]) -> str:
    """Remplace chaque marqueur (une ligne entière) une seule fois, sans réanalyser le résultat.

    Un fragment vide supprime la ligne : une ligne blanche dans le corps d'une macro est une
    erreur LaTeX, et une macro vide masque la section facultative.
    """
    seen: set[str] = set()
    out: list[str] = []
    for line in template.split("\n"):
        match = _MARKER.match(line.strip())
        if not match:
            out.append(line)
            continue
        name = match.group(1)
        if name not in fragments:
            raise RenderError(f"Marqueur inconnu dans le modèle : {name}")
        seen.add(name)
        if fragments[name]:
            out.append(fragments[name])
    text = "\n".join(out)
    if seen != set(fragments) or re.search(r"^%%CV:", text, re.MULTILINE):
        raise RenderError("Les marqueurs du modèle ne correspondent pas aux fragments générés.")
    return text


def render_cv(
    content: CvContent,
    personal: PersonalData,
    language: str,
    density: int = 0,
    abbreviate: int = 0,
    *,
    include_attribution: bool = False,
) -> str:
    fragments = build_fragments(
        content, personal, language, density, abbreviate, include_attribution=include_attribution
    )
    return fill_template(load_template(language), fragments)
