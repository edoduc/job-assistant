"""Compilation standard, compacte, puis une révision rédactionnelle si nécessaire."""

import httpx

from job_assistant.cover_letter.generation import LetterError
from job_assistant.cover_letter.latex import render_letter
from job_assistant.cv.compiler import CompilerUnavailable, failure
from job_assistant.cv.pipeline import CvCancelled
from job_assistant.cv.privacy import PrivacyError
from job_assistant.semantic.llm_client import LlmError


async def build_letter(
    content, personal, offer, language, compiler, *, shorter, cancelled, reference=None
):
    steps = []
    tex = ""
    result = None
    for revision in range(2):
        for density in (0, 1):
            if await cancelled():
                raise CvCancelled("Génération interrompue")
            tex = render_letter(content, personal, offer, language, density, reference)
            try:
                result = await compiler.compile(tex, None)
            except CompilerUnavailable as error:
                result = failure(str(error))
                return tex, result, steps
            steps.append(f"Compilation densité {density} : {result.pages} page(s)")
            if result.ok or not result.pdf or result.errors:
                return tex, result, steps
        if revision == 0:
            if await cancelled():
                raise CvCancelled("Génération interrompue")
            try:
                content = await shorter(content)
            except (LetterError, LlmError, PrivacyError, httpx.HTTPError):
                steps.append("Révision indisponible : corrige le LaTeX manuellement.")
                return tex, result, steps
    return tex, result, steps
