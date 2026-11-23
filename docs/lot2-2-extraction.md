# LOT 2.2 — Extraction contextualisée, preuves et analyse Ollama optionnelle

Version : 0.3.2. Aucune collecte automatique ni persistance PostgreSQL n'est ajoutée.

## Différences avec le LOT 2.1

- Reconnaissance des exigences d'années d'expérience (`at least 5 years of experience`, `3+ years of experience`, `au moins 5 ans`), avec indication obligatoire/préférentiel, intervalle et extrait de preuve.
- **Politique conservatrice :** au moins 5 ans obligatoires → `SENIOR`; 3–4 ans obligatoires → `MID`; 0–2 ans ou préférence → `UNKNOWN` (sauf si le titre donne une séniorité explicite). La classification `MID` ne correspond pas au profil `JUNIOR` et reste exclue selon la configuration actuelle. Le modèle ne constitue pas une définition universelle de la séniorité.
- Ajout des champs `experience_requirements` et `extraction_method` au modèle et au CSV.
- Analyse optionnelle avec Ollama, **désactivée par défaut** : les annonces sélectionnées sont envoyées au modèle installé localement; aucun appel à un fournisseur cloud n'est effectué par le module Ollama.
- Validation des preuves LLM (texte exact dans la description), rejet des valeurs inconnues, absence d'écrasement d'une valeur déjà définie par les règles et absence d'application d'une inférence non explicite.
- Benchmark synthétique `job-assistant extraction benchmark` comparant la classification de séniorité ancienne/nouvelle.

## Utilisation sans LLM (identique au LOT 2.1)

```powershell
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q

docker compose build app
docker compose run --rm app job-assistant collect --diagnostics --show-incompatible --output /data/mirakl_lot22.csv
docker compose run --rm app job-assistant extraction benchmark
```

La commande `extraction benchmark` est entièrement hors réseau. Elle utilise `tests/fixtures/experience_cases.json` (huit exemples **fictifs**, pas d'annonces Mirakl vérifiées). Le résultat n'est pas une garantie de précision en production.

## Option Ollama local

1. Installer Ollama sur Windows depuis son site officiel, l'exécuter et télécharger explicitement un modèle **compatible avec JSON**. Le LOT 2.2 ne télécharge pas lui-même le modèle.
2. Vérifier depuis Windows que `http://localhost:11434/api/tags` est accessible. Depuis Docker Desktop, `host.docker.internal` est le nom de l'hôte Windows. Selon le pare-feu et la configuration d'écoute Ollama, il peut être nécessaire de configurer explicitement l'accès local du conteneur à Ollama. Ne pas exposer Ollama publiquement.
3. Lancer (remplacer `NOM_MODELE_LOCAL` par un modèle réellement installé) :

```powershell
docker compose run --rm app job-assistant collect --source mirakl_labs --diagnostics --show-incompatible --llm-model NOM_MODELE_LOCAL --llm-max-jobs 4 --output /data/mirakl_ollama.csv
```

Depuis Windows, sans Docker, l'adresse par défaut `host.docker.internal` n'est pas adaptée. Utiliser :

```powershell
uv run job-assistant collect --source mirakl_labs --llm-model NOM_MODELE_LOCAL --llm-url http://localhost:11434 --llm-max-jobs 4
```

Le système sélectionne au plus 10 annonces (configurable avec `--llm-max-jobs`, max 50) dont l'intitulé correspond à la recherche et dont au moins un attribut est `UNKNOWN`, en excluant celles déjà classées `SENIOR`. Les réponses invalides ou les erreurs Ollama sont journalisées en message court, puis l'offre conserve son extraction par règles.

**Confidentialité :** même localement, ne pas utiliser le mode Ollama avec un endpoint non maîtrisé. Seules les descriptions et les intitulés sont soumis au modèle, pas le profil candidat. L'URL Ollama est limitée à une liste de noms d'hôte locaux.

## Limites reconnues

- Les règles d'années d'expérience couvrent quelques constructions françaises/anglaises, sans compréhension complète des paragraphes. Le texte des offres doit être vérifié avant candidature.
- La détection des contrats et du télétravail reste basée sur les Regex du LOT 2.1, complétables par LLM uniquement lorsque la preuve est **explicite**. `UNKNOWN` signifie « à confirmer ».
- Les phrases contenant des instructions destinées au modèle sont des données non fiables. La validation des preuves réduit les risques, mais ne garantit pas l'absence d'erreurs de compréhension.
- Aucun benchmark fondé sur les vraies descriptions Mirakl n'est fourni faute d'un jeu de référence annoté. Ajouter des exemples annotés manuellement, puis comparer les faux positifs et faux négatifs sur les mêmes annonces.
- Lors de l'intégration, ne pas remplacer `config/sources.yaml`, `.env` ou `config/profile.yaml`.
