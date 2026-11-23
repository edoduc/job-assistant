FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY migrations/ ./migrations/
COPY tests/ ./tests/
COPY config/ ./config/

# Image de développement locale : outils de tests inclus.
RUN python -m pip install --no-cache-dir ".[dev]"

# Par défaut, vérifie configuration + connexion PostgreSQL.
CMD ["job-assistant", "health"]
