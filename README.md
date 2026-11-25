## LOT 6.2 — Sources complémentaires (v0.7.2)

- Connecteur SmartRecruiters, compatible avec les connecteurs Greenhouse et Lever existants.
- Catalogue de suivi des **16 employeurs/plateformes** dans l'onglet **Collectes** ; seule ALTEN dispose à ce stade d'un identifiant SmartRecruiters vérifié et prêt à configurer (désactivé par défaut).
- Page **Doublons** : rapprochements non destructifs entre sources.
- Aucun changement de schéma PostgreSQL (migration `0004` conservée).
- Voir [documentation du LOT 6.2](docs/lot6-2-sources.md) et [exemple de configuration ALTEN](config/sources.lot62.example.yaml).

# Job Assistant — LOT 6.1 (v0.7.1)

Le **centre de pilotage des collectes** se trouve dans l'onglet
**Collectes** (`http://127.0.0.1:8000/runs`) : activation ou suspension de
l'automatisation, lancement manuel, loader, progression par source et état
du worker. Les paramètres et demandes sont persistés dans PostgreSQL
(migration `0004`). Le service scheduler traite les demandes manuelles même
lorsque l'automatisation est désactivée.

### Démarrage (Windows PowerShell)

```powershell
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
docker compose build app web scheduler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose --profile automation up -d scheduler web
```

Pour arrêter tous les conteneurs sans perdre les offres :
`docker compose down` (**sans `-v`**). Pour sauvegarder la base :
`.\scripts\backup-db.ps1`. L'automatisation est désactivée par défaut
après la migration ; l'activer depuis l'onglet Collectes.

Documentation complète : [LOT 6.1 — Pilotage](docs/lot6-1-pilotage.md).

---

# Job Assistant — LOT 6 (v0.7.0)

Interface web locale FastAPI/Jinja2 au-dessus du LOT 4. Commandes CLI antérieures conservées.

## Démarrage (Windows PowerShell)

```powershell
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
docker compose build app web scheduler
docker compose up -d db
docker compose run --rm app job-assistant db upgrade
docker compose up -d web
```

Ouvrir **http://127.0.0.1:8000** depuis le navigateur Windows.

> Le service `web` n'expose son port que sur la boucle locale de l'hôte. Ne publiez pas
> le port sur un réseau public : cette première interface personnelle ne propose pas
> d'authentification utilisateur. Les formulaires de suivi utilisent un jeton CSRF.

L'interface utilise les offres **déjà présentes** dans PostgreSQL. Le service
`web` ne collecte pas directement. Pour actualiser manuellement les offres :

```powershell
docker compose run --rm app job-assistant collect --save --diagnostics
```

**Pages** : accueil `/`, annonces `/jobs`, classement `/ranking`, détail et suivi
`/jobs/{id}`, historique `/runs`. Le suivi manuel ne transmet aucune candidature.

**Données existantes** : les migrations `0001` et `0002` sont conservées ;
la migration `0003` ajoute les notifications sans supprimer les annonces.
Conservez votre volume PostgreSQL.

Pour suivre les journaux : `docker compose logs -f web`.

Détails : [docs/lot5-interface.md](docs/lot5-interface.md).

---

# Job Assistant — LOT 4 (v0.5.0)

**Nouveau : classement des offres sauvegardées par score explicable, comparaison des compétences et suivi manuel persistant.**

Documentation : [LOT 4 — Classement et suivi](docs/lot4-classement.md).

Après validation du LOT 3, créer une branche depuis `main` à jour. Puis :

```powershell
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q

docker compose build app
docker compose run --rm app job-assistant db upgrade
docker compose run --rm app job-assistant jobs rank --search ID_RECHERCHE --min-score 0
docker compose run --rm app job-assistant jobs review mirakl_labs 6266020004 --review-status SAVED
docker compose run --rm app job-assistant jobs reviews
```

