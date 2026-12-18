# Job Assistant

**Français** · [English](README.en.md)

[![Tests](https://github.com/edoduc/job-assistant/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/edoduc/job-assistant/actions/workflows/tests.yml) [![Détection de secrets](https://github.com/edoduc/job-assistant/actions/workflows/secrets.yml/badge.svg?branch=main)](https://github.com/edoduc/job-assistant/actions/workflows/secrets.yml) [![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.13-3776AB)](pyproject.toml) [![Licence MIT](https://img.shields.io/badge/Licence-MIT-2ea44f)](LICENSE) [![Version](https://img.shields.io/github/v/release/edoduc/job-assistant)](https://github.com/edoduc/job-assistant/releases)

**De l'offre d'emploi à la candidature personnalisée.** Job Assistant est une application locale qui aide le candidat à évaluer une offre, préparer des documents adaptés à son parcours et suivre ses démarches. Le candidat garde le contrôle : il choisit les annonces, vérifie les analyses et décide quoi envoyer.

## Démonstration

https://github.com/user-attachments/assets/b676ed9c-f972-4b6f-ad11-e0164a5cba69

La vidéo présente le parcours de candidature de bout en bout avec un jeu de démonstration ; certains détails d'interface peuvent différer de la V3 actuelle.

## Fonctionnalités

| Étape | Fonctionnalités |
| --- | --- |
| Profil | Expériences, formations, projets, compétences, langues, qualités, aspirations ; import PDF/DOCX avec validation humaine. |
| Annonce | Import volontaire par URL HTTPS ou saisie manuelle ; correction des informations et favoris. |
| Analyse IA | Missions, adéquation technique, aspirations, réserves et recommandation contextualisée ; deux scores indépendants, non assimilables à des probabilités d'embauche. |
| Documents | CV FR/EN, lettre de motivation et message au recruteur ; instructions complémentaires, LaTeX éditable et export PDF pour les CV et lettres. |
| Suivi | États de candidature, filtres, rejet/restauration ; conservation locale facultative des documents. |
| Paramètres | Configuration indépendante des tâches IA, effort de raisonnement, limite de sortie et délai par usage. |

## Architecture et choix techniques

```mermaid
flowchart TD
  U[Utilisateur / navigateur] <-->|HTTP local| W[FastAPI / Jinja2 / JS]
  subgraph D[Docker Compose]
    W <-->|Offres et états| DB[(PostgreSQL)]
    M[Alembic / migration] --> DB
    L[Worker d'analyse] <-->|File et résultats| DB
    W <-->|YAML et documents| F[(Fichiers locaux)]
    W <-->|LaTeX et PDF| J[(Dossier de compilation)]
    J <--> C[TeX Live - isolé]
    F -->|Configuration| L
  end
  W -->|Import volontaire HTTPS| S[Sites carrière]
  W <-->|Documents et import de CV| A[API OpenAI]
  L <-->|Analyse| A
```

- **IA appliquée :** prompts contextualisés par tâche, sorties JSON structurées, validation, corrections manuelles et gestion des erreurs.
- **Architecture :** séparation des responsabilités, persistance des analyses asynchrones PostgreSQL, migrations Alembic et compilation LaTeX isolée sans réseau.
- **Qualité :** tests Pytest, Ruff, GitHub Actions et scan de secrets ; tests de génération, de confidentialité, de persistance et d'import sans appel réel aux LLM.
- **Démarche produit :** la V3 recentre l'application sur les usages éprouvés et retire la collecte automatique, le classement et les notifications. Voir le [changelog](CHANGELOG.md).

**Stack :** Python · FastAPI · Jinja2 · JavaScript · Pydantic · SQLAlchemy · PostgreSQL · Alembic · OpenAI · LaTeX / TeX Live · Docker Compose.

[Architecture détaillée](docs/architecture.md) · [Analyse IA](docs/analyse-pipeline-v3.md) · [Développement](docs/developpement.md)

## Démarrage rapide

Prérequis : Git, Docker Desktop (conteneurs Linux) ou Docker Engine avec Compose v2, et une clé API OpenAI autorisant les modèles choisis. L'utilisation de l'API peut générer des frais. Python et uv ne sont pas requis pour démarrer avec Docker.

```powershell
git clone https://github.com/edoduc/job-assistant.git
cd job-assistant
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

Renseigner dans `.env` un mot de passe PostgreSQL propre à cette installation et la clé OpenAI. Ne pas utiliser `CHANGE_ME`. Compléter les coordonnées dans `config/personal.yaml` ; le profil peut ensuite être renseigné depuis l'interface.

```powershell
docker compose up -d --build
docker compose ps -a
```

Ouvrir **http://127.0.0.1:8000**. Le premier build du compilateur peut prendre plusieurs minutes. Le service `migrate` doit se terminer avec le code 0.

Pour Linux/macOS, la mise à jour d'une installation existante et le dépannage, voir le [guide d'installation](docs/installation.md). Une migration depuis la V2 exige une [sauvegarde préalable](docs/exploitation.md).

## Confidentialité et limites

Application **locale, mono-utilisateur, sans authentification** : ne pas exposer l'interface sur Internet ou un réseau partagé. Les paramètres et documents sont conservés localement, mais l'API OpenAI reçoit du contexte professionnel filtré ; cela ne constitue pas une anonymisation complète. Les réponses de l'IA peuvent contenir des erreurs et doivent être relues. Les sites protégés ou non compatibles peuvent nécessiter une saisie manuelle. Aucune candidature n'est envoyée automatiquement.

[Confidentialité et sécurité](docs/securite-confidentialite.md) · [Signaler une vulnérabilité](SECURITY.md)

## Documentation

- [Guide utilisateur](docs/guide-utilisateur.md) · [Configuration](docs/configuration.md) · [Import](docs/sources-et-import.md)
- [CV](docs/generation-cv.md) · [Lettres et messages](docs/generation-lettres.md) · [Conservation des documents](docs/documents-candidature.md)
- [Architecture](docs/architecture.md) · [Exploitation](docs/exploitation.md) · [Développement](docs/developpement.md) · [Sommaire](docs/README.md)

## Licence

Le code et la documentation originaux sont distribués sous [licence MIT](LICENSE). Les dépendances et ressources tierces restent soumises à leurs licences respectives. Les données personnelles des utilisateurs ne font pas partie du projet public.
