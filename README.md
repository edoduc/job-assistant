# Job Assistant

**Français** · [English](README.en.md)

Assistant personnel de recherche d'emploi : sélectionner soi-même les annonces, vérifier leur adéquation avec son profil et préparer des candidatures personnalisées. Interface web en français, application locale et analyse via OpenAI. Aucun envoi automatique de candidature.

## Démonstration

https://github.com/user-attachments/assets/b676ed9c-f972-4b6f-ad11-e0164a5cba69

La vidéo présente le parcours utilisateur : profil, analyse d'une annonce, CV, lettre et suivi. Certains éléments de l'interface peuvent différer de la version actuelle.

## Fonctionnalités

- **Profil** : présentation, expériences, formations, projets, compétences, langues, qualités et liens ; import PDF/DOCX avec validation humaine.
- **Annonces** : ajout par URL ou saisie manuelle, correction des informations, filtres, favoris, rejet/restauration et suivi des candidatures.
- **Analyse** : missions, adéquation technique et aspirations, réserves et recommandation pour chaque offre.
- **Documents** : CV adapté (FR/EN), lettre de motivation ou message au recruteur, instructions complémentaires propres à chaque génération, LaTeX éditable, PDF et exports ; conservation locale facultative.
- **Paramètres** : modèles OpenAI, raisonnement, limite de sortie et délai par usage.

## Démarrage rapide

Docker Desktop avec Docker Compose, clé API OpenAI. Depuis la racine du dépôt, sous PowerShell :

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

Renseigner le mot de passe PostgreSQL et la clé OpenAI dans `.env`, puis compléter le profil et les coordonnées dans la configuration locale.

```powershell
docker compose up -d --build
```

Ouvrir **http://127.0.0.1:8000**. La migration est effectuée avant le démarrage du serveur et du worker. Pour une installation V2 existante, lire impérativement [la procédure de mise à jour et de sauvegarde](docs/exploitation.md) avant de démarrer.

## Documentation

- [Installation](docs/installation.md) · [Guide utilisateur](docs/guide-utilisateur.md) · [Configuration](docs/configuration.md) · [Import](docs/sources-et-import.md)
- [CV](docs/generation-cv.md) · [Lettres et messages](docs/generation-lettres.md) · [Conservation des documents](docs/documents-candidature.md)
- [Architecture](docs/architecture.md) · [Analyse IA](docs/analyse-pipeline-v3.md) · [Exploitation](docs/exploitation.md) · [Développement](docs/developpement.md)

## Confidentialité et limites

L'application est réservée à l'usage individuel local. Les données professionnelles nécessaires sont envoyées à OpenAI après filtrage des données personnelles ; cela ne constitue pas une anonymisation complète. Les secrets, le profil personnel et les documents restent hors Git. Les scores ne sont pas des probabilités d'embauche : vérifier les annonces et relire les documents avant de candidater. Les pages protégées peuvent nécessiter une saisie manuelle.

Le code utilise Python, FastAPI, Jinja2, JavaScript natif, PostgreSQL, Alembic et TeX Live. Le compilateur est isolé du réseau et des secrets.
