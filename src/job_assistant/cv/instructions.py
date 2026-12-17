"""Instructions éditoriales facultatives, distinctes des données non fiables de l'offre."""

from job_assistant.cv.personal import PersonalData
from job_assistant.cv.privacy import find_private_data

MAX_INSTRUCTIONS_CHARS = 4000
INSTRUCTIONS_KEY = "additional_instructions"


def validate_instructions(value: object, personal: PersonalData) -> str:
    if not isinstance(value, str) or len(value) > MAX_INSTRUCTIONS_CHARS:
        raise ValueError("Instructions complémentaires invalides (4000 caractères maximum).")
    value = value.strip()
    if find_private_data(value, personal):
        raise ValueError(
            "Retire les coordonnées personnelles et les liens des instructions complémentaires."
        )
    return value
