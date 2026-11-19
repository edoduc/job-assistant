# Architecture — décision LOT 0

## Objectif

Valider sous Windows + Docker Desktop un socle Python modulaire et une connexion PostgreSQL, sans scraping ni traitement des candidatures.

## Dépendances

- `domain` : schémas Pydantic ; pas de dépendance à Docker, SQLAlchemy ou aux API externes.
- `core` : charge la configuration YAML et la valide via `domain`.
- `persistence` : sonde SQLAlchemy vers PostgreSQL ; aucun schéma métier au LOT 0.
- `cli` : orchestration des commandes de vérification.

## Lots futurs

- LOT 1 : schémas Candidate/JobOffer/JobMatch détaillés et tests.
- LOT 2 : connecteurs d'ATS autorisés Greenhouse et Lever.
- LOT 3 : modèles SQLAlchemy, Alembic, déduplication et pipeline.
- LOT 4 : matching initial déterministe et export CSV.
- LOT 5 : intégration et campagne de validation.

## Décisions importantes

- Le télétravail inconnu reste `UNKNOWN`; aucune annonce n'est déclarée hybride par défaut.
- La séniorité inconnue reste à examiner ; junior est une préférence de recherche.
- CDI et CDD sont les seuls contrats actuellement visés.
- Le conteneur DB n'expose aucun port réseau sur l'hôte.
- Les fichiers `.env` et `config/profile.yaml` sont privés et ignorés de Git.
- Le POC ne contourne aucun contrôle d'accès des job boards.
