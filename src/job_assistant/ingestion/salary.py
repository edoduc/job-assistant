"""Extraction conservative de fourchettes salariales avec devise explicite."""

import re
from dataclasses import dataclass

_AMOUNT = r"\d{1,3}(?:[ .,\u00a0]\d{3})*(?:[.,]\d{1,2})?\s*[kK]?"
_CURRENCY = r"(?:€|EUR\b|euros?\b|\$|USD\b|£|GBP\b)"
_RANGE = re.compile(
    rf"(?P<lp>{_CURRENCY})?\s*(?P<left>{_AMOUNT})\s*(?P<ls>{_CURRENCY})?"
    rf"\s*(?:-|–|—|\bto\b|\bà\b)\s*"
    rf"(?P<rp>{_CURRENCY})?\s*(?P<right>{_AMOUNT})\s*(?P<rs>{_CURRENCY})?",
    re.IGNORECASE,
)
_CURRENCY_CODES = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "$": "USD",
    "usd": "USD",
    "£": "GBP",
    "gbp": "GBP",
}


@dataclass(frozen=True)
class SalaryRange:
    minimum: float
    maximum: float
    currency: str | None
    period: str | None
    evidence: str


def _amount(raw: str) -> tuple[float, bool] | None:
    value = raw.strip()
    thousands = bool(re.search(r"[kK]", value))
    value = re.sub(r"[kK]", "", value).replace("\u00a0", " ").replace(" ", "")
    if "," in value and "." in value:
        value = (
            value.replace(",", "")
            if value.rfind(".") > value.rfind(",")
            else value.replace(".", "").replace(",", ".")
        )
    elif re.search(r"[.,]\d{3}$", value):
        value = value.replace(",", "").replace(".", "")
    else:
        value = value.replace(",", ".")
    try:
        number = float(value)
    except ValueError:
        return None
    return number * (1000 if thousands else 1), thousands


def extract_salary_range(text: str) -> SalaryRange | None:
    """Return a range only when both amounts and a currency are explicit."""
    for match in _RANGE.finditer(text):
        currencies = {
            _CURRENCY_CODES[value.casefold()]
            for key in ("lp", "ls", "rp", "rs")
            if (value := match.group(key))
        }
        if len(currencies) != 1:
            continue
        left, right = _amount(match.group("left")), _amount(match.group("right"))
        if left is None or right is None:
            continue
        minimum, left_k = left
        maximum, right_k = right
        if right_k and not left_k:
            minimum *= 1000
        elif left_k and not right_k:
            maximum *= 1000
        if maximum < minimum:
            continue
        surrounding = text[max(0, match.start() - 40) : match.end() + 60].casefold()
        if re.search(r"\b(?:hourly|per hour|par heure|daily|per day|par jour)\b", surrounding):
            period = "hourly" if re.search(r"hour|heure", surrounding) else "daily"
        elif re.search(r"\b(?:monthly|per month|par mois|mensuel(?:le)?)\b", surrounding):
            period = "monthly"
        elif re.search(
            r"\b(?:annual(?:ly)?|yearly|per year|per annum|par an|annuel(?:le)?s?)\b",
            surrounding,
        ):
            period = "annual"
        else:
            period = None
        return SalaryRange(minimum, maximum, next(iter(currencies)), period, match.group(0).strip())
    return None


def salary_fields(text: str) -> dict[str, float | str | None]:
    salary = extract_salary_range(text)
    if salary is None:
        return {}
    return {
        "salary_min": salary.minimum,
        "salary_max": salary.maximum,
        "salary_currency": salary.currency,
        "salary_period": salary.period,
    }
