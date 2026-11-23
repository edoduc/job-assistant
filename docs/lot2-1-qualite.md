# LOT 2.1 — Enrichissement prudent des offres

## Ce qui change

- Greenhouse : recherche du contrat et du télétravail dans les métadonnées structurées par **nom du champ**, puis dans la description si le champ n'est pas fourni.
- Lever : priorité au champ `workplaceType`, au `commitment` de `categories`, puis aux descriptions lorsque le fournisseur n'a pas fourni de valeur explicite.
- Séniorité : priorité au titre ; détection conservatrice de certaines exigences explicites d'années d'expérience. Une offre sans indice reste `UNKNOWN` : elle n'est jamais déclarée « junior » par défaut.
- Une mention contradictoire laisse le champ `UNKNOWN`.
- Liste d'alias métier élargie dans `config/searches.yaml` (modifiable).
- Export CSV enrichi de `remote_evidence`, `contract_evidence`, `seniority_evidence`.
- `--diagnostics` compte les titres hors périmètre, les statuts et les principaux motifs.

**Limites :** règles textuelles prudentes, non exhaustives. Des faux positifs et faux négatifs restent possibles, notamment si la description comprend des clauses générales ou plusieurs variantes d'un même poste. Le pays ne se déduit pas d'une ville seule. Aucun score IA, crawl automatique ou dédoublonnage inter-boards n'est ajouté à cette version. Les données ne sont pas encore persistées.

## Commandes Windows

Depuis le dépôt existant, après copie des fichiers et vérification de la configuration :

```powershell
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
docker compose build app
docker compose run --rm app job-assistant collect --diagnostics --show-incompatible
docker compose run --rm app job-assistant collect --diagnostics --show-incompatible --output /data/lot21_jobs.csv
```

Fichier exporté : `data/lot21_jobs.csv`.

## Ajouter d'autres entreprises

1. Ouvrir la page officielle « Careers » de l'entreprise et noter le fournisseur ATS réellement utilisé.
2. Sur un board Greenhouse `https://job-boards.greenhouse.io/{token}`, le token est le `board_identifier`; sur Lever `https://jobs.lever.co/{site}` ou `https://jobs.eu.lever.co/{site}`, l'identifiant est `{site}` et la région est `global` ou `eu`.
3. Vérifier le lien, la réponse JSON et les conditions d'utilisation ; ajouter une nouvelle entrée unique dans `config/sources.yaml`, puis `enabled: true`.
4. Démarrer avec une collecte manuelle. Ne pas activer une collecte horaire tant que les quotas et droits ne sont pas vérifiés.

Il n'existe **pas** d'outil de découverte automatique d'entreprises dans ce lot. Aucun nouveau board réel n'est activé à ton insu ; la configuration existante est conservée.

## Contrôle de qualité conseillé

Pour Mirakl, comparer un échantillon de descriptions originales à leurs champs normalisés. Vérifier spécialement les offres `Senior`, `Lead`, `Principal`, les lieux à plusieurs pays, la mention de « hybrid » dans une présentation générique et les annonces où contrat et télétravail restent inconnus.
