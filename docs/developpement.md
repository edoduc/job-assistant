# Développement et tests

## Installer les outils

```powershell
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
```

Les tests unitaires et d’intégration locale peuvent utiliser SQLite pour isoler la persistance ; l’application déployée utilise PostgreSQL. Les tests de connecteurs s’appuient sur des réponses HTTP simulées et **ne prouvent pas** qu’un site externe reste accessible en production. Un test de collecte sans `--save` valide l’accès réel sans écriture métier.

## Organisation

```text
src/job_assistant/
  automation/       # planification et demandes de collecte
  connectors/       # Greenhouse, Lever, SmartRecruiters, RSS et portails
  core/             # configuration
  domain/           # modèles métier et enums
  ingestion/        # normalisation, extraction et filtrage
  persistence/      # ORM, dépôts, notifications, profils
  semantic/         # analyse Ollama et worker
  web/              # FastAPI, formulaires, templates, ressources
  matching.py       # scoring et explications
  profile_cv.py     # extraction PDF/DOCX
  cli.py            # commandes terminal
migrations/          # révisions Alembic
config/              # configurations locales et exemples
tests/               # tests par composant ou comportement
```

## Convention de tests

Les fichiers sont nommés selon **le module ou le comportement vérifié**, jamais selon une étape du projet. Un fichier de test par fichier source est utile pour les modules isolés, mais une correspondance stricte 1:1 n’est pas souhaitable pour les scénarios qui traversent ingestion, stockage et web.

Exemples :

- `test_semantic_ollama.py` : validation des preuves, score LLM, cache et worker.
- `test_profile_management.py` : profil YAML, édition web et import CV éphémère.
- `test_collection_controls.py` : activation automatique, tâches et progression.
- `test_persistence_repository.py` : migrations, déduplication et événements SQL.
- `test_matching_and_reviews.py` : classement et suivi des offres.
- `test_web_app.py` : navigation, filtrage, HTML et CSRF.
- `test_smartrecruiters_catalog.py` et `test_sources_extension.py` : connecteurs et inventaire.

Une prochaine extraction de tests dans des sous-dossiers `unit/` et `integration/` pourra être faite si la taille de la suite le justifie. Cette refactorisation garde les assertions et les fixtures existantes pour **ne pas modifier la couverture**.

## Bonnes pratiques

- Isoler les règles métier des préférences du vrai `config/searches.yaml` : les tests de comportement doivent construire leur propre recherche.
- Ne pas lancer de requêtes réseau réelles ni de modèle Ollama pendant les tests unitaires.
- Utiliser les migrations Alembic pour toute modification persistante du schéma ; ne pas recréer les tables à la main.
- Conserver `.env`, les CV, les sauvegardes et les profils privés hors du dépôt.
- Exécuter Ruff, pytest et une vérification Docker de bout en bout avant toute publication de version.
