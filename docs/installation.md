# Installation et démarrage

## Prérequis

- Windows avec PowerShell et Docker Desktop (moteur Linux + Docker Compose), ou environnement équivalent adapté.
- Git et `uv` ; Python 3.12 ou 3.13 pour les commandes et tests locaux.
- Espace disque pour PostgreSQL, les documents importés et les images Docker.
- Facultatif : [Ollama](https://ollama.com/) installé **sur l’ordinateur hôte** avec le modèle `qwen2.5:3b`.

## Préparer le projet

```powershell
cd D:\Documents\Travail\job-assistant
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --extra dev
```

Définir une valeur personnelle pour `POSTGRES_PASSWORD` dans `.env`. Ne pas committer ce fichier. Les exemples de configuration sont conservés dans `config/` ; personnaliser `config/searches.yaml` et `config/sources.yaml` selon les métiers et entreprises recherchés. Le fichier `config/profile.yaml` peut servir de profil initial avant le premier enregistrement dans l’interface (voir [Configuration](configuration.md)).

## Initialiser la base et démarrer l’application

```powershell
docker compose build app web scheduler llm-worker
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation up -d web scheduler
```

Ouvrir `http://127.0.0.1:8000`. Le port web est limité à `127.0.0.1` dans Compose ; PostgreSQL n’expose pas de port sur la machine hôte.

Le scheduler est nécessaire pour les collectes **manuelles déclenchées depuis l’interface**, même si l’automatisation est désactivée. L’activer ou la suspendre depuis la page **Collectes**.

## Activer Ollama (facultatif)

Sur Windows :

```powershell
ollama pull qwen2.5:3b
ollama list
Invoke-RestMethod http://localhost:11434/api/tags
```

Une fois le serveur Ollama disponible localement :

```powershell
docker compose --profile llm up -d llm-worker
```

Le worker communique avec `http://host.docker.internal:11434`. Le modèle par défaut est défini par `OLLAMA_MODEL` dans `.env`. Le classement classique fonctionne sans ce service ; ne pas ouvrir l’API Ollama sur Internet.

## Vérifier l’installation

```powershell
docker compose --profile automation --profile llm ps
docker compose run --rm app job-assistant health
docker compose exec db psql -U jobassistant -d jobassistant -c "SELECT version_num FROM alembic_version;"
```

La dernière migration de cette version est `0006`. Les migrations sont **cumulatives**, appliquées par `job-assistant db upgrade` sur une base existante comme sur une base neuve.

## Arrêt et redémarrage

```powershell
docker compose down
docker compose --profile automation --profile llm up -d db web scheduler llm-worker
```

Pour une installation sans Ollama, omettre le profil `llm` et le service `llm-worker`. L’arrêt sans `-v` conserve le volume de données PostgreSQL et le dossier Windows `data/`.
