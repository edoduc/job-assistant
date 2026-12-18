# Job Assistant

[Français](README.md) · **English**

[![Tests](https://github.com/edoduc/job-assistant/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/edoduc/job-assistant/actions/workflows/tests.yml) [![Secret scanning](https://github.com/edoduc/job-assistant/actions/workflows/secrets.yml/badge.svg?branch=main)](https://github.com/edoduc/job-assistant/actions/workflows/secrets.yml) [![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.13-3776AB)](pyproject.toml) [![MIT license](https://img.shields.io/badge/License-MIT-2ea44f)](LICENSE) [![Release](https://img.shields.io/github/v/release/edoduc/job-assistant)](https://github.com/edoduc/job-assistant/releases)

**From job vacancy to tailored application.** Job Assistant is a local, AI-assisted application workflow for evaluating job fit, preparing personalized application documents and tracking applications. The candidate selects vacancies, reviews AI output and decides what to submit. The web interface is in French.

## Demo

https://github.com/user-attachments/assets/b676ed9c-f972-4b6f-ad11-e0164a5cba69

The video shows the end-to-end workflow using demonstration data; some interface details may differ from the current V3.

## Features

| Step | Capabilities |
| --- | --- |
| Profile | Experience, education, projects, skills, languages, personal qualities and career goals; PDF/DOCX import with human review. |
| Vacancy | Import a public HTTPS URL or enter the details manually; edit metadata and mark favorites. |
| AI assessment | Responsibilities, skill fit, career aspirations, reservations and recommendations; independent advisory scores, not hiring probabilities. |
| Documents | Tailored French/English CVs, cover letters and recruiter messages; per-generation instructions, editable LaTeX and PDF export for CVs and letters. |
| Tracking | Application states, filters, rejection/restoration and optional local document storage. |
| Settings | Independent AI settings by task, reasoning effort, output budget and timeout. |

## Architecture and engineering

```mermaid
flowchart TD
  U[User / browser] <-->|Local HTTP| W[FastAPI / Jinja2 / JS]
  subgraph D[Docker Compose]
    W <-->|Vacancies and status| DB[(PostgreSQL)]
    M[Alembic migration] --> DB
    L[Analysis worker] <-->|Queue and results| DB
    W <-->|YAML and documents| F[(Local files)]
    W <-->|LaTeX and PDF| J[(Compilation directory)]
    J <--> C[Isolated TeX Live]
    F -->|Configuration| L
  end
  W -->|Manual HTTPS import| S[Career websites]
  W <-->|Documents and CV import| A[OpenAI API]
  L <-->|Assessment| A
```

- **Applied AI:** task-specific prompts, structured JSON output, validation, human correction and error handling.
- **Architecture:** separated responsibilities, PostgreSQL-backed asynchronous analysis, Alembic migrations and network-isolated LaTeX compilation.
- **Quality:** Pytest, Ruff, GitHub Actions and secret scanning; document generation, privacy, persistence and import tests without real LLM calls.
- **Product engineering:** V3 focuses on the validated application workflow, removing automated collection, ranking and notifications. See the [changelog](CHANGELOG.md).

**Stack:** Python · FastAPI · Jinja2 · JavaScript · Pydantic · SQLAlchemy · PostgreSQL · Alembic · OpenAI · LaTeX / TeX Live · Docker Compose.

## Quick start

Requirements: Git, Docker Desktop (Linux containers) or Docker Engine with Compose v2, and an OpenAI API key with access to the selected models. API calls may incur charges. Python and uv are not required when running with Docker.

In PowerShell:

```powershell
git clone https://github.com/edoduc/job-assistant.git
cd job-assistant
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

Set a unique PostgreSQL password and your OpenAI API key in `.env`; do not keep `CHANGE_ME`. Fill in contact details in `config/personal.yaml`. You can then edit the professional profile from the web interface.

```powershell
docker compose up -d --build
docker compose ps -a
```

Visit **http://127.0.0.1:8000**. The first compiler build may take several minutes. The `migrate` service must finish with exit code 0. For Linux/macOS, troubleshooting and upgrades, see the [installation guide](docs/installation.md). V2 users must [back up their data first](docs/exploitation.md).

## Privacy and limitations

This application is designed for local single-user operation **without authentication**. Do not expose it on the Internet or a shared network. Documents and settings are stored locally; however, OpenAI receives filtered professional context, not fully anonymized data. AI outputs may be inaccurate and require human review. Protected or incompatible websites may require manual entry. Applications are never automatically submitted.

[Security policy](SECURITY.md) · [Privacy and security notes (French)](docs/securite-confidentialite.md)

## Documentation

The [documentation](docs/README.md) is primarily in French: installation, configuration, vacancy import, AI analysis, document generation, architecture, operations and development. Start with the [user guide](docs/guide-utilisateur.md) and [technical architecture](docs/architecture.md).

## License

Original source code and documentation are distributed under the [MIT license](LICENSE). Third-party libraries and resources remain subject to their own licenses. Users' personal data is not part of this public project.
