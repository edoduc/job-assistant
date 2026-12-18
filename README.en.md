# Job Assistant

[Français](README.md) · **English**

A personal job application assistant. Select vacancies yourself, import them by URL or enter the details manually, assess fit against your professional profile, and prepare tailored applications. The web interface is in French and runs locally; AI requests use OpenAI. It never submits applications on your behalf.

## Demo

https://github.com/user-attachments/assets/b676ed9c-f972-4b6f-ad11-e0164a5cba69

The video demonstrates the application workflow; some interface details may differ.

## Features

- Editable candidate profile; PDF/DOCX import with human review.
- Manual vacancy import, metadata editing, favorites, filters, rejection/restoration and application tracking.
- Individual AI assessment of skills and career aspirations.
- Tailored French/English CVs, cover letters and recruiter messages; per-generation instructions; editable LaTeX and PDF export; optional local document storage.
- Independent OpenAI settings for vacancy analysis, CV generation/import, and letters/messages.

## Quick start

Install Docker Desktop with Compose. In PowerShell, from the repository root:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

Set the database password and OpenAI API key in `.env`, complete your personal configuration, then run:

```powershell
docker compose up -d --build
```

Visit http://127.0.0.1:8000. Existing V2 installations must follow the [backup and migration instructions](docs/exploitation.md) first.

## Documentation

The [documentation](docs/README.md) is primarily in French. It covers installation, configuration, vacancy import, document generation, operation, and development.

## Privacy and limitations

Professional context needed for AI processing is sent to OpenAI with personal-data filtering, not full anonymization. Keep secrets and personal files out of Git. The app is designed for local single-user operation. AI scores are advisory; review all application content, and use manual entry when a site cannot be imported.