La mise à jour ne modifie pas `.env`, `config/profile.yaml`, `config/sources.yaml` ou `config/searches.yaml`. Le classement exploite les compétences déjà déclarées dans le profil personnel. **Aucune annonce ni candidature n'est envoyée automatiquement.** Ne pas utiliser `docker compose down -v`.

---

# Job Assistant — LOT 3 (v0.4.0)

**Nouveau : persistance PostgreSQL versionnée, déduplication, historique et consultation CLI.**
Documentation : [LOT 3 — Persistance](docs/lot3-persistance.md).

Après `docker compose build app` et `docker compose up -d db` :

```powershell
docker compose run --rm app job-assistant db upgrade
docker compose run --rm app job-assistant collect --save --diagnostics
docker compose run --rm app job-assistant jobs list
docker compose run --rm app job-assistant runs list
```

Les commandes existantes du LOT 2.2 restent disponibles.

---

**LOT 2.1 (v0.3.1) :** enrichissement prudent des descriptions et diagnostic de filtrage. Voir [documentation](docs/lot2-1-qualite.md).

# Job Assistant — LOT 2 (v0.3.0)

Application personnelle de veille d'offres d'emploi junior en IA en France, en CDI ou CDD, hybride ou remote.

## Ce qui fonctionne

- LOT 0 : Docker Compose, PostgreSQL, CLI, configuration.
- LOT 1 : modèles Pydantic de candidats, recherches et offres ; démonstration fictive.
- **LOT 2 : collecte réelle en lecture seule sur des boards Greenhouse et Lever**, normalisation Pydantic, statut de compatibilité conservateur, affichage terminal et export CSV. Chaque fournisseur est **désactivé par défaut**, et doit être configuré manuellement.

**Non implémentés** : matching sémantique LLM, collecte planifiée, interface web et envoi de candidature. Ils feront l'objet de lots ultérieurs.

## Mise à jour du dépôt Git existant (Windows)

1. Conserver le **même dossier Git** `D:\Documents\Travail\job-assistant` et ses fichiers privés `.env` et `config/profile.yaml`.
2. Faire un commit propre et un tag du LOT 1 avant de passer à la branche LOT 2.
3. Appliquer le fichier `job-assistant-lot2.patch` reçu avec la livraison **sur une branche** (commande `git apply --check` puis `git apply`), ou copier le contenu de l'archive complète par-dessus ton dossier Git sans supprimer `.git`.
4. Attention : `config/sources.yaml` est remplacé par un exemple désactivé. Examiner le fichier s'il a été personnalisé.
5. Vérifier les différences et les fichiers ignorés avant le commit.
6. **Le fichier `uv.lock` doit être mis à jour localement** : `uv lock`, puis `uv sync --extra dev` et `git add pyproject.toml uv.lock`.

Le patch est fourni en priorité pour conserver les corrections de Ruff du LOT 1. L'archive complète est une solution de secours, pas un nouveau dépôt à initialiser.

## Commandes d'installation

```powershell
# Depuis le dossier Git existant :
uv lock
uv sync --extra dev
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q

# Docker (pas de -v : conserver le volume PostgreSQL) :
docker compose build app
docker compose up -d db
docker compose run --rm app job-assistant health
docker compose run --rm app job-assistant domain demo
```

## Collecte

`config/sources.yaml` contient initialement des **sources désactivées**. Configure un board public Greenhouse et/ou Lever réellement utilisé par une entreprise de ton choix, vérifie les conditions d'accès, et définis `enabled: true`.

```powershell
# Vérifier que les sources sont actives, puis lancer la collecte :
docker compose run --rm app job-assistant collect

# Écrire un fichier data/jobs.csv sur Windows :
docker compose run --rm app job-assistant collect --output /data/jobs.csv

# N'interroger qu'une source :
docker compose run --rm app job-assistant collect --source mon_board

# Voir aussi les annonces aux contraintes incompatibles :
docker compose run --rm app job-assistant collect --show-incompatible
```

