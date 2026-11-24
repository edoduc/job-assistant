# LOT 7 — Profil maître et CV (v0.8.0)

## Ce qui change

- `/profile` est l'interface d'édition du profil maître.
- Les modifications sont conservées dans `candidate_profile_versions` (migration Alembic `0005`).
- Les documents CV sont conservés dans `CV_STORAGE_DIR` (`/data/profile-documents` dans le conteneur). Leur texte extrait et les propositions se trouvent dans `cv_documents`.
- Tant qu'aucune version en base n'existe, le profil est lu dans `config/profile.yaml` comme auparavant.
- **Après le premier enregistrement web, la dernière version PostgreSQL est prioritaire** pour le classement web, le classement CLI `jobs rank` et les notifications du scheduler. Le YAML reste un repli, il n'est pas réécrit automatiquement.
- Les collectes ne changent pas ; aucune offre n'est créée ou supprimée par le LOT 7.

## Installation depuis LOT 6.3

```powershell
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q

docker compose build app web scheduler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation up -d --force-recreate web scheduler
```

Vérifier `SELECT version_num FROM alembic_version;` : `0005`. Ouvrir `http://127.0.0.1:8000/profile`.

## Import de CV

- Formats : PDF numérique non chiffré (30 pages max) ou DOCX, 6 Mo maximum par document.
- Les CV scannés sans texte ne sont pas pris en charge par cette version (pas d'OCR).
- Extraction **locale et déterministe**, sans requête LLM ou envoi vers un service distant.
- Compétences détectées à partir d'un vocabulaire initial ; la liste n'est pas exhaustive.
- Les sections expériences, formations et projets sont affichées **comme texte extrait**, pas transformées en fiches structurées : les renseigner via l'éditeur du profil.
- L'utilisateur coche les compétences à intégrer. Les expériences ne sont pas créées automatiquement et le profil existant n'est pas remplacé.
- Chaque import conserve le document original et son texte pour consultation ; le dossier n'est pas servi en HTTP.

## Sauvegarde et confidentialité

`docker compose down` préserve les données ; **ne pas utiliser `docker compose down -v`**.

Le profil structuré, ses versions et le texte des CV sont dans PostgreSQL ; utiliser `scripts/backup-db.ps1`. Les fichiers originaux sont dans `data/profile-documents` sur Windows, **à sauvegarder séparément** (les sauvegardes PostgreSQL ne les contiennent pas). Le dossier `data/` est ignoré par Git.

Ne pas exposer le service web à Internet : il est destiné à `127.0.0.1:8000` et ne contient pas d'authentification multi-utilisateurs.

Le matching reste basé sur les règles des lots précédents ; l'extraction sémantique LLM et la génération de CV personnalisés sont réservées aux lots suivants.
