# Développement et tests

[Documentation](README.md) · [Guide utilisateur](guide-utilisateur.md)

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
  semantic/         # clients LLM, prompts, analyse, import CV et worker
  cv/               # génération, confidentialité, LaTeX et compilation
  cover_letter/     # lettres et messages
  web/              # FastAPI, formulaires, templates, ressources, stockage documentaire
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

Les tests `test_cv_*.py`, `test_cover_letter.py`, `test_document_filenames.py`, `test_pdf_preview.py` et `test_saved_documents.py` vérifient les pipelines documentaires, les noms d’exports, les aperçus, le stockage et la réouverture. `test_candidate_document_domains.py` couvre des profils marketing et commerce dans les deux langues. Les fournisseurs sont simulés : ces tests ne valident pas la qualité d’un modèle distant ou son accessibilité commerciale. Certains tests de compilation réelle peuvent être ignorés lorsque pdfLaTeX manque.

## Bonnes pratiques

- Isoler les règles métier des préférences du vrai `config/searches.yaml` : les tests de comportement doivent construire leur propre recherche.
- Ne pas lancer de requêtes réseau réelles ni de modèle Ollama pendant les tests unitaires.
- Utiliser les migrations Alembic pour toute modification persistante du schéma ; ne pas recréer les tables à la main.
- Conserver `.env`, les CV, les sauvegardes et les profils privés hors du dépôt.
- Exécuter Ruff, pytest et une vérification Docker de bout en bout avant toute publication de version.

## Vérifications ciblées

```powershell
uv run pytest -q tests/test_saved_documents.py tests/test_pdf_preview.py tests/test_candidate_document_domains.py
uv run pytest -q tests/test_cv_privacy.py tests/test_cv_reference.py tests/test_cover_letter.py
```

Pour préparer une mise en production locale, vérifier également dans Docker le démarrage, les migrations, le profil, l’analyse avec le fournisseur choisi, les deux langues des documents et la persistance après redémarrage. Le workflow GitHub Actions `.github/workflows/tests.yml` installe les dépendances, lance pytest et Ruff sur Python 3.12. Il ne valide pas à lui seul un déploiement Docker avec un vrai fournisseur.

## Documentation et publication

La version du package provient de `pyproject.toml`. Maintenir `README.md` en français et `README.en.md` en anglais ; les guides détaillés restent en français. L’index est `docs/README.md`. Mettre à jour la documentation lors d’un changement de comportement ou de configuration. Les anciens noms de guides peuvent rester stables pour éviter de casser les liens.

Ne publier que des exemples génériques et des fixtures fictives. Vérifier les fichiers suivis et l’historique Git, les règles `.gitignore`/`.dockerignore`, les exemples de prompts et les médias de démonstration ; ne jamais ajouter les archives personnelles ou les clés API. Le fichier `docs/assets/job-assistant-demo.mp4` est la vidéo de présentation validée, non un enregistrement brut ni un outil de tournage.