Le résultat console regroupe les annonces normalisées, retient les intitulés recherchés, et classe les annonces en `COMPATIBLE`, `REVIEW` ou `INCOMPATIBLE`. Il peut y avoir **zéro résultat** pour un board ; une API fonctionnelle ne garantit pas des postes junior en France.

Pour la description complète des règles, des endpoints et des limitations, lire **[docs/lot2-collecte.md](docs/lot2-collecte.md)**.

## Développement et sécurité

- Dépendances : Python 3.12, `uv`, `httpx`, `pydantic`, `pytest`, Ruff.
- Tester après chaque lot : `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pytest -q`.
- Ne jamais committer `.env`, `config/profile.yaml`, les exports `data/`, ni un mot de passe dans `.env.example`.
- Aucun scraping non autorisé LinkedIn/Indeed ; aucune soumission automatique de candidature.
- Ne pas exécuter `docker compose down -v` : cela supprimerait les données PostgreSQL.

## Prochaine phase

**LOT 3 :** migrations PostgreSQL, conservation des sources, identifiants, déduplication et historique de collecte.

## LOT 2.2 (v0.3.2) — Extraction contextualisée et Ollama optionnel

Voir [docs/lot2-2-extraction.md](docs/lot2-2-extraction.md). Le moteur de règles reste
le fonctionnement par défaut. Pour comparer l'ancienne et la nouvelle règle d'expérience :

```powershell
docker compose run --rm app job-assistant extraction benchmark
```

Pour analyser quelques annonces avec un modèle Ollama déjà installé (optionnel) :

```powershell
docker compose run --rm app job-assistant collect --source mirakl_labs --llm-model NOM_MODELE_LOCAL --llm-max-jobs 4 --show-incompatible
```


## LOT 6 — Collectes automatiques et notifications

Après `docker compose build app web scheduler` et
`docker compose run --rm app job-assistant db upgrade`, activer les collectes
avec `docker compose --profile automation up -d scheduler`.
La page `/notifications` présente les nouvelles offres pertinentes et les
notifications non lues. Le service est désactivé par défaut.
Voir [docs/lot6-automatisation.md](docs/lot6-automatisation.md).

### Catalogue ciblé et ajout volontaire d'annonces (complément avant LOT 6.3)

Depuis l'onglet **Annonces**, collez une URL HTTPS publique pour importer
volontairement une fiche et consulter sa synthèse : missions, score actuel,
compétences et points à vérifier. Les collectes automatiques ou manuelles
n'enregistrent désormais que les titres correspondant aux recherches actives.
Pour nettoyer les anciennes annonces hors cible, utilisez d'abord
`job-assistant jobs prune-off-target` (aperçu sans suppression), puis
`job-assistant jobs prune-off-target --apply` uniquement après sauvegarde.
Voir [docs/annonces-ciblees-import-manuel.md](docs/annonces-ciblees-import-manuel.md).

## LOT 7 — Profil candidat enrichi

Après `job-assistant db upgrade` (révision `0005`), ouvre `/profile` pour éditer un profil maître versionné. Les données structurées sont conservées dans PostgreSQL et sont prioritaires sur `config/profile.yaml` pour le classement et les notifications. Les PDF/DOCX sont stockés localement dans `data/profile-documents` et doivent être sauvegardés séparément de la base. Détails dans [`docs/lot7-profil-candidat.md`](docs/lot7-profil-candidat.md).

## LOT 8 — Matching sémantique local (v0.9.0)

Les fiches d'annonces proposent **Analyser avec Ollama** ; l'onglet Classement
permet de mettre en file dix annonces à la fois. Les résultats sont stockés en
base et réutilisés tant que l'annonce, le profil, la recherche et le modèle
sont inchangés. Le modèle reste facultatif : le classement à règles fonctionne
sans Ollama. L'analyse produit des missions et des compétences appuyées sur
le texte des sources, jamais sur des déductions non vérifiées.

Installation et démarrage Windows : voir `docs/lot8-ollama.md`.
