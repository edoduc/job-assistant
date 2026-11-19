# Architecture — LOT 1

## Objectif

Conserver l'exécution validée sous Windows + Docker Desktop + PostgreSQL du LOT 0, tout en stabilisant des contrats métier Pydantic et une interface de connecteur pour le LOT 2.

## Dépendances

- `domain` : schémas Pydantic ; aucune dépendance à SQLAlchemy ni au réseau.
- `connectors` : contrat `JobConnector` et `RawJob`; un faux connecteur en mémoire, sans accès réseau.
- `core` : lecture et validation des YAML via `domain`.
- `persistence` : sonde SQLAlchemy pour PostgreSQL LOT 0 ; aucune table métier.
- `cli` : orchestre `health`, `config check`, `db check` et `domain demo`.

## Flux de démonstration

`DemoConnector.fetch_jobs()` -> `RawJob` -> `normalize_demo_job()` -> `JobOffer` -> JSON affiché par la CLI. Cette démonstration est **fictive et locale**.

## Rétrocompatibilité

Les commandes LOT 0 et le format `config/searches.yaml` sont conservés. Les compétences `skills: [Python, SQL]` sont converties automatiquement en objets `Skill`. Les nouvelles expériences, formations et projets sont typés ; leurs anciennes structures libres peuvent nécessiter un ajustement si elles avaient déjà été renseignées.

## Lots futurs

- LOT 2 : connecteurs ATS HTTP et normaliseurs réels.
- LOT 3 : tables SQLAlchemy, Alembic et historisation/déduplication.
- LOT 4 : matching déterministe et classement.

## Sécurité et limites

Le télétravail inconnu reste `UNKNOWN`, aucune annonce n'est déclarée hybride par défaut. La base de données n'expose aucun port. Les fichiers `.env` et `config/profile.yaml` sont privés. Aucune requête à LinkedIn ou Indeed, aucun envoi de candidature.
