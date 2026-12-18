# Installation

Prérequis : Git, Docker Desktop (conteneurs Linux) ou Docker Engine avec Compose v2. Python 3.12/3.13 et uv ne sont nécessaires qu'au développement hors Docker. Prévoir un accès Internet au premier build et une clé OpenAI valide pour les traitements IA (appels potentiellement facturés).

## Nouveau clone

```powershell
git clone https://github.com/edoduc/job-assistant.git
cd job-assistant
```

### Windows (PowerShell)

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
foreach ($name in @('profile','personal','llm','web_features')) {
    if (-not (Test-Path "config/$name.yaml")) {
        Copy-Item "config/$name.example.yaml" "config/$name.yaml"
    }
}
```

### Linux / macOS (shell)

```bash
[ -f .env ] || cp .env.example .env
for name in profile personal llm web_features; do
  [ -f "config/$name.yaml" ] || cp "config/$name.example.yaml" "config/$name.yaml"
done
chmod 600 .env
```

Renseigner `.env` : remplacer `CHANGE_ME` par un mot de passe fort, unique à cette installation (respecter les caractères exclus indiqués dans l'exemple) et définir `OPENAI_API_KEY`. Conserver `LLM_DEBUG=0`. Compléter localement les coordonnées dans `config/personal.yaml` ; le profil professionnel peut être complété dans l'interface. Ne jamais écraser une configuration personnelle existante.

## Démarrage et validation

```powershell
docker compose up -d --build
docker compose ps -a
docker compose logs migrate
docker compose exec web job-assistant health
```

Ouvrir http://127.0.0.1:8000. `migrate` doit terminer avec le code 0, `db` être sain et web, llm-worker et latex-compiler rester actifs. Le premier build de TeX Live peut prendre plusieurs minutes. Dans l'interface, compléter le profil, choisir les paramètres IA, importer une offre et vérifier que l'analyse et les documents fonctionnent. Pour un port 8000 déjà utilisé, arrêter l'autre installation ou choisir un autre port hôte **sur 127.0.0.1** dans une copie locale de Compose. Aucun accès public n'est prévu.

## Mise à jour

Pour une installation V2, suivre impérativement [la sauvegarde et mise à jour](exploitation.md) avant de démarrer. Les versions V3.0.0 et V3.0.1 utilisent le même schéma. Lors de la mise à jour vers V3.0.1, sauvegarder et conserver `config/web_features.yaml` : ce fichier n'est plus suivi par Git, mais reste utilisé localement. Ne pas écraser ses options existantes par défaut.

## Arrêt

```powershell
docker compose down
```

Ne pas utiliser `down -v` sauf si tu souhaites supprimer définitivement la base.
