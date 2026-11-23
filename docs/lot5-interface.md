# LOT 5 — Interface web locale (v0.6.0)

## Périmètre

- Accueil : total, offres ouvertes, sauvegardées et candidatures déclarées ; cinq collectes récentes.
- Liste : pagination (25 annonces/page), recherche sur titre/entreprise, filtres publication/suivi.
- Détail : description, informations normalisées, preuves textuelles, lien sûr vers l'annonce originale.
- Classement : moteur déterministe LOT 4, profil et recherches YAML existants, seuil modifiable.
- Suivi : SAVED, APPLIED, REJECTED et note ; persistance dans `job_reviews`.
- Historique : 50 dernières collectes.

## Architecture

`web` (FastAPI + Jinja2) lit les tables existantes PostgreSQL ; `app` conserve la CLI
et la collecte. Aucun script SQL ni migration Alembic supplémentaire. Les données
de profil restent dans `config/profile.yaml`, monté en lecture seule par Docker.

## Sécurité et limites

Application **personnelle et locale**, sans système de comptes ni authentification.
Port exposé uniquement sur `127.0.0.1:8000` de l'hôte. Les mutations POST exigent un
jeton CSRF aléatoire. Les chaînes sont échappées par Jinja ; les URLs externes ne sont
acceptées que si leur schéma est HTTP(S). Aucune candidature n'est envoyée.

Le classement parcourt les offres ouvertes au moment de la demande : à optimiser
avec cache / tâche de fond si le nombre d'offres devient important.

La lecture des annonces et l'enregistrement des décisions sont synchrones ; la
collecte reste pilotée en CLI pour ne pas introduire de tâches longues sur l'interface.

## Commandes

```
docker compose build app web
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose up -d web
```

Pour tester l'application web sans Docker :

```
uv run job-assistant-web --host 127.0.0.1 --port 8000
```

Variables indispensables : `DATABASE_URL`, `SEARCH_CONFIG_PATH`, `PROFILE_CONFIG_PATH`.
