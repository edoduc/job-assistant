"""Tarifs standards OpenAI en USD par million de tokens (vérifiés le 2026-12-11)."""

from job_assistant.semantic.settings import openai_model_id

USD_PER_MILLION = {
    "gpt-6.2-sol": {"input": 2.0, "cached_input": 0.10, "output": 10.0},
    "gpt-6.2-astra": {"input": 8.0, "cached_input": 0.40, "output": 40.0},
    "gpt-6-luna": {"input": 0.10, "cached_input": 0.01, "output": 0.50},
    "gpt-6.1-terra": {"input": 1.0, "cached_input": 0.05, "output": 5.0},
}


def estimate_openai_cost(
    model: str,
    input_tokens: int | None,
    cached_input_tokens: int | None,
    output_tokens: int | None,
) -> float | None:
    rates = USD_PER_MILLION.get(openai_model_id(model))
    if rates is None or input_tokens is None or output_tokens is None:
        return None
    cached = min(max(cached_input_tokens or 0, 0), input_tokens)
    uncached = input_tokens - cached
    return round(
        (
            uncached * rates["input"]
            + cached * rates["cached_input"]
            + output_tokens * rates["output"]
        )
        / 1_000_000,
        8,
    )
