# LOT 3 — Persistance et historique (v0.4.0)

## Installation sur la branche LOT 3

Le schéma est géré par **Alembic** et non créé implicitement par la collecte.
Pour conserver les volumes et leurs données, **ne pas exécuter `docker compose down -v`**.

```powershell
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q

docker compose build app
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
```

La migration `0001` crée les tables `job_offers`, `collection_runs`,
`source_runs` et `job_events`. Les collectes antérieures au LOT 3 ne sont pas
rétroactivement enregistrées : la première collecte sauvegardée crée la base
historique initiale.

## Commandes

```powershell
# Collecte simple (comme LOT 2.2, sans enregistrement)
docker compose run --rm app job-assistant collect --diagnostics

# Collecte + sauvegarde de toutes les offres (pas seulement les titres retenus)
docker compose run --rm app job-assistant collect --save --diagnostics

# Une source spécifique
docker compose run --rm app job-assistant collect --source mirakl_labs --save

# Consulter les offres
docker compose run --rm app job-assistant jobs list --limit 30
docker compose run --rm app job-assistant jobs list --status POSSIBLY_CLOSED

# Consulter les derniers historiques de collecte
docker compose run --rm app job-assistant runs list --limit 10
```

`--save` est **explicite** pour préserver le comportement précédent ; la
commande `collect` seule ne sauvegarde rien. Si la migration n'a pas été
exécutée, `--save` échoue sans créer silencieusement des tables.

## Règles

- Déduplication stricte par `(source_id, external_id)` via contrainte UNIQUE.
- Empreinte SHA-256 d'une offre normalisée excluant identifiant aléatoire,
  horodatages de collecte et statut. Les modifications s'accompagnent d'un
  événement `UPDATED` ; la première apparition génère `CREATED`.
- `first_seen_at` conservé ; `last_seen_at` mis à jour après observation.
- Après **deux collectes réussies consécutives** où l'annonce est absente,
  elle passe à `POSSIBLY_CLOSED`, sans suppression physique et sans affirmation
  qu'elle est effectivement fermée.
- Une source en erreur ne compte jamais comme une absence.
- Une source dont certaines annonces n'ont pas pu être normalisées ne fait
  pas progresser le compteur d'absence ce jour-là.
- Les sources non sélectionnées ne sont pas affectées.
- Une annonce réapparue repasse à `OPEN` avec un événement de réapparition.
- Deux offres avec des identifiants distincts (même titre à Paris/Bordeaux)
  restent deux enregistrements, même si elles pourraient représenter une
  seule campagne de recrutement. La déduplication sémantique est hors scope.

## Sécurité et limites

- Le texte intégral et les preuves d'extraction sont conservés dans la colonne
  JSON `payload` ; éviter d'y inclure des données personnelles non nécessaires.
- Le CSV reste indépendant de la persistance, et `--output` fonctionne avec
  `--save`.
- Une API retournant temporairement un tableau vide peut entraîner un état
  `POSSIBLY_CLOSED` après deux collectes ; une source en erreur est protégée.
- Les migrations futures passeront par une nouvelle révision Alembic.
- L'historique contient les changements de hash et de statut, pas encore
  l'intégralité de chaque ancienne version du texte des annonces.
- Le backend est PostgreSQL en production locale, SQLite uniquement pour
  les tests automatisés hors Docker.
