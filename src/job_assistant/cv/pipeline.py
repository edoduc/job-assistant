"""Stratégie bornée de mise en page : une seule page A4, sans altérer les faits."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from job_assistant.cv.compiler import CompileResult, CompilerUnavailable
from job_assistant.cv.latex import render_cv
from job_assistant.cv.personal import PersonalData
from job_assistant.cv.schema import CvContent


class CvCancelled(RuntimeError):
    """La demande a été interrompue par l'utilisateur."""


@dataclass
class CvBuild:
    language: str
    content: CvContent
    tex: str
    result: CompileResult | None
    density: int
    conform: bool
    steps: list[str] = field(default_factory=list)
    error: str | None = None


def shorten_title(title: str, step: int) -> str:
    for separator in (" - ", " – ", " : ", " | ", ", "):
        if separator in title:
            return title.split(separator)[0].strip()
    limit = 70 if step == 1 else 55
    return title[:limit].rsplit(" ", 1)[0] if len(title) > limit else title


def shorten_subtitle(subtitle: str, keep: int) -> str:
    items = [item.strip() for item in subtitle.split(",") if item.strip()]
    return ", ".join(items[:keep])


def shorten_header(content: CvContent, step: int) -> CvContent:
    return content.model_copy(
        update={
            "title": shorten_title(content.title, step),
            "subtitle": shorten_subtitle(content.subtitle, 3 if step == 1 else 2),
        }
    )


def compact(content: CvContent, level: int) -> CvContent:
    """Réductions déterministes et cumulatives des éléments les moins prioritaires."""
    data = content.model_copy(deep=True)
    if level >= 1:
        data.projects = []
    if level >= 2:
        data.skills = [
            skill.model_copy(update={"items": skill.items[:7]}) for skill in data.skills[:6]
        ]
    if level >= 3:
        data.experiences = [
            item.model_copy(update={"bullets": item.bullets[: 3 if index < 2 else 2]})
            for index, item in enumerate(data.experiences)
        ]
    if level >= 4:
        data.experiences = [
            item.model_copy(update={"bullets": item.bullets[:2]}) for item in data.experiences
        ]
        data.education = [item.model_copy(update={"details": ""}) for item in data.education]
    return data


def describe(result: CompileResult) -> str:
    if result.errors:
        return "erreur LaTeX"
    if result.pdf is None:
        return "aucun PDF produit"
    parts = [f"{result.pages} page(s)" + (" A4" if result.a4 else " hors A4")]
    if result.header_text_overflow:
        parts.append("titre trop long")
    if result.header_contacts_overflow:
        parts.append("contacts trop longs")
    if result.overfull_pt >= 4:
        parts.append("ligne trop large")
    return ", ".join(parts) if not result.ok else "une page A4 conforme"


async def build_cv(
    content: CvContent,
    personal: PersonalData,
    language: str,
    compiler,
    *,
    shorten: Callable[[CvContent], Awaitable[CvContent]] | None = None,
    cancelled: Callable[[], Awaitable[bool]] | None = None,
) -> CvBuild:
    steps: list[str] = []
    state: dict = {"tex": "", "result": None, "content": content, "density": 0}

    async def attempt(label: str, current: CvContent, density: int, abbreviate: int):
        if cancelled is not None and await cancelled():
            raise CvCancelled("Génération interrompue")
        tex = render_cv(current, personal, language, density, abbreviate)
        state.update(tex=tex, content=current, density=density)
        result = await compiler.compile(tex, personal.photo)
        state["result"] = result
        steps.append(f"{label} : {describe(result)}")
        return result

    def finished(error: str | None = None) -> CvBuild:
        result = state["result"]
        return CvBuild(
            language,
            state["content"],
            state["tex"],
            result,
            state["density"],
            bool(result and result.ok and error is None),
            steps,
            error,
        )

    current = content
    abbreviate = 0
    try:
        result = await attempt("Rendu standard", current, 0, 0)
    except CompilerUnavailable as error:
        state.update(tex=render_cv(current, personal, language, 0, 0), content=current)
        steps.append(f"Compilation impossible : {error}")
        return finished(str(error))
    if result.ok:
        return finished()
    if result.errors or result.pdf is None:
        return finished("La compilation LaTeX a échoué : voir le détail et corriger le code.")

    for step in (1, 2):
        if not result.header_overflow:
            break
        if result.header_contacts_overflow:
            abbreviate = step
        if result.header_text_overflow:
            current = shorten_header(current, step)
        result = await attempt(f"Bandeau abrégé ({step})", current, 0, abbreviate)
        if result.ok:
            return finished()
    for density in (1, 2):
        result = await attempt(f"Préréglage compact {density}", current, density, abbreviate)
        if result.ok:
            return finished()
    previous = current
    for level in range(1, 5):
        reduced = compact(current, level)
        if reduced.model_dump() == previous.model_dump():
            continue
        previous = reduced
        for density in (0, 2):
            result = await attempt(
                f"Réduction déterministe {level}, densité {density}", reduced, density, abbreviate
            )
            if result.ok:
                return finished()
    if shorten is not None:
        shorter = await shorten(previous)
        for density in (0, 1, 2):
            result = await attempt(
                f"Réduction par le modèle, densité {density}", shorter, density, abbreviate
            )
            if result.ok:
                return finished()
    return finished(
        "Le CV ne tient pas sur une page A4 malgré la réduction progressive : "
        "le LaTeX reste modifiable, mais l'export PDF conforme est désactivé."
    )
