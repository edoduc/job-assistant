"""Rendu local des templates fournis, sans exposition des données de contact."""

import re
from importlib import resources

from job_assistant.cover_letter.generation import LetterContent, StructuredLetter
from job_assistant.cv.latex import RenderError, escape_tex, escape_url
from job_assistant.cv.personal import PersonalData
from job_assistant.domain.job import JobOffer


def _command(name: str, value: str) -> str:
    return rf"\newcommand{{\letter{name}}}{{{value}}}"


def render_letter(
    content: LetterContent | StructuredLetter,
    personal: PersonalData,
    offer: JobOffer,
    language: str,
    density: int = 0,
    reference: str | None = None,
) -> str:
    if language not in ("fr", "en") or density not in (0, 1):
        raise RenderError("Langue ou densité invalide")
    template = (
        resources.files("job_assistant.cover_letter")
        .joinpath(f"templates/letter_template_{language}.tex")
        .read_text(encoding="utf-8")
    )
    contact = personal.config.contact
    personal_fields = {
        "Name": escape_tex(personal.config.name),
        "Email": escape_tex(contact.email),
        "EmailURL": escape_url("mailto:" + contact.email) if contact.email else "",
        "Phone": escape_tex(contact.phone_display),
        "LinkedinURL": escape_url(contact.linkedin.url) if contact.linkedin.url else "",
        "LinkedinLabel": escape_tex(contact.linkedin.label or contact.linkedin.url),
    }
    title = offer.title
    # La référence analysée n'est admise que si elle figure réellement dans l'annonce.
    if reference and reference.casefold() in offer.description.casefold():
        if reference.casefold() not in title.casefold():
            title += f" ({reference})"
    title_tex = r"\textbf{" + escape_tex(title) + "}"
    french_prefix = (
        "Candidature au poste d'"
        if re.match(r"^[aeiouyàâäéèêëîïôöùûüœ]", title.lstrip(), re.I)
        else "Candidature au poste de "
    )
    job_fields = {
        "Company": escape_tex(offer.company),
        "Recipient": (
            "À l'attention de l'équipe de recrutement" if language == "fr" else "Recruitment Team"
        ),
        "Subject": (
            french_prefix + title_tex
            if language == "fr"
            else "Application for the " + title_tex + " position"
        ),
    }
    values = {
        "PERSONAL": "\n".join(_command(name, val) for name, val in personal_fields.items()),
        "JOB": "\n".join(_command(name, val) for name, val in job_fields.items()),
        "BODY": _command(
            "Body",
            "\n"
            + "\n\\par\n".join(escape_tex(paragraph) for paragraph in content.paragraphs)
            + "\n",
        ),
        "DENSITY": _command("Density", str(density)),
    }
    # Une seule substitution : un texte injecté ne peut jamais devenir un marqueur.
    return re.sub(r"^%%LETTER:([A-Z]+)%%$", lambda match: values[match[1]], template, flags=re.M)
