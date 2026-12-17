


# Job Assistant

**Français** · [English](README.en.md)

Assistant personnel de recherche d'emploi : centraliser les annonces, évaluer leur adéquation avec son profil et préparer des candidatures personnalisées. L'application fonctionne sur son propre ordinateur, avec une interface web en français et des modèles d'IA locaux ou distants au choix. Elle ne candidate jamais à votre place.

## Démonstration

Découvrez le parcours complet, de l'analyse d'une annonce
à la préparation d'une candidature personnalisée.


https://github.com/user-attachments/assets/b676ed9c-f972-4b6f-ad11-e0164a5cba69

Du profil professionnel au suivi de candidature : ouverture d'une annonce, analyse automatique, CV personnalisé, lettre de motivation et marquage de l'offre comme postulée. Les annotations de la vidéo sont en anglais ; l'interface reste en français.

## Fonctionnalités

| Domaine | Possibilités |
| --- | --- |
| Veille | Collectes manuelles ou planifiées de sources configurables ; import d'une offre par URL ou par texte |
| Profil | Expériences, formations, projets, compétences catégorisées, langues, qualités et liens ; import PDF/DOCX avec validation humaine |
| Annonces | Recherche, filtres, favoris, rapprochements de doublons, rejet/restauration, corrections des données et accès à la source |
| Évaluation | Classement par règles et analyse IA : missions, scores de compatibilité technique et d'aspirations, réserves et recommandation |
| CV | CV adapté en français ou anglais, LaTeX éditable, compilation isolée, contrôle d'une page A4 et export PDF/TeX/ZIP |
| Lettres et messages | Lettre de motivation A4 ou message court au recruteur, en français ou anglais, avec limite de caractères facultative pour le message |
| Documents | Conservation locale facultative des derniers CV, lettres et messages par annonce et langue, réouverture sans nouvel appel IA |
| Suivi | Marquage manuel des candidatures envoyées, alertes locales et historique des collectes |
| Configuration IA | Ollama, Hugging Face Inference Providers ou OpenAI ; réglages distincts pour analyse, CV/import et lettres/messages |

## Démarrage rapide

Prérequis : Git, Docker Desktop avec Docker Compose (conteneurs Linux), PowerShell pour les commandes ci-dessous. Python 3.12/3.13 et `uv` sont nécessaires uniquement pour le développement local. Pour les fonctions IA, prévoir Ollama sur l'hôte ou un accès API distant compatible.

Depuis la racine du dépôt, initialiser les fichiers locaux sans écraser d'éventuelle configuration existante :

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','searches','sources','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

Modifier `POSTGRES_PASSWORD` dans `.env`. Adapter les recherches et activer les sources voulues (les exemples de sources sont désactivés). Pour utiliser Ollama, démarrer son serveur sur l'hôte et installer un modèle du catalogue (par exemple `ollama pull qwen2.5:3b`). Pour un fournisseur distant, renseigner la clé correspondante dans `.env` puis choisir le modèle dans **Paramètres**.

```powershell
docker compose build app web scheduler llm-worker latex-compiler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation --profile llm --profile cv up -d web scheduler llm-worker latex-compiler
```

Ouvrir **http://127.0.0.1:8000**. Le scheduler traite les collectes, même manuelles depuis le web ; le worker LLM traite les analyses d'annonces quel que soit le fournisseur choisi ; le compilateur sert aux CV et lettres PDF. Les services facultatifs peuvent être omis pour un usage limité (voir [Installation](docs/installation.md)).

Pour conserver les documents, ajouter `document_storage: true` à `config/web_features.yaml` puis redémarrer `web`. Compléter `config/personal.yaml` localement avant de générer un document.

> `docker compose down` conserve les données. Ne pas utiliser `docker compose down -v` pour un arrêt normal.

## Parcours utilisateur

1. Compléter le profil et sélectionner les modèles adaptés à chaque tâche.
2. Collecter ou importer les annonces intéressantes.
3. Ouvrir une annonce : consulter ses scores, son analyse et les éléments à vérifier ; réanalyser si nécessaire.
4. Générer et relire le CV, la lettre ou le message ; éditer et exporter les documents.
5. Envoyer la candidature sur le site d'origine, puis activer la coche « postulée » dans Job Assistant.
6. Retrouver les documents enregistrés dans la fiche si leur conservation a été activée.

## Documentation

- [Index de la documentation](docs/README.md)
- **Utilisation** : [installation](docs/installation.md), [guide utilisateur](docs/guide-utilisateur.md), [configuration](docs/configuration.md), [sources et imports](docs/sources-et-import.md).
- **Candidatures** : [CV](docs/generation-cv.md), [lettres et messages](docs/generation-lettres.md), [documents conservés](docs/documents-candidature.md).
- **Technique** : [architecture](docs/architecture.md), [analyse IA](docs/analyse-pipeline-v3.md), [exploitation et sauvegardes](docs/exploitation.md), [développement et tests](docs/developpement.md).

## Technologies et limites

Python, FastAPI, Jinja2, JavaScript natif, Pydantic, SQLAlchemy, Alembic, PostgreSQL, httpx, pypdf, python-docx, TeX Live, Docker Compose, pytest et Ruff. La version du package est définie dans `pyproject.toml`.

L'interface est destinée à un usage individuel sur la boucle locale, sans authentification multi-utilisateur. Le profil actif est en YAML ; les offres et analyses sont en PostgreSQL ; les documents de candidature peuvent être conservés dans `data/`. Les configurations actives, secrets et documents personnels doivent rester privés. Avec un fournisseur distant, le contexte professionnel nécessaire au traitement est transmis au fournisseur : la protection des coordonnées dans la génération documentaire ne rend pas tout le profil anonyme. Voir [Architecture et confidentialité](docs/architecture.md).

Les connecteurs ne couvrent pas tout le marché, certaines pages ne sont pas importables et les analyses IA peuvent se tromper. Les scores ne sont pas des probabilités d'embauche. Toujours relire les documents et vérifier les informations avant de candidater.
