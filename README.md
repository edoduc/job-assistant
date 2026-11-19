# Job Assistant — LOT 0

Application personnelle pour repérer des offres **junior** dans les métiers de l'IA, en **France**, avec travail **hybride ou à distance**, et contrats **CDI / CDD**.

> **Statut : socle technique LOT 0.** Il ne collecte pas encore d'offres et ne dispose pas d'interface graphique. Les connecteurs arrivent au LOT 2 et le stockage métier au LOT 3.

## 1. Prérequis Windows 10/11

- Docker Desktop installé, démarré et configuré en **Linux containers** avec moteur **WSL 2**.
- Terminal **PowerShell** (ou terminal de VS Code).
- Docker Compose v2 (`docker compose` avec un espace).
- Aucun Python installé sur Windows n'est nécessaire.

Dans PowerShell :

```powershell
docker --version
docker compose version
docker info
```

Si `docker info` échoue : vérifier que Docker Desktop est démarré et que WSL2 est activé.

## 2. Installation

Télécharger et décompresser l'archive, puis ouvrir PowerShell dans le dossier **job-assistant** (celui contenant `compose.yaml`).

```powershell
Copy-Item .env.example .env
Copy-Item config/profile.example.yaml config/profile.yaml
New-Item -ItemType Directory -Force data | Out-Null
docker compose config --quiet
docker compose build
docker compose up -d db
```

**Sécurité :** `.env` et `config/profile.yaml` sont ignorés par Git. Ne pas utiliser de vrai mot de passe personnel dans ce POC.

## 3. Vérifications

```powershell
# Vérifier que PostgreSQL fonctionne
docker compose ps

# Version de l'application
docker compose run --rm app job-assistant --version

# Vérification des critères de recherche et du profil
docker compose run --rm app job-assistant config check

# Connexion à PostgreSQL
docker compose run --rm app job-assistant db check

# Vérification complète
docker compose run --rm app job-assistant health

# Tests unitaires
docker compose run --rm app python -m pytest -q

# Vérification du style et des imports
docker compose run --rm app ruff check src tests
```

Résultat attendu pour `health` :

```text
Configuration OK : 1 recherche(s) active(s)
  - Métiers IA junior - France : 5 métiers, FR, contrats CDI, CDD
Profil OK : 0 compétence(s) renseignée(s)
PostgreSQL OK : SELECT 1
```

La commande `health` est la commande par défaut de l'image : `docker compose run --rm app` fonctionne aussi.

## 4. Configuration

- `config/searches.yaml` : cinq métiers et variantes ; France ; junior ; CDI et CDD ; distant/hybride. Les modalités ou séniorités inconnues seront conservées pour revue dans un lot ultérieur.
- `config/profile.yaml` : profil personnel privé, vide initialement.
- `config/sources.yaml` : exemples **désactivés**, connecteurs non implémentés à ce stade.

Après modification du code Python, relancer `docker compose build`. Après modification des fichiers YAML, le prochain lancement les prendra directement en compte.

## 5. Arrêter ou réinitialiser

```powershell
# Arrêter les services sans supprimer les données
docker compose down

# ATTENTION : supprimer définitivement la base locale et les données PostgreSQL
docker compose down -v
```

Éviter `down -v` sauf si vous souhaitez vraiment réinitialiser la base.

## 6. Dépannage

- **Commande docker non reconnue :** installer Docker Desktop, redémarrer le terminal.
- **Docker daemon inaccessible :** lancer Docker Desktop et vérifier le backend WSL2.
- **Échec pendant le build :** vérifier la connexion Internet et l'accès aux registres d'images et à PyPI.
- **Connexion DB refusée :** lancer `docker compose up -d db`, puis `docker compose ps` et `docker compose logs db`.
- **Mot de passe modifié après initialisation de PostgreSQL :** le volume contient toujours l'ancien mot de passe. Conserver le mot de passe initial ou changer celui de l'utilisateur dans PostgreSQL ; ne pas effacer le volume sans sauvegarde.
- **Erreur `profile.yaml` absent :** `Copy-Item config/profile.example.yaml config/profile.yaml`.
- **`.env` absent :** `Copy-Item .env.example .env`.

## 7. Architecture

`src/job_assistant/domain/` contient les contrats du domaine ; `core/` lit et valide les YAML ; `persistence/` contient une sonde PostgreSQL ; `cli.py` relie les composants. Les entités SQL métier, les migrations, les connecteurs, le matching et la collecte périodique **ne sont pas encore implémentés**.

Voir `docs/architecture.md` pour les prochains lots.
