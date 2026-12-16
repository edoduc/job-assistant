# Installation et démarrage

[Documentation](README.md) · [Accueil](../README.md)

## 1. Prérequis

- Git et Docker Desktop (moteur Linux, Docker Compose) ou équivalent. Les commandes ci-dessous sont en PowerShell ; adapter la syntaxe sur un autre système.
- Espace disque pour PostgreSQL et l'image optionnelle TeX Live. Pour le développement hors Docker : Python 3.12 ou 3.13 et `uv`.
- Pour l'IA : Ollama sur l'hôte, ou un compte API Hugging Face/OpenAI compatible avec le catalogue du projet. Aucun fournisseur distant n'est nécessaire pour le classement par règles.

## 2. Initialiser les configurations privées

Depuis la racine du dépôt :

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','searches','sources','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
New-Item -ItemType Directory -Force data/cv-jobs | Out-Null
```

Changer `POSTGRES_PASSWORD` dans `.env` (éviter les caractères réservés des URL SQL non encodés). Ne jamais publier `.env`. Adapter `searches.yaml`, `sources.yaml` et `personal.yaml` ; la page Profil permet d'éditer `profile.yaml`. Les sources d'exemple sont désactivées et nécessitent des identifiants réels pour collecter. Voir [Configuration](configuration.md).

## 3. Démarrer

Installation complète :

```powershell
docker compose build app web scheduler llm-worker latex-compiler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation --profile llm --profile cv up -d web scheduler llm-worker latex-compiler
```

Ouvrir `http://127.0.0.1:8000`. PostgreSQL n'expose aucun port hôte ; le port web est lié à `127.0.0.1`.

| Service | Rôle | Quand le lancer |
| --- | --- | --- |
| `db` | PostgreSQL, volume nommé | Toujours |
| `app` | CLI et migrations | Conteneur ponctuel `run --rm` |
| `web` | Interface, import CV et génération documentaire | Toujours pour le web |
| `scheduler` | Collectes, notifications | Même pour les collectes manuelles depuis l'interface |
| `llm-worker` | Analyses d'offres en arrière-plan | Avec tout fournisseur LLM, local ou distant |
| `latex-compiler` | Compilation des CV et lettres PDF | Pour ces documents ; pas nécessaire aux messages courts |

Pour un usage limité au classement et aux collectes, `docker compose --profile automation up -d web scheduler` suffit après initialisation de la base. Sans worker LLM, les demandes automatiques d'analyse ne seront pas traitées. La collecte automatique est pilotée dans l'onglet Collectes, désactivée initialement.

## 4. Choisir les modèles

### Ollama sur l'hôte

Installer et démarrer [Ollama](https://ollama.com/), puis par exemple :

```powershell
ollama pull qwen2.5:3b
ollama list
Invoke-RestMethod http://localhost:11434/api/tags
```

Le web et le worker Docker accèdent à `http://host.docker.internal:11434`. Sur un environnement Docker autre que Desktop, vérifier la résolution et l'accessibilité de cette adresse. Ne pas exposer l'API sur Internet. Dans **Paramètres**, choisir un modèle installé pour chaque tâche.

### Fournisseur distant

Renseigner `HF_TOKEN` ou `OPENAI_API_KEY` dans `.env` (sans les inscrire dans les YAML). Après modification :

```powershell
docker compose --profile llm up -d --force-recreate web llm-worker
```

Dans Paramètres, choisir le fournisseur pour les trois tâches indépendantes. Les modèles disponibles dépendent du catalogue et du compte ; les appels peuvent entraîner des coûts et transmettre du contexte professionnel hors de la machine. Voir [Configuration](configuration.md#modèles-et-réglages-par-tâche).

## 5. Activer les documents conservés (facultatif)

Dans `config/web_features.yaml`, conserver les autres réglages et définir `document_storage: true`. Redémarrer `docker compose restart web`. La conservation est désactivée par défaut. Les documents seront associés aux annonces dans le dossier privé `data/application-documents/`.

## 6. Vérifier et redémarrer

```powershell
docker compose --profile automation --profile llm --profile cv ps
docker compose run --rm app job-assistant config check
docker compose run --rm app job-assistant health
docker compose exec db psql -U jobassistant -d jobassistant -c "SELECT version_num FROM alembic_version;"
```

Révision du schéma de référence : `0011`. Les migrations sont cumulatives. Voir [Exploitation](exploitation.md) avant une mise à jour.

```powershell
docker compose down
docker compose --profile automation --profile llm --profile cv up -d web scheduler llm-worker latex-compiler
```

Omettre les services non utilisés. Sans `-v`, le volume PostgreSQL reste conservé ; `config/` et `data/` sont des dossiers de l'hôte. Ne pas supprimer le volume pour résoudre un problème de démarrage.
