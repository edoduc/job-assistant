"""Stratégie bornée de mise en page : une seule page A4, sans altérer les faits."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from job_assistant.cv.compiler import CompileResult, CompilerUnavailable
from job_assistant.cv.generation import CvGenerationError
from job_assistant.cv.latex import render_cv
from job_assistant.cv.personal import PersonalData
from job_assistant.cv.reference import fact_in_bullet
from job_assistant.cv.schema import CvContent
from job_assistant.semantic.llm_client import LlmError

UNDERFILLED_REMAINING_PT = 75.0  # environ 26 mm d’espace disponible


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


def compact(
    content: CvContent,
    level: int,
    protected_bullets: dict[str, tuple[str, ...]] | None = None,
) -> CvContent:
    """Réductions déterministes et cumulatives des éléments les moins prioritaires."""
    data = content.model_copy(deep=True)
    if level >= 1:
        if len(data.projects) == 4:
            # Keep the three best projects before removing more content.
            order = {"required": 3, "high": 2, "medium": 1, "low": 0}
            removable = [
                i for i, project in enumerate(data.projects) if project.priority != "required"
            ]
            if removable:
                weakest = min(removable, key=lambda i: (order[data.projects[i].priority], -i))
                data.projects.pop(weakest)
        else:
            data.projects = [project for project in data.projects if project.priority != "low"]
    if level >= 2:
        data.projects = [project for project in data.projects if project.priority != "low"]
        priority_order = {"required": 0, "high": 1, "medium": 2, "low": 3}
        skills = [skill for skill in data.skills if skill.priority != "low"]
        skills.sort(key=lambda skill: priority_order[skill.priority])
        data.skills = [skill.model_copy(update={"items": skill.items[:7]}) for skill in skills[:6]]
    if level >= 3:
        limits = {"required": 5, "high": 4, "medium": 2, "low": 1}
        data.experiences = [
            item.model_copy(
                update={
                    "bullets": _keep_protected_bullets(
                        item,
                        limits[item.editorial_priority or item.priority],
                        protected_bullets or {},
                    )
                }
            )
            for item in data.experiences
        ]
    if level >= 4:
        limits = {"required": 5, "high": 3, "medium": 1, "low": 1}
        data.experiences = [
            item.model_copy(
                update={
                    "bullets": _keep_protected_bullets(
                        item,
                        limits[item.editorial_priority or item.priority],
                        protected_bullets or {},
                    )
                }
            )
            for item in data.experiences
            if item.priority != "low"
        ]
    return data


def _keep_protected_bullets(
    item, limit: int, protected_bullets: dict[str, tuple[str, ...]]
) -> list[str]:
    protected = protected_bullets.get(item.source_ref or "", ())
    selected = {
        index
        for index, bullet in enumerate(item.bullets)
        if any(fact_in_bullet(fact, bullet) for fact in protected)
    }
    target = max(limit, len(selected))
    for index in range(len(item.bullets)):
        if len(selected) >= target:
            break
        selected.add(index)
    return [bullet for index, bullet in enumerate(item.bullets) if index in selected]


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
    if result.overfull_vbox_pt >= 4:
        parts.append("contenu vertical trop long")
    return ", ".join(parts) if not result.ok else "une page A4 conforme"


def _debug_snapshot(content: CvContent) -> dict:
    return {
        "title": content.title,
        "subtitle": content.subtitle,
        "experiences": {
            item.source_ref or f"{item.role}:{index}": {
                "priority": item.priority,
                "bullet_count": len(item.bullets),
            }
            for index, item in enumerate(content.experiences)
        },
        "education": {
            item.source_ref or f"{item.degree}:{index}": {
                "priority": item.priority,
                "details_length": len(item.details),
            }
            for index, item in enumerate(content.education)
        },
        "projects": {
            item.source_ref or f"{item.title}:{index}": item.priority
            for index, item in enumerate(content.projects)
        },
        "skills": {
            item.category: {"priority": item.priority, "item_count": len(item.items)}
            for item in content.skills
        },
    }


async def build_cv(
    content: CvContent,
    personal: PersonalData,
    language: str,
    compiler,
    *,
    shorten: Callable[[CvContent], Awaitable[CvContent]] | None = None,
    expand: Callable[[CvContent], Awaitable[CvContent]] | None = None,
    cancelled: Callable[[], Awaitable[bool]] | None = None,
    protected_bullets: dict[str, tuple[str, ...]] | None = None,
    debug_steps: list[dict] | None = None,
    include_attribution: bool = False,
) -> CvBuild:
    steps: list[str] = []
    state: dict = {"tex": "", "result": None, "content": content, "density": 0}

    async def attempt(label: str, current: CvContent, density: int, abbreviate: int):
        if cancelled is not None and await cancelled():
            raise CvCancelled("Génération interrompue")
        previous = state["content"]
        tex = render_cv(
            current,
            personal,
            language,
            density,
            abbreviate,
            include_attribution=include_attribution,
        )
        state.update(tex=tex, content=current, density=density)
        result = await compiler.compile(tex, personal.photo)
        state["result"] = result
        steps.append(f"{label} : {describe(result)}")
        if debug_steps is not None:
            before = _debug_snapshot(previous)
            after = _debug_snapshot(current)
            debug_steps.append(
                {
                    "reason": label,
                    "density": density,
                    "contact_abbreviation": abbreviate,
                    "before": before,
                    "after": after,
                    "removed_experiences": sorted(
                        set(before["experiences"]) - set(after["experiences"])
                    ),
                    "removed_education": sorted(set(before["education"]) - set(after["education"])),
                    "removed_projects": sorted(set(before["projects"]) - set(after["projects"])),
                    "removed_skill_categories": sorted(
                        set(before["skills"]) - set(after["skills"])
                    ),
                }
            )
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

    async def finish_with_expansion(
        current: CvContent, result: CompileResult, density: int, abbreviate: int
    ) -> CvBuild:
        remaining = result.remaining_vertical_pt
        if expand is None or remaining is None or remaining <= UNDERFILLED_REMAINING_PT:
            return finished()
        before = state.copy()
        try:
            fuller = await expand(current)
        except (CvGenerationError, LlmError, httpx.HTTPError):
            steps.append("CV initial conservé : enrichissement facultatif indisponible.")
            return finished()
        if fuller.model_dump(mode="json") == current.model_dump(mode="json"):
            return finished()
        try:
            fuller_result = await attempt(
                "Développement du contenu sous-rempli", fuller, density, abbreviate
            )
        except CompilerUnavailable:
            state.update(before)
            steps.append("CV initial conservé : compilateur indisponible pour l'enrichissement.")
            return finished()
        fuller_remaining = fuller_result.remaining_vertical_pt
        if fuller_result.ok and fuller_remaining is not None and fuller_remaining < remaining:
            return finished()
        state.update(before)
        steps.append(
            "CV initial conservé : le développement ne tient pas ou ne remplit "
            "pas davantage la page."
        )
        return finished()

    current = content
    abbreviate = 0
    try:
        result = await attempt("Rendu standard", current, 0, 0)
    except CompilerUnavailable as error:
        state.update(
            tex=render_cv(current, personal, language, include_attribution=include_attribution),
            content=current,
        )
        steps.append(f"Compilation impossible : {error}")
        return finished(str(error))
    if result.ok:
        return await finish_with_expansion(current, result, 0, abbreviate)
    if result.errors or result.pdf is None:
        return finished("La compilation LaTeX a échoué : voir le détail et corriger le code.")

    for density in (1, 2):
        result = await attempt(f"Préréglage compact {density}", current, density, abbreviate)
        if result.ok:
            return await finish_with_expansion(current, result, density, abbreviate)
    previous = current
    for level in range(1, 5):
        reduced = compact(current, level, protected_bullets)
        if reduced.model_dump() == previous.model_dump():
            continue
        previous = reduced
        for density in (0, 2):
            result = await attempt(
                f"Réduction déterministe {level}, densité {density}", reduced, density, abbreviate
            )
            if result.ok:
                return await finish_with_expansion(reduced, result, density, abbreviate)
    if shorten is not None:
        shorter = await shorten(previous)
        for density in (0, 1, 2):
            result = await attempt(
                f"Réduction par le modèle, densité {density}", shorter, density, abbreviate
            )
            if result.ok:
                return await finish_with_expansion(shorter, result, density, abbreviate)
    return finished(
        "Le CV ne tient pas sur une page A4 malgré la réduction progressive : "
        "le LaTeX reste modifiable, mais l'export PDF conforme est désactivé."
    )
