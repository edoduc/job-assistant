# Job Assistant

**Job Assistant** est une application personnelle et locale de veille d’offres d’emploi. Elle collecte des annonces depuis des portails de recrutement, conserve les offres correspondant aux métiers ciblés, permet d’ajouter une annonce trouvée soi-même et aide à évaluer sa pertinence à partir d’un profil candidat.

L’application associe une interface web, un moteur de règles explicable et, de manière facultative, une **analyse sémantique locale avec Ollama**. Les données sont conservées dans PostgreSQL ; aucune candidature n’est envoyée automatiquement.

## Fonctionnalités

| Domaine | Possibilités |
| --- | --- |
| Collecte | Sources de recrutement configurables, déclenchement manuel, planification et suivi des erreurs |
| Annonces | Conservation des annonces aux intitulés ciblés, ajout volontaire par URL ou par texte, repérage de doublons potentiels |
| Classement | Scores explicables, prise en compte des compétences, des contraintes et de l’expérience |
| Analyse IA | Missions, compétences démontrées et points à vérifier avec Ollama local (facultatif) |
| Profil | Parcours, projets, compétences, qualités, formations ; import PDF/DOCX et versions du profil |
| Suivi | Enregistrer, marquer comme candidature effectuée ou rejeter une offre ; notifications locales |
| Données | Historique des collectes, sauvegarde PostgreSQL et stockage persistant des CV |

## Démarrage rapide (Windows + Docker Desktop)

Prérequis : **Git, Docker Desktop avec Docker Compose, Python 3.12 ou 3.13 et `uv`**. Ollama est facultatif.

```powershell
# Depuis le dossier du projet
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Modifier POSTGRES_PASSWORD dans .env avant de démarrer

uv sync --extra dev
docker compose build app web scheduler llm-worker
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation --profile llm up -d web scheduler llm-worker
```

Ouvrir **http://127.0.0.1:8000**. Si vous n’utilisez pas Ollama, démarrez simplement `web` et `scheduler` avec `docker compose --profile automation up -d web scheduler`.

La collecte automatique est désactivée par défaut dans l’interface ; le service `scheduler` doit malgré tout être lancé pour traiter les demandes manuelles depuis le web. Pour recevoir des annonces, configurez et activez au moins une source dans `config/sources.yaml`.

> La commande `docker compose down` conserve les données. **Ne pas utiliser `docker compose down -v`**, qui supprime les volumes, dont celui de PostgreSQL.

## Parcours utilisateur

1. **Profil** : compléter le parcours et les compétences, ou importer un CV puis valider les propositions d’extraction.
2. **Collectes** : configurer les sources, lancer une collecte manuelle et observer sa progression ; activer la collecte automatique si souhaité.
3. **Annonces** : examiner les offres conservées et ajouter une URL ou une description copiée depuis un site externe.
4. **Classement** : comparer les annonces aux recherches actives et au profil candidat.
5. **Analyse Ollama** : demander une analyse sur la fiche d’une offre ou traiter une sélection depuis le classement.
6. **Suivi et notifications** : marquer les annonces, consulter les nouvelles offres pertinentes et les historiques.

## Documentation

- [Installation et démarrage](docs/installation.md) — environnements, migrations et services Docker.
- [Guide utilisateur](docs/guide-utilisateur.md) — parcours complet dans l’application et CLI.
- [Configuration](docs/configuration.md) — recherches, profil, sources et paramètres Ollama.
- [Sources et import d’offres](docs/sources-et-import.md) — connecteurs, couverture et limites de l’import.
- [Architecture technique](docs/architecture.md) — modules Python, données, workers et technologies.
- [Exploitation et sauvegardes](docs/exploitation.md) — redémarrage, sauvegarde, dépannage et confidentialité.
- [Développement et tests](docs/developpement.md) — organisation du code, exécution et conventions de test.

## Stack technique

Python, Pydantic, FastAPI, Jinja2, SQLAlchemy, Alembic, PostgreSQL, httpx, Docker Compose, pytest et Ruff. `pypdf` / `python-docx` servent à la lecture des CV ; Ollama fournit l’analyse LLM locale facultative.

**Limites connues :** certaines sources sont partielles ou bloquées par les sites ; l’import d’URL ne peut pas garantir l’extraction de pages protégées ou rendues uniquement en JavaScript ; le matching Ollama ne remplace pas la lecture humaine des annonces. L’application web est conçue pour un usage local et ne dispose pas d’authentification multi-utilisateur.
