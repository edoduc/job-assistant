# Architecture

## Vue d'ensemble

```mermaid
flowchart TD
  U[Utilisateur] <-->|HTTP local| W[Web - FastAPI / Jinja2 / JS]
  subgraph D[Docker Compose]
    W <-->|Offres, suivi, analyses| DB[(PostgreSQL)]
    M[Migrate - Alembic] --> DB
    L[LLM worker] <-->|File durable et résultats| DB
    W <-->|Lecture / écriture| F[(Configuration YAML et documents)]
    F -->|Configuration en lecture| L
    W <-->|Demandes et résultats| J[(Dossier partagé CV-jobs)]
    J <--> C[Compilateur - TeX Live]
  end
  W -->|Import manuel HTTPS| S[Sites carrière et API ATS]
  W <-->|CV, lettres, messages, import de CV| A[API OpenAI]
  L <-->|Analyse individuelle| A
```

## Services

| Service | Responsabilité | Accès |
| --- | --- | --- |
| `db` | PostgreSQL, volume persistant | Réseau Compose interne |
| `migrate` | Migration Alembic ponctuelle avant web et worker | PostgreSQL |
| `web` | Interface, profil, import volontaire, génération et suivi | Port hôte 127.0.0.1:8000, DB, API OpenAI, sites carrière, fichiers locaux |
| `llm-worker` | File durable des analyses individuelles, une à la fois, reprise après redémarrage | DB, API OpenAI, configuration en lecture seule |
| `latex-compiler` | Compilation des CV et lettres en PDF | Dossier d'échange ; aucun réseau ni secret |

## Modules

`domain` : modèles métier ; `ingestion` : import URL et extraction de faits ; `persistence` : offres, analyses, métadonnées et profil ; `semantic` : prompts, paramètres et API OpenAI ; `cv` et `cover_letter` : génération, validation et rendu LaTeX ; `web` : routes et interface.

Le profil maître et les paramètres sont en YAML. PostgreSQL conserve les annonces, leurs états, les données sources, les versions de profil et les analyses. Les documents facultatifs sont enregistrés dans `data/application-documents/`. Les anciennes migrations sont conservées pour mettre à niveau les installations existantes.

## Parcours d'une candidature

```mermaid
sequenceDiagram
  actor C as Candidat
  participant W as Web
  participant D as PostgreSQL
  participant L as Worker
  participant A as API OpenAI
  participant T as Compilateur isolé
  C->>W: Import URL ou saisie manuelle
  W->>D: Offre et demande d'analyse
  L->>D: Prendre la demande
  L->>A: Contexte filtré et schéma
  A-->>L: Analyse structurée
  L->>D: Valider et sauvegarder
  C->>W: Consulter et corriger
  C->>W: Générer un document
  W->>A: Contexte et instructions ponctuelles
  A-->>W: Contenu structuré
  W->>T: LaTeX via dossier partagé
  T-->>W: PDF et contrôle de conformité
  W-->>C: Aperçu modifiable et export
  C->>W: Enregistrer le suivi
  W->>D: Mettre à jour l'état
```

Le message recruteur ne nécessite pas de compilation PDF. Les coordonnées sont réinjectées localement ; le LaTeX des CV et lettres est éditable avant recompilation et export. Aucune candidature n'est envoyée automatiquement.

## Sécurité et compromis

La V3 privilégie un service local mono-utilisateur : pas de collecte périodique, pas de classement et pas de notification. La persistance des analyses et le compilateur isolé sont conservés car ils répondent directement au besoin. Voir [sécurité et confidentialité](securite-confidentialite.md) pour les limites du déploiement, le filtrage des données et les protections d'import.
