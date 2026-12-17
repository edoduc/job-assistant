# Job Assistant

[Français](README.md) · **English**

A personal job search assistant: centralize job postings, assess their fit with your background, and prepare tailored applications. The application runs on your own computer, with a French-language web interface and a choice of local or remote AI models. It never submits applications on your behalf.

## Product demo

Discover the complete process, from analyzing a job posting
to preparing a tailored application.

https://github.com/user-attachments/assets/b676ed9c-f972-4b6f-ad11-e0164a5cba69

From the professional profile to application tracking: opening a job posting, automatic analysis, tailored resume, cover letter, and marking the job as applied. The video has English captions; the application interface is in French.

## Features

| Area | Capabilities |
| --- | --- |
| Job discovery | Manual or scheduled collection from configurable sources; import a posting from a URL or pasted text |
| Profile | Experience, education, projects, categorized skills, languages, strengths and links; PDF/DOCX import with human review |
| Job postings | Search, filters, favorites, possible duplicate detection, rejection/restoration, metadata editing and source inspection |
| Assessment | Rule-based ranking and AI analysis: responsibilities, technical and career-aspiration scores, reservations and recommendations |
| Resumes | Tailored French or English LaTeX resume, editable source, isolated compilation, one-page A4 validation and PDF/TeX/ZIP export |
| Cover letters and messages | A4 cover letters or short recruiter messages in French or English, with an optional character limit for messages |
| Application documents | Optional local storage of the latest resume, letter and message per job and language; reopen without another AI call |
| Tracking | Manually mark submitted applications, local notifications and collection history |
| AI configuration | Ollama, Hugging Face Inference Providers or OpenAI; independent settings for analysis, resume generation/import, and letters/messages |

## Quick start

Requirements: Git, Docker Desktop with Docker Compose (Linux containers), and PowerShell for the commands below. Python 3.12/3.13 and `uv` are only needed for local development. AI features require either Ollama running on the host or compatible remote API access.

From the repository root, initialize the local files without overwriting existing configuration:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','searches','sources','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

Change `POSTGRES_PASSWORD` in `.env`. Adapt the search criteria and enable the desired sources (example sources are disabled). For Ollama, start its server on the host and install a catalog model (e.g. `ollama pull qwen2.5:3b`). For a remote provider, set the corresponding API credential in `.env`, then choose the model in **Paramètres** (Settings).

```powershell
docker compose build app web scheduler llm-worker latex-compiler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation --profile llm --profile cv up -d web scheduler llm-worker latex-compiler
```

Open **http://127.0.0.1:8000**. The scheduler processes collection requests, including manual requests from the web UI; the LLM worker processes job analyses for all supported providers; the compiler produces resume and cover letter PDFs. Optional services can be omitted for limited use (see the [installation guide in French](docs/installation.md)).

To retain generated documents, set `document_storage: true` in `config/web_features.yaml` and restart `web`. Fill in your local `config/personal.yaml` before generating a document.

> `docker compose down` preserves data. Do not use `docker compose down -v` for normal shutdown.

## User workflow

1. Complete your professional profile and select models for each task.
2. Collect or import relevant job postings.
3. Open a posting, review scores, analysis and points to check; rerun the analysis if needed.
4. Generate and review a resume, cover letter or message; edit and export the documents.
5. Apply on the original website, then mark the posting as applied in Job Assistant.
6. Reopen retained documents from the posting if local document storage is enabled.

## Documentation

The detailed documentation is currently in French, matching the interface.

- [Documentation index](docs/README.md)
- **User guide**: [installation](docs/installation.md), [user workflow](docs/guide-utilisateur.md), [configuration](docs/configuration.md), [sources and imports](docs/sources-et-import.md).
- **Applications**: [resumes](docs/generation-cv.md), [letters and messages](docs/generation-lettres.md), [retained documents](docs/documents-candidature.md).
- **Technical reference**: [architecture](docs/architecture.md), [AI analysis](docs/analyse-pipeline-v3.md), [operations and backups](docs/exploitation.md), [development and tests](docs/developpement.md).

## Technology and limitations

Python, FastAPI, Jinja2, vanilla JavaScript, Pydantic, SQLAlchemy, Alembic, PostgreSQL, httpx, pypdf, python-docx, TeX Live, Docker Compose, pytest and Ruff. Package versioning is defined in `pyproject.toml`.

The web interface is intended for single-user localhost operation, without multi-user authentication. The active profile is stored in YAML, postings and analyses in PostgreSQL, and optionally retained application documents in `data/`. Keep active configurations, credentials and personal documents private. Remote AI providers receive the professional context required for processing; filtering contact details during document generation does not make the entire profile anonymous. See [architecture and privacy](docs/architecture.md).

Connectors do not cover the whole job market, some postings cannot be imported, and AI analysis can be wrong. Scores are not hiring probabilities. Always review generated documents and verify information before applying.
